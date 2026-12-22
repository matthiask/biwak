"""Files (specs/files.md): attachments (stage 1), the message board,
folders, docs and files (stage 2). The same operations as the web
interface, and the same visibility: everything through
``Item.objects.visible_to()``."""

import datetime as dt
from typing import Annotated, Literal

from django import forms
from django.db.models import Prefetch, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext as _
from ninja import Field, File, Form, Router, Schema, Status, UploadedFile
from ninja.errors import HttpError
from pydantic import StringConstraints

from biwak.accounts.models import Color, User
from biwak.activity.mentions import (
    new_item,
    resolve as resolve_mentions,
    resolve_for_new,
)
from biwak.activity.operations import NOTE_LENGTH
from biwak.api_conventions import (
    ItemOut,
    PersonOut,
    Refused,
    SomeoneOut,
    Text,
    absolute,
    ask,
    html,
    item_out,
    mention_title,
    page_of,
    paginated,
    person_out,
    refusal,
    refuse_client_switch,
    shown_title,
    someone_out,
)
from biwak.files import attachments, operations, queries
from biwak.files.library import (
    CONTAINED,
    breadcrumbs,
    contents,
    current_version,
    ordering_of,
    version_for,
)
from biwak.files.models import Attachment
from biwak.items import operations as ops
from biwak.items.across import move_notes
from biwak.items.api import item_for
from biwak.items.models import Kind, MessageCategory
from biwak.items.views import shown_items_note
from biwak.permissions import api_staff_only
from biwak.projects.api import project_for
from biwak.projects.locks import Busy
from biwak.reactions.models import Reaction
from biwak.reactions.schemas import ReactionOut, reactions_out
from biwak.templatetags.biwak import excerpt


router = Router(tags=["files"])


class AttachmentOut(Schema):
    key: str
    name: str
    size: int
    content_type: str
    project_id: int
    item_id: int | None
    uploaded_by: PersonOut | SomeoneOut | None = Field(
        description='"Someone" when you may not know them (specs/access.md),'
        " null for nobody (imported)."
    )
    created_at: dt.datetime
    # The download on the web, for people
    url: str
    # The download with the API token (with a bucket a redirect to a
    # presigned URL valid 5 minutes)
    download_url: str
    # What to insert into a text
    markdown: str


def attachment_out(attachment, user):
    """The uploader only for whoever may know them, "Someone" otherwise,
    like who assigned a to-do (decided 2026-12-07 by the user, verification
    round 19)"""
    return {
        "key": attachment.key,
        "name": attachment.name,
        "size": attachment.size,
        "content_type": attachment.content_type,
        "project_id": attachment.project_id,
        "item_id": attachment.item_id,
        "uploaded_by": _uploader(attachment, user),
        "created_at": attachment.created_at,
        "url": absolute(attachment.get_absolute_url()),
        "download_url": absolute(
            reverse("api:attachment_download", kwargs={"key": attachment.key})
        ),
        "markdown": attachment.markdown,
    }


def _uploader(attachment, user):
    from biwak.projects.models import known_ids_for

    if attachment.uploaded_by_id is None:
        return None
    known = known_ids_for(user, attachment)
    if known is not None and attachment.uploaded_by_id not in known:
        return someone_out()
    return person_out(attachment.uploaded_by)


def attachment_for(request, key):
    """The attachment if the person sees it, else 404 (its item's
    visibility; unlinked ones only for their uploader)"""
    return get_object_or_404(
        Attachment.objects.visible_to(request.user).select_related("uploaded_by"),
        key=key,
    )


def refuse_empty(file):
    """Empty uploads are a 400, as the pages' forms refuse them (decided
    2026-11-28 by the user, verification round 2)"""
    if not file.size:
        raise HttpError(400, str(forms.FileField.default_error_messages["empty"]))


@router.post("projects/{project_id}/attachments/", response={201: AttachmentOut})
def attachment_upload(request, project_id: int, file: File[UploadedFile]):
    """Uploads a file (multipart, field ``file``, at most 100 MB); insert
    its ``markdown`` into a text. Saving the text links it to the item;
    until then only you see it, and it's deleted after a day."""
    project = project_for(request, project_id)
    refuse_empty(file)
    try:
        attachment = attachments.upload(
            project=project, file=file, uploaded_by=request.user
        )
    except attachments.UploadError as exc:
        raise HttpError(413, str(exc)) from exc
    return Status(201, attachment_out(attachment, request.user))


@router.get("attachments/{key}/", response=AttachmentOut)
def attachment_detail(request, key: str):
    return attachment_out(attachment_for(request, key), request.user)


@router.get("attachments/{key}/download/", url_name="attachment_download")
def attachment_download(request, key: str):
    """The file, or a redirect to a presigned URL with a bucket"""
    return attachments.serve(attachment_for(request, key))


# Whom to tell besides those told by default (notify_people()) -----------

# What older CLIs send: ``everybody`` and ``nobody`` are ignored, IDs are
# people to tell too (decided 2026-11-21: notifications are additive)
Notify = Literal["everybody", "nobody"] | list[int] | None


def also_people(project, also, notify=None, *, visible):
    """The people ``also`` names (IDs of the project's members), and those
    of an older CLI's ``notify`` list; 400 for anybody else, and for
    clients when the new item is internal (``visible``, decided
    2026-11-22: as the forms)"""
    ids = [*(also or []), *(notify if isinstance(notify, list) else [])]
    people = list(
        User.objects.active().filter(pk__in=ids, memberships__project=project)
    )
    if len(people) != len(set(ids)):
        raise HttpError(400, _("Only members of the project can be told."))
    if not visible and any(person.is_client for person in people):
        raise HttpError(400, _("Clients can't see it."))
    return people


def ids_from_form(value):
    """The multipart endpoints take IDs separated by commas; an older CLI's
    ``everybody`` and ``nobody`` are nothing"""
    if value in {"everybody", "nobody"}:
        return []
    try:
        return [int(part) for part in value.split(",") if part.strip()]
    except ValueError as exc:
        raise HttpError(400, _("Give people's IDs separated by commas.")) from exc


def parent_folder(request, project, parent_id):
    """The folder (a folder the person sees in the project) or None"""
    if parent_id is None:
        return None
    folder = item_for(request, parent_id, Kind.FOLDER)
    if folder.project_id != project.pk:
        raise HttpError(404, _("Not found."))
    return folder


def _staff_creates(request, kind):
    """Clients create to-dos, comments and messages, not folders, docs or
    files (specs/access.md); after the checks which give 404"""
    if not ops.can_create(request.user, kind):
        raise HttpError(403, _("Only staff create folders, docs and files."))


def given_text(data, field):
    """A text field of a ``PATCH``: ``null`` is a 400, not an empty text
    (decided 2026-11-29 by the user, verification round 5; like
    ``"archived": null``)"""
    value = getattr(data, field)
    if value is None:
        raise HttpError(
            400, _("Leave out what doesn't change instead of sending null.")
        )
    return value


def clean_title(title):
    """The title without surrounding spaces; 400 if nothing is left"""
    title = (title or "").strip()
    if not title:
        raise HttpError(400, _("The title can't be empty."))
    return title


def visible_in(folder, switch):
    """Whether a new doc or file is visible to clients: in a folder it
    follows the folder, at the top level the switch (``create_doc()``)"""
    return folder.is_client_visible if folder else bool(switch)


# Messages ---------------------------------------------------------------


class CategoryOut(Schema):
    id: int
    name: str
    emoji: str


def category_out(category):
    if category is None:
        return None
    return {"id": category.pk, "name": category.name, "emoji": category.emoji}


class MessageOut(ItemOut):
    content: str
    content_html: str
    checklist_done: int
    checklist_total: int
    # The first lines as plain text, like the board shows them
    excerpt: str
    category: CategoryOut | None
    pinned: bool
    pinned_at: dt.datetime | None
    # The later of posting and the latest comment (the "latest" order)
    last_activity_at: dt.datetime
    comment_count: int
    reactions: list[ReactionOut]


def message_out(item, user):
    message = item.message
    return item_out(item) | {
        "content": message.content,
        "content_html": html(message.content, item),
        "checklist_done": message.checklist_done,
        "checklist_total": message.checklist_total,
        "excerpt": excerpt(message.content),
        "category": category_out(message.category),
        "pinned": message.pinned_at is not None,
        "pinned_at": message.pinned_at,
        "last_activity_at": message.last_activity_at,
        "comment_count": item.comment_count,
        "reactions": reactions_out(item, None, user),
    }


def message_for(request, pk):
    return item_for(request, pk, Kind.MESSAGE)


def _reactions():
    """One query for the reactions of a page of messages"""
    return Prefetch("reactions", queryset=Reaction.objects.select_related("user"))


def _message(request, pk):
    """With the annotations of the board"""
    return get_object_or_404(
        queries
        .board(None, request.user)
        .filter(pk=pk)
        .select_related("project")
        .prefetch_related(_reactions()),
    )


@router.get("message-categories/", response=list[CategoryOut])
def category_list(request):
    """The categories of the installation, for ``category_id``"""
    return [category_out(c) for c in MessageCategory.objects.all()]


BoardOrder = Literal["latest", "newest"]


@router.get("projects/{project_id}/messages/", response=page_of(MessageOut))
def message_list(
    request,
    project_id: int,
    order: BoardOrder | None = None,
    cursor: str | None = None,
    page_size: int | None = None,
):
    """The message board: the latest pinned first, then the rest in the
    board's order or ``order`` (``latest``: by the later of posting and the
    latest comment; ``newest``: by posting); ``next`` and ``previous``
    carry the order"""
    project = project_for(request, project_id)
    order = queries.messages_order(project, order)
    messages = (
        queries
        .in_order(queries.board(project, request.user), order)
        .annotate(
            pin_key=Coalesce(
                "message__pinned_at", Value(dt.datetime(1970, 1, 1, tzinfo=dt.UTC))
            )
        )
        .prefetch_related(_reactions())
    )
    return paginated(
        request,
        messages,
        lambda item: message_out(item, request.user),
        ordering=("-pin_key", "-sort_at", "-pk"),
        cursor=cursor,
        page_size=page_size,
        # The next page in this one's order, whatever staff set meanwhile
        # (decided 2026-12-09, verification round 22)
        params={"order": order.value},
    )


class BoardOut(Schema):
    # Of the board, for everybody
    order: BoardOrder


class BoardIn(Schema):
    order: BoardOrder


@router.get("projects/{project_id}/message-board/", response=BoardOut)
def board_get(request, project_id: int):
    """The message board's setting: its order"""
    project = project_for(request, project_id)
    return {"order": project.messages_order}


@router.patch("projects/{project_id}/message-board/", response=BoardOut)
def board_update(request, project_id: int, data: BoardIn):
    """The order of the message board, for everybody; staff only
    (specs/files.md, "The message board")"""
    project = project_for(request, project_id)
    api_staff_only(request, _("Only staff change the order."))
    operations.set_messages_order(project, data.order, actor=request.user)
    return {"order": project.messages_order}


class MessageIn(Schema):
    title: str
    content: Text = ""
    category_id: int | None = None
    visible_to_clients: bool = False
    # The IDs of members to tell besides those told by default
    # (notify_people()); ``notify`` is what older CLIs send
    also: list[int] = []
    notify: Notify = None


def _category(category_id):
    if category_id is None:
        return None
    category = MessageCategory.objects.filter(pk=category_id).first()
    if category is None:
        raise HttpError(400, _("There is no such category."))
    return category


@router.post("projects/{project_id}/messages/", response={201: MessageOut})
def message_create(request, project_id: int, data: MessageIn):
    """Posts a message, telling those told by default and ``also`` these
    people (specs/notifications.md). Clients' messages
    are visible to clients. Mentions are written as ``[@Name](person:ID)``."""
    project = project_for(request, project_id)
    title = clean_title(data.title)
    if not request.user.is_client:
        refuse_client_switch(project, data.visible_to_clients)
    visible = ops.message_visibility(request.user, data.visible_to_clients)
    title = mention_title(new_item(project, visible), title, author=request.user)
    if not ops.takes_messages(project):
        # Also refused by the operation, under the project's lock
        raise HttpError(400, _("No messages can be posted in an archived project."))
    try:
        item = ops.create_message(
            project=project,
            title=title,
            content=resolve_for_new(
                project, visible, data.content, author=request.user
            ),
            category=_category(data.category_id),
            creator=request.user,
            visible=visible,
            also=also_people(project, data.also, data.notify, visible=visible),
        )
    except ValueError as exc:
        # Archived meanwhile
        raise refusal(exc) from exc
    return Status(201, message_out(_message(request, item.pk), request.user))


@router.get("messages/{message_id}/", response=MessageOut)
def message_detail(request, message_id: int):
    return message_out(_message(request, message_id), request.user)


class MessagePatch(Schema):
    title: str | None = None
    content: Text | None = None
    # null removes the category
    category_id: int | None = None


@router.patch("messages/{message_id}/", response=MessageOut)
def message_update(request, message_id: int, data: MessagePatch):
    """Changes the fields given; clients only their own messages"""
    item = message_for(request, message_id)
    if not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only change messages you created."))
    given = data.model_fields_set
    changes = {}
    if "title" in given:
        changes["title"] = mention_title(
            item, clean_title(data.title), author=request.user, previous=item.title
        )
    if "content" in given:
        changes["content"] = resolve_mentions(
            item,
            given_text(data, "content"),
            author=request.user,
            previous=item.message.content,
        )
    if "category_id" in given:
        changes["category"] = _category(data.category_id)
    operations.update_message(item, actor=request.user, **changes)
    return message_out(_message(request, message_id), request.user)


@router.put("messages/{message_id}/pin/", response=MessageOut)
def message_pin(request, message_id: int):
    """Pins the message for everybody, staff only; the event notifies
    nobody"""
    item = message_for(request, message_id)
    if request.user.is_client:
        raise HttpError(403, _("Only staff can pin messages."))
    operations.pin_message(item, actor=request.user)
    return message_out(_message(request, message_id), request.user)


@router.delete("messages/{message_id}/pin/", response=MessageOut)
def message_unpin(request, message_id: int):
    item = message_for(request, message_id)
    if request.user.is_client:
        raise HttpError(403, _("Only staff can pin messages."))
    operations.unpin_message(item, actor=request.user)
    return message_out(_message(request, message_id), request.user)


# Folders ----------------------------------------------------------------


class EntryOut(ItemOut):
    # Folders only: the color's name, "" for none
    color: Color | Literal[""] | None = None
    # Files only
    size: int | None = None
    content_type: str | None = None
    download_url: str | None = None


def entry_out(item):
    entry = item_out(item)
    if item.kind == Kind.FOLDER:
        entry["color"] = item.folder.color
    if item.kind == Kind.FILE:
        version = current_version(item)
        entry |= {
            "size": version.size,
            "content_type": version.content_type,
            "download_url": absolute(
                reverse("api:file_download", kwargs={"file_id": item.pk})
            ),
        }
    return entry


class CrumbOut(Schema):
    id: int
    title: str
    shown_title: str


Ordering = Literal["alphabetical", "reverse", "newest", "oldest"]


class FolderOut(Schema):
    # None for the root
    folder: ItemOut | None
    breadcrumbs: list[CrumbOut]
    # The folder's order, or the project's for the root (folders first)
    ordering: Ordering
    # The folder's color name and label; empty for none and for the root
    color: Color | Literal[""] = ""
    color_name: str = ""
    entries: list[EntryOut]


def folder_out(request, project, folder):
    rows = contents(request.user, project, folder).prefetch_related("upload__versions")
    return {
        "folder": item_out(folder) if folder else None,
        "breadcrumbs": [
            {"id": c.pk, "title": c.title, "shown_title": shown_title(c)}
            for c in breadcrumbs(folder) + ([folder] if folder else [])
        ],
        "ordering": ordering_of(project, folder),
        "color": folder.folder.color if folder else "",
        "color_name": folder.folder.get_color_display() if folder else "",
        "entries": [entry_out(row) for row in rows],
    }


@router.get("projects/{project_id}/files/", response=FolderOut)
def folder_contents(request, project_id: int, folder_id: int | None = None):
    """The root of the project's docs and files, or a folder: folders
    first, then docs and files by title"""
    project = project_for(request, project_id)
    folder = parent_folder(request, project, folder_id)
    return folder_out(request, project, folder)


class OrderingIn(Schema):
    ordering: Ordering


@router.patch("projects/{project_id}/files/", response=FolderOut)
def files_update(request, project_id: int, data: OrderingIn):
    """The order of the project's top level, for everybody; staff only
    (specs/files.md, "Folders")"""
    project = project_for(request, project_id)
    api_staff_only(request, _("Only staff change the order."))
    operations.set_ordering(project, data.ordering, actor=request.user)
    return folder_out(request, project, None)


class FolderPatch(Schema):
    title: str | None = None
    ordering: Ordering | None = None
    color: Color | Literal[""] | None = None


@router.patch("folders/{folder_id}/", response=FolderOut)
def folder_update(request, folder_id: int, data: FolderPatch):
    """Renames a folder or sets its color (who may change it: staff, clients
    what they created) or sets the order of its contents (staff)"""
    item = item_for(request, folder_id, Kind.FOLDER)
    given = data.model_fields_set
    if "ordering" in given and data.ordering is not None:
        api_staff_only(request, _("Only staff change the order."))
    changes = "title" in given or ("color" in given and data.color is not None)
    if changes and not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only change folders you created."))
    if changes:
        operations.update_folder(
            item,
            actor=request.user,
            **(
                {
                    "title": mention_title(
                        item,
                        clean_title(data.title),
                        author=request.user,
                        previous=item.title,
                    )
                }
                if "title" in given
                else {}
            ),
            **({"color": data.color} if data.color is not None else {}),
        )
    if "ordering" in given and data.ordering is not None:
        operations.set_ordering(item, data.ordering, actor=request.user)
    item = item_for(request, folder_id, Kind.FOLDER)
    return folder_out(request, item.project, item)


class FolderIn(Schema):
    title: str
    # Left out: none (folders aren't told apart by default)
    color: Color | Literal[""] = ""
    parent_id: int | None = None
    visible_to_clients: bool = False


@router.post("projects/{project_id}/folders/", response={201: ItemOut})
def folder_create(request, project_id: int, data: FolderIn):
    """Staff only (specs/access.md)"""
    project = project_for(request, project_id)
    folder = parent_folder(request, project, data.parent_id)
    _staff_creates(request, Kind.FOLDER)
    refuse_client_switch(project, data.visible_to_clients)
    # Mentions resolved, labels safe, as other titles (decided 2026-12-13
    # by the user, verification round 29: ``@Bob`` stayed text), for the
    # visibility it gets: in a folder its parent's (found 2026-12-14 in
    # verification round 30)
    title = mention_title(
        new_item(project, visible_in(folder, data.visible_to_clients)),
        clean_title(data.title),
        author=request.user,
    )
    try:
        item = ops.create_folder(
            project=project,
            title=title,
            creator=request.user,
            parent=folder,
            visible=data.visible_to_clients,
            color=data.color,
        )
    except ValueError as exc:
        # The folder trashed meanwhile (``ops.locked_folder()``, a 410), an
        # archived project (a 400)
        raise refusal(exc) from exc
    return Status(201, item_out(item))


class ItemMoveIn(Schema):
    # null: the root
    parent_id: int | None = None
    # Another project: to its top level (specs/lists-across-projects.md)
    project_id: int | None = None
    # Moving there adds or drops people or shows it to clients: say so.
    # The plan's key from the 400 saying what it does (its ``value``):
    # refused when the plan changed since (decided 2026-11-29 by the user,
    # verification round 10, like merging); ``true`` (older CLIs) only
    # gets that 400
    confirm: bool | str = False
    # An internal one into a folder clients see (specs/access.md)
    show_to_clients: bool = Field(
        default=False,
        description="Into a folder clients see: show the internal item, what's"
        " in it and the comments to clients (else 400, saying what it shows).",
    )


@router.post("items/{item_id}/move/", response=ItemOut)
def item_move(request, item_id: int, data: ItemMoveIn):
    """Moves a folder, doc or file into a folder or to the root; the
    visibility follows the new place. Clients only move what they created,
    into folders they see. With ``project_id`` of another project (staff
    only), a top-level list, message, check-in, folder, doc or file moves
    to its top level, with everything in it (a check-in with its
    occurrences and answers); assignees and subscribers who aren't members
    there are dropped and clients there may see it: without ``confirm``
    a 400 saying so, with the plan's key to send as ``confirm``; with
    another key than the plan's now, the same 400 saying it changed
    meanwhile. An internal item into a folder clients see is
    a 400 saying what it shows without ``show_to_clients``."""
    item = item_for(request, item_id)
    if data.project_id is not None and data.project_id != item.project_id:
        return _move_to_project(request, item, data)
    if item.kind not in CONTAINED:
        raise HttpError(400, _("Only folders, docs and files can be moved."))
    if not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only move what you created."))
    folder = parent_folder(request, item.project, data.parent_id)
    if folder is None and not ops.can_move_to_top(request.user):
        raise HttpError(403, ops.top_refused())
    if not data.show_to_clients and (note := shown_items_note([item], folder)):
        raise Refused(
            ask(
                "show_to_clients",
                note,
                _("Send “show_to_clients”: true to move it anyway."),
            )
        )
    try:
        with ops.shown_anyway(confirmed=data.show_to_clients):
            ops.move_item(item, parent=folder, actor=request.user)
    except ValueError as exc:
        raise refusal(exc) from exc
    return item_out(item_for(request, item_id))


# The files page's selection (decided 2026-11-28 by the user, verification
# round 2)


class SelectionIn(Schema):
    ids: list[int] = Field(description="Folders, docs and files of the project.")


class SelectionMoveIn(SelectionIn):
    parent_id: int | None = Field(None, description="The folder; null: the top.")
    show_to_clients: bool = Field(
        default=False,
        description="Into a folder clients see: show the internal ones, what's"
        " in them and the comments to clients (else 400, saying what it shows).",
    )


def _selected(request, project, ids, refused):
    """As the page's selection: what the person sees in the project (else
    404) and may change (else 403), all or nothing"""
    from biwak.items.models import Item

    if not ids:
        raise HttpError(400, _("Nothing selected."))
    items = list(
        Item.objects
        .visible_to(request.user)
        .filter(project=project, kind__in=CONTAINED, pk__in=ids)
        .select_related("parent", "creator")
        .order_by("pk")
    )
    if len(items) != len(set(ids)):
        raise HttpError(404, _("Not found."))
    if not all(ops.can_change(request.user, item) for item in items):
        raise HttpError(403, refused)
    return items


def _selected_out(items):
    """The items as they are now (moved: their visibility; trashed)"""
    from biwak.items.models import Item

    found = Item.objects.select_related("creator").in_bulk([i.pk for i in items])
    return [item_out(found[item.pk]) for item in items]


@router.post("projects/{project_id}/files/move/", response=list[ItemOut])
def files_move(request, project_id: int, data: SelectionMoveIn):
    """Moves several folders, docs and files of the project into a folder
    or to the top, as the files page's selection does; those there
    already stay. All or nothing; internal ones into a folder clients
    see: a 400 saying what it shows without ``show_to_clients``."""
    project = project_for(request, project_id)
    items = _selected(
        request, project, data.ids, _("You can only move what you created.")
    )
    folder = parent_folder(request, project, data.parent_id)
    if folder is None and not ops.can_move_to_top(request.user):
        raise HttpError(403, ops.top_refused())
    if not data.show_to_clients and (note := shown_items_note(items, folder)):
        raise Refused(
            ask(
                "show_to_clients",
                note,
                _("Send “show_to_clients”: true to move them anyway."),
            )
        )
    try:
        with ops.shown_anyway(confirmed=data.show_to_clients):
            operations.move_items(items, parent=folder, actor=request.user)
    except ValueError as exc:
        raise refusal(exc) from exc
    return _selected_out(items)


@router.post("projects/{project_id}/files/trash/", response=list[ItemOut])
def files_trash(request, project_id: int, data: SelectionIn):
    """Moves several folders, docs and files of the project to the trash
    (what's in a folder follows it), as the files page's selection does;
    all or nothing"""
    project = project_for(request, project_id)
    items = _selected(
        request, project, data.ids, _("You can only trash what you created.")
    )
    operations.trash_items(items, actor=request.user)
    return _selected_out(items)


def _move_key(request, item, project, confirm, *, changed=False):
    """The key of the move's plan (``ops.move_key()``), or ``Refused``
    asking to send it as ``confirm`` when it adds or drops somebody and
    ``confirm`` isn't it, saying the plan changed when another key was
    sent (or ``changed``)"""
    notes = [note for note in move_notes(item, project, request.user) if note]
    key = ops.move_key(item, project)
    if changed or (notes and confirm != key):
        if changed or (isinstance(confirm, str) and confirm):
            notes.insert(0, str(ops.PlanChanged()))
        raise Refused(
            ask(
                "confirm",
                " ".join(notes),
                _("Send “confirm”: “%(key)s” to move it anyway.") % {"key": key},
                value=key,
            )
        )
    return key


def _move_to_project(request, item, data):
    if not ops.can_move_to_project(request.user):
        raise HttpError(403, _("Only staff move things to another project."))
    if not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only move what you created."))
    if data.parent_id is not None:
        raise HttpError(400, _("Items move to the top of another project."))
    if item.kind not in ops.MOVABLE or item.parent_id is not None:
        raise HttpError(400, _("Only what's at the top of a project moves there."))
    project = project_for(request, data.project_id)
    if not ops.can_create(request.user, item.kind):
        raise HttpError(403, _("Only staff create these."))
    key = _move_key(request, item, project, data.confirm)
    try:
        ops.move_to_project(item, project=project, actor=request.user, key=key)
    except ops.PlanChanged:
        # Changed after the question above, under the locks: asked again
        # with the new key, like the first time (found 2026-11-29,
        # verification round 11: a plain 400 without it)
        _move_key(request, item, project, data.confirm, changed=True)
        raise
    except ValueError as exc:
        raise refusal(exc) from exc
    return item_out(item_for(request, item.pk))


# Docs -------------------------------------------------------------------


class DocOut(ItemOut):
    content: str
    content_html: str
    checklist_done: int
    checklist_total: int
    # The newest version, the ``base_version`` of the next save
    version_id: int
    # Nobody edits it until staff turn this off (specs/collaboration.md)
    read_only: bool
    ask_to_tell: bool = Field(
        description="You began it as a draft and haven't answered “Tell"
        " people about it?” yet: ``docs/{id}/tell/``."
    )
    reactions: list[ReactionOut]


def doc_out(item, user):
    doc = item.doc
    return item_out(item) | {
        "ask_to_tell": doc.tell_pending and item.creator_id == user.pk,
        "content": doc.content,
        "content_html": html(doc.content, item),
        "checklist_done": doc.checklist_done,
        "checklist_total": doc.checklist_total,
        "version_id": doc.versions.first().pk,
        "read_only": doc.read_only,
        "reactions": reactions_out(item, None, user),
    }


class DocIn(Schema):
    # Becomes the text's first line, a heading before ``content``
    title: str
    content: Text = ""
    parent_id: int | None = None
    visible_to_clients: bool = False
    also: list[int] = []
    notify: Notify = None


@router.post("projects/{project_id}/docs/", response={201: DocOut})
def doc_create(request, project_id: int, data: DocIn):
    """Staff only (specs/access.md)"""
    project = project_for(request, project_id)
    folder = parent_folder(request, project, data.parent_id)
    _staff_creates(request, Kind.DOC)
    refuse_client_switch(project, data.visible_to_clients)
    # The heading of its text, Markdown; cut to the field's length as it
    # becomes the title (``doc_title()``), not refused
    title = resolve_for_new(
        project,
        visible_in(folder, data.visible_to_clients),
        clean_title(data.title),
        author=request.user,
    )
    try:
        item = ops.create_doc(
            project=project,
            title=title,
            content=resolve_for_new(
                project,
                visible_in(folder, data.visible_to_clients),
                data.content,
                author=request.user,
            ),
            creator=request.user,
            parent=folder,
            visible=data.visible_to_clients,
            also=also_people(
                project,
                data.also,
                data.notify,
                visible=visible_in(folder, data.visible_to_clients),
            ),
        )
    except ValueError as exc:
        # The folder trashed meanwhile (``ops.locked_folder()``, a 410), an
        # archived project (a 400)
        raise refusal(exc) from exc
    return Status(201, doc_out(item_for(request, item.pk, Kind.DOC), request.user))


@router.get("docs/{doc_id}/", response=DocOut)
def doc_detail(request, doc_id: int):
    return doc_out(item_for(request, doc_id, Kind.DOC), request.user)


class DocPatch(Schema):
    # Refused alone (400): the title is the first line of ``content``;
    # next to ``content`` it is ignored
    title: str | None = None
    content: Text | None = None
    # Make a version now, even within ten minutes of the last one (with
    # nothing changed since it, it is kept instead of copied)
    new_version: bool = False
    # The ``version_id`` you edited; refused (409) if somebody else saved a
    # newer version since, 400 if it isn't one of the doc's
    base_version: int | None = None
    # Staff only
    read_only: bool | None = None


def _changeable_doc(request, doc_id):
    item = item_for(request, doc_id, Kind.DOC)
    if not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only change docs you created."))
    return item


@router.patch("docs/{doc_id}/", response=DocOut)
def doc_update(request, doc_id: int, data: DocPatch):
    """Saves the fields given, with the version rules of the web
    interface: one version per 10 minutes, whoever saves (a save within
    10 minutes of the newest version's start updates it), and a version
    of its own with ``new_version`` (with nothing changed since the
    newest one, that one is kept instead). The content is applied as an edit of
    the text as it was last saved, so what people type in the doc meanwhile
    stays, and it shows up in their editors (specs/collaboration.md). 409
    when ``base_version`` was overtaken by somebody else's save and for
    read-only docs. Clients only change docs they created (403);
    ``read_only`` is for staff."""
    item = _changeable_doc(request, doc_id)
    given = data.model_fields_set
    read_only = data.read_only if "read_only" in given else None
    if read_only is not None and request.user.is_client:
        raise HttpError(403, _("Only staff make docs read-only."))
    changes = {}
    if "title" in given and "content" not in given:
        raise HttpError(400, _("The title is the text's first line."))
    if "content" in given:
        changes["content"] = resolve_mentions(
            item,
            given_text(data, "content"),
            author=request.user,
            previous=item.doc.content,
        )
    if read_only is False:
        operations.set_read_only(item, read_only=False, actor=request.user)
    if changes or data.new_version:
        try:
            operations.update_doc(
                item,
                actor=request.user,
                new_version=data.new_version,
                base_version=data.base_version,
                **changes,
            )
        except operations.DocReadOnly as exc:
            raise HttpError(409, _("The doc is read-only.")) from exc
        except operations.UnknownBase as exc:
            raise HttpError(
                400, _("base_version isn't a version of this doc.")
            ) from exc
        except operations.DocConflict as exc:
            raise HttpError(
                409,
                _("%(name)s saved a newer version.")
                % {"name": exc.author.get_short_name()},
            ) from exc
    if read_only:
        operations.set_read_only(item, read_only=True, actor=request.user)
    return doc_out(item_for(request, doc_id, Kind.DOC), request.user)


class DocVersionOut(Schema):
    id: int
    title: str
    shown_title: str
    created_by: PersonOut
    created_at: dt.datetime
    is_current: bool


class DocVersionDetailOut(DocVersionOut):
    content: str
    content_html: str


def _staff_only(request):
    """Older versions can hold what was meant to be internal, also of docs
    clients see now (like the history): staff only"""
    api_staff_only(request, _("Only staff see the versions."))


def version_out(version, item, *, is_current):
    return {
        "id": version.pk,
        "title": version.title,
        "shown_title": shown_title(item, version.title),
        "created_by": person_out(version.created_by),
        "created_at": version.created_at,
        "is_current": is_current,
    }


@router.get("docs/{doc_id}/versions/", response=list[DocVersionOut])
def doc_versions(request, doc_id: int):
    """Newest first, staff only"""
    item = item_for(request, doc_id, Kind.DOC)
    _staff_only(request)
    versions = list(item.doc.versions.select_related("created_by"))
    return [version_out(v, item, is_current=v.pk == versions[0].pk) for v in versions]


@router.get("docs/{doc_id}/versions/{version_id}/", response=DocVersionDetailOut)
def doc_version(request, doc_id: int, version_id: int):
    item = item_for(request, doc_id, Kind.DOC)
    _staff_only(request)
    version = get_object_or_404(
        item.doc.versions.select_related("created_by"), pk=version_id
    )
    _before, is_latest = queries.neighbours(item.doc.versions, version)
    return version_out(version, item, is_current=is_latest) | {
        "content": version.content,
        "content_html": html(version.content, item),
    }


@router.post("docs/{doc_id}/versions/{version_id}/restore/", response=DocOut)
def doc_version_restore(request, doc_id: int, version_id: int):
    """Saves the old content as a new version; the current one is a 400"""
    item = item_for(request, doc_id, Kind.DOC)
    _staff_only(request)
    version = get_object_or_404(item.doc.versions, pk=version_id)
    try:
        operations.restore_doc_version(item, version, actor=request.user)
    except operations.DocReadOnly as exc:
        raise HttpError(409, _("The doc is read-only.")) from exc
    except operations.CurrentVersion as exc:
        raise HttpError(400, _("That's the doc's current version.")) from exc
    return doc_out(item_for(request, doc_id, Kind.DOC), request.user)


class TellIn(Schema):
    also: list[int] = Field(
        [],
        description="Members to tell besides those told anyway (subscribers"
        " of its folder, people notified of everything); none: “No one else”.",
    )
    note: Annotated[str, StringConstraints(max_length=NOTE_LENGTH)] = Field(
        "", description="One line sent with it."
    )


class ToldOut(DocOut):
    left_out: list[PersonOut] = Field(
        description="Not told: they can't see the doc anymore (its folder"
        " was hidden, they left)."
    )


@router.post("docs/{doc_id}/tell/", response=ToldOut)
def doc_tell(request, doc_id: int, data: TellIn):
    """Answers “Tell people about it?”, asked once of the creator of a doc
    begun as a draft (specs/files.md): those who want to hear are told,
    and ``also``; ``left_out`` names those who can't see it anymore. What
    was typed is saved first; a draft still empty is a 400, an answered
    question a 409 (decided 2026-11-28 by the user, verification round 2),
    also when it was answered meanwhile (verification round 9)."""
    item = item_for(request, doc_id, Kind.DOC, drafts=True)
    if item.creator_id != request.user.pk:
        raise HttpError(403, _("Only the doc's creator is asked."))
    # Without waiting: busy, the typing stays pending, and telling waits
    # for the project as any change (a draft's typing may be what makes it
    # a doc: busy too)
    if operations.save_live(item.pk, wait=False) is None and item.is_draft:
        raise Busy
    item.refresh_from_db()
    if item.is_draft:
        raise HttpError(400, _("The doc is still empty."))
    if not item.doc.tell_pending:
        raise HttpError(409, _("This was answered already."))
    told = operations.default_told(item, request.user)
    also = [
        person
        for person in also_people(
            item.project, data.also, visible=item.is_client_visible
        )
        if person not in told
    ]
    left_out = operations.tell(item, actor=request.user, also=also, note=data.note)
    if left_out is None:
        # Answered meanwhile (the page, or an hour without an answer)
        raise HttpError(409, _("This was answered already."))
    return doc_out(item_for(request, doc_id, Kind.DOC), request.user) | {
        "left_out": [person_out(person) for person in left_out]
    }


# Files ------------------------------------------------------------------


class FileVersionOut(Schema):
    id: int
    name: str
    size: int
    content_type: str
    uploaded_by: PersonOut
    uploaded_at: dt.datetime
    is_current: bool
    download_url: str


class FileOut(ItemOut):
    description: str
    description_html: str
    checklist_done: int
    checklist_total: int
    # The current version
    name: str
    size: int
    content_type: str
    download_url: str
    # Newest first; clients get the current version only, older ones are
    # for staff
    versions: list[FileVersionOut]
    reactions: list[ReactionOut]


def _version_out(item, version, *, current):
    if version.pk == current:
        url = reverse("api:file_download", kwargs={"file_id": item.pk})
    else:
        url = reverse(
            "api:file_version_download",
            kwargs={"file_id": item.pk, "version_id": version.pk},
        )
    return {
        "id": version.pk,
        "name": version.name,
        "size": version.size,
        "content_type": version.content_type,
        "uploaded_by": person_out(version.uploaded_by),
        "uploaded_at": version.uploaded_at,
        "is_current": version.pk == current,
        "download_url": absolute(url),
    }


def file_out(item, user):
    upload = item.upload
    versions = list(upload.versions.select_related("uploaded_by"))
    current = versions[0]
    if user.is_client:
        versions = versions[:1]
    return item_out(item) | {
        "description": upload.description,
        "description_html": html(upload.description, item),
        "checklist_done": upload.checklist_done,
        "checklist_total": upload.checklist_total,
        "name": current.name,
        "size": current.size,
        "content_type": current.content_type,
        "download_url": absolute(
            reverse("api:file_download", kwargs={"file_id": item.pk})
        ),
        "versions": [_version_out(item, v, current=current.pk) for v in versions],
        "reactions": reactions_out(item, None, user),
    }


class FileIn(Schema):
    description: Text = ""
    parent_id: int | None = None
    visible_to_clients: bool = False
    # IDs of members to tell besides those told by default, separated by
    # commas; ``notify`` is what older CLIs send
    also: str = ""
    notify: str = ""


@router.post("projects/{project_id}/files/", response={201: FileOut})
def file_create(request, project_id: int, file: File[UploadedFile], data: Form[FileIn]):
    """Uploads a file (multipart, field ``file``, at most 100 MB) into the
    root or a folder; its title is the file's name. Staff only
    (specs/access.md)."""
    project = project_for(request, project_id)
    folder = parent_folder(request, project, data.parent_id)
    _staff_creates(request, Kind.FILE)
    refuse_client_switch(project, data.visible_to_clients)
    refuse_empty(file)
    try:
        item = ops.create_upload(
            project=project,
            file=file,
            description=resolve_for_new(
                project,
                visible_in(folder, data.visible_to_clients),
                data.description,
                author=request.user,
            ),
            creator=request.user,
            parent=folder,
            visible=data.visible_to_clients,
            also=also_people(
                project,
                ids_from_form(data.also),
                ids_from_form(data.notify),
                visible=visible_in(folder, data.visible_to_clients),
            ),
        )
    except attachments.UploadError as exc:
        raise HttpError(413, str(exc)) from exc
    except ValueError as exc:
        # Gone (a 410), an archived project (a 400)
        raise refusal(exc) from exc
    return Status(201, file_out(item_for(request, item.pk, Kind.FILE), request.user))


@router.get("files/{file_id}/", response=FileOut)
def file_detail(request, file_id: int):
    return file_out(item_for(request, file_id, Kind.FILE), request.user)


class FilePatch(Schema):
    title: str | None = None
    description: Text | None = None


@router.patch("files/{file_id}/", response=FileOut)
def file_update(request, file_id: int, data: FilePatch):
    """Renames the file or changes its description; clients only their
    own files"""
    item = item_for(request, file_id, Kind.FILE)
    if not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only change files you uploaded."))
    given = data.model_fields_set
    changes = {}
    if "title" in given:
        changes["title"] = mention_title(
            item, clean_title(data.title), author=request.user, previous=item.title
        )
    if "description" in given:
        changes["description"] = resolve_mentions(
            item,
            given_text(data, "description"),
            author=request.user,
            previous=item.upload.description,
        )
    operations.update_upload(item, actor=request.user, **changes)
    return file_out(item_for(request, file_id, Kind.FILE), request.user)


@router.post("files/{file_id}/versions/", response={201: FileOut})
def file_replace(request, file_id: int, file: File[UploadedFile]):
    """A new version: the URL, the comments and the earlier versions stay"""
    item = item_for(request, file_id, Kind.FILE)
    if not ops.can_change(request.user, item):
        raise HttpError(403, _("You can only change files you uploaded."))
    refuse_empty(file)
    try:
        operations.replace_upload(item, file, actor=request.user)
    except attachments.UploadError as exc:
        raise HttpError(413, str(exc)) from exc
    except ops.Gone as exc:
        raise refusal(exc) from exc
    return Status(201, file_out(item_for(request, file_id, Kind.FILE), request.user))


@router.get("files/{file_id}/versions/", response=list[FileVersionOut])
def file_versions(request, file_id: int):
    """Newest first, staff only"""
    item = item_for(request, file_id, Kind.FILE)
    _staff_only(request)
    versions = list(item.upload.versions.select_related("uploaded_by"))
    return [_version_out(item, v, current=versions[0].pk) for v in versions]


@router.get("files/{file_id}/download/", url_name="file_download")
def file_download(request, file_id: int):
    """The current version: the file, or a redirect to a presigned URL
    valid 5 minutes with a bucket"""
    item = item_for(request, file_id, Kind.FILE)
    return attachments.serve(version_for(request, item))


@router.get(
    "files/{file_id}/versions/{version_id}/download/",
    url_name="file_version_download",
)
def file_version_download(request, file_id: int, version_id: int):
    item = item_for(request, file_id, Kind.FILE)
    return attachments.serve(version_for(request, item, version_id, deny=_staff_only))
