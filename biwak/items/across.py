"""Copying a list and moving top-level items to another project: the
modals (specs/lists-across-projects.md)

Both ask before doing what can't be seen in the form: who is added to
the target project (assignees who don't see it there), who is left out
(clients, and subscribers who don't see it there) and who would see it
(clients of the target). The form comes back with these
sentences and ``confirmed`` set to what they're about; posting it again
with the same target does it.
"""

from django import forms
from django.core.exceptions import PermissionDenied
from django.db.models.functions import Lower
from django.http import Http404
from django.shortcuts import redirect
from django.utils.text import get_text_list
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from biwak.forms import ComboboxSelect, Confirming, next_url
from biwak.items import operations as ops, visibility
from biwak.items.models import Kind
from biwak.items.views import item_for, show_texts
from biwak.modals import form_response
from biwak.projects.models import Project


NO_NOTES = ("", "")


def target_projects(user, item):
    """The projects the person may move the top-level ``item`` to: those
    they open, not archived, no templates, where they may create such
    items, not its own. None for items in a folder (they move with it, or
    to the top first), for items of templates (specs/templates.md) and
    for clients (``ops.can_move_to_project()``)."""
    if (
        not ops.can_move_to_project(user)
        or item.kind not in ops.MOVABLE
        or item.parent_id is not None
        or item.project.is_quiet
        or not ops.can_create(user, item.kind)
    ):
        return Project.objects.none()
    return (
        Project.objects
        .accessible_to(user)
        .active()
        .exclude(pk=item.project_id)
        .order_by(Lower("name"), "pk")
    )


def _names(people, project, viewer):
    """The names of ``people`` the viewer may know in ``project``, the
    others counted"""
    known = project.people_known_to(viewer, people)
    names = [str(user) for user in known]
    if others := len(people) - len(known):
        names.append(
            ngettext("%(count)d other person", "%(count)d other people", others)
            % {"count": others}
        )
    return get_text_list(names, gettext("and"))


def _added(added, item, project, viewer):
    if not added:
        return ""
    return ngettext(
        "%(names)s will be added to %(project)s.",
        "%(names)s will be added to %(project)s.",
        len(added),
    ) % {"names": _names(added, item.project, viewer), "project": project}


def opening_note(source, target):
    """What moving or merging from ``source`` into ``target`` says when
    ``source`` is limited and ``target`` all-access: all staff will see
    it there (decided 2026-11-29 by the user, verification round 9)"""
    if source.is_all_access or not target.is_all_access:
        return ""
    return _("%(source)s is limited: all staff will see its items in %(target)s.") % {
        "source": source,
        "target": target,
    }


def move_notes(item, project, viewer):
    """What moving the item to ``project`` does that the form doesn't
    show: who is added there and who is dropped, all staff seeing it out
    of a limited project (``opening_note()``), and the clients who'd see
    it (asking like "Show to clients…"): ``(who's added and dropped, who'd
    see it)``, each sentences or empty."""
    added, dropped = (list(people) for people in ops.move_people(item, project))
    notes = [opening_note(item.project, project), _added(added, item, project, viewer)]
    if dropped and item.kind == Kind.QUESTION:
        # People asked aren't assigned (decided 2026-11-29 by the user,
        # verification round 9)
        notes.append(
            ngettext(
                "%(names)s won't see it in %(project)s: they won't be asked"
                " and they'll be unsubscribed.",
                "%(names)s won't see it in %(project)s: they won't be asked"
                " and they'll be unsubscribed.",
                len(dropped),
            )
            % {"names": _names(dropped, item.project, viewer), "project": project}
        )
    elif dropped:
        notes.append(
            ngettext(
                "%(names)s won't see it in %(project)s: they'll be unassigned"
                " and unsubscribed.",
                "%(names)s won't see it in %(project)s: they'll be unassigned"
                " and unsubscribed.",
                len(dropped),
            )
            % {"names": _names(dropped, item.project, viewer), "project": project}
        )
    clients_note = ""
    if clients := ops.new_clients(item, project).count():
        clients_note = show_texts(item, clients)[1]
    return " ".join(filter(None, notes)), clients_note


def copy_notes(item, project, visible, viewer):
    """What copying the list to ``project`` adds there and leaves out, and
    the clients who'd see the copy: ``(who's added and left out, who'd see
    it)``"""
    added, dropped = (
        list(people) for people in ops.copy_people(item, project, visible=visible)
    )
    notes = [_added(added, item, project, viewer)]
    if dropped:
        notes.append(
            ngettext(
                "%(names)s won't see the copy: left unassigned.",
                "%(names)s won't see the copy: left unassigned.",
                len(dropped),
            )
            % {"names": _names(dropped, item.project, viewer)}
        )
    clients = 0
    if visible:
        clients = visibility.clients_of(project)
    clients_note = ""
    if clients:
        todos = ops.open_todos(item).count()
        clients_note = _("Makes the copy and %(todos)s visible to %(clients)s.") % {
            "todos": ngettext("%(count)d to-do", "%(count)d to-dos", todos)
            % {"count": todos},
            "clients": ngettext("%(count)d client", "%(count)d clients", clients)
            % {"count": clients},
        }
    return " ".join(filter(None, notes)), clients_note


class ProjectChoice(forms.ModelChoiceField):
    def __init__(self, queryset, **kwargs):
        super().__init__(queryset, widget=ComboboxSelect(), **kwargs)


class MoveForm(Confirming):
    project = ProjectChoice(Project.objects.none(), label=_("project"))

    def __init__(self, *args, projects, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["project"].queryset = projects


def asking(request, form, *, title, item, notes, submit_label, cancel_url):
    """The form, and what it does that the form doesn't show (``notes``,
    from ``move_notes()`` or ``copy_notes()``)"""
    note, clients_note = notes
    return form_response(
        request,
        form,
        title=title,
        item=item,
        cancel_url=cancel_url,
        submit_label=submit_label,
        destructive=bool(clients_note),
        template="items/across_form.html",
        extra={"note": note, "clients_note": clients_note},
    )


def confirmed_move(request, item, project, form):
    """Moves the item to ``project`` once the person saw what it does
    (``form.asked()``, the plan's key: what they were told, compared
    again under the locks, decided 2026-11-29 by the user, verification
    round 10); else None, and the form asks: ``(response, notes)``. A plan
    changed meanwhile asks again."""
    notes = move_notes(item, project, request.user)
    key = ops.move_key(item, project)
    if any(notes) and not form.asked(f"{project.pk}:{key}"):
        return None, notes
    try:
        ops.move_to_project(item, project=project, actor=request.user, key=key)
    except ops.PlanChanged as exc:
        form.add_error(None, str(exc))
        notes = move_notes(item, project, request.user)
        form.asked(f"{project.pk}:{ops.move_key(item, project)}")
        return None, notes
    except ValueError as exc:
        form.add_error(None, str(exc))
        return None, NO_NOTES
    return redirect(item), NO_NOTES


def item_move_project(request, pk):
    """ "Move to another project…" of lists, messages and check-ins: another project (a
    modal, also a page); folders, docs and files have theirs
    (``files.library.item_move``) with the folders too"""
    item = item_for(request, pk)
    if item.kind not in {Kind.LIST, Kind.MESSAGE, Kind.QUESTION}:
        raise Http404
    if not ops.can_move_to_project(request.user) or not ops.can_change(
        request.user, item
    ):
        raise PermissionDenied
    form = MoveForm(request.POST or None, projects=target_projects(request.user, item))
    notes = NO_NOTES
    if form.is_valid():
        response, notes = confirmed_move(
            request, item, form.cleaned_data["project"], form
        )
        if response is not None:
            return response
    return asking(
        request,
        form,
        title=_("Move to another project"),
        item=item,
        notes=notes,
        submit_label=_("Move"),
        cancel_url=next_url(request) or item.get_absolute_url(),
    )


class CopyForm(Confirming):
    project = ProjectChoice(Project.objects.none(), label=_("project"))
    title = forms.CharField(
        label=_("title"),
        max_length=500,
        help_text=_("Gets “(copy)” if the project has a list of that name."),
    )
    dates = forms.ChoiceField(
        label=_("Due dates"),
        choices=ops.Dates.choices,
        initial=ops.Dates.KEEP,
        widget=forms.RadioSelect,
    )
    days = forms.IntegerField(
        label=_("Days"),
        required=False,
        min_value=-3650,
        max_value=3650,
        help_text=_("For “Move by”: negative numbers move them earlier."),
    )
    visible = forms.BooleanField(label=_("Visible to clients"), required=False)

    def __init__(self, *args, projects, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["project"].queryset = projects
        # Shown only with "Move by" (frontend/shown-for.js)
        self.fields["days"].shown_for = f"dates={ops.Dates.SHIFT.value}"

    def clean(self):
        data = super().clean()
        if data.get("dates") == ops.Dates.SHIFT and not data.get("days"):
            self.add_error("days", _("By how many days?"))
        return data


def copy_targets(user):
    """The projects the person may copy a list to: those they open and
    create lists in, not archived; templates too, for the own staff
    (specs/templates.md), after the projects"""
    if not ops.can_create(user, Kind.LIST):
        return Project.objects.none()
    return (
        Project.objects
        .accessible_to(user)
        .filter(archived_at__isnull=True)
        .order_by("is_template", Lower("name"), "pk")
    )


def list_copy(request, pk):
    """ "Copy…" of a list (a modal, also a page): into a project, with a
    title and what happens to the due dates; staff only, like creating
    lists"""
    item = item_for(request, pk, Kind.LIST)
    if not ops.can_create(request.user, Kind.LIST):
        raise PermissionDenied
    projects = copy_targets(request.user)
    form = CopyForm(
        request.POST or None,
        projects=projects,
        initial={
            "project": item.project if item.project.archived_at is None else None,
            "title": item.title,
        },
    )
    # The @ list as the list's own title field (decided 2026-12-11 by the
    # user, verification round 25): the project is chosen in the same form,
    # so it lists who sees the list; who is told decides who sees the copy
    # (``copy_list()``)
    form.mentions(item, "title")
    notes = NO_NOTES
    if form.is_valid():
        data = form.cleaned_data
        project = data["project"]
        # No clients, no switch: like what's created there (specs/access.md)
        visible = data["visible"] and project.offers_client_switch()
        notes = copy_notes(item, project, visible, request.user)
        if not any(notes) or form.asked(f"{project.pk}:{int(visible)}"):
            try:
                copy = ops.copy_list(
                    item,
                    project=project,
                    title=data["title"],
                    actor=request.user,
                    dates=data["dates"],
                    days=data["days"] or 0,
                    visible=visible,
                )
            except ValueError as exc:
                form.add_error(None, str(exc))
                notes = NO_NOTES
            else:
                return redirect(copy)
    return asking(
        request,
        form,
        title=_("Copy…"),
        item=item,
        notes=notes,
        submit_label=_("Copy"),
        cancel_url=item.get_absolute_url(),
    )
