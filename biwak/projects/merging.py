"""Merging a project into another: the modal and what it says first
(specs/merging-projects.md)

The form comes back with the sentences of ``merge_notes()`` and
``confirmed`` set to the target and the plan's key; posting it again
with the same target and an unchanged plan merges, and the operation
compares the plan again under its locks.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect
from django.utils.text import get_text_list
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from biwak.forms import Confirming
from biwak.items.across import ProjectChoice, _names, opening_note
from biwak.modals import form_response
from biwak.projects import operations as project_ops
from biwak.projects.models import Project
from biwak.projects.views import project_for


def _kinds(counts):
    nouns = {
        "list": lambda n: ngettext("%(count)d list", "%(count)d lists", n),
        "message": lambda n: ngettext("%(count)d message", "%(count)d messages", n),
        "folder": lambda n: ngettext("%(count)d folder", "%(count)d folders", n),
        "doc": lambda n: ngettext("%(count)d doc", "%(count)d docs", n),
        "file": lambda n: ngettext("%(count)d file", "%(count)d files", n),
        "question": lambda n: ngettext("%(count)d check-in", "%(count)d check-ins", n),
    }
    return get_text_list(
        [nouns[kind](count) % {"count": count} for kind, count in counts.items()],
        gettext("and"),
    )


def _moves(plan):
    names = {"source": plan.source, "target": plan.target}
    trashed = (
        ngettext("%(count)d item", "%(count)d items", plan.trashed)
        % {"count": plan.trashed}
        if plan.trashed
        else ""
    )
    if plan.counts and trashed:
        return _("Moves %(what)s to %(target)s, and %(trashed)s in the trash.") % {
            **names,
            "what": _kinds(plan.counts),
            "trashed": trashed,
        }
    if plan.counts:
        return _("Moves %(what)s to %(target)s.") % {
            **names,
            "what": _kinds(plan.counts),
        }
    if trashed:
        return _("Moves %(trashed)s in the trash to %(target)s.") % {
            **names,
            "trashed": trashed,
        }
    return _("%(source)s is empty: nothing moves.") % names


def _clients(people, project, viewer, sees):
    """``people``, clients, named "(client)", who will see what's visible
    to clients in ``sees``"""
    known = project.people_known_to(viewer, people)
    names = [gettext("%(name)s (client)") % {"name": user} for user in known]
    if others := len(people) - len(known):
        names.append(
            ngettext("%(count)d other client", "%(count)d other clients", others)
            % {"count": others}
        )
    return ngettext(
        "%(names)s will see %(project)s's visible items.",
        "%(names)s will see %(project)s's visible items.",
        len(people),
    ) % {"names": get_text_list(names, gettext("and")), "project": sees}


def _externals(people, project, viewer, sees, *, integrations=False):
    """``people``, externals, named "(external)", who will see the items of
    ``sees``, internal ones too (decided 2026-11-29 by the user,
    verification round 9: named apart like clients); with
    ``integrations`` integrations, named "(integration)" (decided
    2026-12-17 by the user, verification round 34)"""
    known = project.people_known_to(viewer, people)
    if integrations:
        names = [gettext("%(name)s (integration)") % {"name": u} for u in known]
    else:
        names = [gettext("%(name)s (external)") % {"name": u} for u in known]
    if others := len(people) - len(known):
        names.append(
            ngettext(
                "%(count)d other integration", "%(count)d other integrations", others
            )
            % {"count": others}
            if integrations
            else ngettext(
                "%(count)d other external", "%(count)d other externals", others
            )
            % {"count": others}
        )
    return ngettext(
        "%(names)s will see %(project)s's items.",
        "%(names)s will see %(project)s's items.",
        len(people),
    ) % {"names": get_text_list(names, gettext("and")), "project": sees}


def merge_notes(plan, viewer):
    """What merging does, before it does it (decided 2026-11-29 by the
    user): ``{"moves", "people", "clients", "warnings", "archived"}``,
    sentences or lists of them; clients and externals named apart
    ("clients": who'll see what)"""
    source, target = plan.source, plan.target
    staff = [user for user in plan.joining if user.sees_all_access] + [
        user for user in plan.added if user.sees_all_access
    ]
    clients = [user for user in plan.joining if user.is_client]
    externals = [user for user in plan.joining + plan.added if user.is_external]
    # Integrations reach as externals do, named as what they are (decided
    # 2026-12-17 by the user, verification round 34)
    tools = [user for user in plan.joining if user.is_integration]
    target_tools = [user for user in plan.externals if user.is_integration]
    target_externals = [user for user in plan.externals if not user.is_integration]
    people = ""
    if staff:
        people = ngettext(
            "%(names)s will be added to %(project)s.",
            "%(names)s will be added to %(project)s.",
            len(staff),
        ) % {"names": _names(staff, source, viewer), "project": target}
    seeing = []
    if clients:
        seeing.append(_clients(clients, source, viewer, target))
    if plan.seeing:
        seeing.append(_clients(plan.seeing, target, viewer, source))
    if externals:
        seeing.append(_externals(externals, source, viewer, target))
    if target_externals:
        seeing.append(_externals(target_externals, target, viewer, source))
    if tools:
        seeing.append(_externals(tools, source, viewer, target, integrations=True))
    if target_tools:
        seeing.append(
            _externals(target_tools, target, viewer, source, integrations=True)
        )
    warnings = []
    if plan.dropped:
        warnings.append(
            ngettext(
                "%(names)s won't see %(source)s's items in %(target)s: they'll be"
                " unassigned and unsubscribed.",
                "%(names)s won't see %(source)s's items in %(target)s: they'll be"
                " unassigned and unsubscribed.",
                len(plan.dropped),
            )
            % {
                "names": _names(plan.dropped, source, viewer),
                "source": source,
                "target": target,
            }
        )
    if plan.limited:
        warnings.append(
            _(
                "%(target)s is limited: staff who aren't members won't see"
                " %(source)s's items anymore."
            )
            % {"source": source, "target": target}
        )
    if plan.opened:
        warnings.append(opening_note(source, target))
    return {
        "moves": _moves(plan),
        "people": people,
        "clients": seeing,
        "warnings": warnings,
        "archived": _("%(source)s will be archived, marked as merged into %(target)s.")
        % {"source": source, "target": target},
    }


def merge_text(plan, viewer):
    """``merge_notes()`` as one text (the API's 400)"""
    notes = merge_notes(plan, viewer)
    return " ".join(
        filter(
            None,
            [
                notes["moves"],
                notes["people"],
                *notes["clients"],
                *notes["warnings"],
                notes["archived"],
            ],
        )
    )


class MergeForm(Confirming):
    project = ProjectChoice(Project.objects.none(), label=_("project"))

    def __init__(self, *args, projects, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["project"].queryset = projects


def project_merge(request, pk):
    """ "Merge into another project…" of a project's "More" menu (a modal, also a page):
    own staff, not for templates or archived projects"""
    project = project_for(request, pk)
    if not project_ops.can_merge(request.user):
        raise PermissionDenied
    if project.is_quiet:
        raise Http404
    form = MergeForm(
        request.POST or None,
        projects=project_ops.merge_targets(request.user, project),
    )
    notes = None
    if form.is_valid():
        target = form.cleaned_data["project"]
        plan = project_ops.merge_plan(project, target)
        if form.asked(f"{target.pk}:{plan.key()}"):
            try:
                project_ops.merge_project(
                    project, into=target, actor=request.user, key=plan.key()
                )
            except ValueError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    _("Merged %(source)s into %(target)s.")
                    % {"source": project, "target": target},
                )
                return redirect(target)
        else:
            notes = merge_notes(plan, request.user)
    return form_response(
        request,
        form,
        title=_("Merge into another project"),
        project=project,
        cancel_url=project.get_absolute_url(),
        intro=_(
            "Everything in %(project)s moves to the project you choose, its"
            " people join it, and %(project)s is archived."
        )
        % {"project": project},
        submit_label=_("Merge"),
        destructive=True,
        template="projects/merge_form.html",
        extra={"notes": notes},
    )
