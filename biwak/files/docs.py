"""Docs: versions (specs/files.md, stage 2), edited live
(specs/collaboration.md)"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from biwak.accounts.models import User
from biwak.activity import timeline as timelines
from biwak.activity.history import diff_lines
from biwak.activity.notify import told_line
from biwak.activity.views import SubscribersForm
from biwak.collab import live
from biwak.collab.models import LiveUpdate
from biwak.files import operations, queries
from biwak.files.common import (
    comments_context,
    fixed_pills,
    show_subscribers,
    sidebar_context,
)
from biwak.files.library import (
    breadcrumbs,
    folder_choices,
    folder_param,
    library_url,
)
from biwak.items import editing, operations as ops
from biwak.items.models import Kind
from biwak.items.views import item_for
from biwak.modals import form_response
from biwak.organizations.names import display_name
from biwak.permissions import staff_only
from biwak.projects.locks import Busy
from biwak.projects.views import project_for
from biwak.reactions.operations import prefetch


# Docs -------------------------------------------------------------------


def doc_new(request, pk):
    """ "New doc": a draft opened in the editor at once, its text ``# ``
    with the cursor after it (specs/files.md, "Docs"). The address
    stays this one until the draft has text (frontend/collab.js puts the
    doc's into the history then); every visit makes a new draft, empty
    ones go after a day (``fairy_tasks``)."""
    project = project_for(request, pk)
    folder = folder_param(request, project)
    if not ops.can_create(request.user, Kind.DOC):
        raise PermissionDenied
    try:
        item = ops.create_draft(project=project, creator=request.user, parent=folder)
    except ops.MovedAway:
        # Moved to another project meanwhile: the refusal, a 410
        # (``locks.RefusedMiddleware``; verification round 11, 2026-11-29)
        raise
    except ops.Gone as exc:
        # The folder trashed meanwhile, as when it was before
        # (``folder_param()``)
        raise Http404 from exc
    except ops.ArchivedProject as exc:
        # Not offered there (specs/archiving.md)
        messages.error(request, str(exc))
        return redirect(library_url(project, folder))
    return _editor(request, item)


def _doc_context(request, item):
    doc = item.doc
    return {
        "item": item,
        "doc": doc,
        "breadcrumbs": breadcrumbs(item),
        # The typing too, when its save was busy (``_save_typing()``)
        "text": live.current_text(doc),
        "is_staff": not request.user.is_client,
        "can_edit": not doc.read_only and ops.can_change(request.user, item),
        "move_choices": folder_choices(request.user, item.project, exclude=item),
        # Whoever has the doc open in the editor (no locks, specs/editor.md)
        "being_edited": editing.heads_up(
            request.user, item.project, editing.holders(item)
        ),
    } | sidebar_context(request, item)


def _save_typing(request, item):
    """Saves what was typed and isn't saved yet, without waiting: "Done" in
    the live editor leads to the doc's page and "Tell people about it?"
    while its connection is still closing (and saving), credited to who
    typed it (collab.live.merge()). The project busy, it stays pending
    (found 2026-11-29, verification round 11: a 503 while the project was
    held): a draft goes back to its editor with "try again" (the typing
    may be what makes it a doc); returns that redirect, else None."""
    if not LiveUpdate.objects.filter(doc_id=item.pk).exists():
        return None
    if operations.save_live(item.pk, wait=False) is None:
        if item.is_draft:
            messages.error(request, str(Busy()))
            return redirect("doc_edit", item.pk)
        return None
    item.refresh_from_db()
    item.doc.refresh_from_db()
    return None


def doc(request, pk):
    item = item_for(request, pk, Kind.DOC, drafts=True)
    if busy := _save_typing(request, item):
        return busy
    if item.is_draft:
        # "Done" before writing anything: nothing to show
        return redirect(library_url(item.project, item.parent))
    comment_form, done = comments_context(request, item)
    if done:
        return done
    # The reactions of the item and its comments in one query
    prefetch(item)
    return render(
        request,
        "files/doc.html",
        _doc_context(request, item)
        | {
            "comment_form": comment_form,
            # Comments and what happened between them (specs/timeline.md)
            "timeline": timelines.entries_for(
                item, request.user, item.comments.select_related("author")
            ),
        },
    )


def doc_edit(request, pk):
    """The doc edited live: everybody who can see it opens the editor,
    those who can't change it (or a read-only doc) watch. Posting saves
    what's typed as a version."""
    item = item_for(request, pk, Kind.DOC, drafts=True)
    if request.method == "POST":
        if live.access(request.user, item.pk) != live.WRITE:
            raise PermissionDenied
        operations.save_version(item, actor=request.user)
        item.refresh_from_db()
        if item.is_draft:
            # A draft with nothing typed yet stays one: no version (decided
            # 2026-11-29 by the user, verification round 4)
            messages.info(request, _("Nothing to save yet."))
        else:
            messages.success(request, _("Saved as a version."))
        return redirect("doc_edit", item.pk)
    return _editor(request, item)


def _editor(request, item):
    """The live editor's page; a draft's creator is asked whom to tell at
    the first "Done" (``doc_tell``)"""
    return render(
        request,
        "files/doc_live.html",
        {
            "project": item.project,
            "item": item,
            "breadcrumbs": breadcrumbs(item),
            "can_edit": live.access(request.user, item.pk) == live.WRITE,
            "history": live.history(item.pk),
            "ask_to_tell": item.doc.tell_pending and item.creator_id == request.user.pk,
        },
    )


class TellForm(SubscribersForm):
    """ "Tell people about it?" (decided 2026-11-21, additive like posting,
    ``files.common.NotifyForm``): "Subscribers", the picker showing the
    creator and those told by default (``default_told()``) as pills that
    stay (decided 2026-11-23), offering the other members, nothing
    preselected, and the note"""

    def __init__(self, *args, item, user, **kwargs):
        super().__init__(*args, item=item, user=user, **kwargs)
        del self.fields["notify"]
        self.told = operations.default_told(item, user)
        field = self.fields["people"]
        field.required = False
        show_subscribers(
            field,
            {
                "all": fixed_pills(
                    self.told,
                    item.project,
                    user,
                    item.parent
                    if item.parent and item.parent.kind == "folder"
                    else None,
                )
            },
            told_line(self.told, item.project, user),
        )
        # The project's members, as when posting (``NotifyForm``)
        field.queryset = field.queryset.filter(
            memberships__project=item.project
        ).exclude(pk__in=[u.pk for u in self.told])
        field.offer_teams(
            project=item.project,
            visible=item.is_client_visible,
            already={user.pk, *(u.pk for u in self.told)},
            everybody=True,
        )


def _left_out(request, people):
    """Who wasn't told because they can't see the doc anymore
    (``operations.tell()``; decided 2026-11-29, verification round 8)"""
    if people:
        messages.warning(
            request,
            _("Not told, they can’t see it anymore: %(people)s.")
            % {
                "people": ", ".join(
                    display_name(person, request.user) for person in people
                )
            },
        )


@never_cache
def doc_tell(request, pk):
    """The first "Done" of a doc begun as a draft (specs/files.md, "Docs"): its
    creator is asked once whom to tell besides those told by default,
    "Tell them too" or "No one else" (only those), never again either way. A
    modal of the editor, also a page.
    What was typed is saved first; a draft still empty goes back to its
    folder."""
    item = item_for(request, pk, Kind.DOC, drafts=True)
    if item.creator_id != request.user.pk:
        return redirect(item)
    if busy := _save_typing(request, item):
        return busy
    if item.is_draft:
        return redirect(library_url(item.project, item.parent))
    if not item.doc.tell_pending:
        return redirect(item)
    if request.method == "POST" and request.POST.get("not_now"):
        # Nobody else, but those who want to hear are told anyway
        # (decided 2026-11-21: additive)
        _left_out(request, operations.tell(item, actor=request.user))
        return redirect(item)
    form = TellForm(request.POST or None, item=item, user=request.user)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        _left_out(
            request,
            operations.tell(
                item, actor=request.user, also=data["people"], note=data["note"]
            ),
        )
        return redirect(item)
    intro = _("Nobody has heard of this doc yet. You're asked once.")
    if (
        not request.user.is_client
        and item.parent_id is None
        and not item.is_client_visible
        and item.project.offers_client_switch()
    ):
        # Clients come in after it (decided 2026-11-23, specs/files.md)
        how = _(
            "Clients can’t see it yet: to tell them, choose “Show to"
            " clients…” in “More” on its page, then add them with"
            " “Subscribers…”."
        )
        intro = f"{intro} {how}"
    return form_response(
        request,
        form,
        title=_("Tell people about it?"),
        intro=intro,
        item=item,
        cancel_url=item.get_absolute_url(),
        submit_label=_("Tell them too"),
        template="files/doc_tell.html",
    )


@require_POST
def doc_read_only(request, pk):
    """Staff make the doc read-only, or editable again"""
    item = item_for(request, pk, Kind.DOC)
    staff_only(request)
    operations.set_read_only(
        item, read_only=bool(request.POST.get("read_only")), actor=request.user
    )
    return redirect(item)


def doc_versions(request, pk):
    item = item_for(request, pk, Kind.DOC)
    staff_only(request)
    return render(
        request,
        "files/doc_versions.html",
        {
            "item": item,
            "breadcrumbs": breadcrumbs(item),
            "versions": item.doc.versions.select_related("created_by"),
        },
    )


def doc_version(request, pk, version_pk):
    """An older version with what changed since the one before it"""
    item = item_for(request, pk, Kind.DOC)
    staff_only(request)
    versions = item.doc.versions.select_related("created_by")
    if (version := versions.filter(pk=version_pk).first()) is None:
        # Made again with a new ID (the newest within its window): the
        # versions instead of a 404 (decided 2026-11-28)
        return redirect("doc_versions", item.pk)
    before, is_latest = queries.neighbours(versions, version)
    # Not on read-only docs, where it's refused (found 2026-11-29,
    # verification round 6)
    can_restore = not is_latest and not item.doc.read_only
    return render(
        request,
        "files/doc_version.html",
        {
            "item": item,
            "breadcrumbs": breadcrumbs(item),
            "version": version,
            "before": before,
            "can_restore": can_restore,
            "typing": _typing(request.user, item) if can_restore else None,
            "diff": diff_lines(before.content if before else "", version.content),
        },
    )


def _typing(viewer, item):
    """Who else typed in the doc what isn't saved yet: restoring saves it
    first, as a version of its own (decided 2026-11-29 by the user,
    verification round 6). Not those whose typing is dropped, who can't
    change the doc anymore (``live.may_write()``; found 2026-11-29,
    verification round 6: they were named)."""
    typists = [
        user
        for user in User.objects.filter(
            pk__in=LiveUpdate.objects.filter(doc_id=item.pk).values("user")
        ).exclude(pk=viewer.pk)
        if live.may_write(user, item)
    ]
    if not typists:
        return None
    if len(typists) > 1:
        return _(
            "Several people are typing: what isn't saved yet is kept in the"
            " version before the restored one."
        )
    name = editing.name_for(viewer, item.project, typists[0]) or _("Someone")
    return _(
        "%(name)s is typing: what isn't saved yet is kept in the version"
        " before the restored one."
    ) % {"name": name}


@require_POST
def doc_version_restore(request, pk, version_pk):
    item = item_for(request, pk, Kind.DOC)
    staff_only(request)
    if (version := item.doc.versions.filter(pk=version_pk).first()) is None:
        return redirect("doc_versions", item.pk)
    try:
        operations.restore_doc_version(item, version, actor=request.user)
    except operations.DocReadOnly:
        messages.error(request, _("The doc is read-only."))
    except operations.CurrentVersion:
        messages.error(request, _("That's the doc's current version."))
    return redirect(item)
