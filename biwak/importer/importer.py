"""Importing a Basecamp 4 account, project by project (specs/import-basecamp.md)

Everything is written by the operations of the apps (``biwak.items``,
``biwak.files``, ``biwak.checkins``, ``biwak.projects``), inside
``importing()``, which keeps the events from telling anybody and gives them
the original time. Afterwards the original timestamps are set on what the
operations wrote. ``ImportedObject`` remembers Basecamp's IDs, so a second
run updates what exists.

A dry run reads everything (the API is only read) and writes nothing: it
counts per kind, lists the people who would be created and the problems.
"""

import copy
import datetime as dt
import json
import re
import time
from collections import Counter, UserDict, defaultdict
from collections.abc import Callable
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Max, Q
from django.utils import timezone, translation

from biwak import schedules
from biwak.accounts import operations as account_ops
from biwak.accounts.languages import language_for
from biwak.accounts.models import User
from biwak.activity import mentions
from biwak.activity.models import Action, Event, Subscription, Unsubscription
from biwak.activity.notify import people_who_see
from biwak.activity.operations import importing, not_importing, subscribe
from biwak.bookmarks import operations as bookmark_ops
from biwak.checkins import operations as checkin_ops
from biwak.checkins.models import Answer
from biwak.files import attachments, models as file_models, operations as file_ops
from biwak.files.models import Attachment, new_key
from biwak.files.titles import with_heading
from biwak.forwarding.models import ForwardedMail
from biwak.forwarding.operations import forwarded_line
from biwak.images import TooLarge
from biwak.importer import client as api
from biwak.importer.convert import (
    MENTION,
    Resolver,
    plain_to_markdown,
    to_markdown,
)
from biwak.importer.images import looks_generated
from biwak.importer.models import MERGED_FROM, ImportedObject
from biwak.items import operations as ops
from biwak.items.models import (
    Comment,
    Group,
    Item,
    Kind,
    MessageCategory,
    Status,
    Todo,
    TodoList,
)
from biwak.organizations import activation, operations as org_ops
from biwak.organizations.models import Kind as OrgKind, Organization, normalize_name
from biwak.projects import locks, operations as project_ops
from biwak.projects.locks import lock_projects_of
from biwak.projects.models import Project


PERSON, PROJECT, ATTACHMENT = "Person", "Project", "Attachment"
# The internal twins of visible containers' lists and folders, and of
# their groups: "<type>::Internal", "<type>::Internal::<project pk>" for
# one in another project (``Importer._twin()``)
# How often a recording's locks are taken again when what it writes in
# moved meanwhile to a project somebody holds (``_lock_again()``)
LOCK_TRIES = 5
INTERNAL = "::Internal"
COMPANY = "Company"
GROUP, COLUMN = "Todolist::Group", "Kanban::Column"
# The types whose updates rename their internal twins (``_rename_twin()``),
# by the twins' type: their projects are locked first too
TWINNED = {
    "Todolist": "Todolist",
    "Kanban::Board": "Todolist",
    "Vault": "Vault",
    GROUP: GROUP,
    COLUMN: COLUMN,
}
# Project templates and the to-do list library's bucket (specs/templates.md)
TEMPLATE = "Template"
# The library's name, whatever Basecamp names its bucket: one library
# (decided 2026-11-22, specs/templates.md)
LIBRARY_NAME = "To-do list library"

# Our names for what the counts and problems talk about
KINDS = {
    "Project": "projects",
    "Template": "templates",
    "Person": "people",
    "Todolist": "lists",
    "Todolist::Group": "groups",
    "Todo": "to-dos",
    "Kanban::Board": "card tables",
    "Kanban::Column": "columns",
    "Kanban::Card": "cards",
    "Message": "messages",
    "Inbox::Forward": "email forwards",
    "Inbox::Reply": "replies to email forwards",
    "Vault": "folders",
    "Vault::Internal": "internal folders",
    "Todolist::Internal": "internal lists",
    "Document": "docs",
    "Upload": "files",
    "Question": "check-in questions",
    "Question::Answer": "check-in answers",
    "Comment": "comments",
    "Attachment": "attachments",
}

# What isn't imported when archived (the recordings' ``status`` filter works
# on the recordings of the project)
# Not "Question": /projects/recordings.json refuses it (400, checked
# 2026-11-22), so archived check-in questions aren't listed
ARCHIVED_SKIPPED = {
    "Message": "message",
    "Document": "doc",
    "Upload": "file",
}

# What is trashed in Biwak when trashed in Basecamp (decided 2026-11-28):
# the types the recordings' listing takes (not "Question", "Inbox::Forward";
# groups are "Todolist" there, but mapped as ``GROUP``), less comments, which
# Biwak can't trash
TRASHED = {
    "Todolist": "list",
    "Todo": "to-do",
    "Kanban::Card": "card",
    "Message": "message",
    "Vault": "folder",
    "Document": "doc",
    "Upload": "file",
    "Question::Answer": "check-in answer",
}

# What is trashed in Biwak when missing from its listing, read completely
# (decided 2026-11-28 by the user): the recordings' listing refuses their
# types, and Basecamp's listings leave trashed recordings out
MISSING = {
    "Question": "check-in question",
    "Inbox::Forward": "email forward",
    GROUP: "group",
    COLUMN: "column",
}
# What a missing group or column holds
GROUPED = {GROUP: "Todo", COLUMN: "Kanban::Card"}
# The tools whose listings these are
MISSING_TOOLS = {"questionnaire": "Question", "inbox": "Inbox::Forward"}

# Mappings whose object is made again when it was deleted in Biwak: not
# recordings (people, companies) and files in texts, which a text changed
# in Basecamp needs. Everything else deleted in Biwak isn't imported again
# (decided 2026-11-28).
REMADE = {PERSON, COMPANY, ATTACHMENT}

# Basecamp's weekdays, 0 is Sunday
WEEKDAYS = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"]

# The kinds of ``/people.json`` entries that are the account's people
ACCOUNT_PEOPLE = {"User", "Client"}

# Basecamp projects never imported, whoever asks (decided 2026-11-22 by
# the user)
EXCLUDED = {24268932}

# Email forwards: messages in this category, created when missing (decided
# 2026-11-23 by the user)
FORWARDS_CATEGORY = ("Email forwards", "\N{INCOMING ENVELOPE}")

# Basecamp's sample people (its demo project's, example.com): never imported
SAMPLE = "DummyUser"


# Basecamp's colors of card table columns (bc3-api, "Change color of a
# column") and the nearest of the palette (specs/import-basecamp.md,
# decided 2026-11-23 by the user); white, none and unknown ones: no color.
# Yellow is the clients' amber's, which the palette leaves out.
BASECAMP_COLORS = {
    "red": "ember",
    "orange": "ember",
    "yellow": "moss",
    "green": "forest",
    "blue": "lake",
    "aqua": "glacier",
    "purple": "heather",
    "gray": "slate",
    "pink": "alpenglow",
    "brown": "bark",
}


def group_color(basecamp_color):
    """The palette name for a column's color, "" for none"""
    return BASECAMP_COLORS.get(basecamp_color or "", "")


class ImportRefused(Exception):
    """Something that must not be imported turned up; nothing more is
    written"""


# A comment without text in Basecamp: Biwak's can't be blank (decided
# 2026-11-29 by the user, found in an import; stored, like "(internal)")
EMPTY_COMMENT = "(empty comment)"


class Report:
    """What a run did (or, in a dry run, would do)"""

    def __init__(self, *, dry_run):
        self.dry_run = dry_run
        self.counts = defaultdict(Counter)
        self.people = []  # the people created (or to create)
        # Inactive people who turn up in a project but aren't among the
        # account's people anymore: marked as having left (or, dry, to mark)
        self.left = []
        # Those marked so who are among the account's people again: cleared
        self.back = []
        self.images = []  # the people whose profile image was imported
        self.generated = []  # those whose image Basecamp generated: skipped
        self.problems = []
        self.archived = []  # archived recordings which aren't imported
        self.archived_projects = []  # archived in Basecamp after the import
        # Trashed in Basecamp since an earlier run: trashed (dry: to trash)
        self.trashed = []
        # Restored in Basecamp after an earlier run trashed them: restored
        # (dry: to restore)
        self.restored = []
        # Imported comments missing from their recording's comments in
        # Basecamp (trashed there): only listed (decided 2026-11-28)
        self.comments_trashed = []
        # Internal items inside containers visible to clients, which go
        # into internal containers of their own
        self.internal = []
        # Messages, docs and files staff made internal in Biwak which get
        # Basecamp's switch: clients see them again (dry: would), with the
        # number of comments written in Biwak (``Importer._shown_again()``)
        self.shown_again = []
        # The to-dos somebody deactivated in Biwak isn't assigned to though
        # Basecamp has them, with who took over and stays; and how many
        # items they aren't subscribed to, by person (a dry run doesn't ask
        # Basecamp for the subscribers)
        self.deactivated = []
        self.not_subscribed = Counter()
        # Files over the upload limit: not imported, listed with where they
        # would have gone and their link in Basecamp
        self.too_large = []
        # Several tools of a kind, merged: "project, kind: titles"
        self.several = []
        # Tools switched off in Basecamp, not imported, with what's in them
        self.switched_off = []
        # Repeating to-dos imported before their schedules were, unchanged
        # since: the schedule added (or, dry, to add)
        self.schedules = []
        # Basecamp's next to-dos of ones completed in both, mapped to
        # Biwak's next ones (dry: to map), "list "…": title"
        self.matched = []
        # Titles longer than Biwak's columns: cut (``fit()``)
        self.cut = []
        # Folders Biwak moved into one Basecamp moved into them: moved out
        # again first (``Importer._unnest()``), "project: "…" out of "…""
        self.unnested = []
        # Files "downloaded", "cached" (from the cache), "not redirected"
        # (not cacheable): the client's counts
        self.files = Counter()
        # JSON answers "cached" (from the cache): the client's counts
        self.answers = Counter()

    def as_text(self):
        lines = ["Dry run, nothing was written." if self.dry_run else "Imported."]
        for label in KINDS.values():
            if counts := self.counts.get(label):
                line = (
                    f"  {label}: {counts['created']} new, {counts['updated']} updated"
                )
                if counts["unchanged"]:
                    line += f", {counts['unchanged']} unchanged"
                if counts["deleted"]:
                    line += f", {counts['deleted']} deleted in Biwak"
                lines.append(line)
        if self.files["downloaded"] or self.files["cached"]:
            line = (
                f"  Files: {self.files['downloaded']} downloaded,"
                f" {self.files['cached']} from the cache"
            )
            if self.files["not redirected"]:
                line += (
                    f" ({self.files['not redirected']} answered without a"
                    " redirect, not cached)"
                )
            lines.append(line)
        if self.answers["cached"]:
            lines.append(f"  Basecamp answers: {self.answers['cached']} from the cache")
        limit = file_models.MAX_SIZE // 2**20
        sections = [
            (
                "People to create:" if self.dry_run else "People created inactive:",
                self.people,
            ),
            ("People who left Basecamp:", self.left),
            ("Back in Basecamp:", self.back),
            ("Profile images imported:", self.images),
            ("Profile images skipped, generated by Basecamp:", self.generated),
            ("Internal inside containers visible to clients, moved:", self.internal),
            (
                "Made internal in Biwak, to show to clients again:"
                if self.dry_run
                else "Made internal in Biwak, visible to clients again:",
                self.shown_again,
            ),
            (
                "Deactivated in Biwak, not assigned or subscribed:",
                self.deactivated
                + [
                    f"{name}: not subscribed to {_amount(count, 'item', 'items')}"
                    for name, count in sorted(self.not_subscribed.items())
                ],
            ),
            (
                f"Too large to import (at most {limit} MB), put them elsewhere:",
                self.too_large,
            ),
            ("Several tools of a kind, merged:", self.several),
            ("Titles too long for Biwak, cut:", self.cut),
            (
                "Folders nested the other way in Basecamp, moved out again:",
                self.unnested,
            ),
            (
                (
                    "Switched off in Basecamp, not imported (--include-disabled"
                    " imports them):"
                ),
                self.switched_off,
            ),
            (
                "To match to Biwak's next to-do:"
                if self.dry_run
                else "Matched to Biwak's next to-do:",
                self.matched,
            ),
            (
                "Schedules to add to to-dos imported before:"
                if self.dry_run
                else "Schedules added to to-dos imported before:",
                self.schedules,
            ),
            (
                "Trashed in Basecamp, to trash here:"
                if self.dry_run
                else "Trashed in Basecamp, trashed here:",
                self.trashed,
            ),
            (
                "Restored in Basecamp, to restore here:"
                if self.dry_run
                else "Restored in Basecamp, restored here:",
                self.restored,
            ),
            ("Comments trashed in Basecamp, kept here:", self.comments_trashed),
            ("Archived in Basecamp, skipped:", self.archived),
            (
                "Projects to archive in Basecamp:"
                if self.dry_run
                else "Projects archived in Basecamp:",
                self.archived_projects,
            ),
            ("Problems:", self.problems),
        ]
        for heading, entries in sections:
            if entries:
                lines.append(heading)
                lines += [f"  {entry}" for entry in entries]
        return "\n".join(lines)


# Biwak's columns for titles (decided 2026-11-29 by the user, verification
# round 7: longer ones aborted the run)
ITEM_TITLE = Item._meta.get_field("title").max_length
GROUP_TITLE = Group._meta.get_field("title").max_length
INTERNAL_SUFFIX = " (internal)"
# What the report calls the recordings whose titles are cut (``fit()``)
TITLED = {
    "Todolist": "list",
    "Todo": "to-do",
    "Kanban::Board": "card table",
    "Kanban::Card": "card",
    GROUP: "group",
    COLUMN: "column",
    "Message": "message",
    "Inbox::Forward": "email forward",
    "Vault": "folder",
    "Document": "doc",
    "Question": "check-in question",
}


def file_entry(element, entries):
    """The entry of the recording's ``*_attachments`` of a ``bc-attachment``
    element in its text: by its ``sgid``, else its file name; or None"""
    sgid = element.get("sgid")
    return next(
        (e for e in entries if e.get("sgid") and e["sgid"] == sgid), None
    ) or next(
        (
            e
            for e in entries
            if e.get("filename") and e["filename"] == element.get("filename")
        ),
        None,
    )


def title_of(rec):
    """A recording's title as Basecamp has it (a message's subject)"""
    return rec.get("subject") or rec.get("title") or ""


def fit(title, limit=ITEM_TITLE):
    """``title`` cut to at most ``limit`` characters, at a word boundary,
    with "…" (decided 2026-11-29 by the user, verification round 7: a
    longer one aborted the run)"""
    if len(title) <= limit:
        return title
    cut = title[: limit - 1]
    if not title[limit - 1].isspace() and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "\N{HORIZONTAL ELLIPSIS}"


def twin_title(title):
    """The title of an "(internal)" twin, fitting"""
    return fit(title, ITEM_TITLE - len(INTERNAL_SUFFIX)) + INTERNAL_SUFFIX


MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")
MARKDOWN_START = re.compile(r"^(\d+)([.)])|^([-+=])")


def with_full_title(title, text):
    """``text`` with the full ``title`` as its first paragraph, as plain
    text, when ``fit()`` cuts it: nothing of it is lost (decided 2026-11-29
    by the user, verification round 7). Built from Basecamp's text, so a
    later run doesn't add it twice."""
    if len(title) <= ITEM_TITLE:
        return text
    plain = MARKDOWN_START.sub(
        lambda m: f"{m[1]}\\{m[2]}" if m[1] else f"\\{m[3]}",
        MARKDOWN_SPECIAL.sub(r"\\\1", " ".join(title.split())),
    )
    return f"{plain}\n\n{text}".strip()


def parse_time(value):
    return dt.datetime.fromisoformat(value) if value else None


def comment_count(rec):
    """Recordings say ``comments_count``, cards ``comment_count``, email
    forwards ``replies_count`` (their replies are the comments)"""
    count = rec.get(
        "comments_count", rec.get("comment_count", rec.get("replies_count"))
    )
    return int(count) if count is not None else None


PROGRESS_EVERY = 25  # items between progress lines
TOOL_NAMES = {
    "todoset": "To-dos",
    "kanban_board": "Card table",
    "message_board": "Message board",
    "vault": "Docs & files",
    "questionnaire": "Check-ins",
    "inbox": "Email forwards",
}
# Where a tool is, for what's in it
TOOL_PATHS = {
    "todoset": "/todosets",
    "kanban_board": "/card_tables",
    "message_board": "/message_boards",
    "vault": "/vaults",
    "questionnaire": "/questionnaires",
    "inbox": "/inboxes",
}


def _amount(count, one, many):
    return f"{count} {one if count == 1 else many}"


def tool_contents(name, rec):
    """What's in a tool, from its own record ("2 lists, 5 to-dos"), empty
    when there's nothing"""
    match name:
        case "todoset":
            # "completed/all" to-dos
            total = int((rec.get("completed_ratio") or "0/0").partition("/")[2] or 0)
            amounts = [
                (rec.get("todolists_count") or 0, "list", "lists"),
                (total, "to-do", "to-dos"),
            ]
        case "kanban_board":
            cards = sum(
                column.get("cards_count") or 0 for column in rec.get("lists") or []
            )
            amounts = [(cards, "card", "cards")]
        case "message_board":
            amounts = [(rec.get("messages_count") or 0, "message", "messages")]
        case "vault":
            amounts = [
                (rec.get("vaults_count") or 0, "folder", "folders"),
                (rec.get("documents_count") or 0, "doc", "docs"),
                (rec.get("uploads_count") or 0, "file", "files"),
            ]
        case "questionnaire":
            amounts = [
                (rec.get("questions_count") or 0, "question", "questions"),
            ]
        case "inbox":
            amounts = [(rec.get("forwards_count") or 0, "forward", "forwards")]
    return ", ".join(_amount(*amount) for amount in amounts if amount[0])


# Not looked up yet (``Importer._mappings``)
UNKNOWN = object()
# A text's file over the limit once downloaded (``Importer._store_files()``)
TOO_LARGE = object()


class _Cache(UserDict):
    """One of the run's caches (the mappings, the "(internal)" twins),
    noting the keys written while a transaction of
    ``Importer._locked()`` is open (``written``): rolled back, they're read
    again (``Importer._rolled_back()``; found 2026-12-04 among verification
    round 15's risks: a group's twin made in a to-do's transaction begun
    again stayed in the mappings, and the retry stopped the run)"""

    written = None

    def __setitem__(self, key, value):
        if self.written is not None:
            self.written.add(key)
        super().__setitem__(key, value)

    def __delitem__(self, key):
        if self.written is not None:
            self.written.add(key)
        super().__delitem__(key)

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]

    def __ior__(self, other):
        for key, value in other.items():
            self[key] = value
        return self


# Where Basecamp has a top-level doc, file or folder (``_place_noted()``),
# in whichever Docs & Files of the project: several are merged here
TOP = 0


@dataclass(frozen=True)
class _Folder:
    """Where the docs, files and folders being imported are in Basecamp:
    ``place`` its folder's ID (``TOP``: the top level), ``item`` that folder
    in Biwak and ``visible`` whether clients see it there after this run;
    ``internal`` makes the "(internal)" twin of its top-level folder
    (``_internal_folder()``); ``container`` is the (type, ID) of what this
    run may make visible with what's inside: that top-level folder, or the
    subfolder made visible on its own (``_made_visible``)"""

    place: int = TOP
    item: Item | None = None
    visible: bool = False
    internal: Callable | None = None
    container: tuple | None = None

    @property
    def nested(self):
        return self.place != TOP

    @property
    def original(self):
        """The (type, ID) of the top-level folder whose twin ``internal`` is"""
        return ("Vault", self.internal.container["id"]) if self.nested else None

    def holds(self, item, parent):
        """Whether the item is where Basecamp has it: in ``parent``, this
        folder or its twin (None: not in Biwak yet), or at the top"""
        if parent is None:
            return not self.nested and item.parent_id is None
        return item.parent_id == parent.pk


class _MergedMeanwhile(Exception):
    """The project imported into was merged into another one meanwhile:
    its transaction begun again with that one's lock
    (``Importer._follow_merge()``)"""


class _ListMergedMeanwhile(Exception):
    """A list (card table, "(internal)" twin) the recording is written in
    was merged in Biwak into another one meanwhile: its transaction begun
    again in that one (``Importer._follow_lists()``)"""


class _TwinShownMeanwhile(Exception):
    """The "(internal)" twin an internal to-do goes into was merged in Biwak
    meanwhile into a list clients see: the to-do is imported again, into
    that list's new twin (``Importer._todo()``)"""


class _ListVisibilityMeanwhile(Exception):
    """The list a to-do is read in was merged in Biwak meanwhile into one of
    the other visibility: the to-do is imported again, deciding again
    whether it goes into the "(internal)" twin (``Importer._todo()``)"""


class _TwinGroup:
    """The twin of the group ``group`` (Basecamp's ``key``) in the
    "(internal)" twin a to-do goes into, found or made under the to-do's
    lock, in its transaction, in the twin as it is then (found 2026-12-04
    in verification round 15: made before in a twin merged meanwhile,
    "The group belongs to another list." stopped the run;
    ``Importer._group_in()``)"""

    def __init__(self, group, key):
        self.group, self.key = group, key


class _FileGoneMeanwhile(Exception):
    """The row of a file imported before, which a text being converted
    uses, was deleted meanwhile (``ops.delete_unused()``): its transaction
    begun again with the file downloaded again (``Importer._write()``)"""

    def __init__(self, bc_id, pk):
        super().__init__(bc_id, pk)
        self.bc_id, self.pk = bc_id, pk


def _list_mapping(bc_type):
    """Whether mappings of the type point at lists (``list_merged()`` moves
    them): lists, card tables and their "(internal)" twins"""
    return bc_type in {"Todolist", "Kanban::Board"} or (
        bc_type.startswith("Todolist::Internal")
    )


class Importer(Resolver):
    def __init__(
        self,
        client,
        *,
        actor,
        dry_run=False,
        since=None,
        full=False,
        include_disabled=False,
        archive=False,
        progress=None,
        clock=time.monotonic,
    ):
        """``actor``: the Biwak person running the import (staff), who
        creates the projects and owns the bookmarks; ``archive``: archive
        each project in Basecamp once it was imported; ``full``: read
        recordings unchanged since the last run too; ``include_disabled``:
        import tools switched off in Basecamp; ``progress``: called with a
        line of text while importing (the command prints them)"""
        self.client = client
        self._progress = progress
        self._clock = clock
        self._started = None
        self._items = 0
        self._project_name = ""
        self.actor = actor
        self.dry = dry_run
        self.since = since
        self.full = full
        self.include_disabled = include_disabled
        self.archive = archive
        # (Basecamp type, ID) of the recordings unchanged since the last run,
        # and of those created in this one
        self._skipped = set()
        self._created = set()
        self._created_items = set()  # their Biwak items' IDs
        # A dry run's matches of ``_match_next()``: (type, ID) to the item
        self._dry_matches = {}
        # The IDs of the to-dos a dry run named as going into a twin with
        # their group (``_group_moved()``), named once
        self._dry_moved = set()
        # The IDs of Biwak's next to-dos matched to Basecamp's (in this run
        # or before, ``done["matched"]``): Biwak's own items
        self._matched_items = set()
        # (Basecamp type, ID) of those deleted in Biwak: nothing in them is
        # imported either
        self._gone = set()
        self.report = Report(dry_run=dry_run)
        self.report.files = client.file_counts
        self.report.answers = client.answer_counts
        self._users = {}  # Basecamp person ID: User, or None
        # (Basecamp type, ID): ``ImportedObject``, None when not imported
        # (``_preload()``); for one project at a time, people's for the run
        self._mappings = _Cache()
        # ({ID: User}, {address in upper case: User}), read once (``_people()``)
        self._everybody = None
        self._persons = {}  # Basecamp person ID: the person's record
        # The IDs of the account's people (``/people.json``), read once
        self._account_people = None
        self._own_company_ids = set()
        # The Basecamp IDs of companies with clients among the account's
        # people: client organizations ("clients win")
        self._client_company_ids = set()
        # The kind of each organization the run creates (a dry run: would)
        # for a company, by its Basecamp ID or else its name
        self._new_organizations = {}
        # Basecamp person IDs already compared with the account's people
        self._looked_at = set()
        self._today = timezone.localdate()
        self._people_by_sgid = {}
        self._imaged = set()  # Basecamp person IDs whose image was looked at
        # While converting a text: its project, author and file entries
        self._text = None
        # The list or card table being imported, and the internal lists made
        # for them in this run
        self._container = None
        self._container_is_board = False
        self._container_project = None
        self._internal_lists = _Cache()
        # Item ID of a list: the keys of the mappings it was read through,
        # read again under the locks of what's written in it
        # (``_follow_lists()``); and the key's list
        self._list_keys = defaultdict(set)
        self._list_of_key = {}
        # The list the to-do being written is read in (``_reading()``),
        # followed with what it's written in; and the visibility of a list
        # of the current list or card table merged meanwhile into one of
        # the other visibility, by the item ID it has now, which its to-dos
        # take (``_todo()``)
        self._reading_in = self._reading_visible = None
        self._visible_meanwhile = {}
        # The twins made again after staff deleted them (``_twin()``), item
        # ID: when (noted on their mappings): their groups older than that
        # are made again too (``_internal_group()``)
        self._twins_made_again = {}
        # A dry run's twins it would make, (mapping type, Basecamp ID): what
        # a real run counts when it reads one again (None: nothing), as a
        # twin merged into an imported list and that list's own share one
        # (``_twin()``)
        self._dry_twins = {}
        # The records of the lists, card tables and top-level folders read
        # in this run, by (Basecamp type, ID): for their twins
        self._container_recs = {}
        # Folder item ID: the ID of its parent folder (None: the top) where
        # this run read it in Basecamp (``_unnest()``)
        self._read_in = {}
        # Top-level folder item ID: Basecamp's switch as this run read it
        # (``_unnest()``)
        self._read_visible = {}
        # (Basecamp type, ID) of the group or column being imported, for its
        # twin in the internal list
        self._group_key = None
        # The project's listings of what ``MISSING`` names: Basecamp type:
        # the IDs listed, None when one wasn't read completely; and where
        # their archived ones are listed
        self._listed = {}
        self._archived_listings = defaultdict(list)
        # The groups and columns missing from their listings whose to-dos
        # and cards are trashed at the end of the project (their pks, with
        # their twins'), and the (Basecamp type, ID) of the to-dos and
        # cards the project's listings had
        self._groups_gone = []
        self._todos_listed = set()
        # (Basecamp type, ID) of the groups and columns the project's
        # listings had: one missing from its list's was moved, not trashed
        self._groups_listed = set()
        # (Basecamp type, ID) of the lists, card tables and folders this
        # run makes visible to clients (a dry run: would): their internal
        # children go into the twin also when unchanged
        self._made_visible = set()
        # The Basecamp project (bucket) being imported: stored on the
        # mappings of its recordings (``ImportedObject.basecamp_bucket``)
        self._bucket = None
        # The project (or template) imported into: its lock first in every
        # transaction (``_lock()``)
        self._target = None
        # Inside a transaction of ``_upsert()`` or ``_locked()``
        self._writing = False
        # The files of the texts of the recording being written, downloaded
        # and stored before its transaction (``_store_files()``): Basecamp
        # ID: the attachment not saved yet, or ``TOO_LARGE``
        self._stored_files = {}
        # (Basecamp type, ID): Basecamp's visibility of what has a switch,
        # noted on the mapping with its state (``_settle()``)
        self._visible_seen = {}
        # The project's recordings in Basecamp's trash, asked once per
        # project and type (``_trashed()``): Basecamp type: their records
        self._trashed_listings = {}

    # Reporting -----------------------------------------------------------

    def problem(self, message):
        self.report.problems.append(message)

    def _too_large(self, name, size, where, url):
        """Records a file over the upload limit (``size`` in bytes, None when
        unknown before downloading); True when it is one"""
        if size is not None and size <= file_models.MAX_SIZE:
            return False
        megabytes = f"{size / 2**20:.0f} MB, " if size else ""
        self.report.too_large.append(f"{name} ({megabytes}in {where}): {url}")
        return True

    def _count(self, bc_type, what):
        # A twin in another project counts as a twin ("<type>::<pk>")
        base, _sep, pk = bc_type.rpartition("::")
        self.report.counts[KINDS.get(base if pk.isdigit() else bc_type, bc_type)][
            what
        ] += 1
        self._items += 1
        if self._items % PROGRESS_EVERY == 0:
            self.say(f"    {self._items} items, {self._so_far()}")

    def say(self, line):
        if self._progress is not None:
            self._progress(line)

    def _so_far(self):
        seconds = int(self._clock() - (self._started or self._clock()))
        cached = self.client.answer_counts["cached"]
        return (
            f"{self.client.request_count} requests,"
            + (f" {cached} answers from the cache," if cached else "")
            + f" {seconds // 60}m {seconds % 60:02d}s"
        )

    # The mapping -----------------------------------------------------------

    def _find(self, bc_type, bc_id):
        """The Biwak object of a Basecamp ID, or None (also when it was
        deleted since)"""
        return self._mapping(bc_type, bc_id)[1]

    def _preload(self, bc_type, records):
        """The mappings of a listing's records, with one query instead of
        one per record (decided 2026-11-23: the import may run against
        production through a tunnel). Kept in ``_mappings`` for the
        project: None for what wasn't imported, ``_remember()`` keeps it
        up to date."""
        ids = {
            rec["id"] for rec in records if (bc_type, rec["id"]) not in self._mappings
        }
        if not ids:
            return
        self._mappings |= dict.fromkeys(((bc_type, bc_id) for bc_id in ids), None)
        for mapped in ImportedObject.objects.filter(
            basecamp_type=bc_type, basecamp_id__in=ids
        ):
            self._mappings[bc_type, mapped.basecamp_id] = mapped

    def _forget_mappings(self):
        """Before the next project: only the people's are kept"""
        self._mappings = _Cache({
            key: mapped for key, mapped in self._mappings.items() if key[0] == PERSON
        })
        self._trashed_listings = {}

    def _mapping(self, bc_type, bc_id):
        """(``ImportedObject``, its Biwak object), or (None, None). The
        object is read from the database each time, the mapping only once
        per project."""
        key = (bc_type, bc_id)
        if key in self._mappings:
            mapped = self._mappings[key]
        else:
            mapped = self._mappings[key] = ImportedObject.objects.filter(
                basecamp_type=bc_type, basecamp_id=bc_id
            ).first()
        if mapped is None:
            return None, None
        if mapped.deleted_at is not None:
            return mapped, None
        model = ContentType.objects.get_for_id(mapped.content_type_id).model_class()
        target = model._base_manager.filter(pk=mapped.object_id).first()
        if target is None and bc_type in REMADE:
            # Only while it still points at what's gone: an organization
            # merged meanwhile moved it to the target, which is followed
            # (decided 2026-12-03 by the user, verification round 14: the
            # source was made again). A dry run deletes nothing (found
            # 2026-11-29 in the risks checked again).
            gone = ImportedObject.objects.filter(
                pk=mapped.pk, object_id=mapped.object_id
            )
            if not (gone.exists() if self.dry else gone.delete()[0]):
                del self._mappings[key]
                return self._mapping(bc_type, bc_id)
            self._mappings[key] = None
            return None, None
        if target is None:
            # Deleted in Biwak: never imported again (decided 2026-11-28)
            mapped.deleted_at = timezone.now()
            if not self.dry:
                mapped.save(update_fields=["deleted_at"])
        elif _list_mapping(bc_type):
            self._read_through(key, target.pk)
        return mapped, target

    def _read_through(self, key, pk):
        """Notes that the list ``pk`` was read through the mapping ``key``
        (``_list_keys``): a key is one list's"""
        old = self._list_of_key.get(key)
        if old is not None and old != pk:
            self._list_keys[old].discard(key)
        self._list_of_key[key] = pk
        self._list_keys[pk].add(key)

    def _remember(self, bc_type, bc_id, obj, **state):
        """``state``: the recording's (``_state()``), when it was read
        completely with it, in the same query"""
        key = (bc_type, bc_id)
        fields = {
            "content_type": ContentType.objects.get_for_model(obj),
            "object_id": obj.pk,
            "imported_at": timezone.now(),
            **state,
        }
        if bc_type not in REMADE:
            fields["basecamp_bucket"] = self._bucket
        mapped = self._mappings.get(key, UNKNOWN)
        if mapped is UNKNOWN:
            mapped, _created = ImportedObject.objects.update_or_create(
                basecamp_type=bc_type, basecamp_id=bc_id, defaults=fields
            )
        elif mapped is None:
            mapped = ImportedObject.objects.create(
                basecamp_type=bc_type, basecamp_id=bc_id, **fields
            )
        else:
            for name, value in fields.items():
                setattr(mapped, name, value)
            mapped.save(update_fields=list(fields))
        self._mappings[key] = mapped
        if _list_mapping(bc_type):
            self._read_through(key, obj.pk)

    def _upsert(
        self,
        bc_type,
        rec,
        *,
        create,
        update=None,
        follow=False,
        into=None,
        prepare=None,
        texts=True,
        done=None,
    ):
        """Creates the Biwak object of the recording or updates the one
        imported before; in a dry run only counts. Each in a transaction
        of its own with the mapping, so an interrupted run continues.

        One unchanged since the last run (``updated_at`` and comment count
        as stored, not ``--full``) isn't updated. ``follow``: the caller
        fetches its comments and subscribers with ``_follow()``, which
        stores its state once they're done; otherwise it is stored here.
        ``into``: what a new one is created in (a list, folder, item, a
        project), whose project is locked with the transaction's others
        at its start (``_lock()``); ``prepare``: what a new one needs
        before the transaction, called before it (an upload's file,
        downloaded and stored, ``_write()``); ``texts``: whether it
        converts the recording's texts (not a twin's); ``done``: noted on
        a new one's mapping, written with it (``ImportedObject.done``)."""
        mapped, found = self._mapping(bc_type, rec["id"])
        if self.dry and (bc_type, rec["id"]) in self._dry_matches:
            # Matched to Biwak's next to-do: an update (``_match_next()``),
            # its title cut as the run's (found 2026-11-29 in verification
            # round 8: not reported)
            self._count(bc_type, "updated")
            self._too_long(bc_type, rec)
            return self._dry_matches[bc_type, rec["id"]]
        if mapped is not None and found is None:
            self._count(bc_type, "deleted")
            self._gone.add((bc_type, rec["id"]))
            return None
        if found is not None and not self.dry:
            self._in_bucket(mapped)
        if found is not None and mapped.trashed_at is not None:
            if self._still_trashed(bc_type, rec):
                # A cached listing from before Basecamp trashed it
                self._count(bc_type, "unchanged")
                self._skipped.add((bc_type, rec["id"]))
                return found
            # Before the check for changes: restoring may keep Basecamp's
            # ``updated_at``
            self._restored(bc_type, mapped, found, rec)
        if found is not None and self._unchanged(mapped, rec):
            self._count(bc_type, "unchanged")
            self._skipped.add((bc_type, rec["id"]))
            return found
        self._count(bc_type, "updated" if found else "created")
        self._too_long(bc_type, rec)
        if self.dry:
            return found
        # Before the transaction: a twin deleted in Biwak writes its mapping
        # (``_mapping()``; found 2026-11-29 in verification round 10: before
        # the projects' locks)
        twins = (
            self._twins(TWINNED[bc_type], rec) if found and bc_type in TWINNED else ()
        )
        return self._write(
            bc_type,
            rec,
            found,
            twins,
            create=create,
            update=update,
            follow=follow,
            into=into,
            prepare=prepare,
            texts=texts,
            done=done,
        )

    @attachments.cleans_up_files
    def _write(
        self,
        bc_type,
        rec,
        found,
        twins,
        *,
        create,
        update,
        follow,
        into,
        prepare,
        texts,
        done=None,
    ):
        """``_upsert()``'s transaction. Basecamp's files are downloaded and
        stored before it, outside the projects' locks (decided 2026-11-29
        by the user, verification round 10: minutes per file under the
        lock), as uploads and mail replies store theirs; the transaction
        only saves their rows. One refused or skipped then (``_Skip``, an
        error) is deleted again (``cleans_up_files``), and so is one the
        text didn't use. A file imported before whose row was deleted
        meanwhile (``_FileGoneMeanwhile``) is downloaded again, as one
        deleted before (``REMADE``), and the transaction begun again."""
        if found is None and prepare is not None:
            prepare()
        # Inside another one's lock (a twin made while moving): nothing
        # downloaded there
        nested = self._writing
        for attempt in range(LOCK_TRIES):
            if texts and not nested:
                self._store_files(rec)
            try:
                with self._locked(found if found is not None else into, *twins):
                    return self._written(
                        bc_type,
                        rec,
                        found,
                        create=create,
                        update=update,
                        follow=follow,
                        done=done,
                    )
            except _FileGoneMeanwhile as gone:
                if nested or attempt == LOCK_TRIES - 1:
                    raise
                ImportedObject.objects.filter(
                    basecamp_type=ATTACHMENT, basecamp_id=gone.bc_id, object_id=gone.pk
                ).delete()
                self._mappings[ATTACHMENT, gone.bc_id] = None
            finally:
                if not nested:
                    self._unused_files()
        raise AssertionError("unreachable")

    def _written(self, bc_type, rec, found, *, create, update, follow, done=None):
        """``_write()`` under the locks"""
        if found is None:
            found = create()
            if isinstance(found, Item):
                self._created_items.add(found.pk)
            self._in_trash(found)
            # Read completely with it unless the caller follows it
            state = {} if follow else self._state(rec)
            if done:
                state["done"] = done
            self._remember(bc_type, rec["id"], found, **state)
            self._created.add((bc_type, rec["id"]))
        else:
            if update is not None:
                update(found)
            if not follow:
                self._settle(bc_type, rec)
        return found

    @contextmanager
    def _locked(self, *found):
        """A transaction holding the locks ``_lock()`` takes for ``found``,
        or the one already open (``_upsert()``'s, another ``_locked()``):
        what follows an operation (times, completion, subscribers, the
        trash) is written under the lock of the project it is in, with the
        operation where it follows one (found 2026-11-29 in verification
        round 10: outside any transaction)"""
        if self._writing:
            yield
            return
        with self._read_again_if_rolled_back(), self._locking(*found):
            self._writing = True
            try:
                yield
            finally:
                self._writing = False

    @contextmanager
    def _read_again_if_rolled_back(self):
        """Notes the keys of the run's caches written in ``_locked()``'s
        transaction (``_Cache``) and reads them again when it's rolled back
        (``_rolled_back()``)"""
        caches = (self._mappings, self._internal_lists)
        for cache in caches:
            cache.written = set()
        try:
            yield
        except BaseException:
            written = [cache.written for cache in caches]
            for cache in caches:
                cache.written = None
            self._rolled_back(*written)
            raise
        finally:
            for cache in caches:
                cache.written = None

    def _rolled_back(self, mappings, internal_lists):
        """The keys of the run's caches written in a transaction rolled back,
        read again: the mappings from the database (callers take a missing
        one for not imported), the "(internal)" twins looked up again"""
        for key in internal_lists:
            self._internal_lists.pop(key, None)
        if not mappings:
            return
        either = Q()
        for bc_type, bc_id in mappings:
            either |= Q(basecamp_type=bc_type, basecamp_id=bc_id)
        rows = {
            (row.basecamp_type, row.basecamp_id): row
            for row in ImportedObject.objects.filter(either)
        }
        for key in mappings:
            row = self._mappings[key] = rows.get(key)
            if row is not None and _list_mapping(key[0]):
                self._read_through(key, row.object_id)

    def _locking(self, *found):
        """The transaction of ``_locked()`` with ``_lock()``'s locks taken:
        rolled back and begun again when what it locks was moved meanwhile
        to a lower project somebody holds (``locks.Busy``), then with where
        it is now read first, so an item moved in Biwak during the import
        doesn't stop the run (decided 2026-11-29 by the user, verification
        round 10); after ``LOCK_TRIES`` the run stops as before. No
        savepoint for what goes through at once (``QueriesTest``)."""
        for attempt in range(LOCK_TRIES):
            stack = ExitStack()
            stack.enter_context(transaction.atomic())
            try:
                self._lock(*found, again=attempt > 0)
                if not found or found[0] is None:
                    # Into the project imported into, not into something
                    # in it (which the operations read again)
                    self._follow_merge()
            except (
                locks.Busy,
                ops.MovedAway,
                _MergedMeanwhile,
                _ListMergedMeanwhile,
            ) as exc:
                # Rolled back: its locks go
                stack.__exit__(type(exc), exc, exc.__traceback__)
                if attempt == LOCK_TRIES - 1:
                    raise
                time.sleep(0.1 * (attempt + 1))
                continue
            except BaseException as exc:
                stack.__exit__(type(exc), exc, exc.__traceback__)
                raise
            return stack
        raise AssertionError("unreachable")

    def _follow_merge(self):
        """The project imported into read again under its lock: merged into
        another one meanwhile, the run goes on there (``_merged()``), the
        target's instance taking that one's values, so what's created
        with it from now on goes there; ``_MergedMeanwhile`` to lock that
        one instead (found 2026-11-29, verification round 11: new
        recordings were created in the archived source)"""
        target = self._target
        if (
            target is None
            or target.pk is None
            or not Project.objects.filter(
                pk=target.pk, merged_into__isnull=False
            ).exists()
        ):
            return
        end = project_ops.merged_end(Project.objects.get(pk=target.pk))
        self.say(f"  merged into {end.name} in Biwak meanwhile: imported there")
        target.pk = end.pk
        target.refresh_from_db()
        raise _MergedMeanwhile

    def _lock(self, found=None, *twins, again=False):
        """The locks of the project imported into and of the one ``found``
        (what the recording was imported as) is in now, first in the
        transaction, in id order (specs/access.md, "One lock per
        project"): the conversion writes attachments and categories before
        the operation takes them"""
        pks = {getattr(self._target, "pk", None)}
        item = None
        if isinstance(found, Project):
            pks.add(found.pk)
        elif isinstance(found, Item):
            item = found
            pks.add(found.project_id)
            if again:
                # Where it is now (moved in Biwak meanwhile), in the same
                # order
                pks.add(
                    Item.objects
                    .filter(pk=found.pk)
                    .values_list("project", flat=True)
                    .first()
                )
        elif found is not None:
            pks.add(getattr(found, "project_id", None))
            item = (
                getattr(found, "todolist_id", None)
                or getattr(found, "item_id", None)
                or getattr(found, "question_id", None)
            )
            if item is not None:
                pks.add(
                    Item.objects
                    .filter(pk=item)
                    .values_list("project", flat=True)
                    .first()
                )
        for twin in twins:
            pks.add(getattr(twin, "project_id", None))
            if isinstance(twin, Group):
                pks.add(
                    Item.objects
                    .filter(pk=twin.todolist_id)
                    .values_list("project", flat=True)
                    .first()
                )
        locks.lock_projects(*pks)
        if item is not None:
            # By its id: the instance may be stale (moved meanwhile), its
            # project is read under the locks
            lock_projects_of(getattr(item, "pk", item))
        if self._follow_lists(found, self._reading_in):
            raise _ListMergedMeanwhile

    def _follow_lists(self, item, reading=None):
        """A list (card table, twin) read through its mappings
        (``_list_keys``), read again under the locks of what's written in
        it: merged in Biwak meanwhile, the instance becomes the list its
        mappings point at now, as if it was merged before the run (decided
        2026-12-03 by the user, verification round 14: the run's cached
        mappings put changed and new to-dos into the trashed source), and
        the run's mappings are those read now. Whether it changed.
        ``_TwinShownMeanwhile`` for a twin merged into a list clients see
        other than its original: what's internal doesn't go there
        (``_shown_by_merge()``). ``reading``: the list a to-do is read in
        (``_reading()``), followed too, in the same query;
        ``_ListVisibilityMeanwhile`` when it was merged into one of the
        other visibility (found 2026-12-04 in verification round 15: an
        internal list's internal to-dos went into the visible target)."""
        if self.dry:
            return False
        lists = []
        for found in (item, reading if reading is not item else None):
            if isinstance(found, Item) and (keys := self._list_keys.get(found.pk)):
                lists.append((found, set(keys)))
        if not lists:
            return False
        either = Q()
        for _found, keys in lists:
            for bc_type, bc_id in keys:
                either |= Q(basecamp_type=bc_type, basecamp_id=bc_id)
        rows = list(ImportedObject.objects.filter(either))
        changed = moved = False
        for found, keys in lists:
            followed = self._follow_list(
                found,
                [row for row in rows if (row.basecamp_type, row.basecamp_id) in keys],
            )
            changed |= followed
            moved |= followed and found is reading
        if moved and reading.visible_to_clients != self._reading_visible:
            # Decided with the other one: its to-dos take the target's
            self._visible_meanwhile[reading.pk] = reading.visible_to_clients
            raise _ListVisibilityMeanwhile
        return changed

    def _follow_list(self, item, rows):
        """``_follow_lists()`` for one list and its mappings' ``rows``. A
        list merged into one of the other visibility notes it for the
        to-dos read in it (``_visible_meanwhile``)."""
        moved = [row for row in rows if row.object_id != item.pk]
        if not moved:
            return False
        for row in rows:
            key = (row.basecamp_type, row.basecamp_id)
            self._mappings[key] = row
            self._read_through(key, row.object_id)
        for key, twin in list(self._internal_lists.items()):
            if twin is not None and twin.pk == item.pk:
                del self._internal_lists[key]
        target = Item.objects.filter(pk=moved[0].object_id).first()
        if target is None:
            return False
        twin = False
        for row in moved:
            if not row.basecamp_type.startswith("Todolist::Internal"):
                continue
            twin = True
            original = (
                self._find(*self._twin_key())
                if self._container is not None
                and self._container["id"] == row.basecamp_id
                else None
            )
            if self._shown_by_merge(row, target, original):
                raise _TwinShownMeanwhile
        was = item.visible_to_clients
        item.pk = target.pk
        item.refresh_from_db()
        if not twin and item.visible_to_clients != was:
            self._visible_meanwhile[item.pk] = item.visible_to_clients
        return True

    def _too_long(self, bc_type, rec):
        """Reports a title the run cuts (``fit()``), new or changed"""
        if bc_type not in TITLED:
            return
        title = title_of(rec)
        limit = GROUP_TITLE if bc_type in {GROUP, COLUMN} else ITEM_TITLE
        if len(title) > limit:
            self.report.cut.append(
                f"{self._project_name}: {TITLED[bc_type]} {rec['id']},"
                f" {len(title)} characters (at most {limit}):"
                f" {title[:59] + chr(0x2026)!r}"
            )

    def _in_bucket(self, mapped):
        """Notes that the recording is listed in the Basecamp project being
        imported: rows from before it was stored, and one Basecamp moved to
        another project"""
        if mapped.basecamp_bucket != self._bucket:
            mapped.basecamp_bucket = self._bucket
            mapped.save(update_fields=["basecamp_bucket"])

    def _in_trash(self, obj):
        """Something new inside a list or folder in Biwak's trash, or moved
        there in Basecamp, is in the trash too (the operations don't refuse
        it while importing), with the container's ``trashed_at``: it comes
        back with it and goes with it (decided 2026-11-28 by the user,
        verification round 2: it was created active inside it; round 3:
        moved there it stayed active). What it contains goes with it, as
        with ``trash()``; one trashed on its own stays as it was."""
        if not isinstance(obj, Item) or obj.parent_id is None:
            return
        with self._locked(obj):
            parent = Item.objects.get(pk=obj.parent_id)
            if parent.status != Status.TRASHED or obj.status == Status.TRASHED:
                return
            obj.status, obj.trashed_at = Status.TRASHED, parent.trashed_at
            Item.objects.filter(pk=obj.pk).update(
                status=obj.status, trashed_at=obj.trashed_at
            )
            Item.objects.filter(
                pk__in=list(Item.objects.descendants(obj).values_list("pk", flat=True)),
                status=Status.ACTIVE,
            ).update(status=Status.TRASHED, trashed_at=obj.trashed_at)

    def _unchanged(self, mapped, rec):
        """Whether the recording is as when it was last read completely"""
        updated = parse_time(rec.get("updated_at"))
        return (
            not self.full
            and updated is not None
            and mapped.basecamp_updated_at == updated
            and mapped.basecamp_comments_count == comment_count(rec)
        )

    def _state(self, rec):
        """What is stored of a recording read completely"""
        return {
            "basecamp_updated_at": parse_time(rec.get("updated_at")),
            "basecamp_comments_count": comment_count(rec),
        }

    def _settle(self, bc_type, rec):
        """Stores the state of the recording, read completely now"""
        if self.dry:
            return
        state = self._state(rec)
        mapped = self._mappings.get((bc_type, rec["id"]))
        seen = self._visible_seen.pop((bc_type, rec["id"]), None)
        noted = {}
        if (
            mapped is not None
            and seen is not None
            and mapped.done.get("visible") != seen
        ):
            # What Basecamp had of its visibility (``_visibility()``), with
            # the state in one query
            noted = {"visible": seen}
        self._save_mapping(bc_type, rec["id"], noted, **state)

    def _save_mapping(self, bc_type, bc_id, noted, **fields):
        """Writes ``fields`` and what ``noted`` notes (None removes) on the
        mapping, the rest of its ``done`` as it is now, and keeps it as
        written: a list merged in Biwak meanwhile keeps the merge's note
        and target (found 2026-12-03 among verification round 14's risks:
        the run's copy was written back, dropping ``merged_from``)"""
        table = ImportedObject._meta.db_table
        sets = [f"{name} = %s" for name in fields]
        params = list(fields.values())
        if noted:
            sets.append("done = (done || %s::jsonb) - %s::text[]")
            params += [
                json.dumps({k: v for k, v in noted.items() if v is not None}),
                [k for k, v in noted.items() if v is None],
            ]
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {table} SET {', '.join(sets)}"
                " WHERE basecamp_type = %s AND basecamp_id = %s"
                " RETURNING object_id, done",
                [*params, bc_type, bc_id],
            )
            row = cursor.fetchone()
        mapped = self._mappings.get((bc_type, bc_id))
        if mapped is None or row is None:
            return
        for name, value in fields.items():
            setattr(mapped, name, value)
        mapped.object_id = row[0]
        mapped.done = json.loads(row[1]) if isinstance(row[1], str) else row[1]

    def _follow(
        self,
        bc_type,
        rec,
        item,
        *,
        comments=True,
        subscriptions=True,
        replies=None,
        settle=True,
    ):
        """The comments and subscribers of a recording (two requests), not
        for one unchanged since the last run; then its state is stored,
        unless ``--since`` skipped older comments (found 2026-11-28: they
        came only with ``--full``). ``replies``: where an email forward's
        replies are, its comments. Whether it was read completely;
        ``settle=False`` leaves storing that to the caller."""
        if (bc_type, rec["id"]) in self._skipped | self._gone:
            return False
        complete = True
        if replies:
            complete = self._comments(rec, item, path=replies, bc_type="Inbox::Reply")
        elif comments:
            complete = self._comments(rec, item)
        if subscriptions and item is not None:
            mapped = self._mappings.get((bc_type, rec["id"]))
            # Never read completely: new, or a run stopped before its
            # subscribers (rows from before the state was stored too); not
            # Biwak's next to-do matched to it (``_match_next()``)
            new = mapped is None or (
                mapped.basecamp_updated_at is None and not mapped.done.get("matched")
            )
            self._subscriptions(rec, item, new=new)
        done = item is not None and complete
        if done and settle:
            self._settle(bc_type, rec)
        return done

    def _skip(self, rec, bc_type=None):
        """``--since``: what wasn't changed since isn't looked at again
        (only its Basecamp project noted, ``_in_bucket()``).
        Not what the import trashed (``bc_type``: its mapping's
        ``trashed_at``): restoring in Basecamp may keep ``updated_at``
        (found 2026-11-28 in verification round 3: it stayed in the trash
        and was purged)."""
        updated = parse_time(rec.get("updated_at"))
        if not (self.since and updated and updated < self.since):
            return False
        if bc_type is None:
            return True
        key = (bc_type, rec["id"])
        if key not in self._mappings:
            self._mappings[key] = ImportedObject.objects.filter(
                basecamp_type=bc_type, basecamp_id=rec["id"]
            ).first()
        mapped = self._mappings[key]
        if mapped is not None and mapped.deleted_at is None and not self.dry:
            # Listed here all the same: a wrong one (``importer`` 0006's
            # guess, or moved in Basecamp) is fixed without waiting for a
            # change (found 2026-11-29 in verification round 4); a query
            # only then
            self._in_bucket(mapped)
        return mapped is None or mapped.trashed_at is None

    # People ------------------------------------------------------------------

    def _user(self, person):
        """The Biwak person of a Basecamp person: by the mapping, by email
        address, or created (staff or client as in Basecamp; own staff
        active in Basecamp active, everybody else inactive).
        None in a dry run for people who would be created."""
        if not person:
            return None
        pid = person["id"]
        if pid in self._users:
            return self._users[pid]
        self._persons[pid] = person
        user = self._known_person(pid)
        if user is None:
            user = self._match_or_create(person)
            if user is not None and not self.dry:
                self._remember(PERSON, pid, user)
        self._users[pid] = user
        return user

    def _match_or_create(self, person):
        if person.get("personable_type") == SAMPLE:
            raise ImportRefused(
                f"{person.get('name')} (Basecamp ID {person['id']}) is one of"
                " Basecamp's sample people: nothing of them is imported"
            )
        email = (person.get("email_address") or "").strip()
        name = person.get("name") or ""
        redacted = not email or "•" in email
        if redacted:
            # Only administrators get addresses; keep the name at least
            self.problem(
                f"No email address for {name} (Basecamp ID {person['id']}):"
                " imported as a placeholder, the token needs an administrator"
            )
            email = f"basecamp-{person['id']}@import.invalid"
        user = self._people()[1].get(email.upper())
        if user is not None:
            return user
        client = bool(person.get("client"))
        company = (person.get("company") or {}).get("name", "")
        # Basecamp's employees are the account's own company; other staff
        # ("collaborators") are externals (specs/organizations.md)
        external = not client and not person.get("employee", True)
        kind = "client" if client else "external" if external else "staff"
        # Own staff active in Basecamp can work in Biwak at once; clients
        # and externals wait to be activated (decided 2026-11-22)
        active = kind == "staff" and not redacted and self._active_in_basecamp(person)
        # Without a company (people removed from Basecamp have none) the
        # address's domain decides, as for invitations (decided 2026-11-23)
        by_domain = (
            self._organization_by_domain(email, client=client)
            if (client or external) and not company
            else None
        )
        if by_domain is not None and by_domain.is_own and external:
            kind = "staff"
        # The company's organization, existing or new: only of the kind
        # they fit into (decided 2026-11-28), else none; the dry run knows
        # what the run would create (found 2026-11-29 in the risks checked
        # again: it didn't report this)
        fits = True
        new_kind = None
        if company and (client or external):
            existing, new_kind = self._company_organization(
                person.get("company") or {}, client=client
            )
            org_kind = existing.kind if existing is not None else new_kind
            if org_kind in (OrgKind.CLIENT, OrgKind.EXTERNAL) and org_kind != (
                OrgKind.CLIENT if client else OrgKind.EXTERNAL
            ):
                fits = False
                org_name = (
                    existing.name if existing is not None else normalize_name(company)
                )
                self._misfit(name, email, org_name, client=client)
        label = f"{name} <{email}> ({kind}{', active' if active else ''}"
        label += f"{', ' + company if company and fits else ''}"
        label += f"{', ' + by_domain.name + ' by the address' if by_domain else ''})"
        self.report.people.append(label)
        if self.dry:
            return None

        def organization_():
            if by_domain is not None:
                return self._organization_by_domain(email, client=client)
            if (client or external) and fits:
                return self._organization(
                    person.get("company") or {},
                    kind=new_kind or (OrgKind.CLIENT if client else OrgKind.EXTERNAL),
                )
            if client or external:
                return None
            return Organization.objects.own()

        user = self._create_person(
            email,
            name,
            client=client,
            active=active,
            organization=by_domain if by_domain is not None else organization_(),
            again=organization_,
        )
        by_pk, by_email = self._people()
        by_pk[user.pk] = user
        by_email.setdefault(user.email.upper(), user)
        return user

    def _create_person(self, email, name, *, client, active, organization, again):
        """The person created in ``organization``, joining it as invitations
        do (``lock_joined()``): its kind decided on as it is under the lock,
        converted meanwhile it's none (found 2026-12-03 among verification
        round 14's risks: a staff member went into an organization made a
        client one); merged or deleted meanwhile, the one ``again()`` gives
        now"""
        for attempt in range(LOCK_TRIES):
            try:
                with transaction.atomic():
                    joined = org_ops.lock_joined(organization)
                    if joined is not None and not joined.fits(is_client=client):
                        self._misfit(name, email, joined.name, client=client)
                        organization = None
                    return User.objects.create_user(
                        email,
                        full_name=name,
                        is_client=client,
                        organization=organization,
                        is_active=active,
                    )
            except ValidationError, locks.Busy:
                if attempt == LOCK_TRIES - 1:
                    raise
                organization = again()
            except IntegrityError:
                # Somebody with the address added after the run read
                # everybody (``_people()``): the next run finds them
                # (decided 2026-12-04 by the user, verification round 15's
                # risks: a traceback)
                if not User.objects.filter(email__iexact=email).exists():
                    raise
                raise ImportRefused(
                    f"Somebody with the address {email} (capitals don't count)"
                    " was added in Biwak meanwhile: run the import again."
                ) from None
        raise AssertionError("unreachable")

    def _misfit(self, name, email, org_name, *, client):
        """Reports a person imported without the organization of their
        company, which is of the other kind"""
        self.problem(
            f"{name} <{email}> is {'a client' if client else 'external'}"
            f" and {org_name} {'an external' if client else 'a client'}"
            " organization: imported without an organization"
        )

    def _people(self):
        """Everybody, by ID and by address (``iexact`` compares in upper
        case; the first by ID when two differ only in case), and the
        mapping of the Basecamp people imported before: read once per run
        (decided 2026-11-23), instead of a few queries per person"""
        if self._everybody is None:
            by_pk, by_email = {}, {}
            for user in User.objects.order_by("pk"):
                by_pk[user.pk] = user
                # Integrations have no address and are never matched
                # (specs/integrations.md)
                if user.email:
                    by_email.setdefault(user.email.upper(), user)
            self._everybody = by_pk, by_email
            for mapped in ImportedObject.objects.filter(basecamp_type=PERSON):
                self._mappings[PERSON, mapped.basecamp_id] = mapped
        return self._everybody

    def _known_person(self, pid):
        """The Biwak person a Basecamp person was imported as, or None"""
        by_pk = self._people()[0]
        mapped = self._mappings.setdefault((PERSON, pid), None)
        if mapped is None:
            return None
        user = by_pk.get(mapped.object_id)
        if user is None:
            # Deleted since; a dry run deletes nothing (found 2026-11-29 in
            # the risks checked again)
            if not self.dry:
                mapped.delete()
            self._mappings[PERSON, pid] = None
        return user

    def _active_in_basecamp(self, person):
        """Still among the account's people, not a removed one's tombstone"""
        if person.get("personable_type") == "Tombstone":
            return False
        return person["id"] in self._account_ids()

    def _account_ids(self):
        """The IDs of the account's people, read once per run. ``/people.json``
        also lists removed people (``Tombstone``), people from outside
        (``Outsider``) and placeholders (``DummyUser``, ``Integration``):
        only users are in the account (checked 2026-11-22)."""
        self._read_account()
        return self._account_people

    def _own_companies(self):
        """The Basecamp IDs of the account's own company: its employees'"""
        self._read_account()
        return self._own_company_ids

    def _read_account(self):
        if self._account_people is not None:
            return
        people = [
            person
            for person in self.client.paginate("/people.json")
            if person.get("personable_type", "User") in ACCOUNT_PEOPLE
        ]
        self._account_people = {person["id"] for person in people}
        self._own_company_ids = {
            person["company"]["id"]
            for person in people
            if person.get("employee") and (person.get("company") or {}).get("id")
        }
        self._client_company_ids = {
            person["company"]["id"]
            for person in people
            if person.get("client") and (person.get("company") or {}).get("id")
        }

    def _people_who_left(self):
        """Inactive people (created by an import, or deactivated) imported
        from the account who aren't among its people anymore have left:
        ``left_at`` is the run's date (specs/activation.md). Those marked so
        who are among them again are back: ``left_at`` is cleared (decided
        2026-11-22). The account's people are read once per run; inactive
        people still in the account wait to be activated, active ones
        aren't touched.

        Everybody imported before counts, not only the people met in this
        run (fixed 2026-11-28): later runs skip unchanged recordings, so
        somebody met only on those in a run that stopped halfway would never
        be looked at again."""
        self._account_ids()
        by_pk = self._people()[0]
        people = {
            pid: by_pk[mapped.object_id]
            for (bc_type, pid), mapped in self._mappings.items()
            if bc_type == PERSON and mapped is not None and mapped.object_id in by_pk
        }
        # Met in this run (created now, or would be in a dry run)
        people.update(self._users)
        new = [pid for pid in people if pid not in self._looked_at]
        self._looked_at.update(new)
        # Somebody removed and added again comes back with a new Basecamp
        # ID, the old one a tombstone: among the account's people under any
        # of their IDs, they haven't left (found 2026-11-28: marked left and
        # cleared in every run)
        present = {
            user.pk
            for pid, user in people.items()
            if user is not None and pid in self._account_people
        }
        gone, back = {}, {}
        for pid in new:
            user = people[pid]
            if pid in self._account_people:
                # Once per person
                if user is None or user not in back.values():
                    back[pid] = user
            elif user is None or user.pk not in present:
                gone[pid] = user
        users = [user for user in gone.values() if user is not None]
        if users:
            # Asked again: another run may have mapped one of their new IDs
            # since this one read the mappings (a race found 2026-11-28 in
            # the verification's risks)
            mapped = set(
                ImportedObject.objects.filter(
                    basecamp_type=PERSON,
                    basecamp_id__in=self._account_people,
                    object_id__in=[user.pk for user in users],
                ).values_list("object_id", flat=True)
            )
            gone = {
                pid: user
                for pid, user in gone.items()
                if user is None or user.pk not in mapped
            }
            users = [user for user in users if user.pk not in mapped]
        if self.dry:
            marked = {
                user.pk for user in users if not user.is_active and user.left_at is None
            }
        else:
            marked = {user.pk for user in activation.mark_left(users, on=self._today)}
        for pid, user in gone.items():
            # In a dry run, people who would be created would also have left
            if (user is None and self.dry) or (user is not None and user.pk in marked):
                self.report.left.append(self._label(pid, user))
        users = [user for user in back.values() if user is not None]
        if self.dry:
            cleared = {
                user.pk
                for user in users
                if not user.is_active
                and user.left_at is not None
                and user.left_in_basecamp
            }
        else:
            cleared = {user.pk for user in activation.clear_left(users)}
        for pid, user in back.items():
            if user is not None and user.pk in cleared:
                self.report.back.append(self._label(pid, user))

    def _label(self, pid, user):
        """ "Name <address>" of a Basecamp person, the Biwak person's if any"""
        if user is None:
            person = self._persons[pid]
            name, email = person.get("name"), person.get("email_address")
        else:
            name, email = user.get_full_name(), user.email
        return f"{name or pid} <{email}>"

    def _image(self, person, user):
        """The person's profile image, once: only for people without one
        (never overwriting what was set in Biwak), and not what Basecamp
        generated (``looks_generated``). ``people.json`` has no
        ``avatar_url``, so the person is fetched. A dry run fetches
        nothing."""
        if self.dry or user is None or user.image or person["id"] in self._imaged:
            return
        self._imaged.add(person["id"])
        name = user.get_full_name() or person.get("name") or user.email
        try:
            data = self._avatar(person)
            generated = data is not None and looks_generated(data)
            if data is not None and not generated:
                account_ops.store_image(user, data)
        except (
            api.NotFound,
            api.ApiError,
            account_ops.InvalidImage,
            TooLarge,
            OSError,
        ) as exc:
            self.problem(f"Profile image of {name} not imported: {exc}")
            return
        if generated:
            self.report.generated.append(name)
        elif data is not None:
            self.report.images.append(name)

    def _avatar(self, person):
        """The bytes of the person's image, None without one"""
        rec = self.client.get(f"/people/{person['id']}.json")
        if not rec.get("avatar_url"):
            return None
        # Not cached: the URL is the person's, whatever the image
        return self.client.download(
            rec["avatar_url"], accept="image/png, image/webp", cache=False
        )

    def _existing_organization(self, company):
        """The organization Basecamp's company was imported as before, else
        the one of its name, or None; never the own organization (see
        ``_organization()``)"""
        cid = company.get("id")
        name = normalize_name(company.get("name") or "")
        if cid is not None and cid in self._own_companies():
            return None
        found = self._find(COMPANY, cid) if cid is not None else None
        if found is None and name:
            found = Organization.objects.named(name)
        return None if found is None or found.is_own else found

    def _company_organization(self, company, *, client):
        """(The organization Basecamp's company is, or None, the kind of the
        one the run creates for it, or None): a client organization when
        any of the account's people of the company is a client (decided
        2026-11-29 by the user: "clients win"; its collaborators get none),
        or the first person met of it in the run is, else an external one.
        Remembered, so a dry run, which creates nothing, says what the run
        will. None for the own organization, which isn't given."""
        cid = company.get("id")
        if cid is not None and cid in self._own_companies():
            return None, None
        existing = self._existing_organization(company)
        if existing is not None:
            return existing, None
        name = normalize_name(company.get("name") or "")
        if (cid is not None and self._find(COMPANY, cid) is not None) or (
            name and Organization.objects.named(name) is not None
        ):
            # The own organization (``_existing_organization()``)
            return None, None
        key = cid if cid is not None else name
        if key not in self._new_organizations:
            clients = client or cid in self._client_company_ids
            self._new_organizations[key] = (
                OrgKind.CLIENT if clients else OrgKind.EXTERNAL
            )
        return None, self._new_organizations[key]

    def _organization(self, company, *, kind):
        """Basecamp's company as an organization: the one it was imported as
        before (merges move that, ``organizations.operations.merge()``), else
        by name (ignoring case and spaces, like the migration from texts),
        else a new one of ``kind``: client for clients, external for
        collaborators (decided 2026-11-28). Never the own organization,
        which only admins give people: the account's own company (its
        employees', whatever either is called, decided 2026-11-22) and a
        company named like the own organization give none."""
        cid = company.get("id")
        name = normalize_name(company.get("name") or "")
        if cid is not None and cid in self._own_companies():
            return None
        found = self._find(COMPANY, cid) if cid is not None else None
        if found is None and name:
            found = Organization.objects.named(name)
            if found is None:
                found = Organization.objects.create(name=name, kind=kind)
        if found is None or found.is_own:
            return None
        if cid is not None:
            self._remember(COMPANY, cid, found)
        return found

    def _organization_by_domain(self, email, *, client):
        """The organization whose domains include the address's (free-mail
        domains never match), if a client (or staff) fits into it and the
        importing person may put people there (``org_ops.can_touch()``, as
        invitations: the own and external organizations only for admins)"""
        org = org_ops.for_new_person(email)
        if org is not None and (
            not org.fits(is_client=client) or not org_ops.can_touch(self.actor, org)
        ):
            return None
        return org

    def user_for_sgid(self, sgid):
        pid = self._people_by_sgid.get(sgid)
        if pid is None:
            # The signed global ID names the person: gid://bc3/Person/ID
            import base64

            try:
                raw = base64.b64decode(sgid.split("--")[0] + "==", validate=False)
            except ValueError:
                raw = b""
            found = re.search(rb"gid://bc3/Person/(\d+)", raw)
            pid = int(found[1]) if found else None
        return self._users.get(pid) if pid else None

    def _done(self, bc_type, bc_id):
        """The mapping of a project (or template) and its ``done``, to
        note what isn't done again; (None, {}) in a dry run of a new one"""
        mapped, _found = self._mapping(bc_type, bc_id)
        return mapped, (mapped.done if mapped is not None else {})

    def _members(self, rec, project, people):
        """Basecamp's people of the project become members once each
        (decided 2026-11-28, verification round 2: every run added
        everybody again, also who was removed in Biwak since). Noted per
        person on the project's mapping, so a run stopped among them goes
        on. The first import's are added at the project's creation by who
        imports, as before; people new in Basecamp later by nobody, now,
        as the import's (Basecamp doesn't say who added them, or when).
        Projects imported before this was noted: everybody once more.
        Into the project it was merged into (``_merged()``) as later ones,
        also those a first import stopped before (verification round 9's
        risk: the target's history had them added at Basecamp's
        creation)."""
        mapped, done = self._done(PROJECT, rec["id"])
        members = set(done.get("members", ()))
        first = not done.get("members_complete") and (
            mapped is None or project is None or mapped.object_id == project.pk
        )
        for person in people:
            user = self._user(person)
            self._image(person, user)
            if user is None or project is None or self.dry or mapped is None:
                continue
            if person["id"] in members:
                continue
            # Inactive people too (``importing()``): once somebody
            # activates them they are members. Under the target's lock,
            # where it was merged into meanwhile (``_follow_merge()``).
            with self._locked():
                if first and mapped.object_id == project.pk:
                    with importing(at=parse_time(rec["created_at"])):
                        project_ops.add_member(project, user, actor=self.actor)
                else:
                    with importing(noted="basecamp"):
                        project_ops.add_member(project, user, actor=None)
                members.add(person["id"])
                mapped.done = mapped.done | {"members": sorted(members)}
                mapped.save(update_fields=["done"])
        if first and mapped is not None and not self.dry:
            mapped.done = mapped.done | {"members_complete": True}
            mapped.save(update_fields=["done"])

    # Texts ---------------------------------------------------------------------

    def mention(self, sgid, label):
        user = self.user_for_sgid(sgid)
        return mentions.syntax(user) if user else None

    def attachment(self, element):
        text = self._text
        entry = file_entry(element, text["attachments"] if text else [])
        if entry is None:
            return None
        name = entry.get("filename") or "file"
        where = f"a text in {self._project_name}"
        url = entry.get("download_url", "")
        if self._too_large(name, entry.get("byte_size") or 0, where, url):
            return f"{name} (not imported: too large)"
        if self.dry or text["project"] is None:
            return None
        known = self._find(ATTACHMENT, entry["id"])
        if known is None:
            # Downloaded and stored before the transaction
            # (``_store_files()``), its row saved now, under the lock
            if self._stored_files.get(entry["id"]) is TOO_LARGE:
                self._too_large(name, None, where, url)
                return f"{name} (not imported: too large)"
            known = self._stored_files.pop(entry["id"], None)
            if known is None:
                # Not downloaded (reported)
                return None
            known.project = self._text_project(text)
            known.uploaded_by = text["author"]
            known.save()
            self._remember(ATTACHMENT, entry["id"], known)
            self._count(ATTACHMENT, "created")
        else:
            pk = known.pk
            known = self._own_attachment(known, text)
            if known is None:
                raise _FileGoneMeanwhile(entry["id"], pk)
        bang = "!" if known.is_image else ""
        return f"{bang}[{known.name}](attachment:{known.key})"

    def _store_files(self, rec):
        """Downloads and stores the files in the recording's texts not
        imported yet, before its transaction (``_write()``): ``attachment()``
        saves their rows under the lock. The files ``attachment()`` would
        take: those of its ``bc-attachment`` elements, not too large."""
        for field in ("content", "description"):
            html, entries = rec.get(field), rec.get(f"{field}_attachments")
            if not html or not entries or self._target is None:
                continue
            for element in BeautifulSoup(html, "html.parser").find_all("bc-attachment"):
                if element.get("content-type") == MENTION:
                    continue
                entry = file_entry(element, entries)
                if (
                    entry is None
                    or entry["id"] in self._stored_files
                    or (entry.get("byte_size") or 0) > file_models.MAX_SIZE
                    or self._find(ATTACHMENT, entry["id"]) is not None
                ):
                    continue
                name = entry.get("filename") or "file"
                try:
                    data = self.client.download(entry["download_url"])
                except (api.NotFound, api.ApiError, KeyError) as exc:
                    self.problem(f"File {entry.get('filename')} not downloaded: {exc}")
                    continue
                try:
                    self._stored_files[entry["id"]] = attachments.stored(
                        project=self._target,
                        file=ContentFile(data, name=name),
                        uploaded_by=None,
                    )
                except attachments.UploadError:
                    self._stored_files[entry["id"]] = TOO_LARGE

    def _unused_files(self):
        """Deletes the files ``_store_files()`` stored which the text didn't
        take"""
        for stored in self._stored_files.values():
            if stored is not TOO_LARGE:
                with suppress(OSError):
                    stored.file.storage.delete(stored.file.name)
        self._stored_files = {}

    def _own_attachment(self, known, text):
        """The row of a file imported before for the text's item: texts
        show only their own item's attachments, so a file in texts of
        several items (or projects) gets a row per item, sharing the stored
        file, which goes with its last row (specs/files.md; found
        2026-11-28: the second text showed a plain "attachment"). A new
        item's (``text["item"]`` None) is linked by the operation creating
        it, as the author's upload. Read again ``FOR KEY SHARE``, as
        ``attachments.share_seen()`` does: ``delete_unused()`` skips it
        until the commit, or it was deleted meanwhile (None; found
        2026-12-03 among verification round 14's risks: the text kept a
        deleted row's key, or a new row a file deleted after the commit)."""
        if not self._key_share(known):
            return None
        item, author = text["item"], text["author"]
        if item is not None and known.item_id == item.pk:
            self._count(ATTACHMENT, "updated")
            return known
        project = self._text_project(text)
        if (
            known.item_id is None
            and known.uploaded_by_id == (author.pk if author else None)
            and known.project_id == project.pk
        ):
            # Not linked yet: the text being converted (or the one before
            # it, for the same new item) has it
            self._count(ATTACHMENT, "updated")
            return known
        if (
            item is not None
            and (
                found := Attachment.objects.filter(
                    item=item, file=known.file.name
                ).first()
            )
            and self._key_share(found)
        ):
            self._count(ATTACHMENT, "updated")
            return found
        self._count(ATTACHMENT, "created")
        shared = Attachment.objects.create(
            project=project,
            item=item,
            key=new_key(),
            file=known.file.name,
            name=known.name,
            size=known.size,
            content_type=known.content_type,
            uploaded_by=author,
        )
        if item is not None:
            attachments.added(item)
        return shared

    def _key_share(self, attachment):
        """Locks the attachment's row ``FOR KEY SHARE``; whether it's still
        there"""
        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {Attachment._meta.db_table} WHERE id = %s"
                " FOR KEY SHARE",
                [attachment.pk],
            )
            return cursor.fetchone() is not None

    def _text_project(self, text):
        """Where the files of a text go: its item's project, which may have
        been moved alone to another project in Biwak (found 2026-11-28 in
        the verification's risks: the row went into the old one), else the
        project given for a new item"""
        item = text["item"]
        return item.project if item is not None else text["project"]

    def _link(self, item, text, author):
        """Links the files of a text changed in Basecamp: the operations link
        their actor's uploads, and Basecamp's changes name nobody, while the
        files were uploaded as ``author`` (``_md()``); unlinked, the cleanup
        deleted them a day later (found 2026-11-28). Nothing is shared: the
        operation stored the text already, and the import's own rows are
        made by ``_own_attachment()``"""
        attachments.link(item, text, actor=author, before=text)

    def _md(self, html, rec_attachments, *, project, author, item=None, plain=False):
        """Markdown of a Basecamp text; files in it are downloaded and
        uploaded as ``author``, who saves the text next. ``item``: the
        text's item, None for one not created yet. ``plain``: a forwarded
        mail's plain lines"""
        self._text = {
            "attachments": rec_attachments or [],
            "project": project,
            "author": author,
            "item": item,
        }
        try:
            text = (plain_to_markdown if plain else to_markdown)(html, self)
        finally:
            self._text = None
        # Links to recordings keep Basecamp's address: shown leading to the
        # import (biwak/importer/links.py)
        return text

    # A run --------------------------------------------------------------------------

    def run(self, project_id):
        """Imports one project; returns the report"""
        if self._started is None:
            self._started = self._clock()
        self._items = 0
        self._forget_mappings()
        rec = self.client.get(f"/projects/{project_id}.json")
        self._project_name = rec["name"]
        self._bucket = rec["id"]
        if int(project_id) in EXCLUDED:
            self.problem(
                f"Skipped {rec['name']} ({project_id}): excluded from importing"
            )
            return self.report
        archived = ", archived" if rec.get("status") == "archived" else ""
        self.say(f"{rec['name']} ({project_id}{archived})")
        people = list(self.client.paginate(f"/projects/{project_id}/people.json"))
        if any(person.get("personable_type") == SAMPLE for person in people):
            # Basecamp's demo: made-up people and content
            self.problem(
                f"Skipped {rec['name']} ({project_id}): Basecamp's sample"
                " project, its people are made up"
            )
            return self.report
        self._target = None
        with importing(), self._recomputing():
            project = self._project(rec)
            if (PROJECT, rec["id"]) in self._gone:
                self.problem(
                    f"Skipped {rec['name']} ({project_id}): deleted in Biwak, not"
                    " imported again"
                )
                return self.report
            # Its own instance: moved to where it was merged into
            # meanwhile, everything new follows (``_follow_merge()``), not
            # the mapping's project
            mapped, project = project, copy.copy(self._merged(project))
            self._target = project
            self.say(f"  {len(people)} people")
            for person in people:
                self._people_by_sgid[person.get("attachable_sgid")] = person["id"]
            self._members(rec, project, people)
            self._dock(rec, project)
            self._finish(project_id, project, mapped=mapped)
        if self.archive and rec.get("status") != "archived":
            # Only reached when the import went through: a failure raises
            if not self.dry:
                self.client.archive_project(project_id)
            self.report.archived_projects.append(rec["name"])
        self.say(f"  done: {self._items} items, {self._so_far()}")
        return self.report

    @contextmanager
    def _recomputing(self):
        """Events recorded while importing don't touch the projects' activity
        times (one UPDATE each); ``_finish()`` recomputes them, and so does
        an import stopping halfway, so they are as far as it got (decided
        2026-11-23)"""
        try:
            yield
        except BaseException:
            if not self.dry:
                # Not hiding why it stopped (a connection gone, say)
                with suppress(DatabaseError):
                    self._recompute()
            raise

    def _recompute(self):
        """The activity times of the projects the import wrote in: the one
        imported into and those its recordings were moved to in Biwak
        (their mappings), under their locks, not every project's under the
        global lock (decided 2026-11-29 by the user, verification round
        10: behind the import's locks it stopped every change)"""
        pks = set(
            Item.objects
            .filter(
                pk__in=ImportedObject.objects.filter(
                    basecamp_bucket=self._bucket,
                    content_type=ContentType.objects.get_for_model(Item),
                ).values("object_id")
            )
            .values_list("project_id", flat=True)
            .distinct()
        )
        if self._target is not None:
            pks.add(self._target.pk)
        for pk in sorted(pks):
            # Each in a transaction of its own under its lock (skipped when
            # somebody holds it: ``record()`` keeps it current meanwhile)
            project_ops.recompute_activity(pk)

    def _merged(self, project):
        """Where the run imports to: the project, or the one it was merged
        into in Biwak, following later merges (decided 2026-11-29,
        specs/merging-projects.md). Its recordings are updated where they
        are, as items moved in Biwak are; people new in the Basecamp project
        and new recordings go there too. The merged project stays as it
        is, archived; its mapping stays on it."""
        if project is None or project.merged_into_id is None:
            return project
        end = project_ops.merged_end(project)
        self.say(f"  merged into {end.name} in Biwak: imported there")
        return end

    def _finish(self, bucket_id, project, *, mapped=None):
        """What follows a project's or template's tools; ``mapped``: the
        project the Basecamp project is mapped to, if it was merged into
        ``project`` (``_merged()``)"""
        mapped = mapped or project
        self._trashed_recordings(bucket_id)
        self._missing_groups_todos()
        self._missing(mapped)
        self._archived_recordings(bucket_id)
        if not self.dry:
            self._bookmarks(mapped)
            self._recompute()
        self._people_who_left()

    def run_templates(self):
        """Basecamp's project templates and its to-do list library, as
        templates (specs/templates.md): served like projects, a bucket with
        a dock each, the library ``{bucket, todolists}``. No members:
        templates have none. Returns the report."""
        if self._started is None:
            self._started = self._clock()
        templates = list(self.client.paginate("/templates.json"))
        for number, listed in enumerate(templates, 1):
            rec = listed
            if "dock" not in listed:
                rec = self.client.get(f"/templates/{listed['id']}.json")
            self._items = 0
            self._forget_mappings()
            self._project_name = rec["name"]
            self._bucket = rec["id"]
            self.say(f"Template [{number}/{len(templates)}] {rec['name']}")
            self._target = None
            with importing(), self._recomputing():
                template = self._template(rec)
                if (TEMPLATE, rec["id"]) in self._gone:
                    continue
                self._target = template
                self._dock(rec, template)
                self._finish(rec["id"], template)
            self.say(f"  done: {self._items} items, {self._so_far()}")
        try:
            library = self.client.get("/template_library/todolists.json")
        except api.NotFound:
            library = None
        if library and library.get("todolists"):
            bucket = library.get("bucket") or {}
            rec = {
                "id": bucket["id"],
                "name": LIBRARY_NAME,
                "description": bucket.get("description") or "",
                "created_at": bucket.get("created_at"),
                "updated_at": bucket.get("updated_at"),
            }
            self._items = 0
            self._forget_mappings()
            self._project_name = rec["name"]
            self._bucket = rec["id"]
            self.say(f"The to-do list library ({len(library['todolists'])} lists)")
            self._target = None
            with importing(), self._recomputing():
                template = self._template(rec)
                if (TEMPLATE, rec["id"]) in self._gone:
                    return self.report
                self._target = template
                for list_rec in sorted(
                    library["todolists"], key=lambda r: r.get("position", 0)
                ):
                    self._todolist(list_rec, template)
                self._finish(rec["id"], template)
            self.say(f"  done: {self._items} items, {self._so_far()}")
        return self.report

    def _template(self, rec):
        """A template of a Basecamp template or the library's bucket"""

        def create():
            template = project_ops.create_template(
                name=rec["name"],
                description=rec.get("description") or "",
                actor=self.actor,
            )
            if created_at := parse_time(rec.get("created_at")):
                Project.objects.filter(pk=template.pk).update(created_at=created_at)
            return template

        fields = {"name": rec["name"], "description": rec.get("description") or ""}

        def update(template):
            self._project_fields(TEMPLATE, rec, template, fields)

        template = self._upsert(TEMPLATE, rec, create=create, update=update)
        self._note_fields(TEMPLATE, rec, fields)
        if (TEMPLATE, rec["id"]) in self._created:
            # Only at the first import, like projects (decided 2026-11-28)
            self._archived(template, rec)
        return template

    def _trashed_recordings(self, bucket_id):
        """What was trashed in Basecamp since it was imported is trashed in
        Biwak (decided 2026-11-28), as Basecamp's change, once: restoring it
        in Biwak sticks. Basecamp's listings leave trashed recordings out;
        the recordings' listing has them with ``status=trashed``."""
        for bc_type, label in TRASHED.items():
            found = self._trashed(bc_type, bucket_id)
            self._preload(bc_type, found)
            for rec in found:
                mapped, item = self._mapping(bc_type, rec["id"])
                if item is None or mapped.trashed_at is not None:
                    continue
                # Now after any change in Biwak since Basecamp's time (found
                # 2026-11-28 in the verification's risks: the timeline said
                # "restored" of what was in the trash; 2026-11-29 in round
                # 4: "completed" after "trashed")
                self._trash(
                    mapped,
                    item,
                    label,
                    lambda rec=rec, item=item: self._changing(rec, item, None),
                )

    def _trashed(self, bc_type, bucket_id=None):
        """The records of the project's recordings of ``bc_type`` in
        Basecamp's trash, always asked (decided 2026-11-29 by the user,
        verification round 4), once per project: what restores and what
        trashes agree (found 2026-11-29 in verification round 5: the cached
        listings restored what this one trashed again, every run within
        the hour)"""
        if bc_type not in self._trashed_listings:
            try:
                found = list(
                    self.client.paginate(
                        "/projects/recordings.json",
                        type=bc_type,
                        bucket=bucket_id or self._bucket,
                        status="trashed",
                        fresh=True,
                    )
                )
            except api.NotFound:
                found = []
            self._trashed_listings[bc_type] = found
        return self._trashed_listings[bc_type]

    def _still_trashed(self, bc_type, rec):
        """Whether Basecamp's trashed listing (always asked) has the
        recording a listing from the answer cache still has: it isn't
        restored (found 2026-11-29 in verification round 5: restored and
        trashed again by every run within the cache's hour)"""
        if bc_type not in TRASHED:
            # Missing from listings which are always asked
            return False
        return any(found["id"] == rec["id"] for found in self._trashed(bc_type))

    def _trash(self, mapped, item, label, changing):
        """Trashes what Basecamp trashed, as its change (``changing()``,
        the context), once: the mapping remembers it (``trashed_at``), so
        restoring it in Biwak sticks. ``label``: for the report, None to
        leave it out."""
        # A list merged into another one in Biwak: that one stays
        # (``_merged_list()``), its twin goes (``_merged_twins()``)
        merged = MERGED_FROM in mapped.done
        trash = item.status != Status.TRASHED and not merged
        if trash and label:
            self.report.trashed.append(f"{label}: {item.title}")
        twins = [
            twin
            for twin in (self._merged_twins(mapped, item) if merged else ())
            if twin.status != Status.TRASHED
        ]
        for twin in twins:
            self.report.trashed.append(f"{label}: {twin.title}")
        if self.dry:
            return
        with transaction.atomic():
            if trash:
                with changing():
                    ops.trash(item, actor=None)
            for twin in twins:
                with changing():
                    ops.trash(twin, actor=None)
            mapped.trashed_at = timezone.now()
            mapped.save(update_fields=["trashed_at"])

    def _merged_twins(self, mapped, target):
        """The "(internal)" twins of a list or card table merged in Biwak
        into ``target`` (``mapped``: the list's mapping, now the target's)
        which weren't merged: they follow Basecamp's trashing and restoring
        of that list as they follow their original otherwise (decided
        2026-12-02 by the user, verification round 13: it stayed). As
        ``importer.models.twins()``, only those in the target's project,
        where the list was merged (decided 2026-12-03 by the user,
        verification round 14: a twin left in another project stays, as
        without the merge), and never the target itself: merged into its
        own twin, Basecamp's trashing of the list doesn't change the target
        (decided 2026-12-03, round 14: everything went to the trash)."""
        if mapped.basecamp_type not in {"Todolist", "Kanban::Board"}:
            return []
        found = []
        key = "Todolist" + INTERNAL
        for twin_type in (key, f"{key}::{target.project_id}"):
            twin_mapped, twin = self._mapping(twin_type, mapped.basecamp_id)
            if (
                isinstance(twin, Item)
                and MERGED_FROM not in twin_mapped.done
                and twin.pk != target.pk
                and twin.project_id == target.project_id
            ):
                found.append(twin)
        return found

    def _listing(self, bc_type, records):
        """Notes a listing of ``MISSING``'s ``bc_type`` read completely
        (its ``records``), or one not read (None)"""
        listed = self._listed.get(bc_type, set())
        if records is None or listed is None:
            self._listed[bc_type] = None
        else:
            self._listed[bc_type] = listed | {rec["id"] for rec in records}

    def _missing(self, project):
        """Check-in questions and email forwards of the Basecamp project
        missing from its listings, read completely, were trashed there
        (decided 2026-11-28 by the user): trashed here, now (Basecamp
        doesn't say when), by nobody, once, as what the recordings'
        listing has (``_trashed_recordings()``); restored when they're
        listed again (``_restored()``). Archived questions aren't missing:
        their listing is asked when something is. Only what came from this
        Basecamp project, wherever it is in Biwak now (decided 2026-11-29
        by the user, verification round 4: a forward moved into another
        imported project was trashed by its runs); rows which don't know
        theirs by what is in the project."""
        for bc_type, listed in self._listed.items():
            if listed is None:
                continue
            gone = list(
                ImportedObject.objects
                .filter(
                    Q(basecamp_bucket=self._bucket)
                    | Q(
                        basecamp_bucket=None,
                        object_id__in=Item.objects.filter(project=project).values("pk"),
                    ),
                    basecamp_type=bc_type,
                    content_type=ContentType.objects.get_for_model(Item),
                    deleted_at=None,
                    trashed_at=None,
                )
                .exclude(basecamp_id__in=listed)
                .order_by("pk")
            )
            archived = self._archived_ids(bc_type) if gone else set()
            for bc_id in (m.basecamp_id for m in gone):
                if bc_id in archived:
                    continue
                mapped, item = self._mapping(bc_type, bc_id)
                if item is not None:
                    self._trash(mapped, item, MISSING[bc_type], self._now)

    def _archived_ids(self, bc_type):
        found = set()
        for path in self._archived_listings[bc_type]:
            try:
                found |= {
                    rec["id"]
                    for rec in self.client.paginate(path, status="archived", fresh=True)
                }
            except api.NotFound:
                pass
        return found

    def _restored(self, bc_type, mapped, item, rec):
        """Restored in Basecamp after the import trashed it (decided
        2026-11-28 by the user, verification round 2: it stayed in the
        trash, was deleted after 30 days and never imported again):
        restored here, as Basecamp's change, unless somebody trashed it in
        Biwak after the import did. Inside a container trashed in Biwak it
        stays in the trash and comes back with the container. Either way
        the mapping forgets the trashing, so trashing it in Basecamp again
        is followed. A group (not an item) only forgets it: its to-dos
        come back with their own mappings (``_missing_groups()``)."""
        label = TRASHED.get(bc_type) or MISSING.get(bc_type, bc_type)
        if MERGED_FROM in mapped.done:
            # A list merged into another one in Biwak: that one stays as it
            # is (``_merged_list()``, ``_trash()``), its twin comes back
            for twin in self._merged_twins(mapped, item):
                self._bring_back(label, twin, rec)
            if not self.dry:
                mapped.trashed_at = None
                mapped.save(update_fields=["trashed_at"])
            return
        if not isinstance(item, Item):
            self.report.restored.append(f"{label}: {item.title}")
            if not self.dry:
                mapped.trashed_at = None
                mapped.save(update_fields=["trashed_at"])
            return
        self._bring_back(label, item, rec, mapped)

    def _bring_back(self, label, item, rec, mapped=None):
        """``_restored()``'s item out of the trash, when the import put it
        there; ``mapped``: its mapping, which forgets the trashing"""
        last = (
            Event.objects
            .filter(item=item, action=Action.TRASHED)
            .order_by("-created_at", "-pk")
            .first()
        )
        restore = (
            item.status == Status.TRASHED
            and last is not None
            and last.data.get("imported") == "basecamp"
        )
        if restore:
            self.report.restored.append(f"{label}: {item.title}")
        if self.dry:
            return
        with transaction.atomic():
            self._lock(item)
            parent = item.parent
            if restore and parent is not None and parent.status == Status.TRASHED:
                Item.objects.filter(pk=item.pk).update(trashed_at=parent.trashed_at)
            elif restore:
                with self._changing(rec, item, [Action.TRASHED]):
                    ops.restore(item, actor=None)
            if mapped is not None:
                mapped.trashed_at = None
                mapped.save(update_fields=["trashed_at"])

    def _archived_recordings(self, project_id):
        """Archived messages, docs, files and questions aren't imported
        (specs/archiving.md); the report lists the messages, docs and files,
        in a dry run too (Basecamp doesn't list archived questions there)"""
        for bc_type, label in ARCHIVED_SKIPPED.items():
            try:
                found = list(
                    self.client.paginate(
                        "/projects/recordings.json",
                        type=bc_type,
                        bucket=project_id,
                        status="archived",
                    )
                )
            except api.NotFound:
                continue
            for rec in found:
                title = rec.get("title") or rec.get("subject") or str(rec["id"])
                self.report.archived.append(f"{label}: {title}")

    def _project(self, rec):
        def create():
            project = project_ops.create_project(
                name=rec["name"],
                description=rec.get("description") or "",
                is_all_access=bool(rec.get("all_access", True)),
                actor=self.actor,
            )
            Project.objects.filter(pk=project.pk).update(
                created_at=parse_time(rec["created_at"])
            )
            return project

        fields = {
            "name": rec["name"],
            "description": rec.get("description") or "",
            "is_all_access": bool(rec.get("all_access", True)),
        }

        def update(project):
            self._project_fields(PROJECT, rec, project, fields)

        project = self._upsert(PROJECT, rec, create=create, update=update)
        self._note_fields(PROJECT, rec, fields)
        if (PROJECT, rec["id"]) in self._created:
            # Archived only at the first import, both ways (decided
            # 2026-11-28): after ``--archive`` Basecamp says so of the
            # project people work in, and archiving in Biwak sticks
            self._archived(project, rec)
        return project

    def _project_fields(self, bc_type, rec, project, fields):
        """A project's (or template's) fields Basecamp changed since the last
        run, compared with what it had then (noted on the mapping,
        ``done["fields"]``), so Biwak's changes of the others stay (decided
        2026-11-28 by the user, verification round 3: a change of the
        project in Basecamp undid every field changed in Biwak). Projects
        imported before this was noted get all of them once."""
        _mapped, done = self._done(bc_type, rec["id"])
        seen = done.get("fields")
        changed = {
            name: value
            for name, value in fields.items()
            if seen is None or name not in seen or seen[name] != value
        }
        if changed:
            with self._changing(rec, project, [Action.EDITED_PROJECT]):
                project_ops.update_project(project, actor=None, **changed)

    def _note_fields(self, bc_type, rec, fields):
        """What Basecamp had of the project's fields, for the next run's
        ``_project_fields()``"""
        if self.dry:
            return
        mapped, done = self._done(bc_type, rec["id"])
        if mapped is not None and done.get("fields") != fields:
            mapped.done = done | {"fields": fields}
            mapped.save(update_fields=["done"])

    def _archived(self, project, rec):
        """A new project or template archived as in Basecamp, by nobody at
        its time"""
        if rec.get("status") == "archived":
            with self._from_basecamp(rec):
                project_ops.archive_project(project, actor=None)

    def _dock(self, rec, project):
        """The tools we import (the schedule, chat and pings aren't); switched-off ones only with ``include_disabled``, otherwise
        the report tells what's in them"""
        tools = []
        self._listed, self._archived_listings = {}, defaultdict(list)
        for tool in rec.get("dock", []):
            if tool["name"] not in TOOL_NAMES:
                continue
            if tool.get("enabled") or self.include_disabled:
                tools.append(tool)
            else:
                self._switched_off(tool)
                if bc_type := MISSING_TOOLS.get(tool["name"]):
                    # Not read: nothing is missing from it
                    self._listing(bc_type, None)
        self._several(tools)
        for tool in tools:
            self.say(f"  {TOOL_NAMES[tool['name']]}")
            match tool["name"]:
                case "todoset":
                    self._todoset(tool["id"], project)
                case "kanban_board":
                    self._card_table(tool["id"], project)
                case "message_board":
                    self._message_board(tool["id"], project)
                case "vault":
                    self._vault(tool["id"], project, _Folder())
                case "questionnaire":
                    self._questionnaire(tool["id"], project)
                case "inbox":
                    self._inbox(rec["id"], tool["id"], project)

    def _several(self, tools):
        """Several tools of a kind are merged; the report names them"""
        by_kind = defaultdict(list)
        for tool in tools:
            by_kind[tool["name"]].append(tool.get("title") or str(tool["id"]))
        for name, titles in by_kind.items():
            if len(titles) > 1:
                self.report.several.append(
                    f"{self._project_name}, {TOOL_NAMES[name]}: "
                    + ", ".join(f'"{title}"' for title in titles)
                )

    def _switched_off(self, tool):
        """What's in a tool switched off in Basecamp, with one request; the
        report lists those which aren't empty"""
        name, tool_id = tool["name"], tool["id"]
        try:
            rec = self.client.get(f"{TOOL_PATHS[name]}/{tool_id}.json")
        except (api.NotFound, api.ApiError) as exc:
            self.problem(
                f"Switched-off tool {tool.get('title')!r} ({tool_id}) in"
                f" {self._project_name} not checked: {exc}"
            )
            return
        contents = tool_contents(name, rec)
        if contents:
            self.report.switched_off.append(
                f'{self._project_name}, {TOOL_NAMES[name]} "{tool.get("title")}":'
                f" {contents}"
            )

    # Shared by the kinds --------------------------------------------------------

    def _inherits(self, rec, parent_visible, label):
        """Whether a child of a visible container may be imported as it is:
        Biwak shows children of visible containers to clients and they have
        no switch of their own, so what was internal there goes into an
        internal container of its own (specs/import-basecamp.md)"""
        return not (parent_visible and not rec.get("visible_to_clients"))

    def _moved(self, label, rec, container, kind):
        bc_id = f" {rec['id']}" if rec.get("id") is not None else ""
        self.report.internal.append(
            f"{label}{bc_id} ({rec.get('title', '')!r}) into"
            f' {kind} "{container["title"]} (internal)"'
        )

    def _internal_folder(self, container, project, creator):
        """A function returning the top-level folder "<title> (internal)"
        for a folder visible to clients in a project (by default the
        folder's), created when first needed (None in a dry run, when it
        doesn't exist)"""
        found = {}

        def get(where=None, *, make=True):
            """``where``: the ID of the project; ``make``: whether something
            goes into it, else only one made before (``_twin()``)"""
            if where is None or (project is not None and where == project.pk):
                where = project
            else:
                where = Project.objects.get(pk=where)
            key = where.pk if where is not None else None
            if key not in found:

                def create(where, creating, title=None):
                    with creating():
                        return ops.create_folder(
                            project=where,
                            title=title or twin_title(container["title"]),
                            creator=creator,
                            parent=None,
                            visible=False,
                        )

                twin = self._twin(
                    "Vault::Internal", container, "Vault", where, create, make=make
                )
                if not make and twin is None:
                    return None
                found[key] = twin
            return found[key]

        get.container = container
        return get

    def _place(self, rec, label, folder, bc_type):
        """Where Basecamp has a folder, doc or file (``folder``) in Biwak:
        (parent, visible, whether that's the twin). Internal ones inside a
        visible folder go to its internal folder, in the project where they
        are (``_where()``); one which stays where it is (``_needs_twin()``,
        ``_follows_place()``) is ``(None, visible, None)`` without its twin:
        no twin is made for it. ``visible`` is what one staying where it is
        has in Biwak, which its children inherit: what is internal in
        Basecamp and goes into a folder staff moved into a visible one goes
        into the twin (decided 2026-11-29 by the user, verification round 8:
        it was visible to clients there)."""
        if not folder.nested:
            return None, bool(rec.get("visible_to_clients")), False
        if self._inherits(rec, folder.visible, label):
            return folder.item, folder.visible, False
        internal = folder.internal
        needed, found = self._needs_twin(bc_type, rec, folder.container)
        if (
            needed
            and isinstance(found, Item)
            and not self._follows_folder(bc_type, rec, found, folder, twinned=True)
        ):
            # Internal where staff put it
            needed = False
        twin = internal(self._where(found, folder.item), make=needed)
        if needed and self._not_in(found, twin):
            self._moved(label, rec, internal.container, "folder")
        visible = False
        if not needed and isinstance(found, Item):
            found.refresh_from_db(fields=["is_client_visible"])
            visible = found.is_client_visible
        if twin is None and not needed and not self.dry:
            return None, visible, None
        return twin, visible, True

    def _needs_twin(self, bc_type, rec, container):
        """(Whether the recording's internal item goes into the twin of
        ``container`` in this run, its item): new, or changed in Basecamp,
        or in a container this run makes visible (``_made_visible``) and
        still inside it (``_still_inside()``). Only then is a missing twin
        made (found 2026-11-29 in verification round 5: an empty one was
        made when staff had moved everything internal out)."""
        mapped, found = self._mapping(bc_type, rec["id"])
        if mapped is None:
            return True, None
        if not isinstance(found, Item):
            return False, found
        needed = not self._unchanged(mapped, rec) or (
            container in self._made_visible and self._still_inside(found, container)
        )
        return needed, found

    def _not_in(self, found, twin):
        """Whether the item (None: new) isn't in the twin yet (None in a
        dry run, when it doesn't exist yet), for the report: it names only
        what goes there in this run (decided 2026-11-29 by the user,
        verification round 4: it named every one, also those which
        stayed). One in another project stays there."""
        return (
            found is None
            or twin is None
            or (found.parent_id != twin.pk and found.project_id == twin.project_id)
        )

    def _in_made_visible(self, rec, parent_visible, container):
        """Whether the recording is internal inside a ``container`` this
        run makes visible: ``--since`` doesn't skip it, it may have to go
        into the twin (found 2026-11-29, verification round 4: it stayed,
        visible to clients)"""
        return (
            bool(container)
            and container in self._made_visible
            and not self._inherits(rec, parent_visible, "")
        )

    def _still_inside(self, item, container):
        """Whether the item is still in the container (``(type, ID)`` of a
        list, card table or top-level folder), in one of its groups or
        subfolders: what staff moved elsewhere stays there when Basecamp
        makes the container visible (decided 2026-11-29 by the user, found
        in verification round 5: it was pulled into the twin)"""
        original = self._find(*container)
        if not isinstance(original, Item):
            return False
        if self._inside(item, original):
            return True
        if self.dry:
            return False
        # Merged meanwhile into the list it's in: where its mapping points
        # now, read without following the merge, which is left to the
        # run's own copy of the list when something is written in it
        # (``_follow_lists()``; found 2026-12-04 among verification round
        # 15's risks: followed on this copy, the run's own never followed
        # again and its later to-dos went into the trashed source)
        now = (
            ImportedObject.objects
            .filter(basecamp_type=container[0], basecamp_id=container[1])
            .values_list("object_id", flat=True)
            .first()
        )
        if now in {None, original.pk}:
            return False
        target = Item.objects.filter(pk=now).first()
        return target is not None and self._inside(item, target)

    @staticmethod
    def _inside(item, container):
        """Whether the item is in the ``container`` item or below it"""
        return (
            item.parent_id == container.pk
            or Item.objects.descendants(container).filter(pk=item.pk).exists()
        )

    def _visibility(self, bc_type, rec, item, visible):
        """The visibility to clients of a container (a list, card table,
        top-level folder, check-in question, whose answers are inside)
        after this run: Basecamp's (``visible``) when it's new or Basecamp
        changed it since the last run (what Basecamp had then is noted on
        the mapping, ``done["visible"]``, ``_top_visibility()``), else what
        it has in Biwak, so staff's switch stays (decided 2026-11-29 by the
        user, verification round 5). Rows from before it was noted follow
        Basecamp once, at their next changed run. What children inherit.
        Messages, docs, files and forwards follow Basecamp's switch always
        (decided 2026-11-29 by the user: "the importer should follow
        Basecamp")."""
        key = (bc_type, rec["id"])
        if item is None or key in self._created:
            return visible
        item.refresh_from_db()
        if not item.has_switch:
            return visible
        if key in self._skipped:
            return item.visible_to_clients
        noted = self._noted(bc_type, rec).get("visible")
        if noted is None or noted != visible:
            return visible
        return item.visible_to_clients

    def _noted(self, bc_type, rec):
        """What the recording's mapping notes (``ImportedObject.done``)"""
        mapped = self._mappings.get((bc_type, rec["id"]))
        return mapped.done if mapped is not None else {}

    def _note(self, bc_type, rec, **done):
        """Notes ``done`` on the recording's mapping (None removes)"""
        mapped = self._mappings.get((bc_type, rec["id"]))
        if self.dry or mapped is None:
            return
        noted = {
            name: value
            for name, value in (mapped.done | done).items()
            if value is not None
        }
        if noted != mapped.done:
            self._save_mapping(bc_type, rec["id"], done)

    def _container_visible(self, bc_type, rec, item, visible, *, switch=True):
        """A list's, card table's or top-level folder's visibility after
        this run (``_visibility()``); notes one Basecamp's change makes
        visible to clients (``_made_visible``), before
        ``_top_visibility()``, so a dry run knows it too; a folder also by
        moving it, a subfolder too (without ``switch``: as visible as
        where it goes; found 2026-12-22 in verification round 39: what's
        internal and unchanged in it became visible with it). Remembered on the
        mapping until its children are done (``_children_done()``): a run
        stopped among them goes on with them (found 2026-11-29 in
        verification round 5: its unchanged internal children stayed
        visible to clients for good)."""
        if switch:
            visible = self._visibility(bc_type, rec, item, visible)
        key = (bc_type, rec["id"])
        if item is None or key in self._created or not visible:
            return visible
        remembered = self._noted(bc_type, rec).get("made_visible")
        if remembered or not item.is_client_visible:
            self._made_visible.add(key)
            self._note(bc_type, rec, made_visible=True)
        return visible

    def _children_done(self, bc_type, rec):
        """A container's children were read: what made it visible needn't be
        remembered any longer (``_container_visible()``)"""
        if self._noted(bc_type, rec).get("made_visible"):
            self._note(bc_type, rec, made_visible=None)

    def _twin_key(self):
        """The Basecamp key of the list or card table being imported"""
        board = self._container_is_board
        return ("Kanban::Board" if board else "Todolist", self._container["id"])

    def _where(self, found, parent):
        """The project ID of what was imported from the recording (``found``;
        it may have been moved to another project in Biwak), else of
        ``parent`` (None for neither): an internal one goes into the twin
        there (decided 2026-11-28 by the user, never moving across
        projects)"""
        if isinstance(found, Item):
            return found.project_id
        return parent.project_id if parent is not None else None

    def _project_of(self, parent, project):
        """Where something new in ``parent`` goes: the folder may have moved
        to another project in Biwak (decided 2026-11-28: the import follows
        it)"""
        return parent.project if parent is not None else project

    def _parent_gone(self, parent, nested, twinned):
        """Whether the folder something goes into was deleted in Biwak (a
        dry run has none for what it would create; ``twinned`` None: it
        stays where it is, ``_place()``)"""
        return nested and parent is None and twinned is not None and not self.dry

    def _internal_list(
        self, todo_rec, group, creator, where=None, *, make=True, later=False
    ):
        """The internal list "<list> (internal)" of the list (or card
        table) being imported in a project (``where``, by default the
        list's), and the group of that title in it (created when needed;
        in a dry run None for what doesn't exist). ``make``: whether
        something goes into it, else only one made before (``_twin()``)."""
        container = self._container
        bc_type = "Kanban::Board" if self._container_is_board else "Todolist"
        where = where or self._container_project
        key = (bc_type, container["id"], where.pk if where is not None else None)
        item = self._internal_lists.get(key, UNKNOWN)
        if item is UNKNOWN:

            def create(where, creating, title=None):
                with creating():
                    item = ops.create_list(
                        project=where,
                        title=title or twin_title(container["title"]),
                        creator=creator,
                        visible=False,
                    )
                    if self._container_is_board:
                        ops.update_list(item, actor=creator, view=TodoList.View.BOARD)
                return item

            twin = self._twin(
                "Todolist::Internal", container, bc_type, where, create, make=make
            )
            if not make and twin is None:
                return None, None
            if twin is None or not twin.is_client_visible:
                # Never kept when clients see it (the twin merged into its
                # original): ``_twin()`` decides each time
                self._internal_lists[key] = twin
            item = twin
        if item is None or group is None:
            return item, None
        if later and not self.dry:
            # Found or made with the to-do, under its lock (``_group_in()``)
            return item, _TwinGroup(group, self._group_key)
        return item, self._internal_group(item, group)

    def _twin(self, bc_type, container, original_type, where, create, *, make=True):
        """The internal twin of a visible list, card table or folder
        (``original_type``, its type) in the project ``where``:
        ``_upsert()``. The one mapped as ``bc_type`` is made with the
        original, in its project; one in another project (something moved
        there in Biwak and made internal in Basecamp, decided 2026-11-28 by
        the user: the import never moves across projects) is mapped as
        "``bc_type``::<project pk>". One made for an original in Biwak's
        trash is in the trash with it, with its ``trashed_at``, and comes
        back with it (found 2026-11-28 in the verification's risks: an
        internal to-do went into an active twin; the twins follow their
        originals, ``importer.models.twins()``). Without ``make`` only
        one made before, else None. One deleted in Biwak is made again
        when something goes into it (decided 2026-11-29 by the user, found
        among verification round 8's risks: nothing moved, the report said
        it went there); the dry run counts it as created. That's the
        import's reaction to Biwak's change: now, by nobody (verification
        round 9: it was dated at the container's creation in Basecamp, by
        the creator of what went into it), and noted on its mapping
        (``done["made_again"]``) for its groups (``_internal_group()``).
        One merged in Biwak into a visible list other than its original is
        replaced by that list's twin, in its project
        (``_shown_by_merge()``); without ``make`` it's None, never the
        visible list. That list imported from Basecamp has one twin, its
        own: the merged twin's mapping adopts the one it has, and a new one
        is its own too, which its own internal to-dos take (decided
        2026-12-03 by the user: two lists of the same name)."""
        original = self._find(original_type, container["id"])
        key = bc_type
        if where is not None and original is not None:
            _mapped, found = self._mapping(bc_type, container["id"])
            there = found.project_id if found is not None else original.project_id
            if there != where.pk:
                key = f"{bc_type}::{where.pk}"
        mapped, found = self._mapping(key, container["id"])
        shown = self._shown_by_merge(mapped, found, original)
        if not make and (mapped is None or shown):
            # Merged into a list clients see: not where internal ones go,
            # whether something goes there or not (found 2026-12-03 among
            # verification round 14's risks: kept for the run, the next
            # new internal one went into the visible list)
            return None
        shared, own = self._shared_twin(
            bc_type, key, container, mapped, found if make and shown else None
        )
        if shared is not UNKNOWN:
            return shared
        if self._dry_twin_again(key, container["id"]):
            return None
        made_again = make and mapped is not None and found is None
        target = found if make and shown else None
        done = {}
        if made_again or target is not None:
            # Taken for new; the old mapping is deleted in the new twin's
            # transaction, which notes what it was made for (found
            # 2026-12-03 among verification round 14's risks: deleted
            # before it, a run stopped in between lost both)
            self._mappings[key, container["id"]] = None
            if made_again:
                done["made_again"] = timezone.now().isoformat()
            if target is not None:
                # Still the merge's: named after the target, not its
                # original (``_twins()``), nor following it into the trash
                # (``twins()``)
                done[MERGED_FROM] = mapped.done[MERGED_FROM]
        if target is not None:
            where = target.project

        def made():
            if done:
                ImportedObject.objects.filter(pk=mapped.pk).delete()
            if target is not None:
                item = create(where, self._now, title=twin_title(target.title))
                Event.objects.filter(item=item).update(actor=None)
            elif made_again:
                item = create(where, self._now)
                Event.objects.filter(item=item).update(actor=None)
            else:
                item = create(
                    where, partial(importing, at=parse_time(container["created_at"]))
                )
                self._stamp(item, container)
            self._made_own(own, item, target, original)
            return item

        counts = self.report.counts[KINDS[bc_type]]
        created = counts["created"]
        twin = self._upsert(
            key, container, create=made, into=where, texts=False, done=done
        )
        self._dry_made(key, container["id"], own, counts["created"] > created)
        if twin is not None:
            self._made_again_at(twin, own[2] if own else self._noted(key, container))
        return twin

    def _made_again_at(self, twin, done):
        """Notes when the twin was made again (``done``: its mapping's
        notes), for its groups (``_internal_group()``)"""
        if when := done.get("made_again"):
            self._twins_made_again[twin.pk] = dt.datetime.fromisoformat(when)

    def _shared_twin(self, bc_type, key, container, mapped, target):
        """For ``_twin()``: the twin merged into ``target``, a list clients
        see, and the target's own twin are one (decided 2026-12-03 by the
        user). (the twin to return, else ``UNKNOWN``; the target's own
        twin's key, mapping and ``done`` when a new twin is the target's
        own too, else None). Not for ``target`` None."""
        own = self._own_twin(bc_type, target) if target is not None else None
        if own is None:
            return UNKNOWN, None
        own_mapped, own_twin = self._mapping(*own)
        if isinstance(own_twin, Item) and not own_twin.is_client_visible:
            # The target's own twin: the merged twin's mapping points there
            # now, still noted as the merge's
            if not self.dry:
                ImportedObject.objects.filter(pk=mapped.pk, object_id=target.pk).update(
                    object_id=own_twin.pk
                )
            mapped.object_id = own_twin.pk
            self._read_through((key, container["id"]), own_twin.pk)
            return own_twin, None
        if own_twin is not None:
            # Its own one is visible to clients (merged into the target): a
            # twin of the merge's alone
            return UNKNOWN, None
        if self.dry and own in self._dry_twins:
            # The dry run made it for the target already
            return None, None
        # Made now, the target's own too (made again when staff deleted it)
        own_done = {}
        if own_mapped is not None:
            own_done["made_again"] = timezone.now().isoformat()
            self._mappings[own] = None
        return UNKNOWN, (own, own_mapped, own_done)

    def _made_own(self, own, item, target, original):
        """The twin ``item`` made now follows its original (``original``)
        into the trash, or is the target's own (``_shared_twin()``'s
        ``own``), following the target, replacing a mapping to one deleted"""
        if own is None:
            self._trashed_with(item, original)
            return
        self._trashed_with(item, target)
        key, mapped, done = own
        if mapped is not None:
            ImportedObject.objects.filter(pk=mapped.pk).delete()
        self._remember(*key, item, done=done)

    def _dry_made(self, key, bc_id, own, created):
        """A dry run's twin it made (``created``), which another list
        sharing it reads later in the run (``_dry_twin_again()``); lists'
        only"""
        if not (self.dry and created and key.startswith("Todolist::Internal")):
            return
        self._dry_twins.setdefault((key, bc_id), None)
        if own is not None:
            # Read again by the target's own path, which a real run counts
            # as updated (its mapping without its state)
            self._dry_twins[own[0]] = "updated"

    def _trashed_with(self, item, followed):
        """A twin made now for a list in Biwak's trash (``followed``, in
        its project) is in the trash with it (``_twin()``)"""
        if (
            followed is not None
            and followed.status == Status.TRASHED
            and followed.project_id == item.project_id
        ):
            item.status, item.trashed_at = Status.TRASHED, followed.trashed_at
            Item.objects.filter(pk=item.pk).update(
                status=item.status, trashed_at=item.trashed_at
            )

    def _dry_twin_again(self, key, bc_id):
        """Whether the dry run made the twin already, for the other list
        sharing it (``_shared_twin()``): counted as a real run counts it"""
        if not self.dry or (key, bc_id) not in self._dry_twins:
            return False
        counted = self._dry_twins[key, bc_id]
        if counted is not None:
            self._count(key, counted)
            self._dry_twins[key, bc_id] = None
        return True

    def _own_twin(self, bc_type, target):
        """The mapping key (type, Basecamp ID) of the "(internal)" twin of
        the list ``target`` in its project, as ``_twin()`` keys it for the
        target's own Basecamp list or card table, or None for a list not
        imported from Basecamp"""
        own = (
            ImportedObject.objects
            .filter(
                content_type=ContentType.objects.get_for_model(Item),
                object_id=target.pk,
                basecamp_type__in=["Todolist", "Kanban::Board"],
            )
            .exclude(done__has_key=MERGED_FROM)
            .values_list("basecamp_id", flat=True)
            .first()
        )
        if own is None:
            return None
        _mapped, found = self._mapping(bc_type, own)
        if found is not None and found.project_id != target.project_id:
            return f"{bc_type}::{target.project_id}", own
        return bc_type, own

    def _shown_by_merge(self, mapped, found, original):
        """Whether the twin (``mapped``, ``found``) was merged in Biwak into
        a list visible to clients other than its original's: what is
        internal in Basecamp goes into a new "(internal)" twin of that
        list, by the import (decided 2026-12-02 by the user, verification
        round 13: it went into the visible list); the twin merged into its
        original (or into the list the original was merged into) brings
        it there, as the merge did (round 12)"""
        return (
            mapped is not None
            and MERGED_FROM in mapped.done
            and isinstance(found, Item)
            and found.is_client_visible
            and (original is None or found.pk != original.pk)
        )

    def _internal_group(self, item, group, group_key=None, *, make=True):
        """The twin of the group being imported (``group_key``, by default
        ``_group_key``) in the internal list ``item``: by its mapping, so a
        group renamed in Basecamp isn't doubled (found 2026-11-28); by its
        title for twins made before they had one; made when missing. None
        (ungrouped) when deleted in Biwak. The mapping of one in another
        list's twin (in another project, ``_twin()``; or in the new twin of
        a twin merged into a list clients see, ``_shown_by_merge()``) is
        "<type>::Internal::<project pk>"; one pointing at a group of
        another list still is replaced (made in a twin merged meanwhile by
        a run before verification round 15's fix, which stopped every
        later run). Without ``make`` it writes nothing: ``UNKNOWN`` for
        one it would make (``_group_in()``)."""
        bc_type, bc_id = group_key or self._group_key
        key = bc_type + INTERNAL
        mapped, found = self._mapping(key, bc_id)
        if found is not None and found.todolist_id != item.pk:
            key = f"{key}::{item.project_id}"
            mapped, found = self._mapping(key, bc_id)
        if found is not None and found.todolist_id != item.pk:
            found = None
        elif mapped is not None and found is None:
            made_again = self._twins_made_again.get(item.pk)
            if made_again is None or mapped.imported_at >= made_again:
                return None
            # Deleted with its twin, made again with it (``_twin()``), in
            # this run or a later one (verification round 9: only in the
            # same run); one deleted in the twin made again stays deleted
            if make and not self.dry:
                mapped.delete()
                self._mappings[key, bc_id] = None
        if found is None:
            found = item.todolist.groups.filter(title=group.title).first()
            if not make:
                return UNKNOWN if found is None else found
            if found is None and not self.dry:
                found = ops.create_group(
                    todolist=item.todolist,
                    title=group.title,
                    color=group.color,
                    stale_after=group.stale_after,
                )
            if found is not None and not self.dry:
                self._remember(key, bc_id, found)
        return found

    def _group_in(self, todolist, group, *, make=True):
        """The group a to-do goes into in ``todolist``: ``group``, or for a
        ``_TwinGroup`` its twin there (``_internal_group()``), found or made
        under the to-do's lock, in the list as it is then"""
        if not isinstance(group, _TwinGroup):
            return group
        return self._internal_group(todolist, group.group, group.key, make=make)

    def _rename_twin(self, bc_type, rec, **fields):
        """The internal twins of a visible list, card table or folder (its
        group, column) renamed in Basecamp follow it (found 2026-11-28:
        they kept the old name), as Basecamp's change; those in other
        projects too"""
        for twin in self._twins(bc_type, rec):
            if isinstance(twin, Group):
                ops.update_group(twin, title=fit(rec["title"], GROUP_TITLE), **fields)
                continue
            title = twin_title(rec["title"])
            with self._changing(rec, twin, [Action.EDITED]):
                if twin.kind == Kind.FOLDER:
                    file_ops.update_folder(twin, actor=None, title=title)
                else:
                    ops.update_list(twin, actor=None, title=title)

    def _twins(self, bc_type, rec):
        """The internal twins of the recording, in any project; not one
        merged in Biwak into another list, whose mapping is that list's now
        (``_merged_list()``)"""
        key = bc_type + INTERNAL
        kinds = (
            ImportedObject.objects
            .filter(
                Q(basecamp_type=key) | Q(basecamp_type__startswith=f"{key}::"),
                basecamp_id=rec["id"],
            )
            .exclude(done__has_key=MERGED_FROM)
            .values_list("basecamp_type", flat=True)
        )
        return [
            twin for kind in kinds if (twin := self._find(kind, rec["id"])) is not None
        ]

    def _merged_list(self, bc_type, rec):
        """Whether the list (card table, "(internal)" twin) was merged in
        Biwak into the list its mapping points at now
        (``importer.models.list_merged()``): its to-dos, groups and twins'
        go there, new ones too, as for a merged project (``_merged()``),
        but Basecamp's changes of the list itself (its title, description,
        visibility, archiving, trashing) don't change that list (decided
        2026-12-02, verification round 12: a later run moved the merged
        to-dos back into the trashed source)"""
        mapped = self._mappings.get((bc_type, rec["id"]))
        return mapped is not None and MERGED_FROM in mapped.done

    def _touch(self, bc_type, rec):
        """Whether what ``_upsert()`` returned for the recording may be
        written on (its visibility, completion, assignees, archiving, times):
        not in a dry run (found 2026-11-28: it wrote on what was imported
        before), and not when it was skipped as unchanged since the last
        run, which may have been changed in Biwak since and isn't touched at
        all (decided 2026-11-28: Biwak's change stays; found 2026-11-27:
        every rerun reset their times)"""
        return not self.dry and (bc_type, rec["id"]) not in self._skipped

    def _restamp(self, bc_type, item, rec):
        """``_stamp()`` after ``_upsert()``, not for what it skipped"""
        if self._touch(bc_type, rec):
            self._stamp(item, rec)

    def _stamp(self, item, rec):
        """The original times; the operations wrote now. Not on Biwak's
        next to-do matched to Basecamp's, which keeps its own (found
        2026-11-29 in verification round 7: its creation was moved back)"""
        if item.pk in self._matched_items:
            return
        with self._locked(item):
            Item.objects.filter(pk=item.pk).update(
                created_at=parse_time(rec["created_at"]),
                updated_at=parse_time(rec.get("updated_at") or rec["created_at"]),
            )

    def _from_basecamp(self, rec):
        """A change brought over from Basecamp: at its time, without a
        person, noted as the import's (``importing(noted=)``). Basecamp says
        when a recording changed, never who changed it; in the creator's
        name, a to-do's creator who had left months before "edited" it
        (decided 2026-11-28)."""
        return importing(at=parse_time(rec.get("updated_at")), noted="basecamp")

    def _changing(self, rec, target, actions, *, when=None):
        """Basecamp's change of ``target`` (an item, or a project or
        template), which may undo a change made in Biwak: when the
        target's last event of ``actions`` (None: any) is newer than
        Basecamp's change
        (``when``, by default its ``updated_at``), it happens now, without
        a person, noted as the import's (decided 2026-11-27 for completing,
        2026-11-28 by the user for every field: at Basecamp's time it would
        sort before what it undoes); otherwise ``_from_basecamp()``"""
        if when is None:
            when = parse_time(rec.get("updated_at"))
        if self._undoes_biwak(target, actions, when):
            return self._now()
        return self._from_basecamp(rec)

    def _now(self):
        """The import's own change, now"""
        return importing(at=timezone.now(), noted="basecamp")

    def _top_visibility(self, bc_type, item, visible, rec, *, basecamp=None):
        """What the operations created is visible as the creator is a
        client (messages); the importer sets ``visible``: Basecamp's for
        messages, docs, files and forwards, always; a container's after
        ``_visibility()`` (Basecamp's when it changed it), noting what
        Basecamp had (``basecamp``) for the next run, with its state
        (``_settle()``).
        Undoing a switch in Biwak (``--full``: switching doesn't change
        ``updated_at``) happens now (``_changing()``)."""
        if (bc_type, rec["id"]) not in self._created:
            # Created in this run: as the operation left it (a query less
            # per item on the first run)
            item.refresh_from_db()
        if not item.has_switch:
            return
        if item.visible_to_clients != visible:
            with self._changing(rec, item, [Action.VISIBILITY_CHANGED]):
                ops.set_visibility(item, visible=visible, actor=None)
            if basecamp is not None:
                # Noted with the switch: a run stopped before the container
                # is stored as read would follow Basecamp again, over a
                # switch staff made in between (found 2026-11-29 in
                # verification round 5)
                self._note(bc_type, rec, visible=basecamp)
        if basecamp is not None:
            # Otherwise noted once the recording was read completely
            # (``_settle()``, in the same query as its state): a run
            # stopped before follows Basecamp's again, which changes
            # nothing
            self._visible_seen[bc_type, rec["id"]] = basecamp

    def _shown_again(self, bc_type, item, visible, rec, *, moves=False):
        """Reports a message, doc or file staff made internal in Biwak which
        Basecamp's switch (``visible``) shows to clients again, always
        followed where it changed there, and how many comments written in
        Biwak they see with it (decided 2026-12-22 by the user, verification
        round 39: the report didn't say it). Before the run changes it, so a
        dry run says the same. Not one internal from Basecamp until now: its
        last switch isn't Biwak's. One staff moved counts too: internal
        where they put it, or at the top level since (a move out of a folder
        turns the switch off), when the run moves it to where clients see it
        (``moves``) or turns its switch on."""
        key = (bc_type, rec["id"])
        if (
            item is None
            or not visible
            or key in self._created | self._skipped
            or not (item.has_switch or moves)
            or item.is_client_visible
        ):
            return
        switched = item.has_switch and self._biwaks_last(
            item, Action.VISIBILITY_CHANGED
        )
        if not switched and (
            item.kind == Kind.MESSAGE
            or not self._noted(bc_type, rec).get("visible", True)
            or not self._biwaks_last(item, Action.MOVED)
        ):
            return
        entry = (
            f"{self._project_name}: {TRASHED[bc_type]} {rec['id']} ({title_of(rec)!r})"
        )
        written = (
            Comment.objects
            .filter(item=item, deleted_at=None)
            .exclude(
                pk__in=ImportedObject.objects.filter(
                    content_type=ContentType.objects.get_for_model(Comment)
                ).values("object_id")
            )
            .count()
        )
        if written:
            comments = _amount(written, "comment", "comments")
            entry += f", with {comments} written in Biwak"
        self.report.shown_again.append(entry)

    def _biwaks_last(self, item, action):
        """Whether the item's last event of ``action`` was made in Biwak,
        not by the import"""
        last = (
            Event.objects
            .filter(item=item, action=action)
            .order_by("-created_at", "-pk")
            .first()
        )
        return last is not None and "imported" not in last.data

    def _status(self, item, rec):
        """Lists stay archived (to-dos are completed, not archived)"""
        archived = rec.get("status") == "archived"
        if archived and item.status == Status.ACTIVE:
            change = ops.archive
        elif not archived and item.status == Status.ARCHIVED:
            change = ops.unarchive
        else:
            # Nothing to change: no query for what it would undo
            return
        with self._changing(rec, item, [Action.ARCHIVED, Action.UNARCHIVED]):
            change(item, actor=None)

    def _comments(self, rec, item, *, path=None, bc_type="Comment"):
        """``path`` and ``bc_type``: an email forward's replies. Whether
        all were read (``--since`` skips older ones)."""
        if self.since and self._skip(rec):
            return False
        count = comment_count(rec)
        if count == 0:
            # None: those imported were trashed
            self._comments_gone(item, bc_type, [])
            return True
        path = path or f"/recordings/{rec['id']}/comments.json"
        try:
            # The listing may be fresher than the comments' cached answer
            # (``--answers-max-age``): changed after it, or with a count it
            # doesn't have, they're read again (found 2026-11-28: a comment
            # added in between was missed, the fresh count stored)
            comments = list(
                self.client.paginate(path, newer_than=parse_time(rec.get("updated_at")))
            )
            if count is not None and len(comments) != count:
                comments = list(self.client.paginate(path, newer_than=timezone.now()))
        except api.NotFound:
            return True
        self._comments_gone(item, bc_type, comments)
        self._preload(bc_type, comments)
        complete = True
        for comment in comments:
            if self._skip(comment):
                # Only one that isn't in Biwak as it is in Basecamp leaves
                # the recording unread (found 2026-11-28, round 2: those
                # imported before did too, so every later run took the
                # recording for changed and undid Biwak's work)
                mapped, _found = self._mapping(bc_type, comment["id"])
                if mapped is None or mapped.basecamp_updated_at != parse_time(
                    comment.get("updated_at")
                ):
                    complete = False
                continue
            author = self._user(comment.get("creator"))
            when = parse_time(comment["created_at"])

            def create(comment=comment, author=author, when=when):
                content = (
                    self._md(
                        comment.get("content"),
                        comment.get("content_attachments"),
                        project=item.project,
                        author=author,
                        item=item,
                    )
                    or EMPTY_COMMENT
                )
                updated = parse_time(comment.get("updated_at")) or when
                if item.pk in self._matched_items and self._undoes_biwak(
                    item, [Action.CREATED], when
                ):
                    # On Biwak's next to-do matched to Basecamp's, older
                    # than the to-do: now, the import's time, still the
                    # author's (decided 2026-11-29 by the user, verification
                    # round 8: commented before the to-do existed)
                    when = updated = timezone.now()
                with importing(at=when):
                    created = ops.add_comment(item, author=author, content=content)
                if not self._who_sees(item).filter(pk=author.pk).exists():
                    # Commenting subscribes the author, who may have lost
                    # access in Biwak since
                    Subscription.objects.filter(item=item, user=author).delete()
                Comment.objects.filter(pk=created.pk).update(
                    created_at=when, updated_at=updated
                )
                return created

            self._upsert(bc_type, comment, create=create, into=item)
        return complete

    def _comments_gone(self, item, bc_type, comments):
        """Imported comments of the item missing from its comments in
        Basecamp, read completely, were trashed there: only listed in the
        report (decided 2026-11-28 by the user), they stay. Not asked for
        an item made in this run, which has none."""
        if item is None or item.pk in self._created_items:
            return
        gone = ImportedObject.objects.filter(
            basecamp_type=bc_type,
            content_type=ContentType.objects.get_for_model(Comment),
            object_id__in=Comment.objects.filter(item=item).values("pk"),
            deleted_at=None,
        ).exclude(basecamp_id__in=[comment["id"] for comment in comments])
        for comment in (
            Comment.objects
            .filter(pk__in=gone.values("object_id"))
            .select_related("author")
            .order_by("created_at", "pk")
        ):
            text = " ".join(comment.content.split())
            text = text if len(text) <= 60 else text[:59] + "\N{HORIZONTAL ELLIPSIS}"
            self.report.comments_trashed.append(
                f"{item.title}: {comment.author}, {text}"
            )

    def _subscriptions(self, rec, item, *, new):
        """Subscribers as in Basecamp, who can see the item, until the
        recording was read completely once. Later runs (not ``new``) only
        add them: nobody is removed, and who unsubscribed in Biwak isn't
        subscribed again (decided 2026-11-28 by the user,
        verification round 2: Biwak's subscriptions were replaced). People
        deactivated in Biwak stay subscribed but aren't anew
        (``subscribe()``), counted in the report (decided 2026-12-22 by the
        user, verification round 39)."""
        if self.dry or not rec.get("subscription_url"):
            return
        try:
            data = self.client.get(f"/recordings/{rec['id']}/subscription.json")
        except api.NotFound:
            return
        users = [self._user(p) for p in data.get("subscribers", [])]
        with self._locked(item):
            users = list(self._who_sees(item).filter(pk__in=[u.pk for u in users if u]))
            if new:
                Subscription.objects.filter(item=item).exclude(user__in=users).delete()
            for user in users:
                subscribe(user, item, added_by=self.actor, explicit=new)
            self._not_subscribed(item, [u for u in users if u.deactivated_here])

    def _not_subscribed(self, item, people):
        """Counts those of the people deactivated in Biwak who would be
        subscribed otherwise: not who is, or unsubscribed"""
        for user in people:
            if not (
                Subscription.objects.filter(item=item, user=user).exists()
                or Unsubscription.objects.filter(item=item, user=user).exists()
            ):
                name = f"{user.get_full_name()} <{user.email}>"
                self.report.not_subscribed[name] += 1

    def _who_sees(self, item):
        """Who sees the item, inactive people too (most imported people
        are, waiting to be activated), as if they were active: only they
        are subscribed (found 2026-11-28 in verification round 3: later
        runs subscribed members removed in Biwak again)"""
        item = Item.objects.get(pk=item.pk)
        return people_who_see(item.project, item.is_client_visible, active=False)

    def _assignees(self, bc_type, rec, item, *, new=False):
        """(Whom to assign, whom to take off) for Basecamp's assignees.
        ``new``: a to-do just created (or, dry, to create) has nobody
        assigned. People deactivated in Biwak aren't assigned (who is stays
        so); taken off here, their to-do was handed over: who was assigned
        in Biwak (``assigned_by``, which the import leaves empty) stays,
        though Basecamp doesn't have them. Reported (decided 2026-12-22 by
        the user, verification round 39: the to-do went back to who left)."""
        people = (self._user(person) for person in rec.get("assignees", []))
        wanted = list(dict.fromkeys(user for user in people if user))
        current = (
            {}
            if new
            else {
                assignment.user: assignment.assigned_by_id
                for assignment in item.todo.assignment_set.select_related("user")
            }
        )
        missing = [user for user in wanted if user not in current]
        removed = [user for user in current if user not in wanted]
        gone = [user for user in missing if user.deactivated_here]
        if not gone:
            return missing, removed
        kept = [user for user in removed if current[user] is not None]
        entry = (
            f"{self._project_name}: {TITLED[bc_type]} {rec['id']}"
            f" ({title_of(rec)!r}): not assigned {', '.join(map(str, gone))}"
        )
        if kept:
            entry += f", kept {', '.join(map(str, kept))}"
        self.report.deactivated.append(entry)
        return (
            [user for user in missing if user not in gone],
            [user for user in removed if user not in kept],
        )

    def _sync_assignees(self, bc_type, rec, item, actor, *, new=False):
        missing, removed = self._assignees(bc_type, rec, item, new=new)
        for user in missing:
            try:
                # Basecamp doesn't say who assigned
                ops.assign(item, [user], actor=actor, assigned_by={})
            except ValueError as exc:
                self.problem(f"Not assigned: {exc}")
        if removed:
            ops.unassign(item, removed, actor=actor)

    # To-do lists --------------------------------------------------------------------

    def _todoset(self, todoset_id, project):
        lists = []
        for status in ({}, {"status": "archived"}):
            lists += self.client.paginate(
                f"/todosets/{todoset_id}/todolists.json", **status
            )
        self._preload("Todolist", lists)
        for rec in sorted(lists, key=lambda r: r.get("position", 0)):
            self._todolist(rec, project)

    def _todolist(self, rec, project):
        creator = self._user(rec.get("creator"))
        visible = bool(rec.get("visible_to_clients"))

        def create():
            with importing(at=parse_time(rec["created_at"])):
                return ops.create_list(
                    project=project,
                    title=fit(rec["title"]),
                    creator=creator,
                    description=with_full_title(
                        rec["title"],
                        self._md(
                            rec.get("description"),
                            rec.get("description_attachments"),
                            project=project,
                            author=creator,
                        ),
                    ),
                    visible=visible,
                )

        def update(item):
            self._rename_twin("Todolist", rec)
            if self._merged_list("Todolist", rec):
                return
            text = self._md(
                rec.get("description"),
                rec.get("description_attachments"),
                project=project,
                author=item.creator,
                item=item,
            )
            text = with_full_title(rec["title"], text)
            with self._changing(rec, item, [Action.EDITED]):
                ops.update_list(
                    item, actor=None, title=fit(rec["title"]), description=text
                )
            self._link(item, text, item.creator)

        item = self._upsert("Todolist", rec, create=create, update=update, follow=True)
        basecamp, visible = (
            visible,
            self._container_visible("Todolist", rec, item, visible),
        )
        if item is not None and self._merged_list("Todolist", rec):
            # The list it was merged into keeps its own
            visible = item.visible_to_clients
        elif item is not None and self._touch("Todolist", rec):
            self._top_visibility("Todolist", item, visible, rec, basecamp=basecamp)
            self._status(item, rec)
            self._stamp(item, rec)
        if ("Todolist", rec["id"]) in self._gone:
            return
        self._list_content(rec, item, visible, project)
        self._children_done("Todolist", rec)
        self._follow("Todolist", rec, item, comments=False)

    def _list_content(self, rec, item, visible, project):
        """Its to-dos and the groups with theirs"""
        self._container, self._container_is_board = rec, False
        self._visible_meanwhile = {}
        self._container_recs["Todolist", rec["id"]] = rec
        self._container_project = item.project if item is not None else project
        self._todos(rec["id"], item, None, visible, project)
        try:
            groups = list(
                self.client.paginate(f"/todolists/{rec['id']}/groups.json", fresh=True)
            )
        except api.NotFound:
            groups = []
        else:
            self._missing_groups(rec["id"], item, groups, GROUP)
        self._preload(GROUP, groups)
        for group_rec in sorted(groups, key=lambda r: r.get("position", 0)):
            self._group(group_rec, item, visible, project, rec_type=GROUP)

    def _missing_groups(self, list_id, item, groups, rec_type):
        """Groups of the list (``rec_type`` ``GROUP``; or columns of the card
        table, ``COLUMN``, decided 2026-11-29 by the user: followed like
        groups, with their cards) missing from Basecamp's listing, read
        completely, were trashed there with their to-dos (decided
        2026-11-28 by the user): Biwak has no trash for groups, so their
        imported to-dos are trashed (also those in the group's twin in the
        "(internal)" list) at the project's end, ``_missing_groups_todos()``,
        now, by nobody, once each, the group stays; when
        it's listed again, its to-dos come back with their own mappings
        (``_restored()``). Archived groups aren't missing: their listing
        is asked when something is. The group's mapping notes it trashed
        only once its to-dos are: a run stopped before the project's end
        finds it missing again (found 2026-11-29 in verification round 5:
        its to-dos were never trashed). Only this Basecamp project's groups
        (``_missing()``): one moved to another Basecamp project is that
        one's, wherever its list is (found 2026-11-29 after verification
        round 6: the runs of both trashed and restored it by turns)."""
        if item is None or item.pk in self._created_items:
            return
        listed = {rec["id"] for rec in groups}
        gone = list(
            ImportedObject.objects
            .filter(
                Q(basecamp_bucket=self._bucket) | Q(basecamp_bucket=None),
                basecamp_type=rec_type,
                content_type=ContentType.objects.get_for_model(Group),
                object_id__in=Group.objects.filter(todolist=item.todolist).values("pk"),
                deleted_at=None,
                trashed_at=None,
            )
            .exclude(basecamp_id__in=listed)
            .order_by("pk")
        )
        if not gone:
            return
        try:
            # Columns aren't archived
            if rec_type == GROUP:
                listed |= {
                    rec["id"]
                    for rec in self.client.paginate(
                        f"/todolists/{list_id}/groups.json",
                        status="archived",
                        fresh=True,
                    )
                }
        except api.NotFound:
            pass
        for mapped in gone:
            if mapped.basecamp_id in listed:
                continue
            twins = ImportedObject.objects.filter(
                Q(basecamp_type=rec_type + INTERNAL)
                | Q(basecamp_type__startswith=f"{rec_type}{INTERNAL}::"),
                basecamp_id=mapped.basecamp_id,
            ).values("object_id")
            groups = Group.objects.filter(Q(pk=mapped.object_id) | Q(pk__in=twins))
            group = groups.filter(pk=mapped.object_id).first()
            if group is None:
                continue
            self._groups_gone.append((
                mapped,
                group.title,
                list(groups.values_list("pk", flat=True)),
            ))

    def _missing_groups_todos(self):
        """The imported to-dos (cards) of the groups (columns)
        ``_missing_groups()`` found, once every listing of the project was
        read: only those no listing had elsewhere (decided 2026-11-29 by the
        user, verification round 4: one moved in Biwak into the group was
        trashed with it), and only this Basecamp project's (``_missing()``).
        The report names them under the group (decided 2026-11-29 by the
        user)."""
        groups, self._groups_gone = self._groups_gone, []
        listed, self._todos_listed = self._todos_listed, set()
        moved, self._groups_listed = self._groups_listed, set()
        for mapped, title, pks in groups:
            rec_type = mapped.basecamp_type
            if (rec_type, mapped.basecamp_id) in moved:
                # Listed in another list: moved there (``_group_moved()``)
                continue
            self.report.trashed.append(f"{MISSING[rec_type]}: {title}")
            todo_type = GROUPED[rec_type]
            label = f'{TRASHED[todo_type]} in {MISSING[rec_type]} "{title}"'
            todos = Item.objects.filter(todo__group__in=pks).values("pk")
            for todo_mapped in (
                ImportedObject.objects
                .filter(
                    Q(basecamp_bucket=self._bucket) | Q(basecamp_bucket=None),
                    basecamp_type=todo_type,
                    content_type=ContentType.objects.get_for_model(Item),
                    object_id__in=todos,
                    deleted_at=None,
                    trashed_at=None,
                )
                .exclude(
                    basecamp_id__in=[
                        bc_id for bc_type, bc_id in listed if bc_type == todo_type
                    ]
                )
                .order_by("pk")
            ):
                todo = Item.objects.get(pk=todo_mapped.object_id)
                self._trash(todo_mapped, todo, label, self._now)
            if not self.dry:
                mapped.trashed_at = timezone.now()
                mapped.save(update_fields=["trashed_at"])
                self._mappings[rec_type, mapped.basecamp_id] = mapped

    def _group(self, rec, item, visible, project, *, rec_type, cards=False):
        color = group_color(rec.get("color"))

        def create():
            # The list as it is under the lock (``_follow_lists()``)
            return ops.create_group(
                todolist=item.todolist,
                title=fit(rec["title"], GROUP_TITLE),
                color=color,
            )

        def update(group):
            ops.update_group(group, title=fit(rec["title"], GROUP_TITLE), color=color)
            self._rename_twin(rec_type, rec, color=color)

        group = self._upsert(rec_type, rec, create=create, update=update, into=item)
        self._group_key = (rec_type, rec["id"])
        self._groups_listed.add((rec_type, rec["id"]))
        if group is not None and item is not None and group.todolist_id != item.pk:
            if not self.dry:
                # Not merged into where it is meanwhile (``_follow_lists()``)
                with self._locked(item):
                    pass
            if group.todolist_id != item.pk:
                group = self._group_moved(rec, group, item)
        if cards:
            self._cards(rec["id"], item, group, visible, project)
        else:
            self._todos(rec["id"], item, group, visible, project)

    def _group_moved(self, rec, group, item):
        """A group moved in Basecamp to another list (``item``) is followed
        (decided 2026-11-29 by the user: it stopped every later run): a
        group of its title and color there, its to-dos moved into it (those
        in its twin into the new list's twin, or into the group when the
        list is internal; internal ones of an internal list into the twin
        when the new list is visible, reported), the mapping on it, the old
        one deleted (a group isn't an item, the operations don't move it).
        The new group keeps Biwak's "Keep untouched to-dos" and takes
        Basecamp's position among the list's groups. One whose list was
        moved to another project in Biwak stays there, as the import never
        moves across projects: the run's new to-dos of it come into the
        list Basecamp has, ungrouped. A dry run only goes on without it,
        naming the internal to-dos going into the new list's twin (found
        2026-11-29 in verification round 7: it named none)."""
        if group.todolist.item.project_id != item.project_id:
            return None
        if self.dry:
            if item.is_client_visible:
                for todo in Item.objects.filter(
                    todo__group=group, is_client_visible=False
                ).order_by("position", "pk"):
                    self._moved("to-do", self._todo_rec(todo), self._container, "list")
                    self._dry_moved.add(todo.pk)
            return None
        rec_type, bc_id = self._group_key
        twin_type = rec_type + INTERNAL
        twins = list(
            ImportedObject.objects.filter(
                Q(basecamp_type=twin_type)
                | Q(basecamp_type__startswith=f"{twin_type}::"),
                basecamp_id=bc_id,
                content_type=ContentType.objects.get_for_model(Group),
                object_id__in=Group.objects.filter(
                    todolist__item__project=item.project
                ).values("pk"),
            )
        )
        with transaction.atomic():
            moved = ops.create_group(
                todolist=item.todolist,
                title=group.title,
                color=group.color,
                stale_after=group.stale_after,
            )
            if rec.get("position"):
                ops.move_group(moved, index=rec["position"] - 1)
            self._remember(rec_type, bc_id, moved)
            for todo in Item.objects.filter(todo__group=group).order_by(
                "position", "pk"
            ):
                if item.is_client_visible and not todo.is_client_visible:
                    # Internal where it was, into a visible list: into the
                    # twin, as a changed one (found 2026-11-29 in
                    # verification round 6: it went along, visible)
                    twin, twin_group = self._internal_list(
                        rec, moved, item.creator, item.project
                    )
                    self._moved("to-do", self._todo_rec(todo), self._container, "list")
                    self._move_todo(todo, twin, twin_group, rec)
                else:
                    self._move_todo(todo, item, moved, rec)
            ops.delete_group(group)
            for mapped in twins:
                old = Group.objects.get(pk=mapped.object_id)
                mapped.delete()
                self._mappings[mapped.basecamp_type, bc_id] = None
                todos = list(
                    Item.objects.filter(todo__group=old).order_by("position", "pk")
                )
                if item.is_client_visible and todos:
                    twin, twin_group = self._internal_list(
                        rec, moved, item.creator, item.project
                    )
                else:
                    twin, twin_group = item, moved
                for todo in todos:
                    self._move_todo(todo, twin, twin_group, rec)
                ops.delete_group(old)
        return moved

    def _todo_rec(self, todo):
        """What the report names of an imported to-do (``_moved()``)"""
        bc_id = (
            ImportedObject.objects
            .filter(
                basecamp_type__in=["Todo", "Kanban::Card"],
                content_type=ContentType.objects.get_for_model(Item),
                object_id=todo.pk,
            )
            .values_list("basecamp_id", flat=True)
            .first()
        )
        return {"id": bc_id, "title": todo.title}

    def _todos(self, list_id, item, group, parent_visible, project):
        found = []
        for params in ({}, {"completed": "true"}, {"status": "archived"}):
            try:
                found += self.client.paginate(
                    f"/todolists/{list_id}/todos.json", **params
                )
            except api.NotFound:
                pass
        self._preload("Todo", found)
        self._todos_listed |= {("Todo", rec["id"]) for rec in found}
        seen = set()
        for rec in found:
            if rec["id"] in seen:
                continue
            seen.add(rec["id"])
            self._todo(rec, item, group, parent_visible, project, "Todo", list_id)

    def _todo(self, rec, item, group, parent_visible, project, bc_type, place):
        """``place``: the Basecamp ID of the list, group or column which
        lists it (``_follows_place()``). Imported again when the twin it
        goes into was merged meanwhile into a list clients see
        (``_TwinShownMeanwhile``): into that list's new twin, as if merged
        before the run, the report as if once; and when the list it's read
        in was merged meanwhile into one of the other visibility
        (``_ListVisibilityMeanwhile``): with the target's, as if merged
        before the run (found 2026-12-04 in verification round 15: internal
        to-dos went into the visible target)"""
        for attempt in range(LOCK_TRIES):
            report = self.report
            saved = (
                copy.deepcopy(report.counts),
                len(report.internal),
                len(report.cut),
                self._items,
            )
            if item is not None:
                parent_visible = self._visible_meanwhile.get(item.pk, parent_visible)
            try:
                return self._todo_once(
                    rec, item, group, parent_visible, project, bc_type, place
                )
            except _TwinShownMeanwhile, _ListVisibilityMeanwhile:
                if attempt == LOCK_TRIES - 1:
                    raise
                report.counts, internal, cut, self._items = saved
                del report.internal[internal:], report.cut[cut:]
        return None

    def _todo_once(self, rec, item, group, parent_visible, project, bc_type, place):
        if self._skip(rec, bc_type) and not self._in_made_visible(
            rec, parent_visible, self._twin_key()
        ):
            return
        # The list it's read in, followed when it's written (``_reading()``)
        todolist = item
        creator = self._user(rec.get("creator"))
        twinned = not self._inherits(rec, parent_visible, "to-do")
        needed = True
        if twinned:
            item, group, needed, project = self._todo_twin(
                bc_type, rec, group, creator, project, place
            )
        if item is None and needed and not self.dry:
            # Its list was deleted in Biwak
            return
        if item is not None:
            # Where the list is: it may have moved to another project in
            # Biwak (decided 2026-11-28: the import follows it)
            project = item.project
        title = fit(rec["title"])

        def notes(todo=None):
            text = self._md(
                rec.get("description"),
                rec.get("description_attachments"),
                project=project,
                author=creator,
                item=todo,
            )
            steps = "\n".join(
                f"- [{'x' if step.get('completed') else ' '}] {step['title']}"
                for step in rec.get("steps", [])
            )
            # A title too long goes at the top in full (decided 2026-11-29)
            return with_full_title(rec["title"], f"{text}\n\n{steps}".strip())

        def dates():
            """The due date and the start date (specs/start-dates.md); a
            start date without a due date or after it isn't brought"""
            due, starts = (
                dt.date.fromisoformat(value) if value else None
                for value in (rec.get("due_on"), rec.get("starts_on"))
            )
            if due is None or (starts and starts > due):
                starts = None
            return {"due_on": due, "starts_on": starts}

        repeat = self._repeat(rec, title)
        created = []

        def create():
            created.append(True)
            with importing(at=parse_time(rec["created_at"])):
                return ops.create_todo(
                    todolist=item,
                    title=title,
                    creator=creator,
                    # The list as it is under the lock (``_follow_lists()``)
                    group=self._group_in(item, group),
                    notes=notes(),
                    **dates(),
                    **repeat,
                )

        def update(todo):
            text = notes(todo)
            # Completed in Biwak, its rule went on to the next to-do: two
            # series if it got Basecamp's back (found 2026-11-29 in the
            # risks checked again), as ``_fill_schedule()``
            rule = {} if todo.following.exists() else repeat
            with self._changing(rec, todo, [Action.EDITED]):
                ops.update_todo(
                    todo, actor=None, title=title, notes=text, **dates(), **rule
                )
            self._link(todo, text, creator)

        self._match_next(bc_type, rec, item, repeat)
        with self._reading(todolist, parent_visible):
            todo = self._upsert(
                bc_type,
                rec,
                create=create,
                update=update,
                follow=True,
                into=item,
                done=self._place_noted(rec, place),
            )
        if (bc_type, rec["id"]) in self._skipped:
            self._fill_schedule(todo, repeat, rec)
        if todo is not None and self._touch(bc_type, rec):
            if not created:
                with self._reading(todolist, parent_visible):
                    self._place_todo(
                        bc_type, rec, todo, item, group, place, twinned=twinned
                    )
            self._todo_state(bc_type, todo, rec, new=bool(created))
        elif todo is not None and (
            not self.dry
            or twinned
            or self._follows_place(
                bc_type, rec, todo, place, twinned=False, container=self._twin_key()
            )
        ):
            with self._reading(todolist, parent_visible):
                self._untouched(
                    bc_type,
                    todo,
                    item,
                    rec,
                    project,
                    twinned=twinned,
                    container=self._twin_key(),
                    group=group,
                )
        if self.dry and (bc_type, rec["id"]) not in self._skipped | self._gone:
            # Only reported
            self._assignees(bc_type, rec, todo, new=todo is None)
        self._follow(bc_type, rec, todo)

    def _todo_twin(self, bc_type, rec, group, creator, project, place):
        """For a to-do internal in Basecamp inside a visible list: (the
        "(internal)" twin, its group there, whether it goes there in this
        run (reported), the project). One staying where staff put it
        (``_follows_place()``) makes no twin."""
        # Into the twin where it is (moved to another project in Biwak:
        # there, decided 2026-11-28)
        needed, found = self._needs_twin(bc_type, rec, self._twin_key())
        if (
            needed
            and isinstance(found, Item)
            and not self._follows_place(
                bc_type, rec, found, place, twinned=True, container=self._twin_key()
            )
        ):
            # Internal where staff put it
            needed, project = False, found.project
        item, group = self._internal_list(
            rec,
            group,
            creator,
            found.project if isinstance(found, Item) else None,
            make=needed,
            later=True,
        )
        if (
            needed
            and self._not_in(found, item)
            # Named with its group already, as the run moves it there
            # first (found 2026-11-29 among verification round 8's
            # risks: named twice)
            and not (isinstance(found, Item) and found.pk in self._dry_moved)
        ):
            self._moved("to-do", rec, self._container, "list")
        return item, group, needed, project

    def _place_todo(self, bc_type, rec, todo, item, group, place, *, twinned):
        """Moves a changed to-do to ``item`` and ``group``, where Basecamp has
        it, unless staff's place stays (``_follows_place()``), and notes
        Basecamp's"""
        if self._follows_place(
            bc_type, rec, todo, place, twinned=twinned, container=self._twin_key()
        ):
            if item is None:
                # Shown to clients since it was found internal where staff
                # put it: again, into the twin
                raise _TwinShownMeanwhile
            self._move_todo(todo, item, group, rec, noting=(bc_type, place))
        self._note(bc_type, rec, **self._place_noted(rec, place))

    @staticmethod
    def _place_noted(rec, place):
        """What the mapping of a to-do, card, doc, file or folder notes of
        where Basecamp has it (``ImportedObject.done``), for
        ``_follows_place()``"""
        return {"place": place, "visible": bool(rec.get("visible_to_clients"))}

    def _follows_place(
        self, bc_type, rec, item, place, *, twinned, container, original=None
    ):
        """Whether what changed goes where Basecamp has it: only when its
        list, group, column or folder (``place``, its Basecamp ID, or
        ``TOP``) isn't the one noted at the last run, else the place staff
        gave it in Biwak stays (decided 2026-12-22 by the user, verification
        round 39: a to-do moved into an internal list went back, visible to
        clients, at any change; then for docs, files and folders too).
        Whatever is noted, what's internal in Basecamp never stays visible to
        clients. One the import put into the "(internal)" twin, as it was
        internal, leaves it once it needn't be there (made visible in
        Basecamp, its list or folder internal in Biwak now); not one in
        another list or folder. Rows from before it was noted: when its last
        move wasn't made in Biwak, so a difference is Basecamp's.
        ``container``: the (type, ID) of the list, card table or folder it's
        in there (None: the top level), ``original`` of the one whose twin
        it may be in, when another one (``_Folder``)."""
        item.refresh_from_db()
        if not rec.get("visible_to_clients") and (
            item.is_client_visible
            # A dry run hasn't switched its container
            or (container in self._made_visible and self._still_inside(item, container))
        ):
            return True
        noted = self._noted(bc_type, rec)
        if "place" not in noted:
            return not self._biwaks_last(item, Action.MOVED)
        if noted["place"] != place:
            return True
        return (
            not twinned
            and container is not None
            and not noted["visible"]
            and self._in_twin(item, original or container)
        )

    def _in_twin(self, item, original):
        """Whether the item is in an "(internal)" twin of the list, card
        table or top-level folder ``original`` (its type and ID), or in the
        list that was merged into"""
        bc_type, bc_id = original
        key = TWINNED[bc_type] + INTERNAL
        return ImportedObject.objects.filter(
            Q(basecamp_type=key) | Q(basecamp_type__startswith=f"{key}::"),
            basecamp_id=bc_id,
            content_type=ContentType.objects.get_for_model(Item),
            object_id=item.parent_id,
        ).exists()

    def _follows_folder(self, bc_type, rec, item, folder, *, twinned):
        """``_follows_place()`` for a doc, file or folder Basecamp has in
        ``folder``; ``twinned`` as ``_place()`` says it (None: internal and
        staying where it is)"""
        return self._follows_place(
            bc_type,
            rec,
            item,
            folder.place,
            twinned=twinned is not False,
            container=folder.container,
            original=folder.original,
        )

    def _in_place(self, bc_type, item, parent, rec, project, folder, *, twinned):
        """Whether a doc, file or folder is where Basecamp has it
        (``parent``) after this run: new, moved there by it
        (``_follows_folder()``) or there already. Elsewhere it's where staff
        put it, with the visibility it has there."""
        key = (bc_type, rec["id"])
        if item is None or key in self._created:
            return True
        return (
            key not in self._skipped
            and item.project_id == project.pk
            and self._follows_folder(bc_type, rec, item, folder, twinned=twinned)
        ) or folder.holds(item, parent)

    def _put_leaf(
        self, bc_type, item, parent, visible, rec, project, folder, *, twinned
    ):
        """``_put()`` for a doc or file, reporting one clients see again"""
        if self._in_place(bc_type, item, parent, rec, project, folder, twinned=twinned):
            moves = item is not None and not folder.holds(item, parent)
            self._shown_again(bc_type, item, visible, rec, moves=moves)
        self._put(bc_type, item, parent, visible, rec, project, folder, twinned=twinned)

    def _put(
        self,
        bc_type,
        item,
        parent,
        visible,
        rec,
        project,
        folder,
        *,
        twinned,
        basecamp=None,
    ):
        """After ``_upsert()`` of a doc, file or folder: moved to where
        Basecamp has it (``parent``) or left where staff put it
        (``_place_item()``), with its original times; one not written on:
        ``_untouched()``"""
        if item is None:
            return
        if self._touch(bc_type, rec):
            self._place_item(
                bc_type,
                item,
                parent,
                visible,
                rec,
                project,
                folder,
                twinned=twinned,
                basecamp=basecamp,
            )
            self._stamp(item, rec)
        elif (
            not self.dry
            or twinned
            or self._follows_folder(bc_type, rec, item, folder, twinned=twinned)
        ):
            self._untouched(
                bc_type,
                item,
                parent,
                rec,
                project,
                twinned=twinned,
                container=folder.container,
                nested=folder.nested,
            )

    def _place_item(
        self,
        bc_type,
        item,
        parent,
        visible,
        rec,
        project,
        folder,
        *,
        twinned,
        basecamp,
    ):
        """As ``_place_todo()``. At the top level it gets Basecamp's switch
        (``_top_visibility()``: a doc's or file's always, decided 2026-11-29
        by the user) where Basecamp has it there; one staff moved there out
        of its folder has no switch in Basecamp: theirs stays, except that
        one Basecamp moved into something internal, which can't follow into
        another project, is made internal. All in one transaction, with what
        is noted, so a run stopped after it leaves nothing half done."""
        if (bc_type, rec["id"]) in self._created:
            self._top_visibility(bc_type, item, visible, rec, basecamp=basecamp)
            return
        with self._locked(item):
            follows = self._follows_folder(bc_type, rec, item, folder, twinned=twinned)
            if follows:
                if twinned is None:
                    # Shown to clients since it was found internal where
                    # staff put it
                    parent = folder.internal(item.project_id)
                    project, visible = parent.project, False
                self._move_item(bc_type, item, parent, rec, project)
            if folder.holds(item, parent) or (follows and not visible):
                self._top_visibility(bc_type, item, visible, rec, basecamp=basecamp)
            self._note(bc_type, rec, **self._place_noted(rec, folder.place))

    @contextmanager
    def _reading(self, todolist, visible):
        """While the to-do read in ``todolist`` (decided with ``visible``,
        its ``parent_visible``) is written or moved, ``_follow_lists()``
        follows the list too, in the same query: merged meanwhile into one
        of the other visibility, the to-do is imported again
        (``_ListVisibilityMeanwhile``)"""
        saved = self._reading_in, self._reading_visible
        self._reading_in, self._reading_visible = todolist, visible
        try:
            yield
        finally:
            self._reading_in, self._reading_visible = saved

    def _todo_state(self, bc_type, todo, rec, *, new):
        """A to-do's assignees, completion and times, in one transaction
        under its lock (``_locked()``). Basecamp doesn't say when somebody
        was assigned: a ``new`` to-do's assignees at its creation, before
        its comments; those added since the last run when Basecamp last
        changed it (in the creator's name, at Basecamp's time, without a
        person later: Basecamp doesn't say who assigned)."""
        with self._locked(todo):
            if new:
                with importing(at=parse_time(rec["created_at"])):
                    self._sync_assignees(bc_type, rec, todo, todo.creator, new=True)
            else:
                with self._changing(rec, todo, [Action.ASSIGNED, Action.UNASSIGNED]):
                    self._sync_assignees(bc_type, rec, todo, None)
            self._completion(todo, rec, new=new)
            self._stamp(todo, rec)

    def _match_next(self, bc_type, rec, todolist, repeat):
        """A new repeating to-do of Basecamp's may be the next one of a
        to-do completed both in Biwak, which made its own next one, and in
        Basecamp: it's mapped to Biwak's, as well as it can be, instead of
        a second series (decided 2026-11-29 by the user, verification round
        6: "people only start working in Biwak for real once the Basecamp
        project is archived, so it shouldn't happen often"). Biwak's is an
        open next to-do (``previous``) with a rule, not imported, in the
        same list with the same title; with several, the one due on
        Basecamp's date, else none. ``_upsert()`` then updates it as
        Basecamp's change. Not in a list new in this run (nothing to match,
        no query). Named in the report; a dry run, which maps nothing,
        counts it as the update it would be (``_dry_matches``, decided
        2026-11-29 by the user: easier to check)."""
        known = self._mappings.get((bc_type, rec["id"]))
        if known is not None and known.done.get("matched"):
            # Matched before
            self._matched_items.add(known.object_id)
        if not repeat or todolist is None or todolist.pk in self._created_items:
            return
        mapped, _found = self._mapping(bc_type, rec["id"])
        if mapped is not None:
            return
        imported = ImportedObject.objects.filter(
            content_type=ContentType.objects.get_for_model(Item)
        ).values("object_id")
        candidates = list(
            Item.objects
            .filter(
                parent=todolist,
                kind=Kind.TODO,
                status=Status.ACTIVE,
                title=fit(rec["title"]),
                todo__completed_at=None,
                todo__previous__isnull=False,
            )
            .exclude(todo__recurrence="")
            .exclude(pk__in=imported)
            # Nor one a dry run matched already, which maps nothing (a risk
            # of verification round 7: matched twice)
            .exclude(pk__in=[item.pk for item in self._dry_matches.values()])
            .select_related("todo")
            .order_by("pk")
        )
        if len(candidates) > 1:
            due = rec.get("due_on")
            candidates = [
                item
                for item in candidates
                if due and item.todo.due_on == dt.date.fromisoformat(due)
            ]
        if len(candidates) == 1:
            if self.dry:
                self._dry_matches[bc_type, rec["id"]] = candidates[0]
            else:
                # Noted: Biwak's item, never taken for new (found
                # 2026-11-29 in verification round 7: its subscriptions were
                # replaced, ``_follow()``), its creation a change of every
                # field (``_undoes_biwak()``)
                self._remember(
                    bc_type, rec["id"], candidates[0], done={"matched": True}
                )
                self._matched_items.add(candidates[0].pk)
            self.report.matched.append(f'list "{todolist.title}": {rec["title"]}')

    def _twin_of_visible(self, bc_type, item, twin, rec, container, *, group=None):
        """An unchanged internal child of a container this run made visible
        goes into the twin all the same (decided 2026-11-29 by the user,
        verification round 4: it stayed, visible to clients), now, as the
        import's change; only what is still inside it (``_still_inside()``)"""
        if container not in self._made_visible or twin is None:
            return
        if not self._still_inside(item, container):
            return
        if item.kind == Kind.TODO:
            self._move_todo(item, twin, group, rec, now=True)
        else:
            self._move_item(bc_type, item, twin, rec, twin.project, now=True)

    def _untouched(
        self,
        bc_type,
        found,
        place,
        rec,
        project,
        *,
        twinned,
        container,
        group=None,
        nested=False,
    ):
        """After ``_upsert()`` for what isn't written on (``_touch()``): an
        internal child of a container the run made visible into the twin
        (``_twin_of_visible()``); in a dry run, a changed recording's move
        is followed only to report what the run puts into an "(internal)"
        twin where it is (``_internal_where_it_is()``, found 2026-11-29 in
        verification round 7: the dry run didn't list it), writing
        nothing, not one going into its container's twin, which is
        reported already. Not one moved into a list or folder the dry run
        doesn't have (``place`` None for a to-do or ``nested``: new, or
        deleted in Biwak), which the run creates first or skips (found
        2026-11-29 in verification round 8: the dry run crashed)."""
        if not self.dry:
            if twinned:
                self._twin_of_visible(
                    bc_type, found, place, rec, container, group=group
                )
        elif place is None and (found.kind == Kind.TODO or nested):
            return
        elif not twinned and (bc_type, rec["id"]) not in self._skipped:
            if found.kind == Kind.TODO:
                self._move_todo(found, place, group, rec)
            else:
                self._move_item(bc_type, found, place, rec, project)

    def _move_todo(self, todo, todolist, group, rec, *, now=False, noting=None):
        """Moved in Basecamp to another list, group or card table column
        (decided 2026-11-28), with the new place's visibility. One moved to
        another project in Biwak stays there (decided 2026-11-28, round 2:
        the import follows the item; moving across projects adds members
        and drops people, which a person decides). ``noting``: its type and
        its place in Basecamp, noted with the move, so a run stopped after it
        doesn't make it again over staff's next one."""
        todo.refresh_from_db()
        if todo.project_id != todolist.project_id:
            if not todolist.is_client_visible:
                self._internal_where_it_is(todo, rec)
            return
        if self.dry or (now and todo.parent_id == todolist.pk):
            return
        group_id = Todo.objects.get(item=todo).group_id
        wanted = self._group_in(todolist, group, make=False)
        if (todo.parent_id, group_id) != (
            todolist.pk,
            wanted.pk if isinstance(wanted, Group) else wanted,
        ):
            changing = self._now() if now else self._changing(rec, todo, [Action.MOVED])
            # Out of the trash or into it with the move, under its lock
            with self._locked(todo):
                if (
                    self._follow_lists(todolist, self._reading_in)
                    and todo.parent_id == todolist.pk
                ):
                    # Merged into where it is meanwhile
                    return
                was_in = self._trashed_at(todo.parent_id)
                with changing:
                    ops.move_todo(
                        todo,
                        todolist=todolist,
                        group=self._group_in(todolist, group),
                        actor=None,
                    )
                todo.refresh_from_db()
                self._out_of_trash(todo, was_in, rec)
                self._in_trash(todo)
                if noting is not None:
                    bc_type, place = noting
                    self._note(bc_type, rec, **self._place_noted(rec, place))

    def _move_item(self, bc_type, item, parent, rec, project, *, now=False):
        """A folder, doc or file moved in Basecamp to another folder (decided
        2026-11-28), with the new place's visibility; ``project``: where the
        new place is. One in another project in Biwak (moved there, or its
        folder) stays there, as to-dos do (``_move_todo()``): moved into an
        internal folder, or to the top level as internal (found 2026-11-29
        in verification round 6: it stayed visible to clients), into the
        twin where it is (``_internal_where_it_is()``)."""
        if item.project_id != project.pk:
            if (
                not parent.is_client_visible
                if parent is not None
                else not rec.get("visible_to_clients")
            ):
                self._internal_where_it_is(item, rec)
            return
        if self.dry:
            return
        if (bc_type, rec["id"]) not in self._created and item.parent_id != (
            parent.pk if parent else None
        ):
            # Out of the trash or into it with the move, under its lock
            with self._locked(item):
                if parent is not None and item.kind == Kind.FOLDER:
                    # Basecamp's own move after undoing Biwak's is now too:
                    # at Basecamp's older time it sorted before the undoing
                    # (decided 2026-11-29 by the user, verification round 8)
                    now = self._unnest(item, parent) or now
                was_in = self._trashed_at(item.parent_id)
                changing = (
                    self._now() if now else self._changing(rec, item, [Action.MOVED])
                )
                with changing:
                    ops.move_item(item, parent=parent, actor=None)
                item.refresh_from_db()
                self._out_of_trash(item, was_in, rec)
                self._in_trash(item)

    def _unnest(self, folder, parent):
        """Basecamp moved ``folder`` into ``parent``, which Biwak moved into
        ``folder`` (or into a folder in it): Basecamp wins, Biwak's move is
        undone first (decided 2026-11-29 by the user, verification round 7:
        "A folder can't be moved into itself." aborted every later run).
        The folder in ``folder`` holding ``parent`` goes where this run read
        it in Basecamp, else where ``folder`` is, now, as the import's
        change; reported. At the top it gets Basecamp's switch, which
        Biwak's move had taken (found 2026-11-29 in verification round 8:
        it stayed internal for good); into a folder in Biwak's trash it is
        in the trash with it (``_in_trash()``, round 8: it stayed
        active). Whether it undid Biwak's move."""
        inside = Item.objects.descendants(folder)
        if not inside.filter(pk=parent.pk).exists():
            return False
        child = parent
        while child.parent_id != folder.pk:
            child = Item.objects.get(pk=child.parent_id)
        where = self._read_in.get(child.pk, folder.parent_id)
        read = self._read_in.get(child.pk, UNKNOWN)
        if where is not None:
            where = (
                Item.objects
                .filter(pk=where, project_id=folder.project_id)
                .exclude(pk=folder.pk)
                .exclude(pk__in=inside.values("pk"))
                .first()
            )
            if where is None and folder.parent_id is not None:
                where = Item.objects.get(pk=folder.parent_id)
        with self._now():
            ops.move_item(child, parent=where, actor=None)
            child.refresh_from_db()
            visible = self._basecamp_switch(child)
            if (
                child.has_switch
                and visible is not None
                and child.visible_to_clients != visible
            ):
                ops.set_visibility(child, visible=visible, actor=None)
        self._in_trash(child)
        if read is UNKNOWN or read != child.parent_id:
            # Not where Basecamp has it: it goes there at its next change,
            # as one the import moved last (``_follows_place()``)
            mapped = self._folder_mapping(child)
            if mapped is not None:
                self._save_mapping("Vault", mapped.basecamp_id, {"place": None})
        self.report.unnested.append(
            f'{folder.project.name}: "{child.title}" out of "{folder.title}"'
        )
        return True

    def _basecamp_switch(self, folder):
        """Basecamp's switch of a top-level folder: as this run read it,
        else as noted on its mapping (``_top_visibility()``), else None; one
        Basecamp has in a folder has none there"""
        if folder.pk in self._read_visible:
            return self._read_visible[folder.pk]
        mapped = self._folder_mapping(folder)
        if mapped is None or mapped.done.get("place", TOP) != TOP:
            return None
        return mapped.done.get("visible")

    @staticmethod
    def _folder_mapping(folder):
        return ImportedObject.objects.filter(
            basecamp_type="Vault",
            content_type=ContentType.objects.get_for_model(Item),
            object_id=folder.pk,
        ).first()

    def _internal_where_it_is(self, item, rec):
        """Moved in Basecamp into an internal list or folder while its
        visible list or folder was moved to another project in Biwak, where
        the import leaves it: into the "(internal)" twin of that list or
        top-level folder in its project, as one made internal there
        (decided 2026-11-28; found 2026-11-29 in the risks checked again:
        it stayed visible to clients). One without a switch only: a
        top-level doc, file or folder gets Basecamp's switch. A list or
        folder not imported from Basecamp has no twin: reported."""
        item.refresh_from_db()
        if not item.is_client_visible or item.parent_id is None:
            return
        label = {
            "Todo": "to-do",
            "Kanban::Card": "card",
            "Vault": "folder",
            "Document": "doc",
            "Upload": "file",
        }.get(rec.get("type"), "item")
        if item.kind == Kind.TODO:
            container = Item.objects.get(pk=item.parent_id)
            types = ["Todolist", "Kanban::Board"]
        else:
            container = item.parent
            while container.parent_id is not None:
                container = container.parent
            types = ["Vault"]
        mappings = ImportedObject.objects.filter(
            basecamp_type__in=types,
            content_type=ContentType.objects.get_for_model(Item),
            object_id=container.pk,
            deleted_at=None,
        ).order_by("pk")
        # A list merged into it in Biwak is the merge's: its own first
        # (found 2026-12-02 among verification round 13's risks: the twin of
        # the merged list was taken)
        mapped = mappings.exclude(done__has_key=MERGED_FROM).first() or mappings.first()
        if mapped is None:
            self.problem(
                f"{label.capitalize()} {rec.get('title', '')!r} ({rec['id']}) is"
                f" internal in Basecamp and stays visible to clients in"
                f" {item.project.name}: {container.title!r} wasn't imported"
            )
            return
        original = self._container_recs.get((mapped.basecamp_type, mapped.basecamp_id))
        if original is None:
            # Not read in this run (another Basecamp project's)
            original = {
                "id": mapped.basecamp_id,
                "title": container.title,
                "created_at": container.created_at.isoformat(),
                "updated_at": container.created_at.isoformat(),
            }
        kind = "list" if item.kind == Kind.TODO else "folder"
        self._moved(label, rec, original, kind)
        if self.dry:
            # Only reported (found 2026-11-29 in verification round 7)
            return
        if item.kind == Kind.TODO:
            twin, group = self._twin_list_of(
                item, original, mapped.basecamp_type == "Kanban::Board", container
            )
        else:
            internal = self._internal_folder(
                original, container.project, container.creator
            )
            twin, group = internal(item.project_id), None
        with self._locked(item):
            with self._changing(rec, item, [Action.MOVED]):
                if item.kind == Kind.TODO:
                    ops.move_todo(item, todolist=twin, group=group, actor=None)
                else:
                    ops.move_item(item, parent=twin, actor=None)
            item.refresh_from_db()
            self._in_trash(item)

    def _twin_list_of(self, todo, original, board, todolist):
        """The twin of the list or card table ``original`` (a Basecamp
        record) in the to-do's project, and of its group there"""
        saved = self._container, self._container_is_board, self._group_key
        group = Todo.objects.get(item=todo).group
        group_key = None
        if group is not None:
            group_key = (
                ImportedObject.objects
                .filter(
                    basecamp_type__in=[GROUP, COLUMN],
                    content_type=ContentType.objects.get_for_model(Group),
                    object_id=group.pk,
                )
                .values_list("basecamp_type", "basecamp_id")
                .first()
            )
        self._container, self._container_is_board = original, board
        self._group_key = group_key
        try:
            return self._internal_list(
                original,
                group if group_key is not None else None,
                todolist.creator,
                todo.project,
            )
        finally:
            self._container, self._container_is_board, self._group_key = saved

    def _trashed_at(self, pk):
        """The ``trashed_at`` of a container (``None`` for none)"""
        if pk is None:
            return None
        return Item.objects.filter(pk=pk).values_list("trashed_at", flat=True).first()

    def _out_of_trash(self, item, was_in, rec):
        """Moved in Basecamp out of a list or folder in Biwak's trash
        (``was_in``: its ``trashed_at``), with which it was trashed: into
        an active one it is restored, as Basecamp's later change, by
        nobody (decided 2026-11-28 by the user, verification round 3: it
        stayed in the trash and was purged with the old container); into
        another one in the trash it takes that one's ``trashed_at``, as new
        ones do (``_in_trash()``), so it comes back with it.
        One trashed on its own (a ``trashed_at`` of its own) stays as it
        was."""
        if item.status != Status.TRASHED or was_in is None:
            return
        if item.trashed_at != was_in:
            return
        with self._locked(item):
            parent = item.parent
            if parent is not None and parent.status == Status.TRASHED:
                Item.objects.filter(
                    Q(pk=item.pk)
                    | Q(
                        pk__in=list(
                            Item.objects.descendants(item).values_list("pk", flat=True)
                        )
                    ),
                    trashed_at=was_in,
                ).update(trashed_at=parent.trashed_at)
                item.trashed_at = parent.trashed_at
                return
            with self._changing(rec, item, [Action.TRASHED]):
                ops.restore(item, actor=None)
            item.refresh_from_db()

    def _repeat(self, rec, title):
        """Basecamp's schedule (``repetition_schedule``), which only the
        newest to-do of a series has (it moves on, as ours does,
        specs/todos.md). Only for an open one: completing one with a rule,
        as the import does with done and archived ones, would make a next
        one. What we don't know is a problem, and the to-do doesn't repeat."""
        none = {"recurrence": "", "recurrence_ends_on": None}
        schedule = rec.get("repetition_schedule")
        if not schedule or rec.get("completed") or rec.get("status") == "archived":
            return none
        try:
            rule, ends_on = recurrence_of(schedule)
        except (ValueError, KeyError, TypeError, schedules.InvalidRule) as exc:
            self.problem(
                f"To-do {title!r} ({rec['id']}) in {self._project_name} doesn't"
                f" repeat: its schedule isn't known ({exc})"
            )
            return none
        return {"recurrence": rule, "recurrence_ends_on": ends_on}

    def _fill_schedule(self, item, repeat, rec):
        """An unchanged to-do imported before schedules were (2026-11-23)
        gets its schedule, which the listing gives anyway: only an open one
        without a rule which never had one in Biwak (no edit of its repeat,
        by anybody or an import), so a rule removed on purpose stays
        removed. Listed in the report."""
        if not repeat["recurrence"] or item is None:
            return
        todo = Todo.objects.get(item=item)
        if todo.recurrence or todo.is_completed:
            return
        if item.following.exists():
            # Completed in Biwak, its rule went on to the next to-do;
            # reopened, it has none (found 2026-11-28, round 2)
            return
        if Event.objects.filter(
            item=item, action=Action.EDITED, data__fields__contains=["recurrence"]
        ).exists():
            return
        self.report.schedules.append(
            f"{self._project_name}: {item.title!r} ({rec['id']}),"
            f" {schedules.describe(repeat['recurrence'])}"
        )
        if self.dry:
            return
        with self._changing(rec, item, [Action.EDITED]):
            ops.update_todo(item, actor=None, **repeat)

    def _completion(self, todo, rec, *, new=False):
        """Archived to-dos come in completed (specs/archiving.md), at the
        time Basecamp last changed them (the archiving), by nobody as
        Basecamp's change: the API doesn't say who archived (decided
        2026-11-28). A ``new`` to-do has nothing done in Biwak to undo."""
        with self._locked(todo):
            done = not new and Todo.objects.get(item=todo).is_completed
            archived = rec.get("status") == "archived"
            if (rec.get("completed") or archived) and not done:
                completion = rec.get("completion") or {}
                when = parse_time(completion.get("created_at")) or parse_time(
                    rec["updated_at"]
                )
                if not new and self._undoes_biwak(todo, [Action.REOPENED], when):
                    with self._now():
                        ops.complete(todo, actor=None)
                    return
                if archived and not rec.get("completed"):
                    # Archiving is Basecamp's change, which names nobody
                    # (decided 2026-11-28)
                    completing = self._from_basecamp(rec)
                    by = None
                else:
                    # Nobody when Basecamp doesn't say (decided 2026-11-28),
                    # noted as the import's then (found 2026-12-22 in
                    # verification round 39: it wasn't)
                    by = self._user(completion.get("creator"))
                    completing = importing(
                        at=when, noted="basecamp" if by is None else None
                    )
                with completing:
                    ops.complete(todo, actor=by)
                Todo.objects.filter(pk=todo.pk).update(completed_at=when)
            elif not (rec.get("completed") or archived) and done:
                # Basecamp doesn't say when it was reopened
                with self._changing(
                    rec, todo, [Action.COMPLETED, Action.MARKED_OBSOLETE]
                ):
                    ops.reopen(todo, actor=None)

    def _undoes_biwak(self, target, actions, when):
        """Whether the last ``actions`` event (None: any) of the item (or
        of the project or template itself) is newer than Basecamp's change:
        then Basecamp's state undoes what was done in Biwak
        (``_changing()``)"""
        events = Event.objects.all()
        if actions is not None:
            if isinstance(target, Item) and target.pk in self._matched_items:
                # Biwak's next to-do matched to Basecamp's: its creation set
                # every field (found 2026-11-29 in verification round 7:
                # Basecamp's change was dated before it existed)
                actions = [*actions, Action.CREATED]
            events = events.filter(action__in=actions)
        if isinstance(target, Item):
            events = events.filter(item=target)
        else:
            events = events.filter(project=target, item=None)
        last = events.aggregate(last=Max("created_at"))["last"]
        return last is not None and (when is None or last > when)

    # Card tables -----------------------------------------------------------------------

    def _card_table(self, table_id, project):
        try:
            # It lists the columns: one missing was trashed in Basecamp
            rec = self.client.get(f"/card_tables/{table_id}.json", fresh=True)
        except api.NotFound:
            return
        creator = self._user(rec.get("creator"))
        visible = bool(rec.get("visible_to_clients"))

        def create():
            with importing(at=parse_time(rec["created_at"])):
                item = ops.create_list(
                    project=project,
                    title=fit(rec["title"]),
                    creator=creator,
                    visible=visible,
                )
                ops.update_list(item, actor=creator, view=TodoList.View.BOARD)
            return item

        def update(item):
            # Its twin is a list too
            self._rename_twin("Todolist", rec)
            if self._merged_list("Kanban::Board", rec):
                return
            with self._changing(rec, item, [Action.EDITED]):
                ops.update_list(item, actor=None, title=fit(rec["title"]))

        item = self._upsert(
            "Kanban::Board", rec, create=create, update=update, follow=True
        )
        basecamp, visible = (
            visible,
            self._container_visible("Kanban::Board", rec, item, visible),
        )
        if item is not None and self._merged_list("Kanban::Board", rec):
            # The list it was merged into keeps its own
            visible = item.visible_to_clients
        elif item is not None and self._touch("Kanban::Board", rec):
            self._top_visibility("Kanban::Board", item, visible, rec, basecamp=basecamp)
            self._stamp(item, rec)
        if ("Kanban::Board", rec["id"]) in self._gone:
            return
        self._container, self._container_is_board = rec, True
        self._visible_meanwhile = {}
        self._container_recs["Kanban::Board", rec["id"]] = rec
        if "lists" in rec:
            # Only from a listing that was there (verification round 6's
            # risk: a record without it trashed all its cards)
            self._missing_groups(rec["id"], item, rec["lists"], COLUMN)
        self._container_project = item.project if item is not None else project
        self._preload(COLUMN, rec.get("lists", []))
        for column in rec.get("lists", []):
            self._group(column, item, visible, project, rec_type=COLUMN, cards=True)
        self._children_done("Kanban::Board", rec)
        self._follow("Kanban::Board", rec, item, comments=False)

    def _cards(self, column_id, item, group, parent_visible, project):
        try:
            cards = list(
                self.client.paginate(f"/card_tables/lists/{column_id}/cards.json")
            )
        except api.NotFound:
            return
        self._preload("Kanban::Card", cards)
        self._todos_listed |= {("Kanban::Card", rec["id"]) for rec in cards}
        for rec in cards:
            self._todo(
                rec, item, group, parent_visible, project, "Kanban::Card", column_id
            )

    # Messages -------------------------------------------------------------------------------

    def _category(self, rec):
        category = rec.get("category")
        if not category:
            return None
        return self._category_named(category["name"], category.get("icon") or "")

    def _category_named(self, name, emoji):
        """The category by name, ignoring case; created last when missing"""
        if self.dry:
            return None
        found = MessageCategory.objects.filter(name__iexact=name).first()
        if found is None:
            last = MessageCategory.objects.order_by("-position").first()
            found = MessageCategory.objects.create(
                name=name,
                emoji=emoji,
                position=(last.position + 1) if last else 0,
            )
        return found

    def _message_board(self, board_id, project):
        messages = list(
            self.client.paginate(f"/message_boards/{board_id}/messages.json")
        )
        self._preload("Message", messages)
        # Oldest first: the board lists newest first by creation
        for rec in sorted(messages, key=lambda r: r["created_at"]):
            self._message(rec, project)

    def _message(self, rec, project):
        if self._skip(rec, "Message"):
            return
        creator = self._user(rec.get("creator"))
        visible = bool(rec.get("visible_to_clients"))

        def content(item=None):
            return with_full_title(
                title_of(rec),
                self._md(
                    rec.get("content"),
                    rec.get("content_attachments"),
                    project=project,
                    author=creator,
                    item=item,
                ),
            )

        def create():
            # Its project's lock before its category (specs/access.md)
            ops.lock_projects(project.pk)
            with importing(at=parse_time(rec["created_at"])):
                return ops.create_message(
                    project=project,
                    title=fit(title_of(rec)),
                    creator=creator,
                    content=content(),
                    visible=visible,
                    category=self._category(rec),
                )

        def update(item):
            text = content(item)
            with self._changing(rec, item, [Action.EDITED]):
                file_ops.update_message(
                    item,
                    actor=None,
                    title=fit(title_of(rec)),
                    content=text,
                    category=self._category(rec),
                )
            self._link(item, text, creator)

        item = self._upsert("Message", rec, create=create, update=update, follow=True)
        self._shown_again("Message", item, visible, rec)
        if item is not None and self._touch("Message", rec):
            # Basecamp's switch, always (decided 2026-11-29 by the user)
            self._top_visibility("Message", item, visible, rec)
            self._stamp(item, rec)
        self._follow("Message", rec, item)
        if item is not None and not self.dry:
            # From the original times, for the board's order
            ops.refresh_message_activity(item)

    # Email forwards ---------------------------------------------------------------

    def _inbox(self, bucket_id, inbox_id, project):
        """Forwarded mails become internal messages (the API wants the
        bucket in the path here)"""
        try:
            forwards = list(
                self.client.paginate(
                    f"/buckets/{bucket_id}/inboxes/{inbox_id}/forwards.json",
                    fresh=True,
                )
            )
        except api.NotFound:
            self._listing("Inbox::Forward", None)
            return
        # Archived forwards can't be found (the listing ignores
        # ``status=archived``): one archived in Basecamp is missing too
        self._listing("Inbox::Forward", forwards)
        self._preload("Inbox::Forward", forwards)
        for rec in sorted(forwards, key=lambda r: r["created_at"]):
            self._forward(bucket_id, rec, project)

    def _forward(self, bucket_id, rec, project):
        """By the forwarder, with the line about the original sender as
        when filing a forwarded mail (specs/forwarding.md), internal, in
        ``FORWARDS_CATEGORY``"""
        if self._skip(rec, "Inbox::Forward"):
            return
        creator = self._user(rec.get("creator"))
        created = parse_time(rec["created_at"])
        title = fit(title_of(rec))

        def content(author, item=None):
            text = self._md(
                rec.get("content"),
                rec.get("content_attachments"),
                project=project,
                author=author,
                item=item,
                plain=True,
            )
            mail = ForwardedMail(
                sender_email=rec.get("from") or "",
                sent_on=timezone.localdate(created),
            )
            with translation.override(language_for(author)):
                line = forwarded_line(mail)
            text = "\n\n".join(part for part in [line, text] if part)
            return with_full_title(title_of(rec), text)

        def create():
            with importing(at=created):
                return ops.create_message(
                    project=project,
                    title=title,
                    creator=creator,
                    content=content(creator),
                    visible=False,
                    category=self._category_named(*FORWARDS_CATEGORY),
                )

        def update(item):
            text = content(item.creator, item)
            with self._changing(rec, item, [Action.EDITED]):
                file_ops.update_message(
                    item,
                    actor=None,
                    title=title,
                    content=text,
                    category=self._category_named(*FORWARDS_CATEGORY),
                )
            self._link(item, text, item.creator)

        item = self._upsert(
            "Inbox::Forward", rec, create=create, update=update, follow=True
        )
        if item is not None and self._touch("Inbox::Forward", rec):
            # Internal also when a client forwarded it
            self._top_visibility("Inbox::Forward", item, visible=False, rec=rec)
            self._stamp(item, rec)
        self._follow(
            "Inbox::Forward",
            rec,
            item,
            replies=f"/buckets/{bucket_id}/inbox_forwards/{rec['id']}/replies.json",
        )
        if item is not None and not self.dry:
            ops.refresh_message_activity(item)

    # Docs & Files -------------------------------------------------------------------------------

    def _vault(self, vault_id, project, folder):
        """The children of a vault: the root vault is the project's root
        (``_Folder()``)"""
        folders = list(self.client.paginate(f"/vaults/{vault_id}/vaults.json"))
        self._preload("Vault", folders)
        for rec in sorted(folders, key=lambda r: r.get("position", 0)):
            self._folder(rec, project, folder)
        documents = list(self.client.paginate(f"/vaults/{vault_id}/documents.json"))
        self._preload("Document", documents)
        for rec in documents:
            self._document(rec, project, folder)
        uploads = list(self.client.paginate(f"/vaults/{vault_id}/uploads.json"))
        self._preload("Upload", uploads)
        for rec in uploads:
            self._upload(rec, project, folder)

    def _folder(self, rec, project, folder):
        nested = folder.nested
        parent, visible, twinned = self._place(rec, "folder", folder, "Vault")
        if self._parent_gone(parent, nested, twinned):
            return
        project = self._project_of(parent, project)
        creator = self._user(rec.get("creator"))
        if not nested:
            self._container_recs["Vault", rec["id"]] = rec

        def create():
            with importing(at=parse_time(rec["created_at"])):
                return ops.create_folder(
                    project=project,
                    title=fit(rec["title"]),
                    creator=creator,
                    parent=parent,
                    visible=visible,
                )

        def update(item):
            # Renamed in Basecamp (found 2026-11-28: neither it nor its
            # internal twin followed)
            with self._changing(rec, item, [Action.EDITED]):
                file_ops.update_folder(item, actor=None, title=fit(rec["title"]))
            if not nested:
                self._rename_twin("Vault", rec)

        item = self._upsert(
            "Vault",
            rec,
            create=create,
            update=update,
            follow=True,
            into=parent or project,
            done=self._place_noted(rec, folder.place),
        )
        if item is not None and twinned is not None:
            # Not one staying where it is (``_place()``): that's not where
            # Basecamp has it (verification round 8's risk)
            self._read_in[item.pk] = parent.pk if parent is not None else None
        if item is not None and not nested:
            self._read_visible[item.pk] = visible
        key = ("Vault", rec["id"])
        basecamp = None if nested else visible
        in_place = self._in_place(
            "Vault", item, parent, rec, project, folder, twinned=twinned
        )
        if in_place:
            visible = self._container_visible(
                "Vault", rec, item, visible, switch=not nested
            )
        self._put(
            "Vault",
            item,
            parent,
            visible,
            rec,
            project,
            folder,
            twinned=twinned,
            basecamp=basecamp,
        )
        if not in_place:
            # What its children inherit where staff put it
            visible = item.is_client_visible
        if key not in self._gone:
            container = folder.container
            if not nested or (
                key in self._made_visible and container not in self._made_visible
            ):
                container = key
            children = _Folder(
                place=rec["id"],
                item=item,
                visible=visible,
                # Of a folder internal in Basecamp too: clients may see it or
                # one of its subfolders here (found 2026-11-29 in
                # verification round 9: one staff showed to clients had none,
                # every later run crashed on its internal children)
                internal=(
                    folder.internal
                    if nested
                    else self._internal_folder(rec, project, creator)
                ),
                container=container,
            )
            self._vault(rec["id"], project, children)
            self._children_done("Vault", rec)
        # Stored as read once its children are (found 2026-11-29 in
        # verification round 5: a run stopped among them skipped it)
        self._follow("Vault", rec, item, comments=False)

    def _document(self, rec, project, folder):
        if self._skip(rec, "Document") and not self._in_made_visible(
            rec, folder.visible, folder.container
        ):
            return
        parent, visible, twinned = self._place(rec, "doc", folder, "Document")
        if self._parent_gone(parent, folder.nested, twinned):
            return
        project = self._project_of(parent, project)
        creator = self._user(rec.get("creator"))

        def content(item=None):
            return self._md(
                rec.get("content"),
                rec.get("content_attachments"),
                project=project,
                author=creator,
                item=item,
            )

        def create():
            with importing(at=parse_time(rec["created_at"])):
                return ops.create_doc(
                    project=project,
                    title=rec["title"],
                    creator=creator,
                    parent=parent,
                    content=content(),
                    visible=visible,
                )

        def update(item):
            # Somebody's typing not saved yet is theirs, saved first, now
            # (decided 2026-11-29 by the user, verification round 5: it
            # was saved as part of the import, at Basecamp's time, its
            # mentions never told)
            with not_importing():
                file_ops.save_live(item.pk)
            # In the creator's name: a doc's versions need an author, its
            # edits are credited to who wrote them (collab.live.merge());
            # undoing an edit made in Biwak since, now (``_changing()``)
            if self._undoes_biwak(
                item, [Action.EDITED], parse_time(rec.get("updated_at"))
            ):
                changing = self._now()
            else:
                changing = importing(at=parse_time(rec.get("updated_at")))
            with changing:
                file_ops.update_doc(
                    item,
                    actor=item.creator,
                    content=with_heading(rec["title"], content(item)),
                )

        item = self._upsert(
            "Document",
            rec,
            create=create,
            update=update,
            follow=True,
            into=parent or project,
            done=self._place_noted(rec, folder.place),
        )
        self._put_leaf(
            "Document", item, parent, visible, rec, project, folder, twinned=twinned
        )
        self._follow("Document", rec, item)

    def _upload(self, rec, project, folder):
        if self._skip(rec, "Upload") and not self._in_made_visible(
            rec, folder.visible, folder.container
        ):
            return
        name = rec.get("filename") or rec["title"]
        listed_in = (rec.get("parent") or {}).get("title")
        where = " / ".join(filter(None, [self._project_name, listed_in]))
        if self._too_large(name, rec.get("byte_size") or 0, where, rec.get("app_url")):
            return
        parent, visible, twinned = self._place(rec, "file", folder, "Upload")
        if self._parent_gone(parent, folder.nested, twinned):
            return
        project = self._project_of(parent, project)
        creator = self._user(rec.get("creator"))

        def description(item=None):
            return self._md(
                rec.get("description"),
                rec.get("description_attachments"),
                project=project,
                author=creator,
                item=item,
            )

        version = []

        def prepare():
            """Downloaded and stored before the transaction (``_write()``)"""
            try:
                data = self.client.download(rec["download_url"])
            except (api.NotFound, api.ApiError, KeyError) as exc:
                self.problem(f"File {rec.get('filename')} not downloaded: {exc}")
                raise _Skip from exc
            try:
                version.append(
                    ops.stored_version(
                        ContentFile(data, name=name),
                        project=project,
                        uploaded_by=creator,
                    )
                )
            except attachments.UploadError as exc:
                self._too_large(name, None, where, rec.get("app_url"))
                raise _Skip from exc

        def create():
            with importing(at=parse_time(rec["created_at"])):
                return ops.create_upload(
                    project=project,
                    file=version[0],
                    creator=creator,
                    parent=parent,
                    description=description(),
                    visible=visible,
                )

        def update(item):
            text = description(item)
            with self._changing(rec, item, [Action.EDITED]):
                file_ops.update_upload(item, actor=None, description=text)
            self._link(item, text, creator)

        try:
            item = self._upsert(
                "Upload",
                rec,
                create=create,
                update=update,
                follow=True,
                into=parent or project,
                prepare=prepare,
                done=self._place_noted(rec, folder.place),
            )
        except _Skip:
            return
        self._put_leaf(
            "Upload", item, parent, visible, rec, project, folder, twinned=twinned
        )
        self._follow("Upload", rec, item)

    # Check-ins ------------------------------------------------------------------------------------

    def _questionnaire(self, questionnaire_id, project):
        path = f"/questionnaires/{questionnaire_id}/questions.json"
        questions = list(self.client.paginate(path, fresh=True))
        self._listing("Question", questions)
        self._archived_listings["Question"].append(path)
        self._preload("Question", questions)
        for rec in questions:
            self._question(rec, project)

    def _question(self, rec, project):
        creator = self._user(rec.get("creator"))
        visible = bool(rec.get("visible_to_clients"))
        try:
            rule, starts_on, time_of_day = schedule_of(rec["schedule"])
        except (ValueError, KeyError, schedules.InvalidRule) as exc:
            self.problem(f"Skipped check-in {rec['title']!r} ({rec['id']}): {exc}")
            return

        def create():
            with importing(at=parse_time(rec["created_at"])):
                item = checkin_ops.create_question(
                    project=project,
                    title=fit(rec["title"]),
                    creator=creator,
                    rule=rule,
                    starts_on=starts_on,
                    time_of_day=time_of_day,
                    visible=visible,
                )
                # Never asked again from here: Basecamp keeps asking. The
                # import's own doing, not the creator's (decided 2026-12-13
                # by the user, verification round 29): "Biwak paused …", at
                # the creation's time
                with importing(noted="basecamp"):
                    checkin_ops.pause(item, actor=None)
            return item

        def update(item):
            with self._changing(rec, item, [Action.EDITED]):
                checkin_ops.update_question(
                    item,
                    actor=None,
                    title=fit(rec["title"]),
                    rule=rule,
                    starts_on=starts_on,
                    time_of_day=time_of_day,
                )

        item = self._upsert("Question", rec, create=create, update=update, follow=True)
        if ("Question", rec["id"]) in self._gone:
            return
        answers = list(self.client.paginate(f"/questions/{rec['id']}/answers.json"))
        self._preload("Question::Answer", answers)
        visible = self._question_switch(item, visible, rec, answers)
        if item is not None:
            self._restamp("Question", item, rec)
        # Those who answered since the last run are asked; who answered
        # before was asked then, and may have been taken off in Biwak since
        # (decided 2026-11-28: Biwak's change stays). An answer's state is
        # stored after its author is asked, so a run stopped in between
        # asks them the next time (found 2026-11-28, round 2: only answers
        # created in the same run counted, the others' authors were lost)
        asked = []
        read = []
        for answer in answers:
            if self._skip(answer, "Question::Answer"):
                continue
            mapped, _found = self._mapping("Question::Answer", answer["id"])
            new = mapped is None or mapped.basecamp_updated_at is None
            user, done = self._answer(answer, rec, item, visible)
            if done:
                read.append(answer)
            gone = ("Question::Answer", answer["id"]) in self._gone
            if user is not None and new and not gone and user not in asked:
                asked.append(user)
        if item is not None and asked and not self.dry:
            # Inactive people too, as if they were active: clients and
            # externals are imported inactive, and are asked once activated
            # (decided 2026-11-29 by the user, verification round 4: they
            # were left out)
            sees = (
                people_who_see(item.project, item.is_client_visible, active=False)
                if item.status != Status.TRASHED
                else User.objects.none()
            )
            allowed = sees.filter(pk__in=[u.pk for u in asked])
            if allowed:
                with importing(noted="basecamp"):
                    checkin_ops.set_people(
                        item,
                        # Those asked before who can't see it anymore
                        # (removed from the project meanwhile) aren't kept
                        sorted(
                            set(allowed)
                            | set(
                                sees.filter(pk__in=item.question.people.values("pk"))
                            ),
                            key=lambda u: u.pk,
                        ),
                        # Basecamp doesn't say who asked them
                        actor=None,
                    )
        for answer in read:
            self._settle("Question::Answer", answer)
        self._follow("Question", rec, item, comments=False)

    def _question_switch(self, item, visible, rec, answers):
        """The question's visibility after this run (Basecamp's
        ``visible``), set and noted"""
        basecamp = visible
        if ("Question", rec["id"]) in self._created:
            # Created with it
            self._visible_seen["Question", rec["id"]] = basecamp
            return visible
        if item is None:
            return visible
        visible = self._question_visibility(
            item, self._visibility("Question", rec, item, visible), rec, answers
        )
        if self._touch("Question", rec):
            # Followed like messages' and lists' (found 2026-11-28: an
            # internal answer landed visible to clients)
            self._top_visibility("Question", item, visible, rec, basecamp=basecamp)
        return visible

    def _question_visibility(self, item, visible, rec, answers):
        """Whether the question imported before is visible to clients after
        this run. Made visible in Basecamp with internal answers imported
        before, it stays internal and the report says so: answers can't
        move (decided 2026-11-29 by the user, verification round 4: they
        became visible to clients)."""
        item.refresh_from_db()
        if ("Question", rec["id"]) in self._skipped:
            # Not touched: its answers go where it is
            return item.visible_to_clients
        if not visible or item.visible_to_clients:
            return visible
        internal = [
            answer for answer in answers if not answer.get("visible_to_clients")
        ]
        self._preload("Question::Answer", internal)
        if any(self._find("Question::Answer", answer["id"]) for answer in internal):
            self.problem(
                f"Check-in question {rec['title']!r} ({rec['id']}) stays internal:"
                " visible to clients in Basecamp, but its internal answers can't"
                " move"
            )
            return False
        return True

    def _answer(self, rec, question_rec, question, visible):
        """(The author, whether the answer was read completely: its state
        is stored by ``_question()``)"""
        if not self._inherits(rec, visible, "check-in answer"):
            # Answers can't be moved elsewhere
            self.problem(
                f"Skipped check-in answer {rec['id']}: internal in Basecamp,"
                " inside a question visible to clients"
            )
            return None, False
        user = self._user(rec.get("creator"))
        day = dt.date.fromisoformat(rec.get("group_on") or rec["created_at"][:10])

        def create():
            with importing(at=parse_time(rec["created_at"])):
                schedule = question.question
                asked_at = dt.datetime.combine(
                    day, schedule.time_of_day, tzinfo=ZoneInfo(settings.TIME_ZONE)
                )
                occurrence = checkin_ops.add_occurrence(
                    question, date=day, asked_at=asked_at
                )
                if self._answered(occurrence, user):
                    self.problem(
                        f"Skipped answer {rec['id']}: {user} answered on {day} already"
                    )
                    raise _Skip
                # Who answered was asked (decided 2026-11-28 by the user:
                # imported occurrences asked nobody)
                occurrence.asked.add(user)
                return checkin_ops.create_answer(
                    question,
                    user,
                    self._md(
                        rec.get("content"),
                        rec.get("content_attachments"),
                        project=question.project,
                        author=user,
                    ),
                    occurrence,
                )

        def update(item):
            text = self._md(
                rec.get("content"),
                rec.get("content_attachments"),
                project=item.project,
                author=item.creator,
                item=item,
            )
            with self._changing(rec, item, [Action.EDITED]):
                checkin_ops.update_answer(
                    Answer.objects.get(item=item), text, actor=None
                )
            self._link(item, text, item.creator)

        try:
            item = self._upsert(
                "Question::Answer",
                rec,
                create=create,
                update=update,
                follow=True,
                into=question,
            )
        except _Skip:
            return user, False
        if item is not None:
            self._restamp("Question::Answer", item, rec)
        done = self._follow(
            "Question::Answer", rec, item, subscriptions=False, settle=False
        )
        return user, done

    def _answered(self, occurrence, user):
        """Whether the person has an active answer of the occurrence: one
        per person (decided 2026-11-29 by the user, verification round 4).
        Not one in Basecamp's trash, which this run trashes here (found
        2026-11-29 in verification round 5: an answer given anew for the
        same day was skipped for good)."""
        answers = occurrence.answers.filter(author=user).not_trashed()
        if not answers.exists():
            return False
        trashed = {rec["id"] for rec in self._trashed("Question::Answer")}
        return answers.exclude(
            item__in=ImportedObject.objects.filter(
                basecamp_type="Question::Answer",
                basecamp_id__in=trashed,
                content_type=ContentType.objects.get_for_model(Item),
            ).values("object_id")
        ).exists()

    # After the project --------------------------------------------------------------------

    def _bookmarks(self, project):
        """The bookmarks of the person whose token it is, once each (noted
        on the project's mapping like its members): one removed in Biwak
        doesn't come back. Those of the Basecamp project's recordings,
        wherever they are in Biwak now (found 2026-11-29 in the risks
        checked again: one moved to another project before was never
        bookmarked); rows without the Basecamp project by the Biwak one."""
        bc_id = (
            ImportedObject.objects
            .filter(
                basecamp_type__in=[PROJECT, TEMPLATE],
                content_type=ContentType.objects.get_for_model(project),
                object_id=project.pk,
            )
            .values_list("basecamp_type", "basecamp_id")
            .first()
        )
        mapped, done = self._done(*bc_id) if bc_id else (None, {})
        marked = set(done.get("bookmarks", ()))
        try:
            bookmarks = list(self.client.paginate("/my/bookmarks.json"))
        except api.NotFound:
            return
        recordings = defaultdict(list)
        for bookmark in bookmarks:
            recordings[bookmark["recording"]["type"]].append(bookmark["recording"])
        for bc_type, listed in recordings.items():
            self._preload(bc_type, listed)
        for bookmark in bookmarks:
            recording = bookmark["recording"]
            item = self._find(recording["type"], recording["id"])
            key = f"{self.actor.pk}:{recording['id']}"
            if not isinstance(item, Item) or key in marked:
                continue
            bucket = self._mappings[recording["type"], recording["id"]].basecamp_bucket
            if (
                bucket == self._bucket
                if bucket is not None
                else item.project_id == project.pk
            ):
                bookmark_ops.add_bookmark(self.actor, item=item)
                marked.add(key)
        if mapped is not None and marked != set(done.get("bookmarks", ())):
            mapped.done = mapped.done | {"bookmarks": sorted(marked)}
            mapped.save(update_fields=["done"])


def recurrence_of(schedule):
    """A to-do's ``repetition_schedule`` (not in Basecamp's documentation,
    seen in the API 2026-11-23) as (RRULE, end date); ``ValueError`` for
    what we don't know. Monthly by day of the month comes as
    ``every_day_of_month`` and ``custom_month`` (with ``month_interval``),
    whose ``days`` are days of the month; the rest are a check-in's shapes
    (``schedule_of()``), whose ``days`` are weekdays"""
    ends_on = schedule.get("end_date")
    ends_on = dt.date.fromisoformat(ends_on) if ends_on else None
    frequency = schedule.get("frequency")
    if frequency in {"every_day_of_month", "custom_month"}:
        interval = schedule.get("month_interval") or 1
        days = sorted({int(day) for day in schedule.get("days") or []})
        if not days:
            days = [dt.date.fromisoformat(schedule["start_date"]).day]
        if any(day < 1 or day > 31 for day in days):
            raise ValueError(f"days of the month {days!r}")
        if len(days) == 1 and days[0] >= 29:
            # The 29th to 31st: the last day of shorter months
            # (specs/todos.md), as for check-ins
            rule = (
                f"FREQ=MONTHLY;INTERVAL={interval};BYMONTHDAY=28,29,30,31;BYSETPOS=-1"
            )
        else:
            rule = f"FREQ=MONTHLY;INTERVAL={interval};BYMONTHDAY={','.join(map(str, days))}"
        return schedules.validate(rule), ends_on
    rule, _start, _time = schedule_of(schedule)
    return rule, ends_on


class _Skip(Exception):
    """Leaves the transaction of one object without writing it"""


def schedule_of(schedule):
    """Basecamp's check-in schedule as (RRULE, first date, time of day)
    in the canonical form (``schedules.validate()``); ``ValueError`` for
    what we don't know"""
    start = dt.date.fromisoformat(schedule["start_date"])
    time_of_day = dt.time(schedule.get("hour", 0), schedule.get("minute", 0))
    days = [WEEKDAYS[int(day)] for day in schedule.get("days") or []]
    days = days or [WEEKDAYS[(start.weekday() + 1) % 7]]
    frequency = schedule["frequency"]
    if frequency == "every_day":
        everyday = len(days) in {0, 7} or not schedule.get("days")
        rule = "FREQ=DAILY" if everyday else f"FREQ=WEEKLY;BYDAY={','.join(days)}"
    elif frequency in {"every_week", "on_certain_days"}:
        rule = f"FREQ=WEEKLY;BYDAY={','.join(days)}"
    elif frequency == "every_other_week":
        rule = f"FREQ=WEEKLY;INTERVAL=2;BYDAY={','.join(days)}"
    elif frequency == "every_month":
        interval = schedule.get("month_interval") or 1
        if schedule.get("week_instance") is not None:
            # "The last Monday of the month" may come as -1 or as 5: the last
            # one either way (a 5th Monday doesn't exist every month)
            instance = int(schedule["week_instance"])
            instance = -1 if instance < 0 or instance >= 5 else instance
            rule = (
                f"FREQ=MONTHLY;INTERVAL={interval};BYDAY={days[0]};BYSETPOS={instance}"
            )
        elif start.day >= 29:
            rule = (
                f"FREQ=MONTHLY;INTERVAL={interval};BYMONTHDAY=28,29,30,31;BYSETPOS=-1"
            )
        else:
            rule = f"FREQ=MONTHLY;INTERVAL={interval};BYMONTHDAY={start.day}"
    else:
        raise ValueError(f"unknown frequency {frequency!r}")
    return schedules.validate(rule), start, time_of_day
