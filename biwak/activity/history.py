"""The history of an item from the audit log (specs/feed.md)

The audit log (``biwak/audit/``) records every change of the item's rows
with who made it. This condenses it into readable changes: which field
changed when and by whom, with the old and the new value, texts as a diff.
Events say what happened, this says the details. Like Governance's history
(``governance/history/audit.py``) it reads the rows of the tables by primary
key and knows which columns matter; positions and timestamps don't.
"""

import dataclasses
import datetime as dt
import difflib

from django.db.models import Choices, Exists, OuterRef, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext, pgettext

from biwak.accounts.models import User
from biwak.activity import mentions
from biwak.audit.models import IMPORT_USER_NAME, LoggedAction
from biwak.items.models import Group, Item, Kind, Status, TodoList
from biwak.projects.models import Project


# table → column → (label, kind of value); the other columns are ignored
TEXT, VALUE, BOOL, DATE, TIME, ITEM, GROUP, COMPLETED, PAUSED, SCHEDULE = (
    "text",
    "value",
    "bool",
    "date",
    "time",
    "item",
    "group",
    "completed",
    "paused",
    "schedule",
)
# Moved to another project (specs/lists-across-projects.md)
PROJECT = "project"
# Folders hold docs, files and folders; lists hold to-dos
IN_FOLDERS = {Kind.DOC, Kind.FILE, Kind.FOLDER}


def _fields(item):
    return {
        "items_item": {
            "title": (gettext("Title"), VALUE),
            "project_id": (gettext("Project"), PROJECT),
            "parent_id": (
                gettext("Folder") if item.kind in IN_FOLDERS else gettext("List"),
                ITEM,
            ),
            "is_client_visible": (gettext("Visible to clients"), BOOL),
            "status": (gettext("Status"), Status),
        },
        "items_todo": {
            "notes": (gettext("Notes"), TEXT),
            "group_id": (gettext("Group"), GROUP),
            "starts_on": (gettext("Starts on"), DATE),
            "due_on": (gettext("Due on"), DATE),
            "completed_at": (gettext("Completed"), COMPLETED),
            "obsolete": (gettext("Obsolete"), BOOL),
        },
        "items_todolist": {
            "description": (gettext("Description"), TEXT),
            "view": (gettext("View"), TodoList.View),
        },
        "items_message": {"content": (gettext("Content"), TEXT)},
        "items_upload": {"description": (gettext("Description"), TEXT)},
        "items_doc": {"content": (gettext("Content"), TEXT)},
        "checkins_answer": {"content": (gettext("Content"), TEXT)},
        "checkins_question": {
            "rule": (gettext("Schedule"), SCHEDULE),
            "starts_on": (gettext("First asked on"), DATE),
            "time_of_day": (gettext("Time of day"), TIME),
            "paused_at": (gettext("Paused"), PAUSED),
        },
    }


# The people of an item: table → (kind, column of the item, label added,
# label removed)
def _people_tables():
    return {
        "items_todo_assignees": (
            Kind.TODO,
            "todo_id",
            gettext("Assigned"),
            gettext("Unassigned"),
        ),
        "checkins_question_people": (
            Kind.QUESTION,
            "question_id",
            gettext("Asked"),
            gettext("No longer asked"),
        ),
    }


@dataclasses.dataclass
class Change:
    when: dt.datetime
    # The person, or the audit's name (a job, 🧚 for nobody) if it's not a person
    user: User | None
    user_name: str
    field: str
    label: str
    kind: str  # created, changed, assigned, unassigned
    old: str | None = None
    new: str | None = None
    # ``[("+", line), ("-", line), (" ", line)]`` for texts
    diff: list | None = None
    # Several people typing a doc (``user`` None, ``user_name`` their
    # names; decided 2026-11-29 by the user, verification round 4)
    users: list = dataclasses.field(default_factory=list)


def diff_lines(old, new, context=1):
    """The lines which changed with some context, separated by ("…", "")"""
    a, b = (old or "").splitlines(), (new or "").splitlines()
    lines = []
    for group in difflib.SequenceMatcher(None, a, b).get_grouped_opcodes(context):
        if lines:
            lines.append(("…", ""))
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                lines += [(" ", line) for line in a[i1:i2]]
            else:
                lines += [("-", line) for line in a[i1:i2]]
                lines += [("+", line) for line in b[j1:j2]]
    return lines


def _rows(item):
    """The audit rows of the item's tables, oldest first. The detail rows
    share the item's primary key (as ``item_id``)."""
    pk = str(item.pk)
    wanted = Q(table_name="items_item", row_data__id=pk) | Q(
        table_name=type(item.detail)._meta.db_table, row_data__item_id=pk
    )
    for table, (kind, column, *_labels) in _people_tables().items():
        if item.kind == kind:
            wanted |= Q(table_name=table, **{f"row_data__{column}": pk})
    return list(
        LoggedAction.objects.filter(wanted, row_data__isnull=False).order_by("event_id")
    )


def _ids(rows, column):
    return {
        int(value)
        for row in rows
        for source in [row.row_data or {}, row.changed_fields or {}]
        for key, value in source.items()
        if key == column and value
    }


def _show(rows, viewer, item):
    """The function turning a raw value of a kind into text"""
    from biwak import schedules

    # Lists and folders in the trash too: the history is staff's, and the
    # trash is theirs (found 2026-11-28, verification: "another list")
    visible = Item.objects.visible_to(viewer, with_trashed=True)
    items = {
        i.pk: i.shown_title for i in visible.filter(pk__in=_ids(rows, "parent_id"))
    }
    # The groups of lists the viewer sees; of the others (a to-do moved
    # in from a project they can't open) only that they exist (found
    # 2026-11-28, verification round 2: their titles were shown)
    groups = {
        pk: title if seen else gettext("another group")
        for pk, title, seen in Group.objects
        .filter(pk__in=_ids(rows, "group_id"))
        .annotate(seen=Exists(visible.filter(pk=OuterRef("todolist"))))
        .values_list("pk", "title", "seen")
    }
    projects = dict(
        Project.objects
        .accessible_to(viewer)
        .filter(pk__in=_ids(rows, "project_id"))
        .values_list("pk", "name")
    )

    def show(kind, raw):
        if raw in {None, ""}:
            return None
        if isinstance(kind, type) and issubclass(kind, Choices):
            # The label in the reader's language, not the stored value
            return str(dict(kind.choices).get(raw, raw))
        if kind == BOOL:
            return gettext("yes") if raw in {"t", "true", True} else gettext("no")
        if kind == ITEM:
            return items.get(
                int(raw),
                gettext("another folder")
                if item.kind in IN_FOLDERS
                else gettext("another list"),
            )
        if kind == PROJECT:
            return projects.get(int(raw), gettext("another project"))
        if kind == GROUP:
            return groups.get(int(raw), gettext("a deleted group"))
        if kind == TIME:
            return raw[:5]
        if kind == SCHEDULE:
            return schedules.describe(raw)
        if kind in {COMPLETED, PAUSED}:
            when = parse_datetime(raw)
            return timezone.localtime(when).strftime("%Y-%m-%d %H:%M") if when else raw
        return raw

    return show


def _assignment(row, who, people):
    """Assigned or unassigned, asked or no longer asked"""
    assigned = row.action == "I"
    _kind, _column, added, removed = _people_tables()[row.table_name]
    name = people.get(int(row.row_data["user_id"]))
    return Change(
        **who,
        field="assignees" if row.table_name == "items_todo_assignees" else "people",
        label=added if assigned else removed,
        kind="assigned" if assigned else "unassigned",
        # "someone" everywhere (decided 2026-11-28); "jemand" in German,
        # where the feed's sentences need "jemanden"
        new=str(name) if name else pgettext("person", "someone"),
    )


def _updates(row, who, show, fields, text):
    for column, (label, kind) in fields.get(row.table_name, {}).items():
        if column not in (row.changed_fields or {}):
            continue
        old, new = row.row_data.get(column), row.changed_fields[column]
        change = Change(**who, field=column, label=label, kind="changed")
        if kind == COMPLETED:
            change.label = gettext("Completed") if new else gettext("Reopened")
        if kind == PAUSED:
            change.label = gettext("Paused") if new else gettext("Resumed")
        if kind == TEXT:
            old, new = text(old), text(new)
            change.old, change.new = old or None, new or None
            change.diff = diff_lines(old, new)
        elif column == "title":
            change.old, change.new = (
                text(old, markdown=False) or None,
                text(new, markdown=False) or None,
            )
        else:
            change.old, change.new = show(kind, old), show(kind, new)
        yield change


# The import's own changes this soon after it created the item are its
# stamping (Basecamp's times, visibility, completion): left out
IMPORT_STAMPING = dt.timedelta(minutes=10)


def _stamping(rows):
    """The event IDs of the import's own updates of the item right after
    it created it (decided 2026-11-28 by the user, verification round 2):
    rows by the import (``IMPORT_USER_NAME``) following its insert of the
    item with nobody else's in between, within ``IMPORT_STAMPING``.
    Assignments and people asked stay, as for any item created with
    them."""
    stamping, created = set(), None
    for row in rows:
        if row.table_name in _people_tables():
            continue
        if row.action == "I" and row.table_name == "items_item":
            created = row if row.user_name == IMPORT_USER_NAME else None
        elif created is None:
            continue
        elif (
            row.user_name != IMPORT_USER_NAME
            or row.created_at - created.created_at > IMPORT_STAMPING
        ):
            created = None
        elif row.action == "U":
            stamping.add(row.event_id)
    return stamping


def _published(rows):
    """The row of a doc begun as a draft becoming a doc, at its first save
    with text (``files.operations._store()``, with its title then), and the
    rows its history leaves out: the draft's before and the first text,
    the doc's creation (decided 2026-11-29 by the user, verification round
    5: the draft's empty title and "# " were shown)"""
    from biwak.items.operations import is_blank

    published = next(
        (
            row
            for row in rows
            if row.table_name == "items_item"
            and row.action == "U"
            and (row.changed_fields or {}).get("is_draft") in {"f", "false"}
        ),
        None,
    )
    if published is None:
        return None, set()
    left_out = {row.event_id for row in rows if row.event_id < published.event_id}
    first_text = next(
        (
            row
            for row in rows
            if row.event_id > published.event_id
            and row.table_name == "items_doc"
            and "content" in (row.changed_fields or {})
        ),
        None,
    )
    if first_text is not None and is_blank(first_text.row_data.get("content") or ""):
        left_out.add(first_text.event_id)
    return published, left_out


def history(item, viewer):
    """The changes of the item, newest first, without the import's own
    stamping (``_stamping()``); a doc begun as a draft from its first save
    with text (``_published()``). ``viewer`` only sees the titles of items
    they can see."""
    rows = _rows(item)
    published, left_out = _published(rows)
    show = _show(rows, viewer, item)

    def text(raw, *, markdown=True):
        """Mentions as the pages show them to the viewer: ``@`` and the
        current name of who they may know (decided 2026-11-29 by the user,
        verification round 4: the stored syntax was shown); titles as
        plain text (``markdown=False``)"""
        if not raw:
            return raw
        with mentions.reading_as(viewer):
            return mentions.plain(raw, item, markdown=markdown)

    fields = _fields(item)
    people = {
        u.pk: u
        for u in User.objects.filter(
            pk__in={pk for r in rows for pk in r.user_ids} | _ids(rows, "user_id")
        )
    }
    # Assigned and asked: named only if the viewer may know them (clients
    # and externals: members, specs/access.md), else "someone"
    known = {u.pk: u for u in item.project.people_known_to(viewer, people.values())}
    changes = []
    stamping = _stamping(rows) | left_out
    for row in rows:
        if row.event_id in stamping:
            continue
        user = people.get(row.user_id)
        several = [] if user else [people[pk] for pk in row.user_ids if pk in people]
        who = {
            "when": row.created_at,
            "user": user,
            "users": several,
            "user_name": (
                ""
                if user
                else ", ".join(str(u) for u in several)
                if several
                else (row.user_name or "🧚")
            ),
        }
        if row.table_name in _people_tables():
            if row.action in {"I", "D"}:
                changes.append(_assignment(row, who, known))
        elif row.action == "I" and row.table_name == "items_item" or row is published:
            title = (row.changed_fields or {}).get("title", row.row_data.get("title"))
            changes.append(
                Change(
                    **who,
                    field="created",
                    label=gettext("Created"),
                    kind="created",
                    new=text(title, markdown=False),
                )
            )
        elif row.action == "U":
            changes += _updates(row, who, show, fields, text)
    return list(reversed(changes))
