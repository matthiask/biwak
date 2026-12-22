"""Changing messages, docs and files (specs/files.md, stage 2)

Creating them is in ``biwak.items.operations`` next to the other kinds.
Views, the API and the CLI call these functions; they record the events
and subscriptions like the rest.
"""

import datetime as dt
from contextlib import nullcontext

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from biwak.accounts.middleware import set_user_name, user_name_kept
from biwak.accounts.models import Color, User
from biwak.activity import mentions
from biwak.activity.models import Action
from biwak.activity.notify import told_by_default
from biwak.activity.operations import (
    is_importing,
    not_importing,
    read_by_acting,
    record,
    share,
    subscribable_people,
)
from biwak.collab import live, ytext
from biwak.files import attachments
from biwak.files.models import Attachment
from biwak.files.titles import doc_title
from biwak.items import editing, operations as ops
from biwak.items.models import (
    Doc,
    DocVersion,
    Folder,
    Item,
    Kind,
    Message,
    Status,
    Upload,
)
from biwak.projects import locks
from biwak.projects.locks import lock_projects_of
from biwak.projects.models import FilesOrdering, MessagesOrder, Project
from biwak.richtext import checklists


_UNCHANGED = ops._UNCHANGED

# Saving makes a version when the last one is older than this (decided
# 2026-11-20), whoever saves (decided 2026-11-28 by the user, verification
# round 2)
VERSION_WINDOW = dt.timedelta(minutes=10)

# A doc begun as a draft whose creator never answered "Tell people about
# it?" tells those who want to hear once it had no change for this long
# (decided 2026-11-21)
TELL_AFTER = dt.timedelta(hours=1)


class DocReadOnly(Exception):
    """The doc is read-only: nobody edits it until staff turn that off"""


class CurrentVersion(Exception):
    """Restoring the doc's current version: there's nothing to restore, and
    the typing saved first would be undone (decided 2026-11-29 by the
    user, verification round 6)"""


class UnknownBase(Exception):
    """``base_version`` isn't a version of the doc"""


def _is_base(doc, base):
    """Whether ``base`` (an ID) may be a version of ``doc``: not another
    doc's, and not newer than its newest (found 2026-11-29, verification
    round 6: another doc's newer version, or any number, skipped the
    conflict check). Versions made again with a new ID since
    (``_save_version()``, the first one too) are gone, so an older ID
    that exists nowhere counts: it checks the versions since, like a base
    of the time."""
    if DocVersion.objects.filter(pk=base).exclude(doc=doc).exists():
        return False
    newest = doc.versions.aggregate(newest=Max("pk"))["newest"]
    return newest is not None and base <= newest


class DocConflict(Exception):
    """Somebody else saved a newer version since the form was opened:
    ``author`` typed in ``version``"""

    def __init__(self, version, author=None):
        self.version = version
        self.author = author or version.created_by
        super().__init__(f"{self.author} saved a newer version")


# Messages ---------------------------------------------------------------


@transaction.atomic
def update_message(
    item, *, actor, title=_UNCHANGED, content=_UNCHANGED, category=_UNCHANGED, base=None
):
    """Changes what's given; ``category`` is a ``MessageCategory`` or None.
    ``base``: see ``items.operations.update_todo()``. ``ops.Gone`` when
    ``actor`` doesn't see it under the lock (trashed or hidden meanwhile,
    found 2026-12-21, verification round 38)."""
    lock_projects_of(item)
    message = Message.objects.select_for_update().get(item=item)
    ops.refuse_unseen(item, actor)
    editing.check_base(item, base, actor=actor)
    editing.stop(item, actor)
    previous = mentions.titled(item.title, message.content)
    edited = []
    if title is not _UNCHANGED and title != item.title:
        item.title = title
        item.updated_at = _now()
        item.save(update_fields=["title", "updated_at"])
        edited.append("title")
    fields = []
    content_was = message.content
    if content is not _UNCHANGED and content != message.content:
        message.content = attachments.link(
            item, content, actor=actor, before=content_was
        )
        fields.append("content")
    if category is not _UNCHANGED and category != message.category:
        message.category = category
        fields.append("category")
    if fields:
        message.save(update_fields=fields)
    if "content" in fields:
        ops.mark_unused(item, content_was)
        ops.text_changed(item)
    if edited or fields:
        # What changed, for the timeline (specs/timeline.md)
        event = record(
            actor=actor,
            action=Action.EDITED,
            project=item.project,
            item=item,
            fields=[*edited, *fields],
        )
        mentions.update(
            item,
            mentions.titled(item.title, message.content),
            actor=actor,
            event=event,
            previous=previous,
        )
        read_by_acting(actor, item)
    return item


@transaction.atomic
def pin_message(item, *, actor):
    """Pins the message for everybody; staff only. Pinning a pinned
    message changes nothing. ``ops.Gone`` as for ``update_message()``, also
    when unpinning (found 2026-12-22, verification round 39)."""
    if actor.is_client:
        raise PermissionDenied
    lock_projects_of(item)
    message = Message.objects.select_for_update().get(item=item)
    ops.refuse_unseen(item, actor)
    if message.pinned_at is not None:
        return False
    message.pinned_at = _now()
    message.save(update_fields=["pinned_at"])
    record(actor=actor, action=Action.PINNED, project=item.project, item=item)
    return True


@transaction.atomic
def unpin_message(item, *, actor):
    if actor.is_client:
        raise PermissionDenied
    lock_projects_of(item)
    message = Message.objects.select_for_update().get(item=item)
    ops.refuse_unseen(item, actor)
    if message.pinned_at is None:
        return False
    message.pinned_at = None
    message.save(update_fields=["pinned_at"])
    record(actor=actor, action=Action.UNPINNED, project=item.project, item=item)
    return True


# Docs: versions, edited live ---------------------------------------------


def _now():
    return timezone.now()


def _locked(item):
    """The doc's row, locked for the transaction, after its project's lock
    (``lock_projects_of()``)"""
    lock_projects_of(item)
    return Doc.objects.select_for_update(of=("self",)).get(item=item)


def _saved_by(version, authors, saves=None):
    """Notes in ``version.saves`` that ``authors`` typed in it now"""
    version.saves = {**(saves or {}), **{str(a.pk): version.pk for a in authors}}
    version.save(update_fields=["saves"])
    return version


def _save_version(doc, *, title, content, authors, force=False):
    """The doc's newest version equals its content: any save within
    ``VERSION_WINDOW`` of its start updates it (and keeps who started it;
    decided 2026-11-28 by the user, verification round 2: one version per
    window, whoever types), else (or ``force``) a new one starts by the
    first author. Everybody else whose typing it holds is a ``coauthor``.
    A forced one is ``kept``: the next save starts a new one too (found
    2026-11-28, verification round 2: it replaced the version asked for).
    ``saves`` notes who typed when (``_typed_since()``). Returns the
    version."""
    latest = doc.versions.first()
    if _starts_version(latest, force=force):
        version = DocVersion.objects.create(
            doc=doc, title=title, content=content, created_by=authors[0], kept=force
        )
        version.coauthors.set(authors[1:])
        return _saved_by(version, authors)
    # Not changed in place: somebody who opened the doc on this version
    # compares primary keys when saving, so a changed text needs a new one
    # (keeping the window's start)
    created_by, created_at = latest.created_by, latest.created_at
    coauthors = {*latest.coauthors.all(), *authors} - {created_by}
    saves = latest.saves or {
        # From before ``saves``: everybody of it typed in it then
        str(user.pk): latest.pk
        for user in [latest.created_by, *latest.coauthors.all()]
    }
    latest.delete()
    version = DocVersion.objects.create(
        doc=doc,
        title=title,
        content=content,
        created_by=created_by,
        created_at=created_at,
    )
    version.coauthors.set(coauthors)
    return _saved_by(version, authors, saves)


def _starts_version(latest, *, force=False):
    """Whether a save starts a new version after ``latest``, the doc's
    newest one (``_save_version()``)"""
    return (
        force
        or latest is None
        or latest.kept
        or latest.created_at < _now() - VERSION_WINDOW
    )


def _mark_unused(item, *, now=None):
    """When a save starts a new version: the doc's attachments none of its
    texts uses (``ops.texts_of()``: its content, every version, the typing
    not saved yet, its comments) and older than a version's window are
    marked unused, those used again unmarked (``attachments.note_unused()``),
    and fairy_tasks deletes them once unused for a day, a file with its
    last row (decided 2026-12-02 by the user, verification of the risks:
    like a file edited out of other texts; a day later, not at once,
    decided 2026-12-03 by the user, verification round 14). Not at every
    save: the window's version is replaced while it lasts, and undo or
    moving an image (cut, a pause, paste) brings it back; a younger one
    may be an upload whose typing isn't stored yet. What a version holds
    stays as long as the version, so restoring it shows it."""
    now = now or _now()
    keys = Attachment.objects.filter(
        item=item, created_at__lt=now - VERSION_WINDOW
    ).values_list("key", flat=True)
    return attachments.note_unused(item, list(keys), texts=ops.texts_of(item), now=now)


def mark_unused_docs(*, now=None):
    """Marks the unused files of docs whose newest version's window is
    over (``_mark_unused()``) once, as if a new version started: a file
    added and taken out within the last window of a doc nobody edits again
    is never marked otherwise (decided 2026-12-03 by the user, the risks
    after verification round 14). fairy_tasks runs it before
    ``delete_unused()``, which deletes them a day later. Only docs with
    versions not checked yet (``DocVersion.files_checked``), so a doc is
    read once after it changed, not every night; a file joining it
    unchecks its newest version (``attachments.added()``). Returns how
    many files it marked."""
    now = now or _now()
    pks = (
        DocVersion.objects
        .filter(files_checked=False, created_at__lt=now - VERSION_WINDOW)
        .order_by("doc")
        .values_list("doc", flat=True)
        .distinct()
    )
    return sum(_mark_unused_doc(pk, now) for pk in list(pks))


@transaction.atomic
def _mark_unused_doc(pk, now):
    """Under its project's lock, skipping a doc somebody holds (the next
    night then), its row locked so the typing waits (``texts_of()`` reads
    it): the versions whose window is over are checked; the files marked
    only when the newest one's is (a younger version's start marked those
    before it, the next night gets the rest). A file younger than the
    window may be an upload whose typing isn't stored yet: the versions
    stay unchecked then, for the next night."""
    if locks.try_lock_projects_of(pk, job="mark_unused_docs") is None:
        return 0
    doc = (
        Doc.objects
        .select_for_update(of=("self",))
        .select_related("item")
        .filter(pk=pk)
        .first()
    )
    if doc is None:
        return 0
    closed = doc.versions.filter(
        files_checked=False, created_at__lt=now - VERSION_WINDOW
    )
    newest = doc.versions.first()
    files = Attachment.objects.filter(item=doc.item)
    if files.filter(created_at__gte=now - VERSION_WINDOW).exists():
        return 0
    count = 0
    if newest.created_at < now - VERSION_WINDOW and files.exists():
        count = _mark_unused(doc.item, now=now)
    closed.update(files_checked=True)
    return count


def _typed_since(version, base):
    """Who typed in ``version`` after the version ``base`` (an ID): from
    its ``saves``, or for a version from before them, its creator and
    co-authors"""
    if version.saves:
        return [int(pk) for pk, saved in version.saves.items() if saved > base]
    return [version.created_by_id, *(u.pk for u in version.coauthors.all())]


def _save(item, doc, *, actor=None, new_version=False, name_authors=False, exact=None):
    """Merges what was typed live (and edits through ``live.apply_text()``)
    into ``Doc.content``; a new text sets the doc's title, its first line
    (specs/doc-titles.md). One ``edited`` event
    per person and editing session (merging into their last one), a
    version by the version rules. Returns whether anything changed.
    The audit log names who typed it (one person, or several by their
    IDs), whoever caused the save (specs/auditing.md): always with
    ``name_authors`` (``save_live()``, which keeps the name set before
    itself), otherwise when somebody other than the actor typed some of
    it ("Save as a version", a save through the API, a restore; found
    2026-11-28, verification round 2: those were logged as the actor's),
    and the request's name comes back afterwards. ``exact`` (a restore's
    text) is stored as it is when the merged document means it: the
    serializer keeps the current text's line breaks at the end and the
    source of unchanged blocks (found 2026-11-29 after verification round
    6: a restored version lost its line break at the end)."""
    merged = live.merge(doc)
    if exact is not None:
        # A restore shares nothing pasted: what it brings back was typed
        # by whoever typed it then (decided 2026-12-04 by the user,
        # verification round 15's risks)
        merged = (*merged[:4], {})
        if ytext.means(live.load(doc.pk), exact):
            merged = (exact, *merged[1:])
    authors = merged[1]
    if not authors or not (name_authors or any(a != actor for a in authors)):
        return _store(item, doc, merged, actor=actor, new_version=new_version)
    with nullcontext() if name_authors else user_name_kept():
        set_user_name(authors[0] if len(authors) == 1 else list(authors))
        return _store(item, doc, merged, actor=actor, new_version=new_version)


def _publishing(item, doc, content):
    """Whether the save makes a draft a doc, None while it stays a draft
    (its text saved: no event, no version). The doc exists from its first
    save with text (specs/files.md, "Docs"): created now, telling nobody
    but who it mentions; saved with its title by ``_store()``, where its
    history starts (``activity.history._published()``)."""
    if not item.is_draft:
        return False
    if ops.is_blank(content):
        # Still nobody's business
        if content != doc.content:
            doc.content = content
            doc.save(update_fields=["content"])
        return None
    item.is_draft = False
    item.created_at = _now()
    return True


def _own_attachments(item, doc, content, pasted):
    """``content`` with rows of the doc's own for what was pasted from
    other items (``attachments.share_seen()``), in the open editors too;
    ``pasted``: who typed each reference new in the save
    (``live.merge()``)"""
    shared = attachments.share_seen(item, content, typed=pasted)
    if shared != content:
        live.rewrite(doc, shared)
    return shared


def _store(item, doc, merged, *, actor, new_version):
    """``_save()`` once the audit log's name is set"""
    content, authors, typed, typists, pasted = merged
    content = _own_attachments(item, doc, content, pasted)
    # Events go to who changed something; who only saved (others' typing
    # as a version, found 2026-11-28, verification round 2) gets none, and
    # is the version's author only when nobody typed
    editors = list(authors)
    if actor is not None and not authors:
        authors = [actor]
    published = _publishing(item, doc, content)
    if published is None:
        return False
    title = doc_title(content) if content != doc.content else item.title
    renamed = title != item.title
    latest = doc.versions.first() if new_version else None
    if latest is not None and not renamed and content == doc.content:
        # "Save as a version" with nothing typed since the newest version
        # keeps that one: no identical copy, the doc not changed, nobody's
        # whole-text save a conflict (decided 2026-11-28 by the user,
        # verification round 3)
        if not latest.kept:
            latest.kept = True
            latest.save(update_fields=["kept"])
        return False
    if not authors or not (renamed or content != doc.content or new_version):
        if published:
            item.save(update_fields=["is_draft", "created_at"])
        return False
    changed = renamed or content != doc.content
    # The text before: mentions in it were looked at when they were written
    previous = mentions.titled(item.title, doc.content)
    if renamed:
        item.title = title
    # A new text is a change of the doc too ("latest docs and files" on the
    # project page)
    item.updated_at = _now()
    item.save(
        update_fields=[
            "title",
            "updated_at",
            *(["is_draft", "created_at"] if published else []),
        ]
    )
    if content != doc.content:
        doc.content = content
        doc.save(update_fields=["content"])
        # Also the files of those whose typing stays without them being
        # authors (they lost access, others built on it); what's shared
        # was, per author (``_own_attachments()``)
        for person in {p.pk: p for p in [*authors, *typists]}.values():
            attachments.link(item, content, actor=person, before=content)
    if published:
        # Only its creator typed in it; quiet: the subscribers of its
        # folder aren't told, the creator tells people at "Done"
        events = [
            record(
                actor=author,
                action=Action.CREATED,
                project=item.project,
                item=item,
                quiet=True,
            )
            for author in editors
        ]
    else:
        # What changed, for the timeline (specs/timeline.md): nothing for
        # "Save as a version" alone
        fields = [
            *(["title"] if renamed else []),
            *(["content"] if changed else []),
        ]
        events = [
            record(
                actor=author,
                action=Action.EDITED,
                project=item.project,
                item=item,
                fields=fields,
            )
            for author in editors
        ]
    if events:
        # Mentions to who typed them, the rest (a title, an API edit) to
        # the first author
        by_author = dict(zip(editors, events, strict=True))
        mentions.update(
            item,
            mentions.titled(item.title, content),
            actor=editors[0],
            event=events[0],
            previous=previous,
            credit={pk: (author, by_author[author]) for pk, author in typed.items()},
        )
    starts = _starts_version(doc.versions.first(), force=new_version)
    _save_version(
        doc, title=item.title, content=content, authors=authors, force=new_version
    )
    if starts:
        _mark_unused(item)
    if changed:
        # Whoever typed it edited the doc (specs/lantern.md)
        for author in editors:
            read_by_acting(author, item)
    return True


def _refuse_unwritable(item, actor):
    """``ops.Gone`` unless ``actor`` still sees the doc (not in the trash)
    and may change it, checked under the doc's lock: their edit would be
    dropped by ``live.merge()`` while the request answered that it was
    saved (found 2026-11-29, verification round 9: a tick after losing
    access, a 200). Not while importing."""
    if not is_importing() and not (
        ops.can_change(actor, item)
        and Item.objects.visible_to(actor, drafts=True).filter(pk=item.pk).exists()
    ):
        raise ops.Gone


@transaction.atomic
def update_doc(
    item,
    *,
    actor,
    content=_UNCHANGED,
    new_version=False,
    base_version=None,
):
    """Saves the doc's content (when given; its first line is the title):
    the content as an
    edit of the text the API saw last, merged with what people type live
    meanwhile, and sent to their editors.

    The version rules of ``_save_version()``; ``new_version`` asks for a
    version of its own (with nothing changed since the newest one, that one
    is kept, ``_store()``). Raises ``DocReadOnly`` for read-only
    docs, ``UnknownBase`` when ``base_version`` isn't one of the doc's
    versions, and ``DocConflict`` when it (the newest version
    when the text was read) isn't the newest anymore and somebody else
    typed in a newer one since (not when only the actor did, found
    2026-11-28, verification round 2); only with ``content``: a version
    alone is no whole-text save (found 2026-11-29, verification round 6).
    The Basecamp import writes on
    read-only docs too (``is_importing()``, decided 2026-11-28: Basecamp
    wins); the doc stays read-only. ``ops.Gone`` when the actor can't see
    it or change it anymore (``_refuse_unwritable()``, a 410 in the API)."""
    doc = _locked(item)
    _refuse_unwritable(item, actor)
    if doc.read_only and not is_importing():
        raise DocReadOnly
    if base_version is not None and not _is_base(doc, base_version):
        raise UnknownBase
    if base_version is not None and content is not _UNCHANGED:
        # Also a version of the actor's with somebody else's typing merged
        # into it
        for newer in (
            doc.versions
            .filter(pk__gt=base_version)
            .select_related("created_by")
            .prefetch_related("coauthors")
        ):
            others = [pk for pk in _typed_since(newer, base_version) if pk != actor.pk]
            if others:
                raise DocConflict(newer, User.objects.get(pk=others[0]))
    changed = content is not _UNCHANGED and live.apply_text(doc, content, user=actor)
    _save(
        item,
        doc,
        actor=actor if changed or new_version else None,
        new_version=new_version,
    )
    return item


@transaction.atomic
def tick_doc(item, *, actor, index, version, checked=None):
    """Toggles checkbox ``index`` of the doc's text as an edit of the live
    text (the open editors' Yjs state, what's typed and not saved yet
    included), sent to the editors like an API edit: it changes the one box
    and nothing else (specs/editor.md, "Docs: ticks never wait").
    ``version`` is the hash of the text the page showed: the stored one
    (``Doc.content``, which follows the typing after a few seconds: its box
    is ticked in the state it came from, and the typing since merges
    around it) or the live one (as the editors have it). ``ChecklistConflict``
    if it's neither. Returns the text the page showed with the tick, not
    the merged one: when the merge brought in more (others' typing), the
    page's next tick is refused and the page reloads, instead of ticking
    a box that moved (found 2026-11-28, verification round 2). When only
    the tick was merged, the stored text (written the editor's way).
    ``ops.Gone`` when the person can't see the doc or change it anymore
    (``_refuse_unwritable()``)."""
    doc = _locked(item)
    _refuse_unwritable(item, actor)
    if doc.read_only:
        raise DocReadOnly
    if checklists.text_hash(doc.content) == version:
        ticked = checklists.tick(doc.content, index, checked)
        changed = live.apply_text(doc, ticked, user=actor)
    elif checklists.text_hash(current := live.live_text(doc)) == version:
        ticked = checklists.tick(current, index, checked)
        changed = live.apply_live_text(doc, ticked, user=actor)
    else:
        raise ops.ChecklistConflict(*editing.last_change(item))
    _save(item, doc, actor=actor if changed else None)
    # Only the tick merged (the text written the editor's way perhaps, a
    # list re-serialized): the stored text, so the next tick isn't refused
    # (decided 2026-11-29 by the user, verification round 5)
    if ytext.means(live.load(doc.pk), ticked):
        return doc.content
    return ticked


@transaction.atomic
def save_live(pk, *, wait=True, job="save_live"):
    """Saves what was typed live (``collab.consumers``, after a pause and
    when the editor leaves, the doc's pages, ``save_pending()``). The audit
    log names who typed it, not who caused the save (decided 2026-11-28),
    and the name set before comes back afterwards. Its project's lock
    first, as every change (``lock_projects_of()``); without ``wait`` only
    if nobody holds it, else it returns None and saves nothing (the
    editors, which try again at the next pause: decided 2026-11-29 by the
    user, verification round 10; ``job`` names it in the log)."""
    if wait:
        lock_projects_of(pk)
    elif locks.try_lock_projects_of(pk, job=job) is None:
        return None
    doc = (
        Doc.objects
        .select_for_update(of=("self",))
        .select_related("item")
        .filter(pk=pk)
        .first()
    )
    if doc is None:
        return False
    with user_name_kept():
        return _save(doc.item, doc, name_authors=True)


def save_typing(*, item=None, project=None, user=None, people=None):
    """Saves what was typed and isn't saved yet in the doc ``item`` and the
    docs inside it, or in the docs of ``project`` (``user``, or ``people``,
    users or IDs: those they typed in), before an operation that may take
    access
    away from who typed it: a move to another project or between folders,
    a visibility switch, removing members, a project made limited, moving
    people to another organization, merging organizations, marking
    another one as the own, making staff a client, deactivating.
    ``merge()`` judges who may write at the save, so typing from
    while they could would be dropped (decided 2026-11-29 by the user,
    verification round 5). Call it in the operation's transaction, before
    the change; ``save_live()`` saves one doc. What's pending is people's
    typing: inside the import (a folder or list it switches or moves) it's
    saved as theirs, now, telling as usual (``not_importing()``, found
    2026-11-29 in verification round 6: it was saved as the import's
    change, at Basecamp's time, its mentions never told)."""
    # The locks of what changes: the item's project, the project, or for
    # people's access changes the projects they see and typed in
    # (``locks.lock_access()``, held already by the operation: what follows
    # takes them out of projects and off their open to-dos there), before
    # reading what's pending
    if item is not None:
        lock_projects_of(item)
    elif project is not None:
        locks.lock_projects(project)
    else:
        locks.lock_access([user] if user is not None else people)
    docs = live.pending()
    if item is not None:
        docs = docs.filter(item__in=Item.objects.descendants(item, include_self=True))
    if project is not None:
        docs = docs.filter(item__project=project)
    if user is not None:
        people = [user]
    if people is not None:
        docs = docs.filter(live_updates__user__in=people)
    pks = list(docs.distinct().order_by("pk").values_list("pk", flat=True))
    with not_importing():
        for pk in pks:
            save_live(pk)


def save_left(*, now=None):
    """Saves what was typed in docs nobody edits anymore: no live editor
    (no editing marker, ``editing.TTL``), the newest typing older than an
    editor's own saves after leaving
    (``collab.consumers.save_after_leaving()``). Each doc in a transaction
    of its own, skipping a doc whose project somebody holds (the next run
    gets it). ``send_mails`` runs it every minute (decided 2026-11-29 by
    the user, verification round 11: busy all the time an editor tried
    after leaving, or a restart in between, the typing waited for
    ``fairy_tasks``). Returns how many docs it saved."""
    from biwak.collab.consumers import SAVE_AT_LEAST_EVERY
    from biwak.items.models import Editing

    now = now or timezone.now()
    left = (
        Doc.objects
        .filter(live_updates__isnull=False)
        .annotate(newest=Max("live_updates__created_at"))
        .filter(newest__lt=now - dt.timedelta(seconds=SAVE_AT_LEAST_EVERY))
        .exclude(
            item__in=Editing.objects.filter(seen_at__gt=now - editing.TTL).values(
                "item"
            )
        )
    )
    return sum(
        save_live(pk, wait=False, job="save_left") is not None
        for pk in left.order_by("pk").values_list("pk", flat=True)
    )


def save_pending():
    """Saves what was typed but not saved, e.g. when the server stopped
    while somebody was typing (``fairy_tasks``)"""
    return sum(save_live(doc.pk) for doc in live.pending())


@transaction.atomic
def save_version(item, *, actor):
    """ "Save as a version": what's typed so far as a version of its own.
    Raises ``DocReadOnly`` for read-only docs, like the other saves
    (decided 2026-11-28), ``ops.Gone`` for a doc trashed after the request
    read it (``_refuse_unwritable()``, found 2026-12-21, verification
    round 38)."""
    doc = _locked(item)
    _refuse_unwritable(item, actor)
    if doc.read_only:
        raise DocReadOnly
    return _save(item, doc, actor=actor, new_version=True)


@transaction.atomic
def restore_doc_version(item, version, *, actor):
    """Makes an older version the doc's content again, exactly, saved as a
    new version; in the open editors too. What was typed and isn't saved
    yet is saved first, as its typists' (``save_live()``), so it's kept in
    the version before (decided 2026-11-29 by the user, verification round
    6: applied to the typing as a diff, the restore kept others' typing in
    it and lost typing in a block it removed). ``CurrentVersion`` for the
    newest, ``ops.Gone`` for a doc trashed after the request read it
    (``_refuse_unwritable()``, found 2026-12-21, verification round 38)."""
    doc = _locked(item)
    _refuse_unwritable(item, actor)
    if version.doc_id != doc.pk:
        raise ValueError("The version belongs to another doc")
    if doc.read_only:
        raise DocReadOnly
    if doc.versions.values_list("pk", flat=True).first() == version.pk:
        raise CurrentVersion
    with user_name_kept():
        _save(item, doc, name_authors=True)
    live.apply_text(doc, version.content, user=actor)
    _save(item, doc, actor=actor, new_version=True, exact=version.content)
    return doc.versions.first()


def default_told(item, user):
    """Those the doc tells by default (``notify.told_by_default()``) who
    aren't subscribed yet (people mentioned in its first text were told
    then) and whom ``user`` may subscribe"""
    told = told_by_default(
        item.project, item.parent, visible=item.is_client_visible, actor=user
    )
    allowed = set(
        subscribable_people(item, user)
        .exclude(subscriptions__item=item)
        .filter(pk__in=[u.pk for u in told])
        .values_list("pk", flat=True)
    )
    return [u for u in told if u.pk in allowed]


@transaction.atomic
def tell(item, *, actor, also=(), note="", unattended=False):
    """ "Tell people about it?" answered, once (specs/files.md, "Docs"): a
    ``shared`` event to those told by default (``default_told()``) and
    ``also``, with the note; nothing when there's nobody. Never asked
    again. The doc's row is locked and checked, so the creator's answer
    and ``tell_unanswered()`` can't both tell; returns None when this call
    didn't tell, else those left out.

    Who sees it is decided under its project's lock, its root's after the
    doc's row: those who can't see it anymore
    (a folder hidden meanwhile) are left out and returned, the others
    told, like a new post (``notify_people()``; decided 2026-11-29 by the
    user, verification round 8: ``share()`` refused them, which aborted
    ``tell_unanswered()`` and was a 500 on the doc's page). An actor who
    can't see it anymore tells nobody, unless it's ``unattended``
    (``tell_unanswered()``: the creator stays the actor also when they were
    deactivated or removed meanwhile, specs/files.md; found 2026-11-29,
    verification round 9: nobody was told and the question was gone)."""
    from biwak.items import visibility

    lock_projects_of(item)
    doc = (
        Doc.objects
        .select_for_update(of=("self",))
        .filter(pk=item.pk, tell_pending=True)
        .first()
    )
    if doc is None:
        return None
    visibility.lock_roots(item)
    item.refresh_from_db(fields=["project", "parent", "is_client_visible"])
    people = list(dict.fromkeys([*default_told(item, actor), *also]))
    seeing = (
        set(
            subscribable_people(item, actor)
            .filter(pk__in=[u.pk for u in people])
            .values_list("pk", flat=True)
        )
        if unattended or Item.objects.visible_to(actor).filter(pk=item.pk).exists()
        else set()
    )
    if told := [u for u in people if u.pk in seeing]:
        share(item, told, actor=actor, notify=True, note=note, unattended=unattended)
    doc.tell_pending = False
    doc.save(update_fields=["tell_pending"])
    return [u for u in people if u.pk not in seeing]


def tell_unanswered(*, now=None):
    """Docs begun as drafts whose creator never answered "Tell people about
    it?" (no first "Done") tell those who want to hear once they had no
    change for ``TELL_AFTER``, as "No one else" would, with the creator as
    the actor; the question isn't asked any more (decided 2026-11-21).
    ``send_mails`` runs it every minute. Each doc in a transaction of its
    own, its project's lock taken without waiting
    (``try_lock_project_of()``: a doc whose project somebody else holds,
    another run, the creator answering, an import, waits for the next
    run, decided 2026-11-29 by the user, verification round 10), then
    its row locked and checked again; one with typing not merged yet
    (``LiveUpdate`` rows) waits for the next run too; one in an archived
    project isn't asked any more, nobody told. Returns how many docs
    told."""
    from biwak.collab.models import LiveUpdate

    cutoff = (now or timezone.now()) - TELL_AFTER
    unanswered = Item.objects.filter(
        kind=Kind.DOC,
        is_draft=False,
        doc__tell_pending=True,
        updated_at__lt=cutoff,
    ).exclude(status=Status.TRASHED)
    count = 0
    for pk in unanswered.order_by("pk").values_list("pk", flat=True):
        with transaction.atomic():
            if not ops.try_lock_project_of(pk, job="tell_unanswered"):
                continue
            doc = (
                Doc.objects
                .select_for_update(of=("self",), skip_locked=True)
                .filter(item__in=unanswered.filter(pk=pk))
                .select_related("item__creator", "item__project")
                .first()
            )
            if doc is None or LiveUpdate.objects.filter(doc_id=pk).exists():
                continue
            if doc.item.project.archived_at:
                # Its project archived meanwhile: not asked any more, nobody
                # told (decided 2026-12-18 by the user, verification round 36)
                doc.tell_pending = False
                doc.save(update_fields=["tell_pending"])
                continue
            count += tell(doc.item, actor=doc.item.creator, unattended=True) is not None
    return count


@transaction.atomic
def set_read_only(item, *, read_only, actor):
    """Staff make a doc read-only for everybody, or editable again; the
    open editors follow"""
    if actor.is_client:
        raise PermissionDenied
    doc = _locked(item)
    if doc.read_only == read_only:
        return False
    doc.read_only = read_only
    doc.save(update_fields=["read_only"])
    live.check_access(doc=item.pk)
    return True


# Folders ----------------------------------------------------------------


@transaction.atomic
def update_folder(item, *, actor, title=_UNCHANGED, color=_UNCHANGED):
    """Renames a folder or sets its color: an edit like any other. A
    color alone is just a setting (like the order): no event. ``ops.Gone``
    as for ``update_message()`` (found 2026-12-22, verification round
    39)."""
    lock_projects_of(item)
    ops.refuse_unseen(item, actor)
    folder = item.folder
    if color is not _UNCHANGED and color != folder.color:
        if color:
            Color(color)  # ValueError for a name outside the palette
        folder.color = color
        folder.save(update_fields=["color"])
    if title is _UNCHANGED or title == item.title:
        return item
    previous = mentions.titled(item.title, "")
    item.title = title
    item.updated_at = _now()
    item.save(update_fields=["title", "updated_at"])
    event = record(actor=actor, action=Action.EDITED, project=item.project, item=item)
    # As other items' titles (decided 2026-12-13 by the user, verification
    # round 28)
    mentions.update(
        item,
        mentions.titled(title, ""),
        actor=actor,
        event=event,
        previous=previous,
    )
    return item


def _outermost(items):
    """``items`` without what's inside a folder among them: it goes with
    its folder (decided 2026-11-28 by the user, verification round 3:
    trashed on its own first, it stayed in the trash when the folder was
    restored)"""
    inside = {
        pk
        for folder in items
        if folder.kind == Kind.FOLDER
        for pk in Item.objects.descendants(folder).values_list("pk", flat=True)
    }
    return [item for item in items if item.pk not in inside]


@transaction.atomic
def move_items(items, *, parent, actor):
    """Moves several folders, docs and files (dragged, or the selection's
    "Move to…") with ``move_item()``; those already there stay, what's
    inside a folder among them goes with it. All or none: a folder into
    itself raises ``ValueError``. Their projects' locks first
    (``lock_projects_of()``), and the folder's they go into."""
    lock_projects_of(*items, parent)
    items = _outermost(items)
    for item in items:
        if item.parent_id != (parent.pk if parent else None):
            ops.move_item(item, parent=parent, actor=actor)


@transaction.atomic
def trash_items(items, *, actor):
    """The selection's "Move to trash" (``trash()`` each; what's inside a
    trashed folder follows it, also when it's selected too). Their
    projects' locks first (``lock_projects_of()``)."""
    lock_projects_of(*items)
    items = _outermost(items)
    for item in items:
        item.refresh_from_db(fields=["status"])
        if item.status != Status.TRASHED:
            ops.trash(item, actor=actor)


@transaction.atomic
def set_ordering(target, ordering, *, actor):
    """The order of a folder's contents (``target`` its item) or of the
    project's top level (``target`` the project), for everybody; staff
    only. Just a setting: no event (specs/files.md, "Folders").
    ``ops.Gone`` as for ``update_folder()`` (decided 2026-12-22 by the user,
    verification round 39)."""
    if actor.is_client:
        raise PermissionDenied
    ordering = FilesOrdering(ordering)
    if isinstance(target, Project):
        locks.lock_projects(target)
    else:
        lock_projects_of(target)
        ops.refuse_unseen(target, actor)
    if isinstance(target, Project):
        Project.objects.filter(pk=target.pk).update(files_ordering=ordering)
        target.files_ordering = ordering
    else:
        Folder.objects.filter(pk=target.pk).update(ordering=ordering)
        target.folder.ordering = ordering
    return ordering


@transaction.atomic
def set_messages_order(project, order, *, actor):
    """The order of the project's message board, for everybody; staff
    only. Just a setting, like ``set_ordering()``: no event."""
    if actor.is_client:
        raise PermissionDenied
    order = MessagesOrder(order)
    locks.lock_projects(project)
    Project.objects.filter(pk=project.pk).update(messages_order=order)
    project.messages_order = order
    return order


# Files ------------------------------------------------------------------


@attachments.cleans_up_files
def replace_upload(item, file, *, actor):
    """Uploads a new version: the URL, the comments and the earlier
    versions stay. Raises ``attachments.UploadError`` over the limit,
    ``ops.Gone`` for a file trashed meanwhile or moved to a project the
    uploader can't open (decided on its row locked and read again after
    the upload's; verification round 8, 2026-11-29: a new version on a
    trashed file). The file is stored first, outside the project's lock
    (``ops.stored_version()``), and deleted again when refused."""
    version = ops.stored_version(file, project=item.project_id, uploaded_by=actor)
    return _replace_upload(item, version, actor=actor)


@transaction.atomic
def _replace_upload(item, version, *, actor):
    lock_projects_of(item)
    upload = Upload.objects.select_for_update().get(item=item)
    item.refresh_from_db(
        fields=["status", "project"], from_queryset=Item.objects.select_for_update()
    )
    if item.status == Status.TRASHED:
        raise ops.Gone
    ops.refuse_unseen(item, actor)
    version.upload = upload
    version.save()
    item.updated_at = _now()
    item.save(update_fields=["updated_at"])
    record(
        actor=actor,
        action=Action.EDITED,
        project=item.project,
        item=item,
        version=version.name,
        fields=["file"],
    )
    read_by_acting(actor, item)
    return version


@transaction.atomic
def update_upload(item, *, actor, title=_UNCHANGED, description=_UNCHANGED, base=None):
    """``ops.Gone`` as for ``update_message()``"""
    lock_projects_of(item)
    upload = Upload.objects.select_for_update().get(item=item)
    ops.refuse_unseen(item, actor)
    editing.check_base(item, base, actor=actor)
    editing.stop(item, actor)
    previous = mentions.titled(item.title, upload.description)
    edited = []
    if title is not _UNCHANGED and title != item.title:
        item.title = title
        item.updated_at = _now()
        item.save(update_fields=["title", "updated_at"])
        edited.append("title")
    if description is not _UNCHANGED and description != upload.description:
        description_was = upload.description
        upload.description = attachments.link(
            item, description, actor=actor, before=description_was
        )
        upload.save(update_fields=["description"])
        ops.mark_unused(item, description_was)
        ops.text_changed(item)
        edited.append("description")
    if edited:
        # What changed, for the timeline (specs/timeline.md)
        event = record(
            actor=actor,
            action=Action.EDITED,
            project=item.project,
            item=item,
            fields=edited,
        )
        mentions.update(
            item,
            mentions.titled(item.title, upload.description),
            actor=actor,
            event=event,
            previous=previous,
        )
        read_by_acting(actor, item)
    return item
