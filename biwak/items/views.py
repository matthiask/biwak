import json
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import BadRequest, PermissionDenied
from django.core.validators import MinValueValidator
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotAllowed,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from biwak import cursors, schedules
from biwak.accounts.middleware import set_user_name
from biwak.accounts.models import Color, User
from biwak.activity import timeline as timelines
from biwak.activity.mentions import (
    reading_as as mention_reading_as,
    title as mention_title,
)
from biwak.activity.operations import (
    StillAssigned,
    is_assigned,
    is_subscribed,
    subscribe_oneself,
    unsubscribe,
)
from biwak.forms import (
    ColorSwatches,
    Confirming,
    DateInput,
    Form,
    PeopleField,
    next_url,
)
from biwak.items import due, editing, glance, operations as ops, stale, visibility
from biwak.items.filters import (
    ANYBODY,
    NO_GROUP,
    ListFilterForm,
    in_group,
    without_empty,
)
from biwak.items.models import (
    STALE_AFTER,
    STALE_AFTER_LONG,
    Comment,
    Group,
    Item,
    Kind,
    Status,
    TodoList,
)
from biwak.modals import form_response
from biwak.reactions.operations import prefetch
from biwak.richtext import checklists
from biwak.schedules.forms import (
    KEEP,
    EndsCountInput,
    EndsOnInput,
    RuleField,
    RuleFormMixin,
)
from biwak.teams.filtering import find_team


def item_for(request, pk, kind=None, *, drafts=False):
    """The item if the person may see it, else 404: the one check
    (specs/access.md), for the pages and the API; ``drafts``: the
    person's own drafts too (the editor's pages)"""
    qs = Item.objects.visible_to(request.user, drafts=drafts).select_related(
        "project", "parent", "creator"
    )
    if kind:
        qs = qs.filter(kind=kind)
    return get_object_or_404(qs, pk=pk)


def comment_for(request, pk):
    """The comment if the person may see its item, else 404: the same check
    as ``item_for()``"""
    return get_object_or_404(
        Comment.objects.filter(
            item__in=Item.objects.visible_to(request.user)
        ).select_related("item", "item__project"),
        pk=pk,
    )


class RepeatForm(RuleFormMixin, Form):
    """The "Repeat" fields shared by the inline form and the to-do's page
    (specs/todos.md, specs/rule-widget.md); ``cleaned_data["recurrence"]``
    is the rule. A rule the widget can't show stays as it is (``initial``).
    The widget starts from the due date (today without one)."""

    recurrence = RuleField(
        label=_("Repeat"),
        help_text=_("The next to-do is created when this one is completed."),
    )
    # Rendered inside the rule widget's fieldset (forms/rule_widget.html)
    recurrence_ends_on = forms.DateField(
        label=_("Repeats until"),
        required=False,
        widget=EndsOnInput(),
    )
    recurrence_count = forms.IntegerField(
        label=_("Repeats left"),
        required=False,
        widget=EndsCountInput(),
        help_text=_("How many more to-dos to create; empty: no limit."),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        widget = self.fields["recurrence"].widget
        widget.anchor = self.initial.get("due_on") or schedules.today()
        # The last to-do of a counted series has 0 left: shown and taken
        # back as that (found 2026-11-28, verification round 2: it was
        # shown empty, and saving the form made the series endless)
        self.least = 0 if self.initial.get("recurrence_count") == 0 else 1
        self.fields["recurrence_count"].validators.append(MinValueValidator(self.least))
        widget.ends = self.ends()

    def ends(self, *, posted=True):
        """The end date and count as the rule widget shows them: what was
        posted (``posted``) or the initial values"""

        def shown(name):
            field = self[name]
            value = field.value() if posted else field.initial
            if hasattr(value, "isoformat"):
                return value.isoformat()
            return "" if value is None else value

        return {
            "on": shown("recurrence_ends_on"),
            "count": shown("recurrence_count"),
            "least": self.least,
        }

    def clean(self):
        data = super().clean()
        if data.get("recurrence") is KEEP:
            data["recurrence"] = self.initial.get("recurrence", "")
        return data

    def recurrence_kwargs(self):
        data = self.cleaned_data
        return {
            "recurrence": data["recurrence"],
            "recurrence_ends_on": data["recurrence_ends_on"],
            "recurrence_count": data["recurrence_count"],
        }


class TodoFieldsForm(RepeatForm):
    """A to-do's fields, for adding one (``TodoForm``) and on its page
    (``TodoDetailForm``); ``item`` is the to-do or its list"""

    title = forms.CharField(label=_("title"), max_length=500)
    notes = forms.CharField(
        label=_("notes"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("Markdown"),
    )
    # Both always there, start first, short labels (specs/start-dates.md,
    # decided 2026-11-22); the start's max is the due date
    # (frontend/start-date.js)
    starts_on = forms.DateField(
        label=_("start"),
        required=False,
        widget=DateInput(attrs={"data-starts-on": ""}),
    )
    due_on = forms.DateField(
        label=_("due"),
        required=False,
        widget=DateInput(),
    )
    assignees = PeopleField(label=_("assignees"), queryset=User.objects.none())

    def __init__(self, *args, item, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignees"].queryset = ops.assignable_people(item, user)
        # Teams add their members (specs/teams.md)
        self.fields["assignees"].offer_teams(
            project=item.project, visible=item.is_client_visible
        )

    def clean(self):
        data = super().clean()
        # Dates entered too far (a date stored before stays when unchanged)
        for name in ["starts_on", "due_on", "recurrence_ends_on"]:
            if data.get(name) and name in self.changed_data:
                try:
                    ops.check_reasonable(data[name])
                except ops.InvalidDates as exc:
                    self.add_error(name, str(exc))
        if "due_on" in data and "starts_on" in data:
            try:
                ops.check_dates(data["starts_on"], data["due_on"])
            except ops.InvalidDates as exc:
                self.add_error("starts_on", str(exc))
        # Where the end is given (on the to-do's page: changed), as in
        # ``update_todo()``
        if (
            data.get("recurrence")
            and "due_on" in data
            and "recurrence_ends_on" in data
            and "recurrence_count" in data
            and "recurrence_ends_on" in self.recurrence_kwargs()
        ):
            try:
                ops.check_repeats_until(data["recurrence_ends_on"], data["due_on"])
            except ops.InvalidDates as exc:
                self.add_error("recurrence_ends_on", str(exc))
        return data


class TodoForm(TodoFieldsForm):
    """Adding a to-do from the list: inline, with everything a to-do has
    at first (specs/todos.md); without JavaScript a plain form"""

    group = forms.IntegerField(required=False, widget=forms.HiddenInput)
    field_order = ["title", "notes", "assignees", "starts_on", "due_on", "group"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["notes"].widget.attrs["rows"] = 3
        self.fields["notes"].help_text = ""


def wants_fragment(request):
    """The inline form (frontend/add-todo.js) wants the new row only"""
    return request.headers.get("X-Biwak-Fragment") == "1"


def _todos(todolist_item):
    return glance.with_signals(
        Item.objects
        .filter(parent=todolist_item, kind=Kind.TODO)
        .exclude(status=Status.TRASHED)
        .select_related("todo")
        .prefetch_related("todo__assignees")
    )


# The completed to-dos below a list (specs/todos.md, "Completed to-dos";
# Basecamp's numbers, to be confirmed by the user): shown at first, and
# added by each "Show more"
COMPLETED_FIRST = 5
COMPLETED_MORE = 25


def _completed_page(todos, *, size, before=None):
    """The next ``size`` completed to-dos, the latest first, after the cursor
    ``before`` (``biwak/cursors.py``, of the last one shown) and the
    cursor of the page after it, or ``None`` at the end."""
    todos = todos.filter(todo__completed_at__isnull=False)
    if before:
        try:
            at, pk = cursors.decode(before)
        except ValueError as error:
            # A 400 like the other pages' (decided 2026-12-08, verification
            # round 21)
            raise BadRequest("Invalid cursor.") from error
        todos = todos.filter(cursors.older("todo__completed_at", at, pk))
    rows = list(todos.order_by("-todo__completed_at", "-pk")[: size + 1])
    more = len(rows) > size
    rows = rows[:size]
    cursor = None
    # None asked for (the count read as 0, one completed since): none
    # shown, no cursor (verification round 22)
    if more and rows:
        last = rows[-1]
        cursor = cursors.encode(last.todo.completed_at, last.pk)
    return rows, cursor


def _shown(value, default):
    """A count from the query, ``default`` for anything else"""
    try:
        return max(default, int(value))
    except TypeError, ValueError:
        return default


def _completed_more(item, *, cursor, shown, keep):
    """ "Show more": the list's page showing ``COMPLETED_MORE`` more (the
    way without JavaScript, and the address htmx puts in the bar, so that
    reloading and live updates keep them) and the fragment htmx loads;
    ``keep`` the view and the filters"""
    if cursor is None:
        return {}
    page = dict(keep)
    fragment = {"before": cursor, "shown": shown, **page}
    page["completed"] = shown + COMPLETED_MORE
    return {
        "more_url": f"{item.get_absolute_url()}?{urlencode(page)}",
        "more_fragment_url": (
            f"{reverse('list_completed', args=[item.pk])}?{urlencode(fragment)}"
        ),
    }


class ListFilter:
    """A list's filter from the query (specs/todos.md, "Filters on a
    list"): ``todos`` filtered (none for unknown values, never a silent
    "everything"), ``keep`` the view and the filters for the list's links,
    ``back`` where completing a to-do returns to"""

    def __init__(self, request, item):
        query = without_empty(request.GET)
        # A link spelling the default out
        if query.get("assignee") == ANYBODY:
            del query["assignee"]
        self.form = ListFilterForm(query, user=request.user, todolist=item)
        self.valid = self.form.is_valid()
        todos = _todos(item)
        if self.valid:
            self.filters = {k: v for k, v in self.form.cleaned_data.items() if v}
            todos = due.assigned_to(
                todos, request.user, self.filters.get("assignee") or None
            )
            if team := find_team(request.user, self.filters.get("team")):
                todos = due.in_team(todos, request.user, team)
            todos = in_group(todos, self.filters.get("group"))
        else:
            self.filters = {
                name: query[name] for name in self.form.fields if name in query
            }
            todos = todos.none()
        self.todos = todos
        view = {"view": query["view"]} if "view" in query else {}
        self.keep = view | self.filters
        # "Reset filters", the menu's and the line's: the view stays
        self.reset_url = item.get_absolute_url() + (
            f"?{urlencode(view)}" if view else ""
        )
        # One group shown (or those outside groups): the others' cards go
        self.group = self.filters.get("group") if self.valid else None
        self.back = (
            f"{item.get_absolute_url()}?{urlencode(self.keep)}" if self.keep else ""
        )

    def context(self):
        return {
            "filter_form": self.form,
            "filtered": len(self.filters),
            "chosen_filters": self.form.chosen() if self.valid else [],
            "filters_query": urlencode(self.filters),
            "reset_url": self.reset_url,
            "back": self.back,
        }


def completed_todos(request, pk):
    """The next page of a list's completed to-dos, for "Show more" (htmx)"""
    item = item_for(request, pk, Kind.LIST)
    filtered = ListFilter(request, item)
    rows, cursor = _completed_page(
        filtered.todos, size=COMPLETED_MORE, before=request.GET.get("before")
    )
    shown = _shown(request.GET.get("shown"), 0) + len(rows)
    return render(
        request,
        "items/_completed.html",
        {"item": item, "completed": rows, "back": filtered.back}
        | _completed_more(item, cursor=cursor, shown=shown, keep=filtered.keep),
    )


def todolist(request, pk):
    item = item_for(request, pk, Kind.LIST)
    todolist = item.todolist
    filtered = ListFilter(request, item)
    todos = filtered.todos
    open_todos = todos.filter(todo__completed_at__isnull=True).order_by(
        "position", "pk"
    )
    completed_count = todos.filter(todo__completed_at__isnull=False).count()
    groups = list(todolist.groups.all())
    by_group = {None: []} | {g.pk: [] for g in groups}
    if filtered.group:
        groups = [g for g in groups if str(g.pk) == filtered.group]
    for todo in open_todos:
        by_group[todo.todo.group_id].append(todo)
    form = TodoForm(request.POST or None, item=item, user=request.user)
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            group = None
            if group_id := data["group"]:
                group = Group.objects.filter(pk=group_id).first()
                if group is not None and group.todolist_id != todolist.pk:
                    raise Http404
            try:
                if group_id and group is None:
                    # A column deleted since the page was shown: its inline
                    # form says so (verification round 7, 2026-11-29: a
                    # 404, "Not saved, please try again." for ever)
                    raise ops.GroupGone
                todo = ops.create_todo(
                    todolist=item,
                    title=data["title"],
                    creator=request.user,
                    group=group,
                    notes=data["notes"],
                    due_on=data["due_on"],
                    starts_on=data["starts_on"],
                    assignees=list(data["assignees"]),
                    **form.recurrence_kwargs(),
                )
            except ValueError as exc:
                # An archived list or project (ops.refuse_closed())
                form.add_error(None, str(exc))
            else:
                if wants_fragment(request):
                    return render(
                        request, "items/_todo.html", {"todo": todo}, status=201
                    )
                return redirect(item)
        if wants_fragment(request):
            return HttpResponse(
                " ".join(e for errors in form.errors.values() for e in errors),
                status=422,
                content_type="text/plain; charset=utf-8",
            )
    view = request.GET.get("view") or todolist.view
    # At most all of them (decided 2026-12-08, verification round 21: a
    # number beyond a bigint was a 500)
    completed, completed_cursor = _completed_page(
        todos,
        size=min(
            _shown(request.GET.get("completed"), COMPLETED_FIRST), completed_count
        ),
    )
    return render(
        request,
        "items/todolist.html",
        {
            "item": item,
            "todolist": todolist,
            "ungrouped": by_group[None],
            "groups": [(g, by_group[g.pk]) for g in groups],
            "one_group": filtered.group,
            "keep_query": urlencode({
                k: v for k, v in filtered.keep.items() if k != "group"
            }),
            "completed": completed,
            "completed_count": completed_count,
            **_completed_more(
                item, cursor=completed_cursor, shown=len(completed), keep=filtered.keep
            ),
            **filtered.context(),
            # On the board, the column of to-dos outside groups shows while
            # the list has any, matching the filter or not, so that
            # filtering keeps the columns (and the board's width)
            "hide_ungrouped": (bool(filtered.group) and filtered.group != NO_GROUP)
            or (
                bool(groups)
                and not filtered.group
                and not by_group[None]
                and not (
                    filtered.filters
                    and _todos(item)
                    .filter(todo__completed_at__isnull=True, todo__group=None)
                    .exists()
                )
            ),
            "all_done": bool(completed_count) and not any(by_group.values()),
            "nothing_matches": bool(filtered.filters)
            and not completed_count
            and not any(by_group.values()),
            "form": form,
            "people": form.fields["assignees"].queryset,
            "people_teams": form.fields["assignees"].widget.team_attrs(),
            "view": view,
            "can_change": ops.can_change(request.user, item),
            "can_add": ops.may_add_to(request.user, item),
        },
    )


def changeable_list(request, pk):
    """The list if the person may change it and its groups: clients only
    lists they created (``can_change()``, 403); for the pages and the API"""
    item = item_for(request, pk, Kind.LIST)
    if not ops.can_change(request.user, item):
        raise PermissionDenied(_("You can only change lists you created."))
    return item


def changeable_group(request, pk):
    """The group and its list, changed like the list"""
    group = get_object_or_404(Group, pk=pk)
    return group, changeable_list(request, group.todolist_id)


class GroupForm(Form):
    title = forms.CharField(label=_("title"), max_length=200)
    # None by default, as for folders (specs/core.md, "Group colors")
    color = forms.ChoiceField(
        label=_("color"),
        choices=[("", _("None")), *Color.choices],
        required=False,
        initial="",
        widget=ColorSwatches,
    )
    # A backlog's to-dos: 365 days instead of 90, staff only
    # (specs/stale-todos.md)
    keep_for_a_year = forms.BooleanField(
        label=_("Keep untouched to-dos for a year"),
        required=False,
        help_text=_("Otherwise they're marked as obsolete after 90 days."),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if user.is_client:
            del self.fields["keep_for_a_year"]

    def group_fields(self):
        """The operations' arguments"""
        data = self.cleaned_data
        fields = {"title": data["title"], "color": data["color"]}
        if "keep_for_a_year" in data:
            fields["stale_after"] = (
                STALE_AFTER_LONG if data["keep_for_a_year"] else STALE_AFTER
            )
        return fields


def group_create(request, pk):
    """A new group: a modal on the list's page, also a page of its own"""
    item = changeable_list(request, pk)
    form = GroupForm(request.POST or None, user=request.user)
    if form.is_valid():
        ops.create_group(todolist=item.todolist, **form.group_fields())
        return redirect(item)
    return form_response(
        request,
        form,
        title=_("New group"),
        item=item,
        parent=item,
        cancel_url=item.get_absolute_url(),
        submit_label=_("Add group"),
    )


@require_POST
def group_delete(request, pk):
    group, item = changeable_group(request, pk)
    ops.delete_group(group)
    return redirect(item)


def group_edit(request, pk):
    """Editing a group (its title and color): a modal on the list's page,
    also a page"""
    group, item = changeable_group(request, pk)
    form = GroupForm(
        request.POST or None,
        user=request.user,
        initial={
            "title": group.title,
            "color": group.color,
            "keep_for_a_year": group.stale_after == STALE_AFTER_LONG,
        },
    )
    if form.is_valid():
        try:
            ops.update_group(group, **form.group_fields())
        except ops.GroupGone as exc:
            # Deleted meanwhile (verification round 8, 2026-11-29)
            form.add_error(None, str(exc))
        else:
            return redirect(item)
    return form_response(
        request,
        form,
        title=_("Edit the group"),
        item=item,
        parent=item,
        cancel_url=item.get_absolute_url(),
        submit_label=_("Save"),
    )


@require_POST
def group_move(request, pk):
    """Dragging (quietly) or the up and down buttons (redirecting back)"""
    group, item = changeable_group(request, pk)
    try:
        ops.move_group(group, index=_index(request.POST.get("index", 0)) or 0)
    except ops.GroupGone as exc:
        # Deleted meanwhile (verification round 8, 2026-11-29)
        if request.POST.get("quiet"):
            return refused_drag(request, exc)
        messages.error(request, str(exc))
        return redirect(item)
    if request.POST.get("quiet"):
        return HttpResponse(status=204)
    return redirect(item)


def _number(value):
    """A number posted (an ID, an index); 400 for anything else"""
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise BadRequest(f"Not a number: {value!r}") from exc


def _index(value):
    """A position, or None for the end"""
    return None if value in {None, "", "end"} else max(0, _number(value))


@require_POST
def todo_move(request, pk):
    """Dragging (frontend/todos.js, quietly): into a list's group at an
    index. The to-do's page (keyboard): ``target`` is ``LIST`` or
    ``LIST:GROUP``, ``index`` 0 (the top) or empty (the end)."""
    item = item_for(request, pk, Kind.TODO)
    if item.todo.is_completed:
        # No grip and no "Move to…" (404 there); the selection's "Move…"
        # takes them on purpose
        return HttpResponse(status=400)
    list_id, group_id = (
        request.POST.get("list", item.parent_id),
        request.POST.get("group"),
    )
    if target_value := request.POST.get("target"):
        list_id, _sep, group_id = target_value.partition(":")
    target = item_for(request, _number(list_id), Kind.LIST)
    if target.project_id != item.project_id:
        # To-dos stay in their project
        return HttpResponse(status=400)
    group = None
    if group_id:
        group = get_object_or_404(Group, pk=_number(group_id), todolist=target.todolist)
    if refused := refuse_showing(request, [item], target):
        return refused
    try:
        ops.move_todo(
            item,
            todolist=target,
            group=group,
            index=_index(request.POST.get("index")),
            actor=request.user,
            open_only=True,
        )
    except ValueError as exc:
        # Into an archived list or project (ops.refuse_closed()), changed
        # meanwhile
        return refused_drag(request, exc)
    if request.headers.get("HX-Request") or request.POST.get("quiet"):
        return HttpResponse(status=204)
    return redirect(item if target_value else target)


class MoveTodoForm(Confirming):
    """Moving a to-do without dragging: the list or one of its groups, and
    where in it; into a list clients see an internal to-do asks first
    (``confirmed``)"""

    target = forms.ChoiceField(label=_("List and group"))
    index = forms.ChoiceField(
        label=_("Position"),
        choices=[("0", _("To the top")), ("end", _("To the end"))],
        initial="end",
        widget=forms.RadioSelect,
    )

    def __init__(self, *args, targets, **kwargs):
        super().__init__(*args, **kwargs)
        choices = []
        for target, groups in targets:
            label = str(target)
            if target.is_client_visible:
                label += f" ({_('clients can see this')})"
            choices.append((
                label,
                [
                    (str(target.pk), str(target)),
                    *((f"{target.pk}:{g.pk}", f"{target} / {g}") for g in groups),
                ],
            ))
        self.fields["target"].choices = choices


def todo_move_to(request, pk):
    """Moving a to-do to a list or group: a modal on its page, also a page"""
    item = item_for(request, pk, Kind.TODO)
    if item.todo.is_completed:
        raise Http404
    todo = item.todo
    initial = f"{item.parent_id}:{todo.group_id}" if todo.group_id else item.parent_id
    form = MoveTodoForm(
        request.POST or None,
        targets=_move_targets(request, item),
        initial={"target": str(initial)},
    )
    clients_note = ""
    if form.is_valid():
        list_id, _sep, group_id = form.cleaned_data["target"].partition(":")
        target = item_for(request, int(list_id), Kind.LIST)
        group = None
        if group_id:
            group = get_object_or_404(Group, pk=int(group_id), todolist=target.todolist)
        # Into a list clients see: asks first, like the switch; into an
        # internal one asks nothing, like the switch (decided 2026-11-29
        # by the user, verification round 4)
        clients_note = shown_note([item], target)
        if not clients_note or form.asked(form.cleaned_data["target"]):
            clients_note = ""
            try:
                ops.move_todo(
                    item,
                    todolist=target,
                    group=group,
                    index=_index(form.cleaned_data["index"]),
                    actor=request.user,
                    open_only=True,
                )
            except ValueError as exc:
                # Into an archived list or project (ops.refuse_closed())
                form.add_error(None, str(exc))
            else:
                return redirect(item)
    return form_response(
        request,
        form,
        title=_("Move to…"),
        item=item,
        parent=item.parent,
        cancel_url=item.get_absolute_url(),
        submit_label=_("Move"),
        template="items/across_form.html",
        destructive=bool(clients_note),
        extra={"clients_note": clients_note},
    )


def todos_to_move(request, target, ids):
    """The to-dos by ID, for moving into the list ``target``: 404 unless
    the person sees them all, 400 for to-dos of another project and for
    completed ones, which have no grip (the pages and the API)"""
    todos = {
        todo.pk: todo
        for todo in Item.objects
        .visible_to(request.user)
        .filter(pk__in=ids, kind=Kind.TODO)
        .select_related("todo")
    }
    if not ids or len(todos) != len(set(ids)):
        raise Http404(_("Not all of these to-dos were found."))
    if any(todo.project_id != target.project_id for todo in todos.values()):
        raise BadRequest(_("To-dos can't move to another project."))
    if any(todo.todo.is_completed for todo in todos.values()):
        raise BadRequest(_("Completed to-dos can't be moved."))
    return todos


@require_POST
def todos_move(request, pk):
    """Dragging one or several to-dos (frontend/todos.js) into list ``pk``,
    a ``group`` (empty: ungrouped), next to each other at ``index`` among
    the others there, or after the to-do ``after`` (before ``before``)
    shown next to them, which counts in a filtered list; ``todos`` in their
    new order"""
    target = item_for(request, pk, Kind.LIST)
    # A repeated ID counts once, as in the API
    ids = list(dict.fromkeys(_number(value) for value in request.POST.getlist("todos")))
    try:
        todos = todos_to_move(request, target, ids)
    except BadRequest as exc:
        # A completed one (a row completed a moment ago, a page from
        # before) answers like other refused drags (decided 2026-12-13 by
        # the user, verification round 27: a bare 400 reloaded without a
        # word)
        return refused_drag(request, exc)
    group = None
    if group_id := request.POST.get("group"):
        group = get_object_or_404(Group, pk=_number(group_id), todolist=target.todolist)
    neighbours = {
        name: _number(value)
        for name in ("after", "before")
        if (value := request.POST.get(name))
    }
    if refused := refuse_showing(request, todos.values(), target):
        return refused
    try:
        ops.move_todos(
            [todos[pk] for pk in ids],
            todolist=target,
            group=group,
            index=_index(request.POST.get("index")),
            actor=request.user,
            open_only=True,
            **neighbours,
        )
    except ValueError as exc:
        return refused_drag(request, exc)
    return HttpResponse(status=204)


def refused_drag(request, exc):
    """A refused drag's 400 with the reason: the script reloads the page
    (``frontend/http.js``), which shows it as a message (verification round
    7, 2026-11-29: it reloaded without one)"""
    messages.error(request, str(exc))
    return HttpResponse(str(exc), status=400, content_type="text/plain; charset=utf-8")


@require_POST
def todo_toggle(request, pk):
    """Completes (``done=1``) or reopens (``done=0``) a to-do: what the
    button said, so a page from before someone else's change doesn't undo
    it; already so, nothing happens. A row's script toggling in place
    (``X-Biwak-In-Place``, frontend/celebrate.js) gets no page, a 204 and
    ``X-Biwak-Moved: end`` when the reopened to-do went to the end, its
    position taken (decided 2026-12-13 by the user, verification round 28:
    its own tab moves it there too)."""
    item = item_for(request, pk, Kind.TODO)
    done = request.POST.get("done")
    if done not in {"0", "1"}:
        return HttpResponse(status=400)
    to_end = False
    if done == "1":
        # Done already, nothing happens; an obsolete one becomes done
        ops.complete(item, actor=request.user)
    elif done == "0" and item.todo.is_completed:
        to_end = ops.reopen(item, actor=request.user)
    if request.headers.get("X-Biwak-In-Place"):
        response = HttpResponse(status=204)
        if to_end:
            response["X-Biwak-Moved"] = "end"
        return response
    return redirect(next_url(request) or item.parent)


@require_POST
def todo_obsolete(request, pk):
    """Marks an open to-do as obsolete (specs/stale-todos.md): whoever may
    complete it; no question, reopening undoes it"""
    item = item_for(request, pk, Kind.TODO)
    ops.mark_obsolete(item, actor=request.user)
    return redirect(next_url(request) or item)


class TodoDetailForm(TodoFieldsForm):
    field_order = ["title", "notes", "starts_on", "due_on", "assignees"]

    # What the form showed when it opened (its dates, assignees and repeat,
    # whether the to-do was open): saved, it applies only what differs from
    # that, so "Assign…", "Due date…" or the API meanwhile stay (decided
    # 2026-11-29 by the user, verification round 5; round 4 did it for the
    # repeat alone). The title and notes have the version (``base``).
    shown = forms.CharField(required=False, widget=forms.HiddenInput)

    SHOWN = [
        "starts_on",
        "due_on",
        "assignees",
        "recurrence",
        "recurrence_ends_on",
        "recurrence_count",
    ]
    RULE = ["recurrence", "recurrence_ends_on", "recurrence_count"]

    def __init__(self, *args, item, user, **kwargs):
        super().__init__(*args, item=item, user=user, **kwargs)
        # Who can't be assigned anymore but still is (a client on a to-do
        # made internal) is offered too, so saving never drops anybody
        # silently: they stay unless taken out
        self.fields["assignees"].queryset = ops.assignable_or_assigned(item, user)
        self.initial["shown"] = json.dumps(
            self._values(self.initial) | {"open": not item.todo.is_completed}
        )

    @classmethod
    def _values(cls, values):
        def text(name, value):
            if name == "assignees":
                return sorted(getattr(v, "pk", v) for v in value or ())
            if hasattr(value, "isoformat"):
                return value.isoformat()
            return "" if value is None else str(value)

        return {name: text(name, values.get(name)) for name in cls.SHOWN}

    def _shown(self):
        """What the form showed, None for a form without it (it gives
        everything, as before)"""
        try:
            shown = json.loads(self.data.get("shown") or "null")
        except ValueError:
            return None
        return shown if isinstance(shown, dict) else None

    def _changed(self):
        """The names of the fields changed from what the form showed"""
        shown = self._shown()
        values = self._values(self.cleaned_data)
        return {
            name
            for name in self.SHOWN
            if shown is None or shown.get(name) != values[name]
        }

    def recurrence_kwargs(self):
        """The parts of the repeat changed in the form: what it showed
        stays as stored, whatever happened meanwhile"""
        changed = self._changed()
        return {
            name: value
            for name, value in super().recurrence_kwargs().items()
            if name in changed
        }

    def changes(self, todo):
        """``update_todo()``'s arguments for the dates and the assignees
        changed in the form; the assignees it added or took out, the
        others as they are now"""
        changed = self._changed()
        data = self.cleaned_data
        kwargs = {
            name: data[name] for name in ["starts_on", "due_on"] if name in changed
        }
        if "assignees" in changed:
            if self._shown() is None:
                kwargs["assignees"] = list(data["assignees"])
            else:
                shown = set(self._shown().get("assignees") or ())
                posted = {user.pk: user for user in data["assignees"]}
                now = {user.pk: user for user in todo.assignees.all()}
                kwargs["assignees"] = [
                    user for pk, user in now.items() if pk in posted or pk not in shown
                ] + [
                    user
                    for pk, user in posted.items()
                    if pk not in now and pk not in shown
                ]
        return kwargs

    def completed_meanwhile(self, todo):
        """Open when the form showed it, completed since: completed now, or
        open again with the repeat it showed moved on to the next one
        (decided 2026-11-29 by the user, verification round 6: a changed
        repeat on the reopened one made two series)"""
        shown = self._shown()
        if not (shown and shown.get("open")):
            return False
        return todo.is_completed or bool(
            shown.get("recurrence") and not todo.recurrence
        )


class CommentForm(Form):
    content = forms.CharField(
        label=_("Comment"), widget=forms.Textarea(attrs={"rows": 3})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The "Comments" heading is right above the field
        self.fields["content"].hide_label = True


class CommentEditForm(Form):
    content = forms.CharField(
        label=_("Comment"), widget=forms.Textarea(attrs={"rows": 6})
    )


def changeable_comment(request, pk):
    """The comment if the person sees its item (else 404) and may change it:
    its author only (else 403), not once deleted (410, the refusal; decided
    2026-12-02, GitHub issue #12)"""
    comment = comment_for(request, pk)
    if comment.author_id != request.user.pk:
        raise PermissionDenied
    if comment.deleted_at is not None:
        raise ops.CommentDeleted
    return comment


def comment_edit(request, pk):
    """Editing one's comment: a modal on the item's page (its "…" menu),
    also a page; saving goes back to the page at the comment. Like the
    other edit forms it holds the editing marker (the comment's boxes
    aren't ticked while it's open) and carries ``base``: ticked meanwhile,
    the save is refused rather than undoing the tick (verification round
    12, specs/editor.md)."""
    comment = changeable_comment(request, pk)
    item = comment.item
    form = CommentEditForm(request.POST or None, initial={"content": comment.content})
    form.mentions(item, "content")
    base = request.POST.get("base") or editing.comment_version(comment)
    if form.is_valid():
        # Gone or deleted meanwhile: the refusal, a 410 the modal shows
        # above what was typed (``locks.RefusedMiddleware``)
        try:
            ops.edit_comment(
                comment,
                actor=request.user,
                content=form.cleaned_data["content"],
                base=request.POST.get("base"),
            )
        except editing.StaleEdit as exc:
            form.add_error(
                None,
                editing.stale_message(request.user, item.project, exc.who, exc.when),
            )
        else:
            return redirect(comment.get_absolute_url())
    editing.start(item, request.user, comment=comment)
    return form_response(
        request,
        form,
        title=_("Edit comment"),
        item=item,
        cancel_url=comment.get_absolute_url(),
        submit_label=_("Save"),
        template="items/comment_form.html",
        extra={"comment": comment, "base": base},
    )


@require_POST
def comment_editing(request, pk):
    """The comment's edit form is open (renewed every minute,
    frontend/editing.js) or, with ``release``, closed; while it's open
    nobody ticks the comment's boxes (specs/editor.md)"""
    comment = changeable_comment(request, pk)
    if request.POST.get("release"):
        editing.stop(comment.item, request.user, comment=comment)
    else:
        editing.start(comment.item, request.user, comment=comment)
    return HttpResponse(status=204)


def comment_delete(request, pk):
    """Deleting one's comment: asks first (a modal, also a page), the POST
    empties it (``ops.delete_comment()``)"""
    comment = changeable_comment(request, pk)
    if request.method != "POST":
        return form_response(
            request,
            None,
            title=_("Delete comment"),
            intro=_(
                "Its text, reactions and attached files are deleted;"
                " “Deleted comment” stays in its place."
            ),
            item=comment.item,
            cancel_url=comment.get_absolute_url(),
            submit_label=_("Delete comment"),
            destructive=True,
        )
    ops.delete_comment(comment, actor=request.user)
    return redirect(comment.get_absolute_url())


def todo(request, pk, *, edit=False):
    """The to-do's page: the to-do to read, or with ``edit`` (its own URL,
    also a posted form) the form in place of the text; the page's htmx
    takes the same region out of either (specs/ui.md, "Click to edit")"""
    item = item_for(request, pk, Kind.TODO)
    todo = item.todo
    edit = edit or request.POST.get("form") == "todo"
    form = TodoDetailForm(
        request.POST if request.POST.get("form") == "todo" else None,
        initial={
            "title": item.title,
            "notes": todo.notes,
            "due_on": todo.due_on,
            "starts_on": todo.starts_on,
            "assignees": list(todo.assignees.all()),
            "recurrence": todo.recurrence,
            "recurrence_ends_on": todo.recurrence_ends_on,
            "recurrence_count": todo.recurrence_count,
        },
        item=item,
        user=request.user,
    )
    form.mentions(item, "title", "notes")
    base = request.POST.get("base") or editing.version(item)
    if form.is_valid():
        data = form.cleaned_data
        rule = form.recurrence_kwargs()
        # Completed meanwhile, the rule moved on: a changed repeat goes to
        # the to-do carrying the series, the rest stays here (decided
        # 2026-11-29 by the user, verification round 5)
        carrier = None
        if rule and form.completed_meanwhile(todo):
            carrier = ops.series_carrier(item, request.user)
        try:
            ops.update_todo_and_carrier(
                item,
                carrier=carrier,
                rule=rule,
                actor=request.user,
                title=data["title"],
                notes=data["notes"],
                base=request.POST.get("base"),
                **form.changes(todo),
            )
        except editing.StaleEdit as exc:
            form.add_error(
                None,
                editing.stale_message(request.user, item.project, exc.who, exc.when),
            )
        except (ops.InvalidDates, ops.AssignRefused) as exc:
            # Assigning somebody who can't see it anymore (its list hidden
            # meanwhile): the form's error, as the API's 400 (verification
            # round 8, 2026-11-29)
            form.add_error(None, str(exc))
        else:
            if carrier:
                messages.info(
                    request,
                    _(
                        "This to-do was completed meanwhile: the changed repeat"
                        " was saved on the next one, which carries the series."
                    ),
                )
            return redirect(item)
    if edit:
        # Shown now: nobody ticks the text meanwhile (specs/editor.md)
        editing.start(item, request.user)
    prefetch(item)
    comment_form = CommentForm(
        request.POST if request.POST.get("form") == "comment" else None
    )
    comment_form.mentions(item, "content")
    if comment_form.is_valid():
        try:
            comment = ops.add_comment(
                item, author=request.user, content=comment_form.cleaned_data["content"]
            )
        except ops.Gone as exc:
            # Trashed or out of sight meanwhile (verification round 9,
            # 2026-11-29): the text stays in the form
            comment_form.add_error(None, str(exc))
        else:
            # At the comment (GitHub issue #12)
            return redirect(comment.get_absolute_url())
    return render(
        request,
        "items/todo.html",
        {
            "item": item,
            "todo": todo,
            "form": form,
            "edit": edit,
            "can_edit": True,
            "base": base,
            "comment_form": comment_form,
            "timeline": timelines.entries_for(
                item, request.user, item.comments.select_related("author")
            ),
            # Clients only learn about the project's members
            "subscribers": item.project.people_known_to(
                request.user,
                [s.user for s in item.subscriptions.select_related("user")],
            ),
            "is_subscribed": is_subscribed(request.user, item),
            "is_assigned": is_assigned(request.user, item),
            "move_targets": _move_targets(request, item),
            "can_change": ops.can_change(request.user, item),
            "previous": _previous(request, todo),
            "stale": _stale_banner(request, item),
        },
    )


def _stale_banner(request, item):
    """For staff while the to-do is warned (specs/stale-todos.md): why,
    and the day it'll be marked obsolete"""
    if request.user.is_client or not stale.is_warned(item):
        return None
    return {
        "reason": stale.banner_reason(item),
        "day": stale.obsolete_on(item.todo),
    }


@require_POST
def todo_keep(request, pk):
    """ "Keep open" on a stale to-do (specs/stale-todos.md): staff who see
    it, like the warning (decided 2026-12-04 by the user); not a completed
    (or obsolete) one, like the mail's link"""
    if request.user.is_client:
        raise PermissionDenied
    item = item_for(request, pk, Kind.TODO)
    if item.todo.is_completed:
        raise Http404
    stale.keep(item, actor=request.user)
    return redirect(next_url(request) or item)


@login_not_required
@never_cache
def todo_keep_link(request, token):
    """ "Keep open" from the warning mail, without logging in: the signed
    link is the key. A GET only asks (link checkers follow links), a POST
    keeps it as the mail's recipient; 404 for a bad token, a to-do they
    don't see (any more) or a client: the mail and keeping are staff's
    (found 2026-12-04, verification round 17: staff made a client kept
    to-dos through the link)."""
    if not (ids := stale.read_keep_token(token)):
        raise Http404
    user = User.objects.active().filter(pk=ids[0], is_client=False).first()
    item = (
        Item.objects.visible_to(user).filter(pk=ids[1], kind=Kind.TODO).first()
        if user is not None
        else None
    )
    if item is None:
        raise Http404
    done = False
    if request.method == "POST" and not item.todo.is_completed:
        # The audit log names the recipient, not who's signed in here
        set_user_name(user)
        stale.keep(item, actor=user)
        done = True
    with mention_reading_as(user):
        title = mention_title(item.title, item)
    return render(
        request,
        "items/keep.html",
        {
            "item": item,
            "title": title,
            "done": done,
            "completed": item.todo.is_completed,
        },
    )


def todo_peek(request, pk):
    """The notes in full and the latest comments below a row, without
    leaving the list (htmx, specs/glance.md); no forms"""
    item = item_for(request, pk, Kind.TODO)
    comments = glance.peek_comments(item)
    return render(
        request,
        "items/_peek.html",
        {
            "item": item,
            "todo": item.todo,
            "comments": comments,
            # Deleted comments show, but don't count (decided 2026-12-02)
            "comment_count": item.comments.filter(deleted_at=None).count(),
            "shown_count": sum(comment.deleted_at is None for comment in comments),
        },
    )


def _previous(request, todo):
    """The to-do this one was created from, if the person sees it"""
    if todo.previous_id is None:
        return None
    return (
        Item.objects
        .visible_to(request.user)
        .filter(pk=todo.previous_id)
        .select_related("todo__completed_by")
        .first()
    )


def _move_targets(request, item):
    """The lists (and their groups) a to-do can move to, without dragging:
    the active lists of the project the person sees"""
    lists = (
        Item.objects
        .visible_to(request.user)
        .filter(
            project=item.project_id,
            kind=Kind.LIST,
            parent=None,
            status=Status.ACTIVE,
        )
        .prefetch_related("todolist__groups")
    )
    return [(target, list(target.todolist.groups.all())) for target in lists]


@require_POST
def subscription(request, pk):
    item = item_for(request, pk)
    if request.POST.get("unassign"):
        # "You're assigned, so you hear about it": the way out is
        # unassigning oneself
        if is_assigned(request.user, item):
            ops.unassign(item, [request.user], actor=request.user)
    elif request.POST.get("subscribe"):
        try:
            subscribe_oneself(request.user, item)
        except ops.MovedAway:
            # Moved to another project meanwhile: the refusal, a 410
            # (``locks.RefusedMiddleware``; verification round 11, 2026-11-29)
            raise
        except ops.Gone:
            # Out of their sight meanwhile (verification round 10)
            raise Http404 from None
    else:
        try:
            unsubscribe(request.user, item)
        except StillAssigned as exc:
            return HttpResponseBadRequest(str(exc))
    return redirect(item)


def show_texts(item, clients=None):
    """The question's title and what showing the item to clients makes
    visible (``visibility.affected()``); ``clients``: how many, if others
    than its project's (moving it to another project)"""
    affected = visibility.affected(item)
    if clients is not None:
        affected["clients"] = clients
    clients = ngettext("%(count)d client", "%(count)d clients", affected["clients"]) % {
        "count": affected["clients"]
    }
    comments = ngettext(
        "%(count)d comment", "%(count)d comments", affected["comments"]
    ) % {"count": affected["comments"]}
    values = {"comments": comments, "clients": clients}
    match item.kind:
        case Kind.LIST:
            title = _("Show this list to clients?")
            todos = ngettext(
                "%(count)d to-do", "%(count)d to-dos", affected["items"]
            ) % {"count": affected["items"]}
            intro = _(
                "Makes this list, %(todos)s and %(comments)s visible to %(clients)s."
            ) % {"todos": todos, **values}
        case Kind.QUESTION:
            title = _("Show this check-in to clients?")
            intro = (
                _(
                    "Makes the check-in, its answers and their comments visible to %(clients)s."
                )
                % values
            )
        case _:
            title = {
                Kind.MESSAGE: _("Show this message to clients?"),
                Kind.FOLDER: _("Show this folder to clients?"),
                Kind.DOC: _("Show this doc to clients?"),
                Kind.FILE: _("Show this file to clients?"),
            }[item.kind]
            items = ngettext(
                "%(count)d item below it", "%(count)d items below it", affected["items"]
            ) % {"count": affected["items"]}
            intro = _(
                "Makes it, %(items)s and %(comments)s visible to %(clients)s."
            ) % {"items": items, **values}
    return title, intro


def shown_note(todos, todolist=None, *, project=None, visible=None):
    """What moving the to-dos into the list (or a new one of ``project``,
    ``visible`` or not) shows clients, as a sentence asking like the
    switch's (``visibility.shown_by_moving_into()``); empty if nothing"""
    if todolist is not None:
        project, visible = todolist.project, todolist.is_client_visible
    shown = visibility.shown_by_moving_into(todos, project, visible=visible)
    if shown is None:
        return ""
    return _("Makes %(todos)s and %(comments)s visible to %(clients)s.") % {
        "todos": ngettext("%(count)d to-do", "%(count)d to-dos", shown["items"])
        % {"count": shown["items"]},
        "comments": ngettext(
            "%(count)d comment", "%(count)d comments", shown["comments"]
        )
        % {"count": shown["comments"]},
        "clients": ngettext("%(count)d client", "%(count)d clients", shown["clients"])
        % {"count": shown["clients"]},
    }


def shown_items_note(items, folder):
    """What moving folders, docs and files into ``folder`` shows clients,
    as a sentence asking like the switch's
    (``visibility.shown_by_moving_items()``): one item the switch's own,
    several together; empty if nothing"""
    shown = visibility.shown_by_moving_items(items, folder)
    if shown is None:
        return ""
    if len(items) == 1:
        return show_texts(items[0])[1]
    return _("Makes %(items)s and %(comments)s visible to %(clients)s.") % {
        "items": ngettext("%(count)d item", "%(count)d items", shown["items"])
        % {"count": shown["items"]},
        "comments": ngettext(
            "%(count)d comment", "%(count)d comments", shown["comments"]
        )
        % {"count": shown["comments"]},
        "clients": ngettext("%(count)d client", "%(count)d clients", shown["clients"])
        % {"count": shown["clients"]},
    }


def restored_note(item):
    """What restoring the trashed item shows clients, as the moves'
    sentence (``visibility.shown_by_restoring()``); empty if nothing new"""
    shown = visibility.shown_by_restoring(item)
    if shown is None:
        return ""
    values = {
        "comments": ngettext(
            "%(count)d comment", "%(count)d comments", shown["comments"]
        )
        % {"count": shown["comments"]},
        "clients": ngettext("%(count)d client", "%(count)d clients", shown["clients"])
        % {"count": shown["clients"]},
    }
    if item.kind == Kind.TODO:
        return _("Makes %(todos)s and %(comments)s visible to %(clients)s.") % {
            "todos": ngettext("%(count)d to-do", "%(count)d to-dos", shown["items"])
            % {"count": shown["items"]},
            **values,
        }
    return _("Makes %(items)s and %(comments)s visible to %(clients)s.") % {
        "items": ngettext("%(count)d item", "%(count)d items", shown["items"])
        % {"count": shown["items"]},
        **values,
    }


def refuse_showing(request, todos, todolist):
    """The posts of dragging (no page asks there, dragging stays within a
    list): 400 when moving the to-dos into the list shows clients what
    they don't see, unless ``show_to_clients`` says so; else None"""
    if request.POST.get("show_to_clients") or not (note := shown_note(todos, todolist)):
        return None
    return HttpResponse(note, status=400, content_type="text/plain; charset=utf-8")


class ShowForm(forms.Form):
    """Only carries the switch's value"""

    visible = forms.CharField(widget=forms.HiddenInput, initial="1")


def switch(request, pk):
    """The visibility switch, staff only. Showing something to clients asks
    first (a modal, also a page: it can reveal what shouldn't be revealed),
    hiding it again is one click"""
    if request.user.is_client:
        raise PermissionDenied
    item = item_for(request, pk)
    if not item.has_switch:
        return HttpResponse(status=400)
    if request.method == "GET":
        if item.is_client_visible:
            return redirect(next_url(request) or item)
        title, intro = show_texts(item)
        return form_response(
            request,
            ShowForm(),
            title=title,
            intro=intro,
            help_page="clients",
            item=item,
            cancel_url=next_url(request) or item.get_absolute_url(),
            submit_label=_("Show to clients"),
            destructive=True,
        )
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    try:
        ops.set_visibility(
            item, visible=bool(request.POST.get("visible")), actor=request.user
        )
    except ops.SwitchMoved as exc:
        # Moved into a folder meanwhile (verification round 7, 2026-11-29)
        messages.error(request, str(exc))
        return redirect(next_url(request) or item)
    # Back to the grid when switched from a tile's menu
    return redirect(next_url(request) or item)


@require_POST
def tick(request, pk):
    """Ticks a checkbox of the item's text, or of one of its comments
    (``comment``), without opening the editor (specs/editor.md): ``index``
    is the checkbox, ``version`` the hash of the text the page showed, so
    the text changed since: 409 and the page reloads. ``checked`` sets the
    box (1 or 0), so a repeated click can't flip it back. Answers with the
    new version."""
    from biwak.files.operations import DocReadOnly

    item = item_for(request, pk)
    comment = None
    if request.POST.get("comment"):
        comment = get_object_or_404(Comment, pk=request.POST["comment"], item=item)
    try:
        index = int(request.POST["index"])
    except KeyError, ValueError:
        raise BadRequest("index") from None
    checked = {"1": True, "0": False}.get(request.POST.get("checked"))
    try:
        text = ops.tick(
            item,
            actor=request.user,
            index=index,
            version=request.POST.get("version", ""),
            comment=comment,
            checked=checked,
        )
    except editing.BeingEdited as exc:
        return _refused(
            editing.being_edited_message(request.user, item.project, exc.users)
        )
    except ops.ChecklistConflict as exc:
        return _refused(
            editing.changed_message(request.user, item.project, exc.who, exc.when),
            reload=True,
        )
    except DocReadOnly:
        # Made read-only since the page was shown: its boxes are disabled now
        return _refused("", reload=True)
    except ops.Gone as exc:
        # Out of sight (or no longer theirs to change) meanwhile: the page
        # reloads, saying so (verification round 9, 2026-11-29: a 200 for
        # a tick that was dropped)
        return _refused(str(exc), reload=True)
    except checklists.NoCheckbox:
        raise BadRequest("index") from None
    return JsonResponse({"version": checklists.text_hash(text)})


def _refused(message, *, reload=False):
    """A tick that didn't happen: ``reload`` says the page's text is old"""
    return JsonResponse({"message": str(message), "reload": reload}, status=409)


@require_POST
def item_editing(request, pk):
    """The item's edit form is open (renewed every minute, frontend/editing.js)
    or, with ``release``, closed; while it's open nobody ticks the item's
    text (specs/editor.md)"""
    item = item_for(request, pk)
    if item.kind not in editing.EDITABLE or not ops.can_tick(request.user, item):
        raise PermissionDenied
    if request.POST.get("release"):
        editing.stop(item, request.user)
    else:
        editing.start(item, request.user)
    return HttpResponse(status=204)


def item_trash(request, pk):
    """Moving an item to the trash: asks first (a modal, also a page),
    the POST does it"""
    item = item_for(request, pk)
    if not ops.can_change(request.user, item):
        raise PermissionDenied
    if request.method != "POST":
        return form_response(
            request,
            None,
            title=_("Move to the trash?"),
            intro=_("It can be restored for %(days)s days.") % {"days": ops.TRASH_DAYS},
            item=item,
            cancel_url=next_url(request) or item.get_absolute_url(),
            submit_label=_("Move to the trash"),
            destructive=True,
        )
    ops.trash(item, actor=request.user)
    messages.success(
        request,
        _("“%(title)s” is in the trash for %(days)s days.")
        % {"title": item.shown_title, "days": ops.TRASH_DAYS},
    )
    return redirect(next_url(request) or item.parent or item.project)


class RestoreForm(forms.Form):
    """Only carries the confirmation of showing it to clients"""

    show_to_clients = forms.CharField(widget=forms.HiddenInput, initial="1")


def item_restore(request, pk):
    """From the project's trash, staff only. Restoring into a place clients
    see asks first, like moving (decided 2026-11-28): the question is a
    modal, also a page, and a post without ``show_to_clients`` asks too"""
    if request.user.is_client:
        raise PermissionDenied
    if request.method not in {"GET", "POST"}:
        return HttpResponseNotAllowed(["GET", "POST"])
    item = get_object_or_404(
        Item.objects.visible_to(request.user, with_trashed=True), pk=pk
    )
    trash_url = reverse("project_trash", args=[item.project_id])
    note = restored_note(item)
    if note and (request.method == "GET" or not request.POST.get("show_to_clients")):
        return form_response(
            request,
            RestoreForm(),
            title=_("Restore and show to clients?"),
            intro=note,
            help_page="clients",
            item=item,
            cancel_url=trash_url,
            submit_label=_("Restore"),
            destructive=True,
        )
    if request.method == "GET":
        return redirect(trash_url)
    try:
        ops.restore(item, actor=request.user)
    except ValueError as exc:
        # What it's in is in the trash, or it was restored meanwhile
        # (``ops.restore()``)
        messages.error(request, str(exc))
        return redirect("project_trash", pk=item.project_id)
    return redirect(item)


@require_POST
def item_archive(request, pk):
    """Archives a list, or (``unarchive``) brings it back"""
    item = item_for(request, pk, Kind.LIST)
    if not ops.can_change(request.user, item):
        raise PermissionDenied
    try:
        if request.POST.get("unarchive"):
            ops.unarchive(item, actor=request.user)
        else:
            ops.archive(item, actor=request.user)
    except ops.Gone as exc:
        # Trashed meanwhile (verification round 6, 2026-11-29)
        messages.error(request, str(exc))
        return redirect(item.project)
    return redirect(next_url(request) or item)


class ListEditForm(Form):
    title = forms.CharField(label=_("title"), max_length=500)
    description = forms.CharField(
        label=_("description"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("Markdown"),
    )
    view = forms.ChoiceField(
        label=_("Shown as"),
        choices=TodoList.View.choices,
        widget=forms.RadioSelect,
    )
    # The version the form opened with, as the other texts' forms carry it
    # (specs/editor.md, "Stale saves")
    base = forms.CharField(required=False, widget=forms.HiddenInput)


def list_edit(request, pk):
    item = item_for(request, pk, Kind.LIST)
    if not ops.can_change(request.user, item):
        raise PermissionDenied
    form = ListEditForm(
        request.POST or None,
        initial={
            "title": item.title,
            "description": item.todolist.description,
            "view": item.todolist.view,
            "base": editing.version(item),
        },
    )
    # The @ list as messages' (decided 2026-12-11 by the user, verification
    # round 25)
    form.mentions(item, "title", "description")
    if form.is_valid():
        try:
            ops.update_list(item, actor=request.user, **form.cleaned_data)
        except editing.StaleEdit as exc:
            form.add_error(
                None,
                editing.stale_message(request.user, item.project, exc.who, exc.when),
            )
        except ops.Gone as exc:
            # Trashed meanwhile
            form.add_error(None, str(exc))
        else:
            return redirect(item)
    # A modal, also a page (AGENTS.md); archiving and the trash are in the
    # list's "More" menu
    return form_response(
        request,
        form,
        title=_("Edit list"),
        wide=True,
        item=item,
        parent=item,
        cancel_url=item.get_absolute_url(),
        submit_label=_("Save"),
    )
