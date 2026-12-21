"""Uploading, linking and serving attachments (specs/files.md, stage 1)

The operations of attachments: views and the API call these. The item
operations saving texts call ``link()``.
"""

import contextlib
import contextvars
import datetime as dt
import functools
from pathlib import PurePath

from django.db import connection, transaction
from django.http import FileResponse, HttpResponseRedirect
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _

from biwak.activity.models import Action, Event
from biwak.files import file_urls, references
from biwak.files.models import (
    MAX_SIZE,
    Attachment,
    content_type_for,
    new_key,
)
from biwak.items.models import DocVersion, Kind
from biwak.projects import locks


# Unlinked attachments (uploaded, but the text never saved) are deleted
# after this (fairy_tasks)
UNLINKED_DAYS = 1
# Attachments no text of their item uses are deleted after this
# (fairy_tasks, ``note_unused()``)
UNUSED_DAYS = 1


class UploadError(ValueError):
    pass


def clean_name(name):
    """The file's name without directories, never empty"""
    name = " ".join(PurePath(str(name).replace("\\", "/")).name.split())
    return name[-255:] or "file"


# The files stored by the operation running (see ``cleans_up_files``)
_stored = contextvars.ContextVar("stored_files", default=None)


def store(fieldfile, name, file):
    """Saves ``file`` through the model's file field. If the running
    operation fails afterwards, ``cleans_up_files`` deletes it."""
    fieldfile.save(name, file, save=False)
    if (stored := _stored.get()) is not None:
        stored.append((fieldfile.storage, fieldfile.name))


def cleans_up_files(function):
    """For operations storing files (``store()``) inside a transaction: a
    rolled back transaction doesn't take the files back, so the files
    stored are deleted when the operation raises. Put it outside of
    ``@transaction.atomic``."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        if _stored.get() is not None:  # nested: the outer one cleans up
            return function(*args, **kwargs)
        stored = []
        token = _stored.set(stored)
        try:
            return function(*args, **kwargs)
        except BaseException:
            for storage, name in stored:
                with contextlib.suppress(OSError):
                    storage.delete(name)
            raise
        finally:
            _stored.reset(token)

    return wrapper


def check_size(file):
    if file.size > MAX_SIZE:
        raise UploadError(
            _("Files can be at most %(size)s MB.") % {"size": MAX_SIZE // 2**20}
        )


@cleans_up_files
@transaction.atomic
def upload(*, project, file, uploaded_by, item=None):
    """Stores the file as an attachment without item (linked when the text
    referencing it is saved), or of ``item``, a doc edited live (linked at
    once, so the other editors load it); the caller checked that the
    person may open the project, and write in the doc. The file is stored
    before the project's lock is taken (``stored()``), the row after: a
    doc's in the project the doc is in under the lock (it may have moved
    while the file was stored; found 2026-11-29, verification round 10:
    saved in its old project), ``Gone`` when it's gone, or trashed or out
    of the person's reach meanwhile, as the doc's other writes
    (``_refuse_unwritable()``; found 2026-12-18, verification round 36:
    linked to a trashed doc)."""
    attachment = stored(project=project, file=file, uploaded_by=uploaded_by, item=item)
    if item is None:
        locks.lock_projects(project)
    else:
        from biwak.items.operations import Gone

        # By id: the doc's project now, whatever the request read
        if (project_id := locks.lock_projects_of(item.pk).get(item.pk)) is None:
            raise Gone
        from biwak.files.operations import _refuse_unwritable

        _refuse_unwritable(item, uploaded_by)
        attachment.project_id = project_id
    attachment.save()
    if item is not None:
        added(item)
    return attachment


def added(item):
    """A file joined ``item``: a doc's newest version is unchecked again,
    so the nightly job (``files.operations.mark_unused_docs()``) reads the
    doc once more and marks the file unused if no text uses it. An upload
    in the live editor never typed into the doc, or typed and undone,
    leaves its content as it was and starts no version (found 2026-12-04,
    verification round 15: a doc whose versions were all checked kept it
    for good). Nothing for other items, which have no versions."""
    if item.kind != Kind.DOC:
        return
    newest = DocVersion.objects.filter(doc=item.pk).values("pk")[:1]
    DocVersion.objects.filter(pk__in=newest, files_checked=True).update(
        files_checked=False
    )


def stored(*, project, file, uploaded_by, item=None):
    """The attachment with its file stored, not saved: storing a large
    file doesn't hold the project's lock (decided 2026-11-29 by the user,
    specs/access.md); the caller saves it under the lock, inside
    ``cleans_up_files``, which deletes the file if it's refused"""
    check_size(file)
    name = clean_name(file.name)
    attachment = Attachment(
        project=project,
        item=item,
        key=new_key(),
        name=name,
        size=file.size,
        content_type=content_type_for(name),
        uploaded_by=uploaded_by,
    )
    store(attachment.file, name, file)
    return attachment


def link(item, text, *, actor, before):
    """Links the attachments ``text`` references to ``item``: those without
    item yet, uploaded by ``actor`` (the one saving the text), in the
    item's project or one it (or what it's in) moved from, for a form left
    open across the move; those come along. Returns the text to store:
    references to other items' attachments new in it (not in ``before``,
    the text before the save, "" for a new one) that the actor can see
    changed to rows of the item's own (``share_seen()``). Called by the
    operations saving texts, in their transaction, before they store it."""
    if actor is not None:
        text = share_seen(
            item, text, typed=dict.fromkeys(new_references(text, before), actor)
        )
    # Used again: no longer deleted as unused (``note_unused()``), in code
    # too for those linked in code
    note_unused(item, references.all_keys(text), texts=[text], mark=False)
    keys = set(references.keys(text))
    if not keys:
        return text
    found = Attachment.objects.filter(key__in=keys, item=None, uploaded_by=actor)
    linked = found.filter(project=item.project_id).update(item=item)
    foreign = found.exclude(project=item.project_id)
    if foreign.exists():
        linked += foreign.filter(project__in=_moved_from(item)).update(
            item=item, project=item.project_id
        )
    if linked:
        added(item)
    return text


def attach(item, rows):
    """Links ``rows``, attachments the system put into a text of ``item``
    (a forwarded mail's files, a reply's by mail) and not linked yet, to
    it by their rows: in code they're no references, so ``link()``
    doesn't find them (decided 2026-12-04 by the user, verification
    round 17: never linked, deleted the next day). They go once their key
    is in no text of the item at all, in code or not (decided 2026-12-05
    by the user, verification round 18: never marked unused, they stayed
    for good)."""
    pks = [row.pk for row in rows]
    # Those ``link()`` didn't link are in code: kept while their key is in a
    # text, in code too (``used()``)
    if Attachment.objects.filter(pk__in=pks, item=None).update(
        item=item, linked_in_code=True
    ):
        added(item)


def used(rows, texts):
    """The keys of ``rows`` (``(key, linked_in_code)``) that ``texts`` use:
    referenced outside code, or anywhere for those linked in code
    (``attach()``)"""
    rows = list(rows)
    referenced, anywhere = set(), set()
    for text in texts:
        referenced |= set(references.keys(text))
        if any(in_code for key, in_code in rows):
            anywhere |= set(references.all_keys(text))
    return {
        key
        for key, in_code in rows
        if key in referenced or (in_code and key in anywhere)
    }


def note_unused(item, keys, *, texts, now=None, mark=True):
    """Of the attachments of ``item`` with ``keys``, marks those none of
    ``texts`` (the item's texts now, ``items.operations.texts_of()``)
    references as unused since ``now`` (one marked already keeps its
    time) and clears the mark of the others: a file edited out of a text
    or a deleted comment's goes once no text has used it for a day
    (``UNUSED_DAYS``, ``items.operations.delete_unused()``; decided
    2026-12-03 by the user, verification round 14: deleted at once, a
    form open meanwhile saved a dead reference). Used is what ``used()``
    says. ``mark=False`` only clears (a save using them again). Under the
    item's project's lock, as every change. Returns how many were
    marked."""
    keys = set(keys)
    if not keys:
        return 0
    rows = {
        pk: (key, in_code)
        for pk, key, in_code in Attachment.objects.filter(
            item=item, key__in=keys
        ).values_list("pk", "key", "linked_in_code")
    }
    in_use = used(rows.values(), texts)
    Attachment.objects.filter(
        pk__in=[pk for pk, (key, _) in rows.items() if key in in_use],
        unused_since__isnull=False,
    ).update(unused_since=None)
    if not mark:
        return 0
    return Attachment.objects.filter(
        pk__in=[pk for pk, (key, _) in rows.items() if key not in in_use],
        unused_since=None,
    ).update(unused_since=now or timezone.now())


def new_references(text, before):
    """The attachment keys ``text`` references and ``before`` doesn't
    have, in code or not (``references.all_keys()``)"""
    return set(references.keys(text)) - set(references.all_keys(before))


def share_seen(item, text, *, typed):
    """``text`` of ``item`` referencing rows of its own for the attachments
    of other items new in the save that who typed them can see
    (``typed``: the person per key, or a tuple of people who all must see
    it, ``None`` for nobody, ``collab.live.merge()``): pasted from another
    item, new keys pointing at the same stored files (like the next to-do
    of a repeating one); a file is deleted with its last row. Their
    uploader is who shared them, the last of several who typed it
    (decided 2026-12-07 by the user, verification round 19: the original
    uploader was named to everybody seeing the item, a client to another
    client organization's people).
    Decided 2026-11-29 by the user, verification round 5: they rendered
    as "attachment". Only what's new in the save, by who typed it (decided
    2026-12-04 by the user, verification round 15's risks: a client's
    reference to an internal file was shared once staff saved the text).
    Every text gets them through ``link()``; docs typed live, per author
    (``collab.live.merge()``), through ``files.operations._store()``."""
    keys = set(references.keys(text)) & set(typed)
    if not keys:
        return text
    foreign = list(
        Attachment.objects
        .filter(key__in=keys, item__isnull=False)
        .exclude(item=item)
        .values_list("pk", flat=True)
    )
    if not foreign:
        return text
    # ``FOR KEY SHARE``: ``delete_unused()`` skips them, or deleted meanwhile
    # they're gone here, so no row points at a file deleted after the
    # commit (a risk after verification round 14); marking them unused
    # (``note_unused()``) doesn't wait
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM files_attachment WHERE id = ANY(%s) ORDER BY id"
            " FOR KEY SHARE",
            [foreign],
        )
        locked = [pk for (pk,) in cursor.fetchall()]
    for attachment in Attachment.objects.filter(pk__in=locked).order_by("pk"):
        people = typed[attachment.key]
        if not isinstance(people, tuple):
            people = (people,)
        if not all(
            person is not None
            and Attachment.objects.visible_to(person).filter(pk=attachment.pk).exists()
            for person in people
        ):
            continue
        shared = Attachment.objects.create(
            project=item.project,
            item=item,
            key=new_key(),
            file=attachment.file.name,
            name=attachment.name,
            size=attachment.size,
            content_type=attachment.content_type,
            uploaded_by=people[-1],
        )
        added(item)
        text = references.replace(text, attachment.key, shared.key)
    return text


def _moved_from(item):
    """The projects ``item`` and what it's in moved from"""
    pks = []
    while item is not None:
        pks.append(item.pk)
        item = item.parent
    return set(
        Event.objects.filter(
            item__in=pks, action=Action.MOVED, data__has_key="from_project_id"
        ).values_list("data__from_project_id", flat=True)
    )


@transaction.atomic
def delete_unlinked(*, now=None):
    """Deletes attachments whose text was never saved, after a day; the
    files go when the transaction commits (``models.delete_file``). Their
    rows locked, skipping those a save is linking right now (``link()``
    updates them): they were deleted by their id, linked meanwhile or not
    (found 2026-11-29 after verification round 10). No project lock: the
    rows are what's shared, and ``link()`` takes attachments from the
    projects its item moved from too, under its item's project's lock."""
    cutoff = (now or timezone.now()) - dt.timedelta(days=UNLINKED_DAYS)
    old = Attachment.objects.filter(item=None, created_at__lt=cutoff).select_for_update(
        skip_locked=True
    )
    count = 0
    for attachment in old:
        attachment.delete()
        count += 1
    return count


def serve(attachment):
    """The download, after the visibility check: a redirect to the
    presigned URL (``file_urls``, valid an hour, the same one pages get)
    with a bucket, the file itself otherwise. Images and PDFs inline,
    everything else (SVG and HTML above all) as a download; never sniffed.
    Works for everything with ``file``, ``name``, ``content_type`` and
    ``is_inline`` (attachments, file versions, forwarded files). For
    addresses which must stay valid: mails, the API, links people share;
    pages use ``file_urls.file_url()`` directly."""
    return respond(
        attachment.file.storage,
        attachment.file.name,
        content_type=attachment.content_type,
        filename=attachment.name,
        as_attachment=not attachment.is_inline,
    )


def respond(storage, name, *, content_type, filename, as_attachment):
    if file_urls.presigns(storage):
        response = HttpResponseRedirect(
            file_urls.storage_url(
                storage,
                name,
                content_type=content_type,
                filename=filename,
                as_attachment=as_attachment,
            )
        )
    else:
        response = FileResponse(
            storage.open(name, "rb"),
            as_attachment=as_attachment,
            filename=filename,
            content_type=content_type,
        )
    response["X-Content-Type-Options"] = "nosniff"
    patch_cache_control(response, private=True, max_age=0)
    return response
