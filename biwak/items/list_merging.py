"""Merging a to-do list into another list of its project: the modal and
what it says first (specs/merging-lists.md)

The form comes back with the sentences of ``merge_notes()`` and
``confirmed`` set to the target and the plan's key; posting it again
with the same target and an unchanged plan merges, and the operation
compares the plan again under its locks.
"""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect
from django.utils.text import get_text_list
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from biwak.forms import ComboboxSelect, Confirming
from biwak.items import operations as ops
from biwak.items.across import _names
from biwak.items.models import Item, Kind, Status
from biwak.items.views import item_for
from biwak.modals import form_response


def _counts(plan):
    parts = [
        ngettext("%(count)d open to-do", "%(count)d open to-dos", n) % {"count": n}
        for n in [plan.open]
        if n
    ]
    parts += [
        ngettext("%(count)d completed to-do", "%(count)d completed to-dos", n)
        % {"count": n}
        for n in [plan.completed]
        if n
    ]
    parts += [
        ngettext("%(count)d group", "%(count)d groups", n) % {"count": n}
        for n in [plan.groups]
        if n
    ]
    parts += [
        ngettext("%(count)d to-do in the trash", "%(count)d to-dos in the trash", n)
        % {"count": n}
        for n in [plan.trashed]
        if n
    ]
    return parts


def merge_notes(plan, viewer):
    """What merging does, before it does it: ``{"moves", "clients",
    "warnings", "trashed"}``, sentences or lists of them"""
    source, target = plan.source.shown_title, plan.target.shown_title
    if parts := _counts(plan):
        moves = _("Moves %(what)s to %(target)s.") % {
            "what": get_text_list(parts, gettext("and")),
            "target": target,
        }
    else:
        moves = _("%(source)s is empty: nothing moves.") % {"source": source}
    clients = []
    if shown := plan.shown:
        # The sentence of moving to-dos into a list clients see
        # (shown_note()), with the groups (verification round 13)
        values = {
            "todos": ngettext("%(count)d to-do", "%(count)d to-dos", shown["items"])
            % {"count": shown["items"]},
            "groups": ngettext("%(count)d group", "%(count)d groups", shown["groups"])
            % {"count": shown["groups"]},
            "comments": ngettext(
                "%(count)d comment", "%(count)d comments", shown["comments"]
            )
            % {"count": shown["comments"]},
            "clients": ngettext(
                "%(count)d client", "%(count)d clients", shown["clients"]
            )
            % {"count": shown["clients"]},
        }
        if not shown["groups"]:
            sentence = _("Makes %(todos)s and %(comments)s visible to %(clients)s.")
        elif not shown["items"]:
            sentence = _("Makes %(groups)s visible to %(clients)s.")
        else:
            sentence = _(
                "Makes %(todos)s, %(groups)s and %(comments)s visible to %(clients)s."
            )
        clients.append(sentence % values)
    warnings = []
    if plan.hidden:
        warnings.append(
            _(
                "%(target)s is internal: clients won't see the to-dos of %(source)s anymore."
            )
            % {"source": source, "target": target}
        )
    if plan.unassigned:
        warnings.append(
            ngettext(
                "%(names)s will be unassigned.",
                "%(names)s will be unassigned.",
                len(plan.unassigned),
            )
            % {
                "names": _names(plan.unassigned, plan.source.project, viewer),
            }
        )
    return {
        "moves": moves,
        "clients": clients,
        "warnings": warnings,
        "trashed": _("Then %(source)s goes to the trash, empty.") % {"source": source},
    }


def merge_text(plan, viewer):
    """``merge_notes()`` as one text (the API's 400)"""
    notes = merge_notes(plan, viewer)
    return " ".join([
        notes["moves"],
        *notes["clients"],
        *notes["warnings"],
        notes["trashed"],
    ])


class ListChoice(forms.ModelChoiceField):
    """The lists, those clients see marked as "Move to…" of a to-do marks
    them"""

    def label_from_instance(self, obj):
        if obj.is_client_visible:
            return f"{obj.shown_title} ({gettext('clients can see this')})"
        return obj.shown_title


class ListMergeForm(Confirming):
    todolist = ListChoice(
        Item.objects.none(),
        label=_("list"),
        widget=ComboboxSelect(),
        help_text=_(
            "Only lists of this project. For a list in another project, move"
            " this list there first (“Move to…”)."
        ),
    )

    def __init__(self, *args, lists, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["todolist"].queryset = lists


def list_merge(request, pk):
    """ "Merge into another list…" of a list's "More" menu (a modal, also a
    page): staff, other active lists of its project only"""
    item = item_for(request, pk, Kind.LIST)
    if not ops.can_merge_lists(request.user):
        raise PermissionDenied
    if item.project.is_quiet or item.status == Status.TRASHED:
        raise Http404
    form = ListMergeForm(
        request.POST or None, lists=ops.list_merge_targets(request.user, item)
    )
    notes = None
    if form.is_valid():
        target = form.cleaned_data["todolist"]
        plan = ops.list_merge_plan(item, target)
        if form.asked(f"{target.pk}:{plan.key()}"):
            try:
                ops.merge_list(item, into=target, actor=request.user, key=plan.key())
            except ValueError as exc:
                # Changed under the locks too: sending it again shows the
                # new plan
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    _("Merged %(source)s into %(target)s.")
                    % {"source": item.shown_title, "target": target.shown_title},
                )
                return redirect(target)
        else:
            notes = merge_notes(plan, request.user)
    return form_response(
        request,
        form,
        title=_("Merge into another list…"),
        item=item,
        cancel_url=item.get_absolute_url(),
        intro=_(
            "The groups and to-dos of %(list)s move to the list you choose,"
            " and %(list)s goes to the trash."
        )
        % {"list": item.shown_title},
        submit_label=_("Merge"),
        destructive=True,
        template="items/list_merge_form.html",
        extra={"notes": notes},
    )
