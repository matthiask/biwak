"""Creating and changing items (specs/core.md)

Every change goes through here: it writes the item and its detail row
together, keeps positions and the stored visibility right, and records the
event and the subscriptions. Views, the API and imports call these, they
don't save items themselves.
"""

import copy
import datetime as dt
import hashlib
import json
import uuid
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.core.files import File
from django.db import connection, transaction
from django.db.models import Exists, F, Max, OuterRef, Q, TextChoices
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from biwak import schedules
from biwak.accounts.models import Color, User, own_staff
from biwak.activity import mentions
from biwak.activity.models import Action, Event, LevelOverride, Subscription
from biwak.activity.notify import (
    forget_left,
    forget_taken_off,
    keep_out,
    notify_people,
    watchers,
    who_can_see,
)
from biwak.activity.operations import (
    bring_back,
    is_importing,
    read_by_acting,
    record,
    subscribe,
)
from biwak.files import attachments, references
from biwak.files.models import (
    Attachment,
    FileVersion,
    content_type_for,
    new_key,
)
from biwak.files.titles import doc_title, with_heading
from biwak.items import editing, visibility
from biwak.items.models import (
    STALE_AFTER,
    STALE_AFTER_LONG,
    SWITCHABLE,
    Assignment,
    Comment,
    Doc,
    DocVersion,
    Folder,
    Group,
    Item,
    Kind,
    Message,
    Status,
    Todo,
    TodoList,
    Upload,
)
from biwak.live import announce as live
from biwak.projects import locks, operations as project_ops
from biwak.projects.locks import lock_projects_of, try_lock_projects_of
from biwak.projects.models import Membership, Project, knows_people_of
from biwak.public_links.operations import end_links
from biwak.richtext import checklists
from biwak.richtext.text import line_breaks


def _next_position(qs):
    return (qs.aggregate(m=Max("position"))["m"] or 0) + 1


def create_item(
    *,
    project,
    kind,
    title,
    creator,
    parent=None,
    visible=False,
    position=None,
    draft=False,
    root=None,
):
    """The item of a new item with its stored visibility, for the
    ``create_*`` operations (of every app), which add the detail model and
    record the event (``created()``). ``position``: at the end of its
    siblings of the same kind unless given. ``root``: the parent's root,
    locked and read again by the caller already (``lock_lists()``), whose
    switch it takes. ``ArchivedProject`` in an archived project, read
    under its lock (``refuse_archived()``), except for check-in answers."""
    # Held already when the operation locked the parent
    locks.lock_projects(project)
    if kind != Kind.ANSWER:
        refuse_archived(project)
    if position is None:
        siblings = Item.objects.filter(project=project, parent=parent, kind=kind)
        position = _next_position(siblings)
    item = Item(
        project=project,
        parent=parent,
        kind=kind,
        title=title,
        creator=creator,
        position=position,
        visible_to_clients=visible,
        is_draft=draft,
    )
    if root is not None:
        # New, nothing in it yet: stored with it
        item.is_client_visible = root.visible_to_clients and root.has_switch
        item.save()
        return item
    item.save()
    visibility.recompute(item)
    return item


class ArchivedProject(ValueError):
    """Nothing new in an archived project: lists, folders, docs (drafts
    too), files, check-ins (decided 2026-11-29 by the user, verification
    round 10: created at the top of a project being merged, it landed in
    the archived source); a 400 in the API. To-dos and messages say so
    in their own words (``refuse_closed()``, ``takes_messages()``);
    comments and check-in answers stay allowed."""

    def __init__(self):
        super().__init__(gettext("Nothing can be added to an archived project."))


def refuse_archived(project):
    """``ArchivedProject`` when the project is archived, read again (under
    its lock, taken by the caller); not while importing, which brings the
    source's items wherever they are"""
    if is_importing():
        return
    if Project.objects.filter(pk=project.pk, archived_at__isnull=False).exists():
        raise ArchivedProject


def takes_new(project):
    """Whether new lists, folders, docs, files and check-ins go into the
    project: not archived (``refuse_archived()``); the pages and the
    palette offer them only then"""
    return project.archived_at is None


def created(item, creator, **data):
    """The creator subscribed and the event recorded (returned), with
    ``data`` (a ``batch`` of files uploaded together). Not for folders:
    creating one is housekeeping, and following a folder brings every new
    file whatever the level (decided 2026-11-22, specs/notifications.md)"""
    if item.kind != Kind.FOLDER:
        subscribe(creator, item)
    return record(
        actor=creator, action=Action.CREATED, project=item.project, item=item, **data
    )


def _group_gone(group):
    """``GroupGone`` when the group was deleted after the request read it,
    checked under its list's lock (``lock_lists()``, as deleting takes it;
    found 2026-11-29, verification round 8: renaming saved a deleted row, a
    500)"""
    if not Group.objects.filter(pk=group.pk).exists():
        raise GroupGone


class Gone(ValueError):
    """What a change goes into was trashed (or moved to another project)
    after the request read it (found 2026-11-29, verification round 6);
    410 Gone in the API with its message (decided 2026-11-29 by the user,
    verification round 8)"""

    def __init__(self, message=None):
        super().__init__(
            message
            or gettext(
                "This isn’t here anymore: it was trashed, or you can’t see it anymore."
            )
        )


class GroupGone(Gone):
    """The group to create or move into was deleted after the request read
    it (found 2026-11-29, verification round 7: an ``IntegrityError``)"""

    def __init__(self):
        super().__init__(gettext("This group was deleted meanwhile."))


def _group_again(group, todolist_item):
    """The group read again under its list's lock (``lock_lists()``, as
    deleting a group takes it): ``GroupGone`` when it was deleted"""
    if group is None:
        return None
    found = Group.objects.filter(pk=group.pk).first()
    if found is None:
        raise GroupGone
    if found.todolist_id != todolist_item.pk:
        raise ValueError(gettext("The group belongs to another list."))
    return found


def locked_folder(folder, creator=None):
    """The folder to create or move something into, read again with its
    row locked, after its root's (``visibility.lock_roots()``, as a create
    or a move locks them): its project as it is now. ``Gone`` when it was
    trashed meanwhile, or for a ``creator`` who can't see it in the project
    it was moved to meanwhile (``refuse_moved_away()``) (found 2026-11-29, verification round 6: what went
    in was active inside a trashed folder and purged with it); not while
    importing, which brings the source's items wherever they are, like
    ``refuse_closed()``."""
    visibility.lock_roots(folder)
    # Without a join, as ``lock_lists()``
    list(Item.objects.select_for_update().filter(pk=folder.pk))
    locked = Item.objects.select_related("project").get(pk=folder.pk)
    if locked.status == Status.TRASHED and not is_importing():
        raise Gone
    if creator is not None:
        refuse_moved_away(folder, locked, creator)
    return locked


def try_lock_project_of(pk, *, job):
    """For jobs (``send_mails``, ``ask_due()``): whether the lock of the
    item's project was taken without waiting
    (``locks.try_lock_projects_of()``, which follows a move meanwhile
    without waiting too), in the job's transaction for the item. False
    when another transaction holds it (an import, a merge, a long change)
    or the item is gone: the job skips it and gets it at its next run
    (decided 2026-11-29 by the user, verification round 10: ``send_mails``
    waited, and the next minute's queued behind it). ``job`` names it for
    the log: skipping the same project for ten minutes is an error."""
    return pk in (locks.try_lock_projects_of(pk, job=job) or {})


def refuse_moved_away(container, locked, creator):
    """``Gone`` when the list or folder to create something in (the
    request's instance ``container``, ``locked`` read again under its lock)
    was moved to another project meanwhile and the creator can't see it
    there: a project staff can't open (limited, not a member), one a
    client isn't a member of (decided 2026-11-29 by the user,
    verification round 7: refused like moves). For a client also when it
    was hidden from them meanwhile: created internal, their to-do was
    hidden from them, refused like their move into a list hidden
    meanwhile (found 2026-11-29, verification round 8). Not while
    importing."""
    if locked.project_id != container.project_id or (
        creator.is_client and locked.is_client_visible != container.is_client_visible
    ):
        refuse_unseen(locked, creator)


def refuse_unseen(item, user):
    """``Gone`` unless ``user`` sees the (locked) item; not while
    importing"""
    if (
        not is_importing()
        and not Item.objects.visible_to(user).filter(pk=item.pk).exists()
    ):
        raise Gone


@transaction.atomic
def create_list(
    *, project, title, creator, description="", visible=False, view=TodoList.View.LIST
):
    item = create_item(
        project=project, kind=Kind.LIST, title=title, creator=creator, visible=visible
    )
    description = attachments.link(item, description, actor=creator, before="")
    TodoList.objects.create(item=item, description=description, view=view)
    event = created(item, creator)
    # Like every other text (decided 2026-12-02, verification round 12)
    mentions.update(
        item, mentions.titled(title, description), actor=creator, event=event
    )
    return item


def _checked_color(color):
    """A palette name or "" (specs/core.md, "Group colors"); ValueError for
    anything else, the clients' amber included"""
    if color:
        Color(color)
    return color


def _checked_stale_after(days):
    """90 or 365 days, nothing else (specs/stale-todos.md, decided
    2026-11-26: a switch, not arbitrary values)"""
    if days not in (STALE_AFTER, STALE_AFTER_LONG):
        raise ValueError(f"stale_after is {STALE_AFTER} or {STALE_AFTER_LONG}")
    return days


@transaction.atomic
def create_group(*, todolist, title, color="", stale_after=STALE_AFTER):
    lock_projects_of(todolist.pk)
    live.changed(todolist.item, action="grouped")
    return Group.objects.create(
        todolist=todolist,
        title=title,
        color=_checked_color(color),
        stale_after=_checked_stale_after(stale_after),
        position=_next_position(todolist.groups.all()),
    )


def _recurrence_fields(recurrence, ends_on, count, *, stored=""):
    """The validated recurrence fields of a to-do; without a rule neither an
    end date nor a count. Raises ``schedules.InvalidRule``. The ``stored``
    rule as it is: it may not be valid any more (it gives no date, never an
    error; found 2026-11-28, verification round 3), and changing something
    else keeps it, as for check-ins."""
    if recurrence and recurrence == stored:
        rule = stored
    else:
        rule = schedules.validate(recurrence) if recurrence else ""
    return {
        "recurrence": rule,
        "recurrence_ends_on": ends_on if rule else None,
        "recurrence_count": count if rule else None,
    }


class InvalidDates(ValueError):
    """A start date without a due date or after it (specs/start-dates.md);
    the message says which"""


def check_dates(starts_on, due_on):
    """Raises ``InvalidDates`` unless ``starts_on`` is empty, or there's a
    due date and it isn't before the start: the one rule for the forms, the
    API and the operations"""
    if starts_on is None:
        return
    if due_on is None:
        raise InvalidDates(gettext("A start date needs a due date."))
    if starts_on > due_on:
        raise InvalidDates(gettext("The start date can't be after the due date."))


# What people enter is within this many years of today, before and after:
# further is an editing error (decided 2026-12-02 by the user, verification
# round 12: shifting past 9999 was a 500), not just a possible date
REASONABLE_YEARS = 20


def _years_from(day, years):
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        # 29 February
        return day.replace(year=day.year + years, day=28)


def reasonable_range(today=None):
    """(earliest, latest): the dates people may enter, ``REASONABLE_YEARS``
    around today"""
    today = today or timezone.localdate()
    return (
        _years_from(today, -REASONABLE_YEARS),
        _years_from(today, REASONABLE_YEARS),
    )


def is_reasonable(value):
    """Whether a date (or its ISO string, which operations take as the
    model's fields do) is within ``REASONABLE_YEARS`` of today"""
    if isinstance(value, str):
        value = dt.date.fromisoformat(value)
    earliest, latest = reasonable_range()
    return earliest <= value <= latest


def too_far():
    return InvalidDates(
        ngettext(
            "Dates must be within %(years)d year of today.",
            "Dates must be within %(years)d years of today.",
            REASONABLE_YEARS,
        )
        % {"years": REASONABLE_YEARS}
    )


def check_reasonable(*values):
    """``InvalidDates`` for a date somebody enters (a due or start date, a
    "repeats until") further than ``REASONABLE_YEARS`` from today: the one
    rule for the forms, the API and the operations, for what's given and
    changes (dates stored before stay). Not while importing: Basecamp's
    dates are brought as they are."""
    if is_importing():
        return
    for value in values:
        if value is not None and not is_reasonable(value):
            raise too_far()


def shift_date(value, delta):
    """The date moved by ``delta`` ("Move by", copying a list with shifted
    dates): within the range if it was; one outside it from before (or the
    import) moves along, but past what a date can be is refused too
    (``InvalidDates``, verification round 12: an ``OverflowError``)"""
    if value is None:
        return None
    try:
        moved = value + delta
    except OverflowError as exc:
        raise too_far() from exc
    if is_reasonable(value):
        check_reasonable(moved)
    return moved


def check_repeats_until(ends_on, due_on):
    """Raises ``InvalidDates`` for a "repeats until" before the due date
    (decided 2026-11-29 by the user, verification round 4): the forms, the
    API and the operations, where the end is given. Not while importing:
    Basecamp lets a to-do be postponed past its series' end, which then
    simply ends (decided 2026-11-29 by the user, verification round 5: the
    refusal aborted the run)."""
    if is_importing():
        return
    if ends_on is not None and due_on is not None and ends_on < due_on:
        raise InvalidDates(gettext("The repeats can't end before the due date."))


def lock_projects(*pks):
    """Takes the projects' locks (``locks.lock_projects()``: in id order,
    held until the transaction ends) and returns them read again by pk, so
    archiving waits or is seen (found 2026-11-29, verification round 7: a
    move and a copy into a project archived meanwhile went through).

    One lock per project (decided 2026-11-29 by the user, specs/access.md,
    replacing the one order of row locks of rounds 7 to 9): every
    operation writing in a project takes its lock first, before any row
    lock or write; one spanning projects takes all of theirs at the start.
    The row locks taken after it (lists, roots, ``Todo`` and ``Doc`` rows)
    can't deadlock then: whoever wants them holds the project's lock."""
    locks.lock_projects(*pks)
    return Project.objects.in_bulk(set(pks))


def _lock_docs(item):
    """Locks the ``Doc`` rows of the docs in ``item`` (or of it), after its
    project's lock (``lock_projects_of()``), before its items: a doc's save
    locks its row before its item"""
    lock_projects_of(item)
    list(
        Doc.objects
        .select_for_update(of=("self",))
        .filter(item__in=Item.objects.descendants(item, include_self=True))
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def lock_todo_lists(items):
    """The lists the to-dos are in now locked (``lock_lists()``), after
    their projects' locks (``lock_projects_of()``, which every move
    holds): read again under them, their ``parent_id`` taken over"""
    lock_projects_of(*items)
    parents = dict(
        Item.objects.filter(pk__in=[item.pk for item in items]).values_list(
            "pk", "parent_id"
        )
    )
    locked = lock_lists(*parents.values())
    for item in items:
        item.parent_id = parents.get(item.pk, item.parent_id)
    return locked


def lock_lists(*pks):
    """Locks lists for changing their to-dos, returning their items read
    again by pk: their projects' locks first (``lock_projects_of()``),
    then the lists' items (a list is at the top level, its own root, as a
    switch locks it, ``visibility.locked_root()``), then their
    ``TodoList`` rows. A move locks the lists it leaves too, so a switch
    of one of them waits and leaves the moved to-dos alone."""
    pks = sorted(set(pks) - {None})
    lock_projects_of(*pks)
    # Locked without a join, then read: locked with its project joined, a
    # list moved to another project meanwhile wasn't found (PostgreSQL
    # checks the join again with the old project's row; found 2026-11-29,
    # verification round 6)
    list(Item.objects.select_for_update().filter(pk__in=pks).order_by("pk"))
    list(TodoList.objects.select_for_update().filter(item__in=pks).order_by("pk"))
    return {
        item.pk: item
        for item in Item.objects.select_related("project").filter(pk__in=pks)
    }


def _todos_in(todolist_item, group):
    """The open to-dos of a list's group (or the ungrouped ones), in order;
    the list and the group as objects or IDs"""
    return Item.objects.filter(
        parent=todolist_item,
        kind=Kind.TODO,
        todo__group=group,
        todo__completed_at__isnull=True,
    ).exclude(status=Status.TRASHED)


def subscribe_watchers(todolist, items):
    """Watching the list (specs/notifications.md): its watchers are
    subscribed to every new to-do (decided 2026-11-26), the next one of a
    repeating one, to-dos moved in from another list or project and added
    from text (decided 2026-11-28); those who see it only, automatically
    (an earlier unsubscribing stays). Not while importing: an import
    brings the source's subscriptions."""
    if is_importing() or not items:
        return
    people = watchers(todolist)
    if not people:
        return
    seeing = {}
    for item in items:
        key = (item.project_id, item.is_client_visible, item.status)
        if key not in seeing:
            seeing[key] = set(who_can_see(item).values_list("pk", flat=True))
        for user in people:
            if user.pk in seeing[key]:
                subscribe(user, item, explicit=False)


@transaction.atomic
def create_todo(
    *,
    todolist,
    title,
    creator,
    group=None,
    notes="",
    due_on=None,
    starts_on=None,
    assignees=(),
    recurrence="",
    recurrence_ends_on=None,
    recurrence_count=None,
    from_outside=False,
):
    """``todolist`` is the list's item; ``InvalidDates`` for a start date
    without a due date or after it, ``ValueError`` for an archived list or
    one in an archived project (``refuse_closed()``), and for dates too far
    (``check_reasonable()``). A rule counts from the due date
    (``recurrence_anchor``). ``from_outside``: notes somebody else wrote
    (a forwarded mail), whose references to files aren't the creator's
    (``typed_by_nobody()``)."""
    check_dates(starts_on, due_on)
    check_reasonable(starts_on, due_on)
    if recurrence:
        check_reasonable(recurrence_ends_on)
        check_repeats_until(recurrence_ends_on, due_on)
    # Checked on the locked row: a list trashed meanwhile takes none (found
    # 2026-11-29, verification)
    root = lock_lists(todolist.pk)[todolist.pk]
    refuse_closed(root)
    group = _group_again(group, root)
    # Moved to another project meanwhile: refused for a creator who can't
    # see it there (decided 2026-11-29 by the user, verification round 7:
    # created there, a client stayed subscribed in a project they aren't
    # in), the text kept by the form
    refuse_moved_away(todolist, root, creator)
    # The locked list as it is now: moved to another project meanwhile, the
    # request's was in the old one (found 2026-11-29, verification round 6)
    todolist = root
    item = create_item(
        root=root,
        project=todolist.project,
        parent=todolist,
        kind=Kind.TODO,
        title=title,
        creator=creator,
        position=_next_position(_todos_in(todolist, group)),
    )
    notes = attachments.link(
        item, notes, actor=creator, before=typed_by_nobody(notes, from_outside)
    )
    Todo.objects.create(
        item=item,
        group=group,
        notes=notes,
        starts_on=starts_on,
        due_on=due_on,
        **_recurrence_fields(recurrence, recurrence_ends_on, recurrence_count),
        recurrence_anchor=due_on if recurrence else None,
    )
    # Its list's watchers before the creation's event, as a repeating
    # to-do's copied subscribers: subscribed no later than the creation,
    # told of it without an assignment (``notify.forget_taken_off()``)
    subscribe_watchers(todolist, [item])
    event = created(item, creator)
    mentioned = mentions.update(
        item, mentions.titled(title, notes), actor=creator, event=event
    )
    if assignees:
        assign(item, assignees, actor=creator, mentioned=(event, mentioned))
    return item


def typed_by_nobody(text, from_outside):
    """``attachments.link()``'s text before the save for a new text:
    nothing, or for one from outside (a forwarded mail) the text itself,
    so its references to other items' files are nobody's new ones and
    share nothing, as its mention syntax mentions nobody (found
    2026-12-04, verification round 16: a client mailing an internal
    file's reference had it shared into the to-do staff filed). The
    files that came with it are linked anyway: the filer stored them."""
    return text if from_outside else ""


def message_visibility(creator, visible):
    """What clients post is visible to clients (specs/access.md)"""
    return bool(visible) or creator.is_client


@transaction.atomic
def create_message(
    *,
    project,
    title,
    creator,
    content="",
    visible=False,
    category=None,
    also=(),
    from_outside=False,
):
    """Tells those told by default and ``also`` these people
    (``notify_people()``, specs/notifications.md). ``ValueError`` in an
    archived project, read under its lock (``takes_messages()``, decided
    2026-11-29 by the user: like to-dos); the import brings them anyway.
    ``from_outside`` as for ``create_todo()``."""
    if not is_importing():
        project = lock_projects(project.pk)[project.pk]
        if not takes_messages(project):
            raise ValueError(
                gettext("No messages can be posted in an archived project.")
            )
    item = create_item(
        project=project,
        kind=Kind.MESSAGE,
        title=title,
        creator=creator,
        visible=message_visibility(creator, visible),
    )
    content = attachments.link(
        item, content, actor=creator, before=typed_by_nobody(content, from_outside)
    )
    Message.objects.create(
        item=item, content=content, category=category, last_activity_at=item.created_at
    )
    event = created(item, creator)
    # Those told anyway subscribed before the mentions: a mention removed
    # before the mail keeps their notification (``notify.told_anyway()``)
    notify_people(item, actor=creator, also=also)
    mentions.update(item, mentions.titled(title, content), actor=creator, event=event)
    return item


@transaction.atomic
def create_folder(*, project, title, creator, parent=None, visible=False, color=""):
    """In a folder: the folder's project, ``Gone`` when it was trashed
    meanwhile (``locked_folder()``), like docs and files"""
    if parent is not None:
        parent = locked_folder(parent, creator)
        project = parent.project
    item = create_item(
        project=project,
        kind=Kind.FOLDER,
        title=title,
        creator=creator,
        parent=parent,
        visible=visible and parent is None,
    )
    Folder.objects.create(item=item, color=color)
    event = created(item, creator)
    # As other items' titles (decided 2026-12-13 by the user, verification
    # round 28)
    mentions.update(item, mentions.titled(title, ""), actor=creator, event=event)
    return item


@transaction.atomic
def create_doc(
    *,
    project,
    title,
    creator,
    parent=None,
    content="",
    visible=False,
    also=(),
):
    """``content`` follows the heading made of ``title``: the doc's text
    starts with ``# title`` and its title is that first line
    (specs/doc-titles.md)"""
    content = with_heading(title, content)
    title = doc_title(content)
    if parent is not None:
        parent = locked_folder(parent, creator)
        project = parent.project
    item = create_item(
        project=project,
        kind=Kind.DOC,
        title=title,
        creator=creator,
        parent=parent,
        visible=visible and parent is None,
    )
    # The live editor counts a line break as one character
    # (biwak/richtext/text.py)
    content = line_breaks(attachments.link(item, content, actor=creator, before=""))
    Doc.objects.create(item=item, content=content)
    DocVersion.objects.create(
        doc_id=item.pk, title=title, content=content, created_by=creator
    )
    event = created(item, creator)
    # Those told anyway subscribed before the mentions: a mention removed
    # before the mail keeps their notification (``notify.told_anyway()``)
    notify_people(item, actor=creator, also=also)
    mentions.update(item, mentions.titled(title, content), actor=creator, event=event)
    return item


# A draft has nothing beyond headings' "#"s (``is_blank()``)
DRAFT_TEXT = "# "


def is_blank(content):
    """Whether a draft's text is still nothing but ``# ``"""
    return not content.replace("#", "").strip()


@transaction.atomic
def create_draft(*, project, creator, parent=None):
    """ "New doc": a doc to write in at once, the editor needs one to sync
    (specs/files.md, "Docs"). Nobody's business until it has text
    beyond ``# `` (``files.operations._save()`` makes it a doc then): no
    event, only its creator sees it, its creator the only subscriber.
    Internal at the top level, in a folder as the folder says."""
    if parent is not None:
        parent = locked_folder(parent, creator)
        project = parent.project
    item = create_item(
        project=project,
        kind=Kind.DOC,
        title=doc_title(DRAFT_TEXT),
        creator=creator,
        parent=parent,
        draft=True,
    )
    # Nothing in a template tells anybody (specs/templates.md)
    Doc.objects.create(
        item=item, content=DRAFT_TEXT, tell_pending=not project.is_template
    )
    subscribe(creator, item)
    return item


def stored_version(file, *, project, uploaded_by):
    """``file`` (an uploaded file) stored as a version, not saved: outside
    the project's lock, which storing a large file would hold up (decided
    2026-11-29 by the user, specs/access.md); saved under it with its
    upload, inside ``attachments.cleans_up_files``, which deletes the file
    again when that's refused. ``project``: where it's uploaded to (its
    storage path). Raises ``attachments.UploadError`` for files over the
    limit."""
    name = attachments.clean_name(file.name)
    attachments.check_size(file)
    version = FileVersion(
        name=name,
        size=file.size,
        content_type=content_type_for(name),
        uploaded_by=uploaded_by,
    )
    version.stored_in = getattr(project, "pk", project)
    attachments.store(version.file, name, file)
    return version


@attachments.cleans_up_files
def create_upload(
    *,
    project,
    file,
    creator,
    parent=None,
    description="",
    visible=False,
    also=(),
    title=None,
    batch=None,
    more=False,
):
    """Uploads a file into the root or a folder; its title is the file's
    name unless ``title`` is given. ``batch``: files uploaded together
    share it on their events, which the lantern and the mails merge into
    one entry (specs/files.md, "Uploading files"); ``more``: more files
    of the batch follow, its mail waits for them. Raises
    ``attachments.UploadError`` for files over the limit. The file is
    stored first, the item created under the project's lock
    (``stored_version()``); ``file`` may be a version stored already (the
    importer stores Basecamp's files before its transaction)."""
    if isinstance(file, FileVersion):
        version = file
    else:
        version = stored_version(
            file, project=parent.project_id if parent else project, uploaded_by=creator
        )
    return _create_upload(
        version,
        project=project,
        creator=creator,
        parent=parent,
        description=description,
        visible=visible,
        also=also,
        title=title,
        batch=batch,
        more=more,
    )


@transaction.atomic
def _create_upload(
    version, *, project, creator, parent, description, visible, also, title, batch, more
):
    if parent is not None:
        parent = locked_folder(parent, creator)
        project = parent.project
    item = create_item(
        project=project,
        kind=Kind.FILE,
        title=title or version.name,
        creator=creator,
        parent=parent,
        visible=visible and parent is None,
    )
    description = attachments.link(item, description, actor=creator, before="")
    upload = Upload.objects.create(item=item, description=description)
    version.upload = upload
    version.save()
    data = {"batch": batch} if batch else {}
    if batch and more:
        data["more"] = True
    event = created(item, creator, **data)
    # Those told anyway subscribed before the mentions: a mention removed
    # before the mail keeps their notification (``notify.told_anyway()``)
    notify_people(item, actor=creator, also=also)
    mentions.update(
        item, mentions.titled(item.title, description), actor=creator, event=event
    )
    return item


@transaction.atomic
def add_comment(item, *, author, content):
    """The author's comment on the item. Its root locked first, as a switch
    or a move locks it, and the item read again: trashed meanwhile, or out
    of the author's sight (hidden from a client, its project closed to
    them), ``Gone`` and nothing saved, nobody subscribed (found
    2026-11-29, verification round 9: saved on the old instance, a 201 in
    the API saying "visible to clients"). ``comment.item`` is the item
    as it is now. Not while importing, which brings comments wherever
    their items are."""
    visibility.lock_roots(item)
    found = (
        Item.objects
        .visible_to(author, drafts=True)
        .select_related("project")
        .filter(pk=item.pk)
        .first()
    )
    if found is None:
        if not is_importing():
            raise Gone
        found = Item.objects.select_related("project").get(pk=item.pk)
    item = found
    content = attachments.link(item, content, actor=author, before="")
    comment = Comment.objects.create(item=item, author=author, content=content)
    if subscribe(author, item, explicit=False) is not None:
        bring_back(author, item)
    event = record(
        actor=author,
        action=Action.COMMENTED,
        project=item.project,
        item=item,
        comment=comment.pk,
    )
    mentions.update(item, content, comment=comment, actor=author, event=event)
    read_by_acting(author, item)
    if item.kind == Kind.MESSAGE:
        refresh_message_activity(item)
    return comment


def can_change_comment(user, comment):
    """Only its author changes a comment, edits or deletes it, as long as
    it isn't deleted: staff neither change others' comments (decided
    2026-12-02, GitHub issue #12, specs/core.md, "Comments"). Seeing its
    item is the caller's (``comment_for()``)."""
    return comment.author_id == user.pk and comment.deleted_at is None


class CommentDeleted(Gone):
    """Deleted meanwhile: nothing to edit or delete anymore (410 in the
    API)"""

    def __init__(self):
        super().__init__(gettext("The comment was deleted."))


def _locked_comment(comment, actor):
    """The comment read again under its item's root's lock (as a switch
    locks it) and its own: ``Gone`` when the person can't see its item
    anymore, ``PermissionDenied`` unless they wrote it, ``CommentDeleted``
    once deleted. A doc's row before the root, as a doc's save locks it:
    the typing waits, so what it uses stays (``mark_unused()``; found
    2026-12-02, verification of the risks: a file copied into the live
    editor was deleted with its comment)."""
    if comment.item.kind == Kind.DOC:
        _lock_docs(comment.item)
    visibility.lock_roots(comment.item)
    comment = (
        Comment.objects
        .select_for_update(of=("self",))
        .select_related("item__project")
        .get(pk=comment.pk)
    )
    refuse_unseen(comment.item, actor)
    if comment.author_id != actor.pk:
        raise PermissionDenied
    if comment.deleted_at is not None:
        raise CommentDeleted
    return comment


def comment_event(comment):
    """The ``commented`` event of posting the comment (``data["comment"]``),
    None for comments without one"""
    return (
        Event.objects
        .select_related("item")
        .filter(item=comment.item_id, action=Action.COMMENTED, data__comment=comment.pk)
        .order_by("pk")
        .first()
    )


def _comment_mentions(comment, content, *, actor, previous):
    """The mentions of the comment's new text (``mentions.update()``),
    through the event of posting it: those it newly mentions are subscribed
    and told after the commit, nobody else (``notify(only=)``; a mail
    about the comment sent already, a new one), and mentions removed
    before their mail send none (decided 2026-12-02 by the user). No new
    event. A client newly mentioned (the item visible to clients now,
    ``mentions.update()`` mentions only who sees it) is told even if the
    comment was posted while the item was internal: its event becomes
    visible, with the item's title of now (decided 2026-12-02 by the
    user, verification round 12; the comment is theirs to see already).
    Every other internal event still never tells clients."""
    from biwak.activity.notify import notify

    event = comment_event(comment)
    newly = mentions.update(
        comment.item,
        content,
        comment=comment,
        actor=actor,
        event=event,
        previous=previous,
    )
    if (
        event is not None
        and not event.is_client_visible
        and any(user.is_client for user in newly)
    ):
        event.is_client_visible = True
        event.data["title"] = comment.item.title
        event.save(update_fields=["is_client_visible", "data"])
    if newly and event is not None:
        ids = [user.pk for user in newly]
        transaction.on_commit(lambda: notify(event.pk, only=ids), robust=True)


def texts_of(item):
    """Every text of ``item`` that may reference its attachments, as stored
    now: its own (``text_of()``, a list's description), its comments, a
    doc's versions and what's typed in it and not saved yet (read with the
    doc's row locked, ``_lock_docs()``: typing waits for it)"""
    from biwak.collab import live as collab_live

    texts = list(Comment.objects.filter(item=item).values_list("content", flat=True))
    if item.kind == Kind.LIST:
        texts += TodoList.objects.filter(item=item).values_list(
            "description", flat=True
        )
    elif item.kind in TEXT_FIELDS:
        name, field = TEXT_FIELDS[item.kind]
        model = Item._meta.get_field(name).related_model
        texts += model.objects.filter(item=item).values_list(field, flat=True)
    if item.kind == Kind.DOC:
        texts += DocVersion.objects.filter(doc=item.pk).values_list(
            "content", flat=True
        )
        texts.append(collab_live.current_text(Doc.objects.get(item=item)))
    return texts


def mark_unused(item, previous):
    """Marks the attachments of ``item`` that ``previous``, one of its
    texts before an edit or a deleted comment's, referenced and none of
    its texts uses now (``texts_of()``) as unused: a file edited out of a
    text or a comment, a deleted comment's, goes unless another text of
    the item still shows it (decided 2026-12-02 by the user, round 12 and
    the risks after round 13), once none has for a day
    (``delete_unused()``; decided 2026-12-03 by the user, verification
    round 14: deleted at once, a form open meanwhile saved a dead
    reference). Call it once the new text is stored. Docs typed live mark
    theirs when a version starts (``files.operations``). Those linked in
    code (``attachments.attach()``) also when ``previous`` had them in
    code (decided 2026-12-05 by the user, verification round 18: never
    marked, they stayed for good)."""
    keys = set(references.keys(previous))
    if in_code := set(references.all_keys(previous)) - keys:
        keys |= set(
            Attachment.objects.filter(
                item=item, key__in=in_code, linked_in_code=True
            ).values_list("key", flat=True)
        )
    if keys:
        attachments.note_unused(item, keys, texts=texts_of(item))


def delete_unused(*, now=None):
    """Deletes the attachments no text of their item has used for a day
    (``attachments.note_unused()``, ``UNUSED_DAYS``; fairy_tasks), a file
    with its last row after the commit (``models.delete_file``). Item by
    item under its project's lock, skipping one somebody holds (next
    night then), its texts read again (a doc's with its row locked, so
    the typing waits): one a text uses again keeps it, its mark cleared.
    The rows locked skipping those locked: ``share_seen()`` copying one
    into another item's text right now. Returns how many went."""
    cutoff = (now or timezone.now()) - dt.timedelta(days=attachments.UNUSED_DAYS)
    pks = (
        Attachment.objects
        .filter(unused_since__lt=cutoff)
        .order_by("item")
        .values_list("item", flat=True)
        .distinct()
    )
    return sum(_delete_unused(pk, cutoff) for pk in list(pks))


@transaction.atomic
def _delete_unused(pk, cutoff):
    if try_lock_projects_of(pk, job="delete_unused") is None:
        return 0
    item = Item.objects.filter(pk=pk).first()
    if item is None:
        return 0
    if item.kind == Kind.DOC:
        _lock_docs(item)
    rows = list(
        Attachment.objects
        .filter(item=item, unused_since__lt=cutoff)
        .select_for_update(skip_locked=True)
        .order_by("pk")
    )
    used = attachments.used(
        [(row.key, row.linked_in_code) for row in rows], texts_of(item)
    )
    count = 0
    for attachment in rows:
        if attachment.key in used:
            Attachment.objects.filter(pk=attachment.pk).update(unused_since=None)
        else:
            attachment.delete()
            count += 1
    return count


@transaction.atomic
def edit_comment(comment, *, actor, content, base=None):
    """Its author's new text, no time limit; ``edited_at`` says when
    (shown as "edited"). Files edited out are dropped unless another text
    of the item uses them. No event, the comment's subscribers aren't told;
    people newly mentioned are subscribed and told through the comment's
    event, a mention removed before its mail sends none
    (``_comment_mentions()``, decided 2026-12-02 by the user, GitHub issue
    #12). The pages showing the item update. ``base``: the
    ``editing.comment_version()`` the form carried, so
    ``editing.StaleEdit`` if it was ticked meanwhile (verification round
    12); the form's editing marker goes. Returns the comment."""
    comment = _locked_comment(comment, actor)
    item = comment.item
    editing.check_comment_base(comment, base)
    editing.stop(item, actor, comment=comment)
    content = attachments.link(item, content, actor=actor, before=comment.content)
    if content != comment.content:
        previous = comment.content
        comment.content = content
        comment.edited_at = comment.updated_at = timezone.now()
        comment.save(update_fields=["content", "edited_at", "updated_at"])
        # Files edited out go, unless another text of the item uses them
        # (decided 2026-12-02, verification round 12)
        mark_unused(item, previous)
        _comment_mentions(comment, content, actor=actor, previous=previous)
        live.changed(item, action="comment_edited", actor=actor)
    read_by_acting(actor, item)
    return comment


@transaction.atomic
def delete_comment(comment, *, actor):
    """Its author deletes it: not removed, which would be confusing (the
    replies after it), but emptied, ``deleted_at`` set, its reactions (and
    their events) and attachments gone; the row stays with author and date, saying "Deleted
    comment" (decided 2026-12-02, GitHub issue #12). Its mentions are
    removed: those not mailed yet send nothing (``_comment_mentions()``,
    decided 2026-12-02 by the user); the other notifications and mails
    about it stay as they were. Returns the comment."""
    from biwak.reactions.operations import drop_comment_reactions

    comment = _locked_comment(comment, actor)
    item = comment.item
    drop_comment_reactions(comment)
    previous = comment.content
    _comment_mentions(comment, "", actor=actor, previous=previous)
    comment.content = ""
    comment.deleted_at = comment.updated_at = timezone.now()
    comment.save(update_fields=["content", "deleted_at", "updated_at"])
    mark_unused(item, previous)
    if item.kind == Kind.MESSAGE:
        refresh_message_activity(item)
    live.changed(item, action="comment_deleted", actor=actor)
    read_by_acting(actor, item)
    return comment


# The later of posting and the latest comment of messages, and who wrote
# that comment (specs/files.md, "The order"); editing doesn't count, nor do
# deleted comments (decided 2026-12-02, verification round 12). For one
# message (``refresh_message_activity()``) and, without the condition, all
# of them (the data migration).
MESSAGE_ACTIVITY_SQL = """
UPDATE items_message m SET
  last_activity_at = GREATEST(
    i.created_at,
    (SELECT max(c.created_at) FROM items_comment c
     WHERE c.item_id = m.item_id AND c.deleted_at IS NULL)
  ),
  last_commenter_id = (
    SELECT c.author_id FROM items_comment c
    WHERE c.item_id = m.item_id AND c.deleted_at IS NULL
    ORDER BY c.created_at DESC, c.id DESC LIMIT 1
  )
FROM items_item i
WHERE i.id = m.item_id
"""


def refresh_message_activity(item):
    """After a comment, and in the importer, which sets the original times
    afterwards"""
    with connection.cursor() as cursor:
        cursor.execute(MESSAGE_ACTIVITY_SQL + " AND m.item_id = %s", [item.pk])


class ChecklistConflict(Exception):
    """The text changed since the page showed it; ``who`` changed it last
    (None if unknown), at ``when``"""

    def __init__(self, who=None, when=None):
        super().__init__(f"{who} changed it at {when}")
        self.who = who
        self.when = when


def can_tick(user, item):
    """Whoever may change the text; to-dos are shared work, so everybody
    who sees one (specs/access.md). Nobody in read-only docs
    (specs/collaboration.md)."""
    if item.kind == Kind.DOC and item.doc.read_only:
        return False
    return item.kind == Kind.TODO or can_change(user, item)


# Where each kind keeps the text that may have a task list: the name of the
# detail row (``Detail``'s related name) and the field
TEXT_FIELDS = {
    Kind.TODO: ("todo", "notes"),
    Kind.MESSAGE: ("message", "content"),
    Kind.DOC: ("doc", "content"),
    Kind.FILE: ("upload", "description"),
    Kind.ANSWER: ("answer", "content"),
}


def text_of(item):
    """The text of an item that may have a task list; its hash is the
    version a page sends back when ticking"""
    if item.kind not in TEXT_FIELDS:
        return ""
    name, field = TEXT_FIELDS[item.kind]
    return getattr(getattr(item, name), field)


@transaction.atomic
def tick(item, *, actor, index, version, comment=None, checked=None):
    """Toggles checkbox ``index`` of the item's text (or of ``comment``, one
    of its comments) through the operation that edits it, so it's an edit
    like any other. ``version`` is ``checklists.text_hash()`` of the text
    the person saw: ``ChecklistConflict`` if it changed since,
    ``editing.BeingEdited`` while anybody has the item's edit form open (the
    person's own too; docs never wait, their editors are live), or the
    comment's, ``PermissionDenied`` unless they may change that text,
    ``checklists.NoCheckbox`` if there's no such box, ``Gone`` when the
    person can't see it (or change a doc) anymore, checked under the
    locks (verification round 9, 2026-11-29). Returns the new text."""
    lock_projects_of(item)
    from biwak.checkins import operations as checkin_ops
    from biwak.files import operations as file_ops

    if comment is not None:
        # Its item's root first, as a switch locks it, then the comment:
        # out of the person's sight meanwhile, ``Gone`` (found 2026-11-29,
        # verification round 9)
        visibility.lock_roots(item)
        comment = Comment.objects.select_for_update().get(pk=comment.pk, item=item)
        refuse_unseen(item, actor)
        if actor.is_client and comment.author_id != actor.pk:
            raise PermissionDenied
        # Its author has its edit form open (verification round 12)
        if users := editing.holders(item, comment=comment):
            raise editing.BeingEdited(users)
        if checklists.text_hash(comment.content) != version:
            raise ChecklistConflict(comment.author, comment.updated_at)
        comment.content = checklists.tick(comment.content, index, checked)
        comment.updated_at = timezone.now()
        comment.save(update_fields=["content", "updated_at"])
        read_by_acting(actor, item)
        return comment.content
    if not can_tick(actor, item):
        raise PermissionDenied
    if item.kind not in TEXT_FIELDS:
        raise checklists.NoCheckbox(index)
    # Lock the detail row, so that two ticks can't both be based on one text;
    # a to-do's after its list's, as every change of a to-do locks them
    # (``_locked_todo()``; found 2026-11-29, verification round 8: the
    # ``Todo`` row first deadlocked with completing it)
    name = TEXT_FIELDS[item.kind][0]
    if item.kind == Kind.TODO:
        _locked_todo(item)
    else:
        getattr(item, name).__class__.objects.select_for_update().get(item=item)
    item = Item.objects.select_related(name).get(pk=item.pk)
    if item.kind == Kind.DOC:
        # Docs are edited live: ticks go into the open editors
        # (specs/editor.md, "Docs: ticks never wait")
        text = file_ops.tick_doc(
            item, actor=actor, index=index, version=version, checked=checked
        )
        read_by_acting(actor, item)
        return text
    if users := editing.holders(item):
        raise editing.BeingEdited(users)
    text = text_of(item)
    if checklists.text_hash(text) != version:
        raise ChecklistConflict(*editing.last_change(item))
    new = checklists.tick(text, index, checked)
    match item.kind:
        case Kind.TODO:
            update_todo(item, actor=actor, notes=new)
        case Kind.MESSAGE:
            file_ops.update_message(item, actor=actor, content=new)
        case Kind.FILE:
            file_ops.update_upload(item, actor=actor, description=new)
        case Kind.ANSWER:
            checkin_ops.update_answer(item.answer, new, actor=actor)
    read_by_acting(actor, item)
    return new


def assignable_people(item, by=None):
    """Who can be assigned to the to-do: the active people who can see it
    (specs/access.md, specs/todos.md), the project's members first. Staff
    of all-access projects whether they're members or not (assigning makes
    them members), clients only members and only on visible to-dos. The
    one rule for the forms, the API and the next to-do of a recurring
    one. Externals of all-access projects only as members (specs/access.md).
    Clients (``by``) assign members only: they don't learn about other
    staff; externals in the project know its people (decided 2026-11-21).
    """
    project = item.project
    members = Q(memberships__project=project)
    # Clients (``by``) don't learn about others than members; the importer
    # assigns as in Basecamp, also for a creator who's an external now
    everybody = project.is_all_access and (
        by is None or knows_people_of(by, project) or is_importing()
    )
    staff = Q(is_client=False) & members
    if everybody:
        # Own staff; externals only as members
        staff |= own_staff()
    who = staff | (Q(is_client=True) & members) if item.is_client_visible else staff
    # Inactive people only while importing (they have no account yet);
    # never integrations (decided 2026-12-17 by the user, issue #15)
    people = User.objects.all() if is_importing() else User.objects.active()
    return _members_first(
        people.filter(who).exclude(is_integration=True).distinct(), project
    )


def _members_first(people, project):
    return people.annotate(
        is_member=Exists(
            Membership.objects.filter(project=project, user=OuterRef("pk"))
        )
    ).order_by("-is_member", Lower("full_name"), "email")


def unknown_to(viewer, project, people):
    """Those of ``people`` the viewer may not know
    (``Project.people_known_to()``): pickers neither offer nor drop them
    (found 2026-11-28, verification round 2: a member removed from the
    project, still assigned to a completed to-do or asked by a check-in,
    was named to clients and externals). Nobody for the importer and for
    nobody in particular."""
    if viewer is None or not viewer.is_authenticated or is_importing():
        return []
    known = project.known_ids(viewer)
    if known is None:
        return []
    return [user for user in people if user.pk not in known]


def assignable_or_assigned(item, by=None):
    """``assignable_people()`` and those assigned already who aren't (a
    client on a to-do made internal): the to-do's edit form offers them, so
    saving never drops anybody silently. Not those ``by`` may not know
    (``unknown_to()``): ``update_todo()`` keeps them."""
    assignable = assignable_people(item, by)
    assigned = item.todo.assignees.exclude(pk__in=assignable.values("pk")).exclude(
        pk__in=[u.pk for u in unknown_to(by, item.project, item.todo.assignees.all())]
    )
    if not assigned.exists():
        return assignable
    return _members_first(
        User.objects.filter(
            Q(pk__in=assignable.values("pk")) | Q(pk__in=assigned.values("pk"))
        ),
        item.project,
    )


def _assignable(item, by=None):
    """``{pk: is_member}`` of ``assignable_people()``, with the stored
    visibility, not what the object knew when it was loaded"""
    item.refresh_from_db(fields=["is_client_visible"])
    return dict(assignable_people(item, by).values_list("pk", "is_member"))


class AssignRefused(ValueError):
    """Assigning changed nothing: somebody can't be assigned to the to-do
    (or to some of several); the forms and the API answer it with its
    message (found 2026-11-29, verification round 8: a plain
    ``ValueError`` from ``assign()`` was a 500 on the to-do's form and in
    "Assign…")"""


@transaction.atomic
def assign(item, users, *, actor, mentioned=None, assigned_by=None, batch=None):
    """Adds assignees (``assignable_people()``, ``ValueError`` for anybody
    else); staff who aren't members yet become members, recorded as added
    (decided 2026-11-21). Returns those newly assigned.

    ``mentioned``: ``(event, people)``, the event of the same change and
    those it newly mentions (what ``mentions.update()`` returned). Those
    both assigned and mentioned get one notification, the assignment's
    (decided 2026-11-21): the assignment event says it mentions them, the
    other event stops telling them (``notify.candidates()``).

    ``assigned_by`` is who gets stored as the assigner: the actor by
    default, or ``{user pk: assigner or None}`` to say otherwise (the next
    to-do of a repeating one keeps the assigners, the importer leaves them
    empty; decided 2026-11-21).

    ``batch``: the to-dos of one "Assign…" share it on their events, which
    the lantern and the mails merge into one entry per person told
    (specs/handover.md)."""
    # Its list's lock first, as hiding the list takes it before it
    # unassigns those who can't see it (``unassign_hidden()``): one
    # assigned at the same moment stayed assigned to an internal to-do
    # (found 2026-11-29, verification round 7)
    _locked_todo(item)
    todo = item.todo
    users = [u for u in users if not todo.assignees.filter(pk=u.pk).exists()]
    allowed = _assignable(item, actor) if users else {}
    for user in users:
        if user.is_integration:
            raise AssignRefused(
                gettext("%(name)s is an integration: it can't be assigned.")
                % {"name": user}
            )
        if user.pk not in allowed:
            raise AssignRefused(
                gettext("%(person)s can't be assigned to this to-do.")
                % {"person": user}
            )
    for user in users:
        # Nobody becomes a member of a template (specs/templates.md)
        if not allowed[user.pk] and not item.project.is_template:
            project_ops.add_member(item.project, user, actor=actor)
    for user in users:
        by = actor if assigned_by is None else assigned_by.get(user.pk)
        todo.assignees.add(user, through_defaults={"assigned_by": by})
    for user in users:
        subscribe(user, item, added_by=actor)
        bring_back(user, item)
    if users:
        both = set()
        if mentioned is not None:
            event, people = mentioned
            both = {u.pk for u in users} & {u.pk for u in people}
        extra = {"mentioned": sorted(both)} if both else {}
        if batch:
            extra["batch"] = batch
        record(
            actor=actor,
            action=Action.ASSIGNED,
            project=item.project,
            item=item,
            assignees=[u.pk for u in users],
            **extra,
        )
        if both:
            left = set(event.data.get("mentioned", ())) - both
            event.data["mentioned"] = sorted(left)
            if not left:
                del event.data["mentioned"]
            event.data["assigned"] = sorted(set(event.data.get("assigned", ())) | both)
            event.save(update_fields=["data"])
    return users


def assignable_to_all(items, by=None):
    """The people who can be assigned to every one of the to-dos
    (``assignable_people()`` of each), the members first when they're all
    in one project; for "Assign…" (specs/handover.md). A query per project
    and visibility, not per to-do."""
    common = None
    seen = set()
    for item in items:
        key = (item.project_id, item.is_client_visible)
        if key in seen:
            continue
        seen.add(key)
        pks = set(assignable_people(item, by).values_list("pk", flat=True))
        common = pks if common is None else common & pks
    people = User.objects.filter(pk__in=common or ())
    projects = {item.project_id for item in items}
    if len(projects) == 1:
        return _members_first(people, items[0].project)
    return people.order_by(Lower("full_name"), "email")


def assignable_to_all_or_assigned(items, by=None):
    """``assignable_to_all()`` and those assigned to any of the to-dos (a
    deactivated co-assignee repeated with ``replace``): ``assign_todos()``
    keeps them where they're assigned and refuses them elsewhere, like the
    edit form of one to-do (``assignable_or_assigned()``); not those ``by``
    may not know (``unknown_to()``), whom ``assign_todos()`` keeps"""
    assignable = assignable_to_all(items, by)
    hidden = {
        user.pk
        for item in items
        for user in unknown_to(by, item.project, item.todo.assignees.all())
    }
    assigned = User.objects.filter(
        assigned_todos__pk__in=[item.pk for item in items]
    ).exclude(pk__in=hidden)
    if not assigned.exclude(pk__in=assignable.values("pk")).exists():
        return assignable
    people = User.objects.filter(
        Q(pk__in=assignable.values("pk")) | Q(pk__in=assigned.values("pk"))
    )
    projects = {item.project_id for item in items}
    if len(projects) == 1:
        return _members_first(people, items[0].project)
    return people.order_by(Lower("full_name"), "email")


@transaction.atomic
def assign_todos(items, users, *, actor, replace=False):
    """ "Assign…" for several to-dos (specs/handover.md): adds ``users`` to
    each to-do, or with ``replace`` makes them its only assignees (those
    taken out are recorded, nobody is told). One ``unassign()`` per
    to-do, all of them first, then one ``assign()`` each, so an event each,
    which merge in the feed; a new assignee is told
    once for all of them (their events share a ``batch``). All or nothing:
    ``AssignRefused`` when somebody can't be assigned to one of them.
    Returns ``{item: [newly assigned]}``."""
    items = list(items)
    users = list(users)
    # All their projects' locks first (``lock_todo_lists()``), the lists
    # read where they're now (verification round 8)
    lock_todo_lists(items)
    allowed = {}
    refused = {}
    for item in items:
        # Its project too: its list moved to another one meanwhile, judged
        # against the old one (found 2026-11-29, verification round 8)
        item.refresh_from_db(fields=["is_client_visible", "project"])
        key = (item.project_id, item.is_client_visible)
        if key not in allowed:
            allowed[key] = set(
                assignable_people(item, actor).values_list("pk", flat=True)
            )
        for user in users:
            if (
                user.pk not in allowed[key]
                and not item.todo.assignees.filter(pk=user.pk).exists()
            ):
                refused.setdefault(user, []).append(item)
    if refused:
        raise AssignRefused(
            " ".join(
                ngettext(
                    "%(person)s can't be assigned to %(count)s of the to-dos.",
                    "%(person)s can't be assigned to %(count)s of the to-dos.",
                    len(todos),
                )
                % {"person": user, "count": len(todos)}
                for user, todos in sorted(refused.items(), key=lambda r: str(r[0]))
            )
        )
    batch = uuid.uuid4().hex if len(items) > 1 else None
    done = {}
    keep = {user.pk for user in users}
    removed = {}
    taken = {}
    # All removals first, then the assignments: each merges in the feed
    # ("Ada removed people from 3 to-dos", "Ada took on 3 to-dos"; decided
    # 2026-12-14 by the user, verification round 31)
    for item in items if replace else ():
        # Those the actor may not know stay (``unknown_to()``)
        hidden = set(unknown_to(actor, item.project, item.todo.assignees.all()))
        removed[item], taken[item] = _unassign(
            item,
            [
                u
                for u in item.todo.assignees.all()
                if u.pk not in keep and u not in hidden
            ],
            actor=actor,
        )
    for item in items:
        done[item] = assign(item, users, actor=actor, batch=batch)
        if done[item]:
            # Taken off within the creation's minute: the assignment
            # replacing them doesn't tell them (decided 2026-12-14 by the
            # user, verification round 32)
            keep_out([_last_assignment(item)], taken.get(item, set()))
        if removed.get(item) or done[item]:
            # Reading by acting, like "Due date…" (specs/lantern.md)
            read_by_acting(actor, item)
    return done


@transaction.atomic
def unassign(item, users, *, actor, incidental=False):
    """Removes assignees; those who were assigned are recorded
    (``UNASSIGNED``, "Ada removed Bob" on the timeline, nobody is told).
    ``incidental``: made by a change of its list or project (merged,
    moved, hidden) or of the person's membership or access, not of the
    to-do: no activity for stale to-dos (``stale._activity()``, decided
    2026-12-03 by the user, verification round 14)"""
    return _unassign(item, users, actor=actor, incidental=incidental)[0]


def _last_assignment(item):
    """The to-do's newest assignment event (``assign()`` just recorded it)"""
    return Event.objects.filter(item=item, action=Action.ASSIGNED).latest("pk")


def _unassign(item, users, *, actor, incidental=False):
    """``unassign()`` inside the caller's transaction; also returns the IDs
    of those taken off within the creation's minute
    (``notify.forget_taken_off()``), for ``notify.keep_out()``"""
    lock_projects_of(item)
    todo = item.todo
    removed = [u for u in users if todo.assignees.filter(pk=u.pk).exists()]
    if not removed:
        return [], set()
    todo.assignees.remove(*removed)
    record(
        actor=actor,
        action=Action.UNASSIGNED,
        project=item.project,
        item=item,
        assignees=[u.pk for u in removed],
        **({"incidental": True} if incidental else {}),
    )
    # Taken off again within the creation's minute: not told of the
    # assignment (decided 2026-12-13 by the user, verification round 29)
    return removed, forget_taken_off(item, {u.pk for u in removed})


def unassign_dropped(user, *, actor, project=None):
    """Takes the person off the open to-dos (trashed ones too) of
    ``project``, or of every project: removed from the project (decided
    2026-11-21, specs/todos.md; deactivating keeps them since 2026-11-22,
    specs/handover.md). Through ``unassign()``,
    so the history shows it and nobody is told; completed to-dos are
    history and keep them. Incidental (``unassign()``): no activity for
    stale to-dos."""
    items = Item.objects.filter(
        kind=Kind.TODO,
        todo__assignees=user,
        todo__completed_at__isnull=True,
    ).order_by("pk")
    if project is not None:
        items = items.filter(project=project)
    for item in items.select_related("todo", "project"):
        unassign(item, [user], actor=actor, incidental=True)


def unassign_unseen(user, *, actor):
    """Takes the person off the open to-dos (trashed ones too) they can't
    open any more: moved to an external organization or a client one,
    another organization marked as the own (``organizations.operations
    .access_changed()``), as ``remove_member()`` does (decided 2026-11-29
    by the user, verification round 5). Judged as if active: deactivated
    people keep what they'd see once active (specs/handover.md).
    Incidental (``unassign()``): no activity for stale to-dos."""
    if not user.is_active:
        user = copy.copy(user)
        user.is_active = True
    items = (
        Item.objects
        .filter(
            kind=Kind.TODO,
            todo__assignees=user,
            todo__completed_at__isnull=True,
        )
        .exclude(pk__in=Item.objects.visible_to(user, with_trashed=True).values("pk"))
        .order_by("pk")
    )
    for item in items.select_related("todo", "project"):
        unassign(item, [user], actor=actor, incidental=True)


def unassign_hidden(pks, *, actor, incidental=False):
    """Takes assignees off the open to-dos (trashed ones too) among
    the items with the IDs ``pks`` which they can't open any more: the list hidden from clients
    or the to-dos moved into an internal one, the rule of
    ``unassign_unseen()`` (decided 2026-11-29 by the user, verification
    round 5; specs/access.md). Completed to-dos keep them; showing the list
    again doesn't bring them back. Judged as if active. ``incidental``:
    the list's change (hidden, merged), not the to-dos' (``unassign()``)."""
    todos = Item.objects.filter(
        pk__in=pks,
        kind=Kind.TODO,
        todo__completed_at__isnull=True,
    )
    unseen = {}
    people = User.objects.filter(assigned_todos__item__in=todos).distinct()
    for user in people.order_by("pk"):
        user.is_active = True
        seen = Item.objects.visible_to(user, with_trashed=True).values("pk")
        hidden = todos.filter(todo__assignees=user).exclude(pk__in=seen)
        for pk in hidden.values_list("pk", flat=True):
            unseen.setdefault(pk, []).append(user)
    for item in todos.filter(pk__in=unseen).select_related("todo", "project"):
        unassign(item, unseen[item.pk], actor=actor, incidental=incidental)


_UNCHANGED = object()


def _set_dates(todo, due_on, starts_on, *, shifted=False):
    """Sets the dates given (``_UNCHANGED`` keeps one; no due date, no
    start date), the fields changed; ``InvalidDates`` (in the transaction
    of the change, so nothing is saved), also for a date changed to one
    too far (``check_reasonable()``; ``shifted``: checked by
    ``shift_date()``)"""
    due_on = todo.due_on if due_on is _UNCHANGED else due_on
    if starts_on is _UNCHANGED:
        starts_on = todo.starts_on if due_on is not None else None
    check_dates(starts_on, due_on)
    changed = []
    for name, value in [("due_on", due_on), ("starts_on", starts_on)]:
        if getattr(todo, name) != value:
            if not shifted:
                check_reasonable(value)
            setattr(todo, name, value)
            changed.append(name)
    return changed


def _anchor(todo, *, renewed):
    """The series counts from its own date (decided 2026-11-28 by the
    user, verification round 2): a new rule from the due date, a rule
    without one from the first due date given; changing the due date
    alone keeps it, so postponing one to-do doesn't shift the rest.
    Sets ``recurrence_anchor``, the fields changed."""
    if not todo.recurrence:
        anchor = None
    elif renewed or todo.recurrence_anchor is None:
        anchor = todo.due_on
    else:
        anchor = todo.recurrence_anchor
    if anchor == todo.recurrence_anchor:
        return []
    todo.recurrence_anchor = anchor
    return ["recurrence_anchor"]


def _check_repeats_end(ends_on, todo):
    """A "repeats until" given: not too far when changed
    (``check_reasonable()``), not before the due date"""
    if ends_on != todo.recurrence_ends_on:
        check_reasonable(ends_on)
    check_repeats_until(ends_on, todo.due_on)


@transaction.atomic
def update_todo(
    item,
    *,
    actor,
    title=_UNCHANGED,
    notes=_UNCHANGED,
    due_on=_UNCHANGED,
    starts_on=_UNCHANGED,
    assignees=_UNCHANGED,
    recurrence=_UNCHANGED,
    recurrence_ends_on=_UNCHANGED,
    recurrence_count=_UNCHANGED,
    base=None,
    batch=None,
    shifted=False,
):
    """Changes what's given (the to-do's page and the API); assignees are
    the complete new set. Removing the recurrence removes its end and
    count too, removing the due date its start date (``InvalidDates`` for
    a start date without a due date or after it). ``base``: the
    ``editing.version()`` the form carried, so ``editing.StaleEdit`` if
    somebody saved since. Saving ends one's editing. ``batch``: the to-dos
    of one "Due date…" share it on their events, told once
    (specs/handover.md). ``shifted``: the dates and "repeats until" move
    by the same days, so the end isn't checked (decided 2026-11-29 by the
    user, verification round 5: one postponed past it was refused)."""
    # Its list's lock first, as ``assign()`` takes it (verification round 7)
    _locked_todo(item, actor)
    editing.check_base(item, base, actor=actor)
    editing.stop(item, actor)
    todo = Todo.objects.get(item=item)
    item.todo = todo
    previous = mentions.titled(item.title, todo.notes)
    title_was, due_was, starts_was = item.title, todo.due_on, todo.starts_on
    edited = False
    if title is not _UNCHANGED and title != item.title:
        item.title = title
        item.updated_at = timezone.now()
        item.save(update_fields=["title", "updated_at"])
        edited = True
    fields = []
    notes_was = todo.notes
    if notes is not _UNCHANGED and notes != todo.notes:
        todo.notes = attachments.link(item, notes, actor=actor, before=notes_was)
        fields.append("notes")
    fields += _set_dates(todo, due_on, starts_on, shifted=shifted)
    given = {
        "recurrence": recurrence,
        "recurrence_ends_on": recurrence_ends_on,
        "recurrence_count": recurrence_count,
    }
    if any(value is not _UNCHANGED for value in given.values()):
        merged = {
            name: getattr(todo, name) if value is _UNCHANGED else value
            for name, value in given.items()
        }
        fields_now = _recurrence_fields(*merged.values(), stored=todo.recurrence)
        if recurrence_ends_on is not _UNCHANGED and not shifted:
            _check_repeats_end(fields_now["recurrence_ends_on"], todo)
        for name, value in fields_now.items():
            if getattr(todo, name) != value:
                setattr(todo, name, value)
                fields.append(name)
    anchor = _anchor(todo, renewed="recurrence" in fields)
    if fields or anchor:
        todo.save(update_fields=fields + anchor)
    # Files edited out of the notes
    mark_unused(item, notes_was if "notes" in fields else "")
    if edited or fields:
        # Edits merge into one event per editing session (record()); what
        # changed and the new title and due date, for the timeline
        # (specs/timeline.md)
        changed = (["title"] if edited else []) + [
            "recurrence" if name.startswith("recurrence") else name for name in fields
        ]
        extra = {"fields": list(dict.fromkeys(changed))}
        # What it was before, so the timeline can tell a change which
        # went back (the first one stays when edits merge, record())
        if edited:
            extra["title_was"] = title_was
        if batch:
            extra["batch"] = batch
        if {"due_on", "starts_on"} & set(fields):
            # Both dates, what they are and were (specs/start-dates.md)
            for name, value in [
                ("due_on", todo.due_on),
                ("due_was", due_was),
                ("starts_on", todo.starts_on),
                ("starts_was", starts_was),
            ]:
                extra[name] = value.isoformat() if value else None
        event = record(
            actor=actor,
            action=Action.EDITED,
            project=item.project,
            item=item,
            **extra,
        )
        mentioned = mentions.update(
            item,
            mentions.titled(item.title, todo.notes),
            actor=actor,
            event=event,
            previous=previous,
        )
    if assignees is not _UNCHANGED:
        old = set(todo.assignees.all())
        # Those the actor may not know stay: not shown, not dropped
        new = set(assignees) | set(unknown_to(actor, item.project, old))
        added = assign(
            item,
            list(new - old),
            actor=actor,
            mentioned=(event, mentioned) if edited or fields else None,
        )
        _removed, taken = _unassign(item, list(old - new), actor=actor)
        # Taken off within the creation's minute: neither this edit nor the
        # assignment replacing them tells them (decided 2026-12-14 by the
        # user, verification round 32)
        keep_out(
            [
                *([event] if edited or fields else []),
                *([_last_assignment(item)] if added else []),
            ],
            taken,
        )
    if edited or fields or (assignees is not _UNCHANGED and new != old):
        read_by_acting(actor, item)
    return item


@transaction.atomic
def update_todo_and_carrier(item, *, carrier, rule, actor, **changes):
    """The to-do's form: ``update_todo()`` with ``changes``, and the
    repeat ``rule`` on the to-do now carrying the series when the form's
    was completed meanwhile (``carrier``, ``series_carrier()``; decided
    2026-11-29 by the user, verification round 5), or on it. Both
    projects' locks first (``lock_todo_lists()``; verification round 9,
    2026-11-29: the carrier in another list was locked after the first
    save's event, and deadlocked)."""
    if carrier is None:
        return update_todo(item, actor=actor, **changes, **rule)
    lock_todo_lists([item, carrier])
    update_todo(item, actor=actor, **changes)
    return update_todo(carrier, actor=actor, **rule)


@transaction.atomic
def date_todos(items, *, actor, dates, due_on=None, days=0):
    """ "Due date…" for several to-dos (specs/handover.md), the choices of
    copying a list (``Dates``): ``KEEP`` sets ``due_on`` on all of them
    (start dates stay, so one after it is refused, as on the to-do's
    page), ``SHIFT`` moves due dates, start dates and "repeats until" by
    ``days`` ("repeats until" also without a due date, as copying does),
    ``REMOVE``
    removes due and start dates. Through ``update_todo()`` per to-do, so
    an event each, sharing a ``batch`` (one entry in the lantern, one mail).
    All or nothing: ``InvalidDates`` changes nothing, also for a date set
    or shifted too far (``check_reasonable()``, ``shift_date()``: one outside
    the range from before moves along)."""
    try:
        delta = dt.timedelta(days=days)
    except OverflowError as exc:
        raise too_far() from exc
    batch = uuid.uuid4().hex if len(items) > 1 else None
    # All their projects' locks first (``lock_todo_lists()``), the dates
    # read under them (verification round 8, 2026-11-29)
    items = list(items)
    lock_todo_lists(items)
    for item in items:
        todo = Todo.objects.get(item=item)
        if dates == Dates.KEEP:
            update_todo(item, actor=actor, due_on=due_on, batch=batch)
        elif dates == Dates.REMOVE:
            update_todo(item, actor=actor, due_on=None, batch=batch)
        elif dates != Dates.SHIFT:
            raise ValueError(f"Unknown dates: {dates}")
        else:
            changes = {}
            if todo.due_on is not None:
                changes = {
                    "due_on": shift_date(todo.due_on, delta),
                    "starts_on": shift_date(todo.starts_on, delta),
                }
            # Also without a due date, as copying does (decided 2026-11-28)
            if todo.recurrence_ends_on:
                changes["recurrence_ends_on"] = shift_date(
                    todo.recurrence_ends_on, delta
                )
            if changes:
                update_todo(item, actor=actor, batch=batch, shifted=True, **changes)
            if todo.recurrence_anchor:
                # The whole series moves (its end too)
                Todo.objects.filter(item=item).update(
                    recurrence_anchor=shift_date(todo.recurrence_anchor, delta)
                )


@transaction.atomic
def complete(item, *, actor):
    """Completes the to-do for all its assignees; an obsolete one becomes
    done (decided 2026-11-29 by the user, verification round 5), its
    series going on as after reopening it. Done already, nothing
    happens."""
    todo = _locked_todo(item, actor)
    if todo.is_completed and not todo.obsolete:
        return
    todo.completed_at = timezone.now()
    todo.completed_by = actor
    todo.obsolete = False
    todo.save(update_fields=["completed_at", "completed_by", "obsolete"])
    record(actor=actor, action=Action.COMPLETED, project=item.project, item=item)
    if todo.recurrence:
        _create_next(item, todo, actor=actor)
    read_by_acting(actor, item)


@transaction.atomic
def mark_obsolete(item, *, actor, warned=()):
    """Completes the to-do as obsolete, not done (specs/stale-todos.md):
    whoever may complete it; ``actor`` None is Biwak marking a stale one,
    an internal event clients aren't told about. A recurring one's series
    ends: no next one. Already completed, nothing happens. Its list's lock
    first (``_locked_todo()``, verification round 9, 2026-11-29: with the
    ``Todo`` row alone, its event's key share waited for the to-do's item,
    which a move or a merge held waiting for the ``Todo`` row).
    ``warned``: the IDs of the people the stale to-do's warning went to,
    told as its subscribers are (``stale.warned()``)."""
    todo = _locked_todo(item, actor)
    if todo.is_completed:
        return
    todo.completed_at = timezone.now()
    todo.completed_by = actor
    todo.obsolete = True
    todo.save(update_fields=["completed_at", "completed_by", "obsolete"])
    record(
        actor=actor,
        action=Action.MARKED_OBSOLETE,
        project=item.project,
        item=item,
        internal=actor is None,
        **({"warned": list(warned)} if warned else {}),
    )
    if actor is not None:
        read_by_acting(actor, item)


@transaction.atomic
def mark_obsolete_todos(items, *, actor):
    """``mark_obsolete()`` for several to-dos (the API's
    ``todos/obsolete/``): all their projects' locks first
    (``lock_todo_lists()``, as "Due date…" does; verification round 9,
    2026-11-29: the first one's event held the project's row while the
    next one waited for a dragged to-do's rows)"""
    items = list(items)
    lock_todo_lists(items)
    for item in items:
        mark_obsolete(item, actor=actor)


def _locked_todo(item, actor=None):
    """The to-do's row locked after its list's (``lock_lists()``), for
    changes which may add to the list: its project's lock first
    (``lock_projects_of()``), then the list it's in now, read again under
    it (a move holds the lock). Its project, list, status and title taken
    over: moved to another project since the instance was read, the next
    one went into the old (found 2026-11-29, verification round 6);
    trashed meanwhile, completing it started an active next one (round
    7). ``Gone`` for a client ``actor`` who doesn't see it now
    (``refuse_unseen()``; found 2026-11-29, verification round 9: a
    client's edit of a to-do whose list staff had just hidden went
    through on the old instance)."""
    lock_projects_of(item)
    item.parent_id = Item.objects.values_list("parent_id", flat=True).get(pk=item.pk)
    lock_lists(item.parent_id)
    todo = (
        Todo.objects
        .select_for_update(of=("self",))
        .select_related("item")
        .get(item=item)
    )
    item.project_id = todo.item.project_id
    item.status = todo.item.status
    item.title = todo.item.title
    if actor is not None and actor.is_client:
        refuse_unseen(item, actor)
    return todo


def _create_next(item, todo, *, actor):
    """The next to-do of a recurring one: same list and group, at the end,
    same title, notes, assignees and subscribers, the rule moved over to
    it, due on the rule's next date after today, or after the due date when
    completed early (specs/todos.md). None when the count or the end date
    is used up. Reopening and completing again makes none, the rule having
    moved on; a rule given again by hand starts a new series (decided
    2026-11-28 by the user, verification round 3)."""
    if todo.recurrence_count is not None and todo.recurrence_count <= 0:
        return None
    if item.status == Status.TRASHED:
        # Completed in the trash, its series stays on it (decided
        # 2026-11-29 by the user, verification round 7)
        return None
    # The series' own date, so a postponed one doesn't shift the rest
    # (decided 2026-11-28); the due date for one without
    anchor = todo.recurrence_anchor or todo.due_on
    # After the due date when completed early: a weekly to-do due Friday
    # and done on Wednesday is next due the Friday after; after its date
    # in the series too, so one moved earlier makes no second one in the
    # same month (decided 2026-11-28 by the user, verification round 3)
    after = max(filter(None, [schedules.today(), todo.due_on, anchor]))
    due_on = schedules.next_date(todo.recurrence, after, anchor=anchor)
    if due_on is None or (
        todo.recurrence_ends_on is not None and due_on > todo.recurrence_ends_on
    ):
        return None
    # The same distance between start and due date (specs/start-dates.md)
    starts_on = None
    if todo.starts_on and todo.due_on:
        starts_on = due_on - (todo.due_on - todo.starts_on)
    # Locked by ``_locked_todo()``, read again
    todolist = Item.objects.select_related("project").get(pk=item.parent_id)
    if not takes_todos(todolist):
        # Nothing new in an archived list or project (specs/archiving.md)
        return None
    following = create_item(
        root=todolist,
        project=todolist.project,
        parent=todolist,
        kind=Kind.TODO,
        title=item.title,
        creator=item.creator,
        position=_next_position(_todos_in(todolist, todo.group)),
    )
    Todo.objects.create(
        item=following,
        group=todo.group,
        # Its checklist starts again (decided 2026-11-28)
        notes=checklists.untick(_share_attachments(todo.notes, item, following)),
        starts_on=starts_on,
        due_on=due_on,
        recurrence=todo.recurrence,
        recurrence_ends_on=todo.recurrence_ends_on,
        recurrence_count=None
        if todo.recurrence_count is None
        else todo.recurrence_count - 1,
        # Its own date in the series, a date of the rule, so the rhythm
        # stays and the one after counts from it (verification round 3)
        recurrence_anchor=due_on,
        previous=item,
    )
    # Its mentions as a copy's: silently, so search finds it by the current
    # names and a mention typed again tells (decided 2026-12-13 by the
    # user, verification round 29)
    mentions.copied(
        following,
        mentions.titled(following.title, following.todo.notes),
        actor=actor,
    )
    # Moved, not copied (decided 2026-11-23): only the newest repeats, so
    # changing a done one's due date can't touch the schedule
    todo.recurrence = ""
    todo.recurrence_ends_on = None
    todo.recurrence_count = None
    todo.recurrence_anchor = None
    todo.save(
        update_fields=[
            "recurrence",
            "recurrence_ends_on",
            "recurrence_count",
            "recurrence_anchor",
        ]
    )
    # Only who sees it, like the list's watchers (decided 2026-11-29 by the
    # user, verification round 5: a client subscribed to a to-do moved into
    # an internal list was subscribed to its internal next one)
    seeing = set(who_can_see(following).values_list("pk", flat=True))
    for subscription in item.subscriptions.select_related("user"):
        if subscription.user_id in seeing:
            subscribe(subscription.user, following, added_by=subscription.added_by)
    # Watching the list, as for a new to-do (decided 2026-11-28)
    subscribe_watchers(todolist, [following])
    record(
        actor=actor, action=Action.CREATED, project=following.project, item=following
    )
    # Assignees removed from the project since aren't brought back
    allowed = _assignable(following)
    assignments = list(todo.assignment_set.select_related("user", "assigned_by"))
    people = [a.user for a in assignments if allowed.get(a.user_id)]
    if people:
        assign(
            following,
            people,
            actor=actor,
            assigned_by={a.user_id: a.assigned_by for a in assignments},
        )
    # Deactivated people stay assigned where they'd still see it, without
    # being subscribed or told, as when copying (decided 2026-11-28,
    # specs/handover.md)
    staying_ids = set(
        User.objects.filter(
            staying(following.project, following.is_client_visible)
        ).values_list("pk", flat=True)
    )
    now = timezone.now()
    Assignment.objects.bulk_create([
        Assignment(
            todo_id=following.pk,
            user_id=a.user_id,
            assigned_by=a.assigned_by,
            assigned_at=now,
        )
        for a in assignments
        if not a.user.is_active and a.user_id in staying_ids
    ])
    return following


def series_carrier(item, user):
    """The open to-do now carrying the series ``item`` was part of,
    following the next ones (``Todo.previous``) as far as ``user`` sees
    them; None when there's none (the series ended, or ``item`` carries
    it still)"""
    current = item
    visible = Item.objects.visible_to(user).filter(kind=Kind.TODO)
    while following := visible.filter(todo__previous=current).order_by("-pk").first():
        current = following
    if current == item or Todo.objects.get(item=current).is_completed:
        return None
    return current


@transaction.atomic
def reopen(item, *, actor):
    """Back where it was among its group's open to-dos (completing keeps
    its position; decided 2026-12-13 by the user, verification round 27:
    at the end, others and a reload saw it moved), at the end when an
    open one has its position now (moved since, its group removed), in
    the list it's in now, locked (``_locked_todo()``; verification round
    6, 2026-11-29: a stale instance put it among the old list's to-dos).
    Open again, it loses the
    assignees who can't open it any more (``unassign_hidden()``: removed
    from the project, clients after it went internal; decided 2026-12-02
    by the user), as hiding and moving do for open to-dos. True when it
    went to the end (the row's script moves it there too, decided
    2026-12-13 by the user, verification round 28)."""
    todo = _locked_todo(item, actor)
    if not todo.is_completed:
        return False
    siblings = _todos_in(item.parent_id, todo.group_id)
    item.position = todo.item.position
    to_end = siblings.filter(position=item.position).exists()
    if to_end:
        item.position = _next_position(siblings)
        item.save(update_fields=["position"])
    todo.completed_at = None
    todo.completed_by = None
    todo.obsolete = False
    todo.save(update_fields=["completed_at", "completed_by", "obsolete"])
    record(actor=actor, action=Action.REOPENED, project=item.project, item=item)
    unassign_hidden([item.pk], actor=actor)
    read_by_acting(actor, item)
    return to_end


def _renumber(items):
    for position, item in enumerate(items, start=1):
        if item.position != position:
            Item.objects.filter(pk=item.pk).update(position=position)
            item.position = position


@transaction.atomic
def move_todo(item, *, todolist, group=None, index=None, actor, open_only=False):
    """Moves a to-do into a list's group (or ungrouped) at ``index`` (0-based,
    None: at the end), see ``move_todos()``; ``open_only`` (the page's and
    the API's single moves, which refuse completed ones): refused for one
    completed meanwhile (verification round 29: it was moved)"""
    move_todos(
        [item],
        todolist=todolist,
        group=group,
        index=index,
        actor=actor,
        open_only=open_only,
    )


def _index_among(siblings, index, *, after, before):
    """Where in ``siblings`` to put to-dos: right after the one with the ID
    ``after`` or before ``before`` when it's there, else at ``index``
    (None or beyond: the end)"""
    pks = [i.pk for i in siblings]
    if after in pks:
        return pks.index(after) + 1
    if before in pks:
        return pks.index(before)
    if index is None or index > len(siblings):
        return len(siblings)
    return max(0, index)


class MovedMeanwhile(ValueError):
    """A to-do to move was moved (shown, hidden, trashed) after the request
    read it: what it decided on (who may, whether to ask about showing it
    to clients) was the old list (found 2026-11-29, verification round 6)"""

    def __init__(self, message=None):
        super().__init__(
            message
            or gettext("A to-do was moved or changed meanwhile: nothing was moved.")
        )


class MovedAway(Gone, MovedMeanwhile):
    """What the request read was moved to another project before the
    operation got its project's lock: what it decided on was the old
    project, and locking the new one too could deadlock
    (``locks.lock_projects_of()``; decided 2026-11-29 by the user,
    verification round 10). A ``MovedMeanwhile`` too, for the forms which
    answer that one."""

    def __init__(self):
        super().__init__(
            gettext("It was moved to another project meanwhile: nothing was changed.")
        )


class ShownMeanwhile(MovedMeanwhile):
    """What the request moves or restores, or where it goes, was shown to
    clients after it read it (or, for a client's move, hidden from them):
    under the locks the move would show clients what the request didn't
    ask about, or hide a client's to-do from them (found 2026-11-29,
    verification round 7). Hidden meanwhile, a staff member's move goes
    ahead: hiding asks nothing."""

    def __init__(self, *, restoring=False):
        super().__init__(
            gettext(
                "It was shown to clients or hidden from them meanwhile:"
                " nothing was restored."
            )
            if restoring
            else gettext(
                "It was shown to clients or hidden from them meanwhile:"
                " nothing was moved."
            )
        )


_shown_anyway = ContextVar("shown_anyway", default=False)


@contextmanager
def shown_anyway(*, confirmed=True):
    """Inside it a move or a restore goes ahead when what it decided on
    was shown to clients meanwhile: the request said to show it anyway
    (the API's ``show_to_clients: true``), whatever it shows (decided
    2026-11-29, verification round 8: the explicit confirmation was
    refused with ``ShownMeanwhile``). A client's to-do hidden from them
    meanwhile is still refused."""
    token = _shown_anyway.set(bool(confirmed))
    try:
        yield
    finally:
        _shown_anyway.reset(token)


def refuse_shown(was, now, *, actor=None, restoring=False):
    """``ShownMeanwhile`` when the stored visibility of what a move or a
    restore decided on (``was``: the request's instance, ``now``: the
    locked row) turned visible (unless ``shown_anyway()``), or turned
    internal for a client ``actor`` (a client's move never hides a to-do
    from them); not while importing"""
    if is_importing() or was == now:
        return
    if (now and not _shown_anyway.get()) or (
        not now and actor is not None and actor.is_client
    ):
        raise ShownMeanwhile(restoring=restoring)


def _read_again(items, locked, target, *, open_only=False):
    """The to-dos as they are now, read again under their lists' locks
    (``locked``, from ``lock_lists()``; a list one of them is in now and
    which isn't locked yet is locked too): their list, group and project
    taken over, ``MovedMeanwhile`` for one in another list than the
    instance says, or, leaving its list for the list ``target``, shown,
    hidden meanwhile; ``Gone`` for one trashed meanwhile; ``open_only``
    (drags, which have no grip on completed ones): ``ValueError`` for one
    completed meanwhile (the risks of verification round 28: a drag
    waiting for the lock of a completion moved it). The import takes
    all of it over instead:
    it brings the source's to-dos wherever they are (``refuse_closed()``)."""
    pks = [item.pk for item in items]
    while True:
        rows = {
            row["pk"]: row
            for row in Item.objects.filter(pk__in=pks).values(
                "pk",
                "parent_id",
                "project_id",
                "is_client_visible",
                "status",
                "todo__group_id",
                "todo__completed_at",
            )
        }
        if not (missing := {row["parent_id"] for row in rows.values()} - set(locked)):
            break
        locked.update(lock_lists(*missing))
    if open_only and any(row["todo__completed_at"] for row in rows.values()):
        raise ValueError(gettext("Completed to-dos can't be moved."))
    for item in items:
        row = rows[item.pk]
        if (
            not is_importing()
            and row["status"] == Status.TRASHED
            and item.status != Status.TRASHED
        ):
            # Gone, wherever it goes (decided 2026-11-29 by the user,
            # verification round 9: 410 in the API, as folders)
            raise Gone
        if not is_importing() and (
            row["parent_id"] != item.parent_id
            # Its list moved to another project (verification round 7)
            or row["project_id"] != item.project_id
            or (
                row["parent_id"] != target
                and (row["is_client_visible"], row["status"])
                != (item.is_client_visible, item.status)
            )
        ):
            raise MovedMeanwhile
        item.parent_id = row["parent_id"]
        item.is_client_visible = row["is_client_visible"]
        item.status = row["status"]
        item.project_id = row["project_id"]
        item.todo.group_id = row["todo__group_id"]


def _refuse_unseen_by_client(items, actor):
    """``Gone`` for a client's move of to-dos hidden from them meanwhile,
    also within their list (found 2026-11-29, verification round 9: a
    client's drag reordered a to-do staff had just hidden)"""
    if actor is not None and actor.is_client:
        for item in items:
            refuse_unseen(item, actor)


def _refuse_target_shown(items, todolist, locked, *, actor):
    """``refuse_shown()`` for to-dos coming into the list ``todolist`` (the
    request's instance; ``locked`` from ``lock_lists()``): shown meanwhile,
    the question was decided on the old switch; hidden, a client's to-do
    would be hidden from them (found 2026-11-29, verification round 7)"""
    if any(item.parent_id != todolist.pk for item in items):
        refuse_shown(
            todolist.is_client_visible,
            locked[todolist.pk].is_client_visible,
            actor=actor,
        )


def _refuse_target_moved(todolist, locked):
    """``MovedMeanwhile`` when the target list (the request's instance) was
    moved to another project meanwhile: what the request decided on (who's
    added and dropped there) was the old project (found 2026-11-29,
    verification round 7)"""
    if locked[todolist.pk].project_id != todolist.project_id and not is_importing():
        raise MovedMeanwhile(
            gettext(
                "The list was moved to another project meanwhile: nothing was moved."
            )
        )


@transaction.atomic
def move_todos(
    items,
    *,
    todolist,
    group=None,
    index=None,
    after=None,
    before=None,
    actor,
    open_only=False,
    _from=None,
):
    """Moves to-dos together (dragging several at once) into a list's group
    (or ungrouped), next to each other in the given order, starting at
    ``index`` among the others there (0-based, None: at the end), or right
    after the to-do with the ID ``after`` or before ``before`` when it's
    there (dragging in a filtered list, where the index among those shown
    isn't the index among all, specs/todos.md). Locks the
    lists, so concurrent moves don't mix up positions. Moving into another
    list recomputes the visibility. Raises ``ValueError`` for a to-do given
    twice and for to-dos coming into an archived list or one in an
    archived project (``refuse_closed()``; reordering there stays). The events of more than one share a ``batch``
    (specs/handover.md). Into another project: ``move_todos_to()``, which
    passes ``_from``, the projects they come from by to-do. ``open_only``
    (drags): refused for one completed meanwhile (``_read_again()``)."""
    if not items:
        return
    if len({i.pk for i in items}) != len(items):
        raise ValueError(gettext("A to-do can't be moved twice at once."))
    # The lists they leave too: a switch of one waits (found 2026-11-29,
    # verification: it stored a to-do that just left visible in an internal
    # list); the target's status checked on the locked row, the to-dos
    # read again (``_read_again()``, verification round 6: a client's drag
    # of a to-do staff had just moved into an internal list brought it
    # back into a visible one)
    locked = lock_lists(todolist.pk, *(i.parent_id for i in items))
    _read_again(items, locked, todolist.pk, open_only=open_only)
    _refuse_unseen_by_client(items, actor)
    _refuse_target_shown(items, todolist, locked, actor=actor)
    _refuse_target_moved(todolist, locked)
    todolist = locked[todolist.pk]
    sources = {(i.parent_id, i.todo.group_id) for i in items}
    group = _group_again(group, todolist)
    if any(i.parent_id != todolist.pk for i in items):
        refuse_closed(todolist)
    _from = _from or {}
    if any(i.project_id != todolist.project_id and i.pk not in _from for i in items):
        raise ValueError(gettext("To-dos can't move to another project."))
    batch = {"batch": uuid.uuid4().hex} if len(items) > 1 else {}

    moved = {i.pk for i in items}
    siblings = [i for i in _todos_in(todolist, group) if i.pk not in moved]
    index = _index_among(siblings, index, after=after, before=before)
    siblings[index:index] = items

    moved_in = set()
    for item in items:
        list_was, group_was = item.parent_id, item.todo.group_id
        across = {}
        if source := _from.get(item.pk):
            # Named in the target's terms (feed.add_projects())
            item.project = todolist.project
            across = {
                "from_project": source.name,
                "from_project_id": source.pk,
                "to_project": todolist.project.name,
                "to_project_id": todolist.project_id,
            }
        changed_list = item.parent_id != todolist.pk
        if changed_list:
            item.parent = todolist
            item.save(update_fields=["parent"])
        changed_group = item.todo.group_id != (group.pk if group else None)
        if changed_group:
            item.todo.group = group
            item.todo.save(update_fields=["group"])
        if changed_group and not changed_list:
            # A board column; merged like edits (record())
            record(
                actor=actor,
                action=Action.MOVED,
                project=item.project,
                item=item,
                group=group.title if group else "",
                list=todolist.title,
                # Where from and to, for leaving out moving back
                # (specs/timeline.md); merging keeps the first "was"
                group_id=group.pk if group else None,
                group_was=group_was,
                **batch,
            )
        if changed_list:
            visibility.recompute(item)
            moved_in.add(item.pk)
            record(
                actor=actor,
                action=Action.MOVED,
                project=item.project,
                item=item,
                to=todolist.title,
                to_id=todolist.pk,
                to_was=list_was,
                # The column it ends up in and came from: moving back
                # cancels out only if it's back in its column too
                group_id=group.pk if group else None,
                group_was=group_was,
                **across,
                **batch,
            )
    # Moved in from another list (or project): the list's watchers follow
    # them like new to-dos (decided 2026-11-28)
    subscribe_watchers(todolist, [i for i in items if i.pk in moved_in])
    # Added from text and moved away before the mail: the adding tells of
    # their mentions only those who see them there (decided 2026-12-08 by
    # the user, verification round 21: mentions follow the to-do)
    forget_left([i for i in items if i.pk in moved_in], moved=True)
    # Into an internal list: who can't open them any more is unassigned
    # (decided 2026-11-29 by the user, verification round 5)
    unassign_hidden(list(moved_in), actor=actor)
    _renumber(siblings)
    for list_id, group_id in sources:
        if (list_id, group_id) != (todolist.pk, group.pk if group else None):
            _renumber(list(_todos_in(list_id, group_id)))
    # The lists' open pages: reordered, and the lists the to-dos left, each
    # by its own visibility (a client's page of the list a to-do left for
    # an internal one loses the row, and hears nothing of where it went)
    live.changed(todolist, action="reordered", actor=actor)
    for source in Item.objects.filter(
        pk__in={list_id for list_id, _group in sources} - {todolist.pk}
    ):
        live.changed(source, action="reordered", actor=actor)


@transaction.atomic
def move_group(group, *, index):
    """Moves a group with its to-dos as a block: only its position changes;
    ``GroupGone`` when it was deleted meanwhile"""
    lock_lists(group.todolist_id)
    _group_gone(group)
    todolist = TodoList.objects.get(pk=group.todolist_id)
    live.changed(todolist.item, action="grouped")
    groups = [g for g in group.todolist.groups.all() if g.pk != group.pk]
    groups.insert(min(index, len(groups)), group)
    for position, g in enumerate(groups, start=1):
        if g.position != position:
            Group.objects.filter(pk=g.pk).update(position=position)
            g.position = position


@transaction.atomic
def delete_group(group):
    """Its to-dos stay, ungrouped at the end"""
    lock_lists(group.todolist_id)
    todolist = TodoList.objects.get(pk=group.todolist_id)
    todos = list(_todos_in(todolist.item, group))
    Todo.objects.filter(group=group).update(group=None)
    ungrouped = list(
        _todos_in(todolist.item, None).exclude(pk__in=[t.pk for t in todos])
    )
    _renumber(ungrouped + todos)
    group.delete()
    live.changed(todolist.item, action="grouped")


@transaction.atomic
def reorder(items):
    """Top-level items of one kind (e.g. the lists on the project page) in
    the given order"""
    lock_projects_of(*items)
    _renumber(items)


def asks(folder, item):
    """Whether moving the folder, doc or file into ``folder`` asks about
    showing it to clients (``visibility.shown_by_moving_items()``), by
    their stored visibility"""
    return (
        folder is not None
        and folder.is_client_visible
        and not item.is_client_visible
        and not item.is_draft
    )


@transaction.atomic
def move_item(item, *, parent, actor):
    """Moves a folder, doc or file (or another item) into another folder or
    to the top level, with its subtree; recomputes visibility. A folder
    can't go into itself or what's in it."""
    # Its project's lock first (``_lock_docs()``), then the docs' rows in
    # it: a doc's save locks its ``Doc`` row, then its item. Then the
    # roots it leaves and goes into, before the item, as a switch locks
    # them; the typing saved once the items are locked
    _lock_docs(item)
    visibility.lock_roots(item, parent)
    # What the request's question was decided on (``asks()``)
    asked = asks(parent, item)
    if parent is not None:
        # Trashed meanwhile, nothing goes in (verification round 6,
        # 2026-11-29: it was active inside the trashed folder)
        parent = locked_folder(parent)
    project_was = item.project_id
    # Locked and read again, saving only what the move changes: an instance
    # read before somebody else's change doesn't take it back (found
    # 2026-11-28, verification: a trashing, a title); its status too
    # (verification round 7, 2026-11-29: one trashed with its folder
    # meanwhile was moved out of it, trashed, and didn't come back with it)
    item.refresh_from_db(
        fields=[
            "parent",
            "project",
            "visible_to_clients",
            "is_client_visible",
            "status",
        ],
        from_queryset=Item.objects.select_for_update(),
    )
    _save_typing(item)
    if item.project_id != project_was:
        # Moved meanwhile (with what it's in) to a project the mover can't
        # open: refused, into a folder or to the top (found 2026-11-29,
        # verification round 8)
        refuse_unseen(item, actor)
    if parent is not None and parent.project_id != item.project_id:
        # Moved to another project meanwhile
        raise Gone
    if item.status == Status.TRASHED and not is_importing():
        raise Gone
    # The folder shown or the item hidden meanwhile: the move would show
    # clients what the request didn't ask about (verification round 7)
    if (
        asks(parent, item)
        and not asked
        and not is_importing()
        and not _shown_anyway.get()
    ):
        raise ShownMeanwhile
    # Under the locks: two folders moved into each other at once, the
    # second sees the first's move (found 2026-11-29, after verification
    # round 6: refused by the tree, with its message)
    if parent is not None and (
        parent.pk == item.pk
        or Item.objects.descendants(item).filter(pk=parent.pk).exists()
    ):
        raise ValueError(gettext("A folder can't be moved into itself."))
    folder_was = item.parent_id
    item.parent = parent
    item.position = _next_position(
        Item.objects.filter(project=item.project, parent=parent, kind=item.kind)
    )
    if parent is not None:
        item.visible_to_clients = False
    item.save(update_fields=["parent", "position", "visible_to_clients"])
    visibility.recompute(item)
    # Where from and to by ID (None: the top level), for the timeline
    # (specs/timeline.md): the names as the reader may see them now
    record(
        actor=actor,
        action=Action.MOVED,
        project=item.project,
        item=item,
        folder_id=parent.pk if parent else None,
        folder_was=folder_was,
    )


def _save_typing(item):
    """What was typed in the docs of ``item`` while their typists could
    is saved before a change that may take their access away
    (``files.operations.save_typing()``)"""
    from biwak.files.operations import save_typing

    save_typing(item=item)


class SwitchMoved(ValueError):
    """The item to switch was moved into a folder after the request read
    it: it has no switch of its own anymore (found 2026-11-29,
    verification round 7: a doc shown on the old instance was stored
    visible inside an internal folder)"""

    def __init__(self):
        super().__init__(
            gettext(
                "It was moved into a folder meanwhile: the folder decides who sees it."
            )
        )


@transaction.atomic
def set_visibility(item, *, visible, actor):
    """Turns the switch of a top-level item on or off; decides on the item
    read again under its root's lock, as moves lock it (``SwitchMoved``
    for one moved into a folder meanwhile, its project taken over when it
    moved to another one; found 2026-11-29, verification round 7)"""
    # Its project's lock (``_lock_docs()``), the docs' rows, the root, the
    # item, then the typing saved
    _lock_docs(item)
    visibility.lock_roots(item)
    project_was = item.project_id
    item.refresh_from_db(
        fields=["parent", "project", "visible_to_clients", "is_client_visible"],
        from_queryset=Item.objects.select_for_update(),
    )
    _save_typing(item)
    if item.project_id != project_was:
        # Taken over in a project the actor can't open: refused (found
        # 2026-11-29, verification round 8)
        refuse_unseen(item, actor)
    if item.kind in SWITCHABLE and not item.has_switch:
        raise SwitchMoved
    if item.kind == Kind.QUESTION:
        from biwak.checkins import operations as checkin_ops

        # Clients asked see it again: subscribed again (decided 2026-11-29
        # by the user, verification round 4)
        seen = checkin_ops.asked_sight(project=item.project, question=item)
        visibility.set_switch(item, visible=visible)
        checkin_ops.subscribe_regaining(seen, project=item.project)
    else:
        visibility.set_switch(item, visible=visible)
    if not visible:
        # The list's change, not the to-dos': no activity for stale to-dos
        # (decided 2026-12-03 by the user, verification round 14)
        unassign_hidden(
            list(Item.objects.descendants(item).values_list("pk", flat=True)),
            actor=actor,
            incidental=True,
        )
    record(
        actor=actor,
        action=Action.VISIBILITY_CHANGED,
        project=item.project,
        item=item,
        visible=visible,
    )


# Items which follow another one into the trash and back, as its
# descendants do though they aren't in it: functions taking an item and
# returning those (a queryset or list of items). The importer registers
# the "(internal)" twins of lists and folders (decided 2026-11-28,
# specs/import-basecamp.md).
FOLLOWERS = []

# Called with the source and the target of a list merged into another one
# (``merge_list()``), under its locks: the importer moves its mappings to
# the target (decided 2026-12-02, specs/import-basecamp.md)
LISTS_MERGED = []


def _followers(item):
    return [found for follow in FOLLOWERS for found in follow(item)]


@transaction.atomic
def trash(item, *, actor, followers=True):
    """Soft and recoverable; active descendants follow, and come back with
    it, those trashed earlier stay trashed. An archived item comes back
    archived, its public links don't. Its followers (``FOLLOWERS``) not in
    the trash yet go with it, with its ``trashed_at``, unless
    ``followers`` is false (a merged list, which is empty: its twin, or
    the target, stays; decided 2026-12-02, verification round 12).

    Decides on the row locked and read again, its parent's first, as
    ``restore()`` does (verification round 8, 2026-11-29: two trashings
    at once recorded two events): in the trash already, nothing
    happens."""
    _lock_parent(item)
    _refresh_locked(
        item, ["status", "trashed_at", "parent", "project", "is_client_visible"]
    )
    if item.status == Status.TRASHED:
        return
    _trash(item, actor=actor, at=timezone.now())
    if item.kind == Kind.TODO:
        # Added from text and trashed before the mail: the adding no
        # longer tells of its mentions (decided 2026-12-08 by the user,
        # verification round 20)
        forget_left([item])
    for follower in _followers(item) if followers else ():
        if follower.status != Status.TRASHED:
            _trash(follower, actor=actor, at=item.trashed_at)


def _trash(item, *, actor, at):
    descendants = list(Item.objects.descendants(item).values_list("pk", flat=True))
    # Their unread notifications leave the lantern: the tabs are pinged
    live.lantern_lost([item.pk, *descendants])
    item.archived_when_trashed = item.status == Status.ARCHIVED
    item.status = Status.TRASHED
    item.trashed_at = at
    item.save(update_fields=["status", "trashed_at", "archived_when_trashed"])
    Item.objects.filter(pk__in=descendants, status=Status.ACTIVE).update(
        status=Status.TRASHED, trashed_at=item.trashed_at
    )
    # Its public links (and those of what's in it) end for good
    # (specs/public-links.md), after the rows are locked by the updates: a
    # link being made at the same moment is waited for and ended, or sees
    # the trash (found 2026-11-29, verification round 7)
    end_links(item=item)
    record(actor=actor, action=Action.TRASHED, project=item.project, item=item)


def _lock_parent(item):
    """Locks the parent's row of the item as stored, before the item's, as
    trashing and restoring take them; ``Gone`` when the item was deleted
    for good meanwhile (purged from the trash, a draft deleted; found
    2026-11-29, verification round 9: an ``IndexError``). Its project's
    lock first (``lock_projects_of()``)."""
    lock_projects_of(item)
    parents = list(Item.objects.filter(pk=item.pk).values_list("parent", flat=True))
    if not parents:
        raise Gone
    if parents[0]:
        list(Item.objects.select_for_update(no_key=True).filter(pk=parents[0]))


def _refresh_locked(item, fields):
    """The item's ``fields`` read again with its row locked; ``Gone`` when
    it was deleted meanwhile"""
    try:
        item.refresh_from_db(
            fields=fields, from_queryset=Item.objects.select_for_update()
        )
    except Item.DoesNotExist as exc:
        raise Gone from exc


@transaction.atomic
def restore(item, *, actor):
    """Brings back what was trashed with it: its descendants and its
    followers (``FOLLOWERS``) of the same ``trashed_at``; those trashed on
    their own stay. Decides on the row locked and read again: two restores
    at once recorded two events (found 2026-11-29, after verification
    round 6), the second is refused like a later one. Its parent's row
    first, as trashing locks it before what's in it: an answer restored
    while its question was being trashed came back active inside it
    (found 2026-11-29, verification round 7)."""
    _lock_parent(item)
    seen = item.is_client_visible
    # Whom the request's question was decided on: its project then
    # (``visibility.shown_by_restoring()``)
    asked = bool(visibility.shown_by_restoring(item))
    _refresh_locked(
        item,
        [
            "status",
            "trashed_at",
            "archived_when_trashed",
            "parent",
            "project",
            "is_client_visible",
        ],
    )
    if item.status != Status.TRASHED:
        raise ValueError(gettext("The item isn't in the trash."))
    # Shown meanwhile (what it's in switched): the request asked nothing
    # (verification round 7, 2026-11-29)
    refuse_shown(seen, item.is_client_visible, restoring=True)
    # Its list or folder moved meanwhile to a project with other clients:
    # it would show them what the request didn't ask about (found
    # 2026-11-29, verification round 8)
    if (
        not asked
        and not is_importing()
        and not _shown_anyway.get()
        and visibility.shown_by_restoring(item)
    ):
        raise ShownMeanwhile(restoring=True)
    if (
        item.parent_id
        and Item.objects.filter(pk=item.parent_id, status=Status.TRASHED).exists()
    ):
        raise ValueError(gettext("Restore what it's in first."))
    trashed_at = item.trashed_at
    _restore(item, actor=actor)
    for follower in _followers(item):
        if follower.status == Status.TRASHED and follower.trashed_at == trashed_at:
            _restore(follower, actor=actor)


def _restore(item, *, actor):
    # A change, for what comes back with it too: a doc whose "Tell people
    # about it?" is unanswered is told an hour after this, not at once
    # (trashing isn't a way around telling)
    now = timezone.now()
    descendants = list(
        Item.objects
        .descendants(item)
        .filter(trashed_at=item.trashed_at)
        .values_list("pk", flat=True)
    )
    # Their unread notifications come back into the lantern: the tabs are
    # pinged
    live.lantern_found([item.pk, *descendants])
    Item.objects.filter(pk__in=descendants).update(
        status=Status.ACTIVE, trashed_at=None, updated_at=now
    )
    if item.kind == Kind.QUESTION:
        from biwak.checkins import operations as checkin_ops
        from biwak.checkins.models import Question

        # What was asked before isn't due, as after resuming (decided
        # 2026-12-13 by the user, verification round 29)
        checkin_ops.came_back(
            Question.objects.select_for_update().filter(item=item),
            since=item.trashed_at,
            now=now,
        )
    item.status = Status.ARCHIVED if item.archived_when_trashed else Status.ACTIVE
    item.trashed_at = None
    item.archived_when_trashed = False
    item.updated_at = now
    item.save(
        update_fields=["status", "trashed_at", "archived_when_trashed", "updated_at"]
    )
    item.refresh_from_db()
    record(actor=actor, action=Action.RESTORED, project=item.project, item=item)


# Changing, archiving and the trash (specs/core.md) -----------------------

# Trashed items are deleted for good after this (fairy_tasks)
TRASH_DAYS = 30


# What clients create where they can see (specs/access.md, decided
# 2026-11-20); comments too. Everything else is staff only.
CLIENTS_CREATE = {Kind.TODO, Kind.MESSAGE, Kind.ANSWER}


def can_create(user, kind):
    return not user.is_client or kind in CLIENTS_CREATE


def can_move_to_top(user):
    """Whether the person moves folders, docs and files to the top level
    of a project: staff. It's internal; a client moving their own file
    there lost it (decided 2026-11-28 by the user, verification)."""
    return not user.is_client


def can_move_to_project(user):
    """Whether the person moves things to another project: staff. Clients
    don't, not even their own messages (decided 2026-11-29 by the user,
    verification round 4: "Exposing to more staff is fine. I don't know
    why clients would need to move messages anyway.")"""
    return not user.is_client


def top_refused():
    return gettext(
        "Only staff move things to the top level of a project: clients don't see it."
    )


def _created_as_client(creator, item):
    """Whether ``creator`` (a client now) created ``item`` as a client: a
    former staff member made a client created what's from when they were
    staff as staff (``User.staff_periods``)"""
    return not creator.was_staff_at(item.created_at)


def can_change(user, item):
    """Staff change everything they see; clients what they created
    (renaming, archiving, trashing; to-dos' fields stay open to everybody
    who sees them). Files also what a client of the same organization
    uploaded; an empty organization never matches (decided 2026-11-21).
    A former staff member made a client changes of what they created as
    staff only what clients create (decided 2026-11-28 by the user,
    verification round 2)."""
    if not user.is_client:
        return True
    if item.creator_id == user.pk and (
        item.kind in CLIENTS_CREATE or _created_as_client(user, item)
    ):
        return True
    return bool(
        item.kind == Kind.FILE
        and user.organization_id is not None
        and item.creator.is_client
        and item.creator.organization_id == user.organization_id
        and _created_as_client(item.creator, item)
    )


@transaction.atomic
def update_list(
    item,
    *,
    actor,
    title=_UNCHANGED,
    description=_UNCHANGED,
    view=_UNCHANGED,
    base=None,
):
    """Changes what's given and differs; records an edit only then, like
    ``update_todo()``. ``Gone`` for a list trashed after the request read
    it, read again under its project's lock (found 2026-11-29,
    verification round 10: the edit was saved in the trash); not while
    importing. Its title and description are read again under the lock
    too, not taken from the request's list (found 2026-12-03,
    verification round 14: a file saved into the description meanwhile
    and edited out stayed linked). ``base``: the ``editing.version()`` the
    form carried, so ``editing.StaleEdit`` if somebody saved since, as the
    other texts' forms."""
    lock_projects_of(item)
    if (
        not is_importing()
        and Item.objects.filter(pk=item.pk, status=Status.TRASHED).exists()
    ):
        raise Gone
    todolist = (
        TodoList.objects
        .select_for_update(of=("self",))
        .select_related("item")
        .get(item=item)
    )
    item.title = todolist.item.title
    item.todolist = todolist
    editing.check_base(item, base, actor=actor)
    previous = mentions.titled(item.title, todolist.description)
    edited = False
    if title is not _UNCHANGED and title != item.title:
        item.title = title
        item.updated_at = timezone.now()
        item.save(update_fields=["title", "updated_at"])
        edited = True
    fields = [
        name
        for name, value in [("description", description), ("view", view)]
        if value is not _UNCHANGED and value != getattr(todolist, name)
    ]
    description_was = todolist.description
    if "description" in fields:
        description = attachments.link(
            item, description, actor=actor, before=description_was
        )
    for name in fields:
        setattr(todolist, name, description if name == "description" else view)
    if fields:
        todolist.save(update_fields=fields)
    if "description" in fields:
        mark_unused(item, description_was)
    if edited or fields:
        event = record(
            actor=actor, action=Action.EDITED, project=item.project, item=item
        )
        mentions.update(
            item,
            mentions.titled(item.title, todolist.description),
            actor=actor,
            event=event,
            previous=previous,
        )
        read_by_acting(actor, item)
    return item


def _locked_status(item):
    """The list's status read again under its lock (``lock_lists()``):
    trashed meanwhile, archiving or unarchiving it brought it out of the
    trash without its to-dos (found 2026-11-29, verification round 6)"""
    item.status = lock_lists(item.pk)[item.pk].status


@transaction.atomic
def archive(item, *, actor):
    """Readable, but out of the way: lists only (specs/archiving.md; to-dos
    are completed, not archived); archiving an archived list again changes
    nothing (a double submit). Ends its to-dos' public links
    (specs/public-links.md)."""
    if item.kind != Kind.LIST:
        raise ValueError("Only lists can be archived")
    _locked_status(item)
    if item.status == Status.ARCHIVED:
        return
    if item.status != Status.ACTIVE:
        raise Gone
    item.status = Status.ARCHIVED
    item.save(update_fields=["status"])
    # Its to-dos' public links end for good, like an archived project's
    # (decided 2026-11-28 by the user, verification round 2)
    end_links(item=item)
    record(actor=actor, action=Action.ARCHIVED, project=item.project, item=item)


@transaction.atomic
def unarchive(item, *, actor):
    _locked_status(item)
    if item.status == Status.ACTIVE:
        return
    if item.status != Status.ARCHIVED:
        raise Gone
    item.status = Status.ACTIVE
    item.save(update_fields=["status"])
    record(actor=actor, action=Action.UNARCHIVED, project=item.project, item=item)


@transaction.atomic
def update_group(group, *, title=_UNCHANGED, color=_UNCHANGED, stale_after=_UNCHANGED):
    """Renames a group, sets its color or how long its untouched to-dos
    are kept (specs/stale-todos.md); none is an event (groups have none of
    their own, specs/core.md); ``GroupGone`` when it was deleted
    meanwhile"""
    lock_lists(group.todolist_id)
    _group_gone(group)
    fields = []
    if stale_after is not _UNCHANGED and stale_after != group.stale_after:
        group.stale_after = _checked_stale_after(stale_after)
        fields.append("stale_after")
    if title is not _UNCHANGED and title != group.title:
        group.title = title
        fields.append("title")
    if color is not _UNCHANGED and color != group.color:
        group.color = _checked_color(color)
        fields.append("color")
    if fields:
        group.save(update_fields=fields)
        live.changed(group.todolist.item, action="grouped")


def trashed_roots(items):
    """The trashed items to show in the trash: those whose parent isn't
    trashed too (the parent's restore brings them back)"""
    return (
        items
        .filter(status=Status.TRASHED)
        .exclude(parent__status=Status.TRASHED)
        .order_by("-trashed_at", "-pk")
    )


# Drafts nobody wrote in are deleted after this (fairy_tasks)
DRAFT_DAYS = 1


def delete_drafts(*, now=None):
    """Deletes drafts left empty for a day (specs/files.md, "Docs");
    what was typed and not saved yet is saved first (``save_pending``
    runs before), making a doc of them. Each is checked again with its
    rows locked: one published meanwhile stays, so does one with typing
    not merged yet (``live_updates``); an open editor of a deleted draft
    is told (``live.check_access()``). Returns how many."""
    cutoff = (now or timezone.now()) - dt.timedelta(days=DRAFT_DAYS)
    old = Item.objects.filter(is_draft=True, created_at__lt=cutoff)
    count = 0
    for pk in old.order_by("pk").values_list("pk", flat=True):
        try:
            count += _delete_draft(old, pk)
        except locks.Busy:
            # Moved meanwhile into a project somebody holds: the next run
            # (decided 2026-11-29 by the user, verification round 11: one
            # moved meanwhile stopped the run)
            continue
    return count


@transaction.atomic
def _delete_draft(old, pk):
    """``delete_drafts()`` for one: whether it was deleted"""
    from biwak.collab import live
    from biwak.collab.models import LiveUpdate

    # Its project's lock first (``lock_projects_of()``, by id: where it is
    # now, moved meanwhile too), then the doc's row before the item's, as a
    # doc's save locks them. Typing arriving now (``live.append()``) waits
    # for this lock (its foreign key), so none slips in between the check
    # and the delete.
    lock_projects_of(pk)
    Doc.objects.select_for_update(of=("self",)).filter(item_id=pk).exists()
    item = old.select_for_update().filter(pk=pk).first()
    if item is None or LiveUpdate.objects.filter(doc_id=item.pk).exists():
        return 0
    item.delete()
    live.check_access(doc=pk)
    return 1


def purge_trash(*, now=None):
    """Deletes items trashed more than TRASH_DAYS ago, with their subtree,
    comments and events (cascading); returns how many trashed items were
    deleted for good"""
    cutoff = (now or timezone.now()) - dt.timedelta(days=TRASH_DAYS)
    old = Item.objects.filter(status=Status.TRASHED, trashed_at__lt=cutoff)
    count = old.count()
    # Roots first is enough: children cascade; each under its project's
    # lock, as every change (specs/access.md, "One lock per project"), by
    # id: where it is now. Moved meanwhile into a project somebody holds,
    # it's purged by the next run (decided 2026-11-29 by the user,
    # verification round 11: one moved meanwhile stopped the run).
    for pk in old.exclude(parent__in=old).order_by("pk").values_list("pk", flat=True):
        try:
            with transaction.atomic():
                lock_projects_of(pk)
                # Restored meanwhile, it stays
                if (item := old.filter(pk=pk).first()) is not None:
                    item.delete()
        except locks.Busy:
            continue
    return count


# Copying lists and moving across projects (specs/lists-across-projects.md) --

# What moves to another project: what's at the top of its project
# (anything in a folder moves with its folder)
# What moves to another project, at the top of its project; check-in
# questions with their occurrences and answers too (decided 2026-11-29 by
# the user, specs/merging-projects.md)
MOVABLE = {Kind.LIST, Kind.MESSAGE, Kind.FOLDER, Kind.DOC, Kind.FILE, Kind.QUESTION}


class Dates(TextChoices):
    """What copying a list does with its to-dos' dates"""

    KEEP = "keep", _("Keep")
    SHIFT = "shift", _("Move by")
    REMOVE = "remove", _("Remove")


def staying(project, visible):
    """``Q()`` for the people who see an item of ``project`` (visible to
    clients or not) and stay assigned and subscribed when it's copied or
    moved there: its members (clients only if it's visible) and, in an
    all-access project, the own staff; inactive people too (they keep
    their assignments, specs/handover.md). ``notify.people_who_see()``
    without the active filter."""
    can_see = Q(is_client=False, memberships__project=project)
    if project.is_all_access:
        can_see |= own_staff()
    if visible:
        can_see |= Q(is_client=True, memberships__project=project)
    return Q(pk__in=User.objects.filter(can_see).values("pk"))


def people_plan(assignees, subscribers, project, visible, *, inactive=False):
    """Who copying or moving into ``project`` adds there and who it drops
    (decided 2026-11-22): assignees who aren't members there are added as
    members, staff and externals alike, if they're active, also own staff
    seeing an all-access project already, as assigning makes them members
    (decided 2026-11-29 by the user, verification round 5: automatic
    membership only for staff); clients aren't, those who don't see it are
    dropped with their assignments and subscriptions. With ``inactive``
    (moving, not copying) inactive staff and externals who wouldn't see
    it there are added too, as inactive members, and stay assigned for
    the handover (decided 2026-11-29 by the user, verification round 9:
    they were unassigned while active ones were added). Subscribers who
    don't see it there (and aren't added) are dropped. ``(added,
    dropped)``, querysets of people ordered by name."""
    seeing = User.objects.filter(staying(project, visible))
    candidates = assignees.exclude(memberships__project=project).filter(is_client=False)
    added = candidates.filter(is_active=True)
    if inactive:
        added = User.objects.filter(
            Q(pk__in=added.values("pk"))
            | Q(
                pk__in=candidates
                .filter(is_active=False)
                .exclude(pk__in=seeing.values("pk"))
                .values("pk")
            )
        )
    added = added.distinct()
    if project.is_template:
        # Nobody is added to a template (specs/templates.md)
        added = added.none()
    kept = Q(pk__in=seeing.values("pk")) | Q(pk__in=added.values("pk"))
    dropped = User.objects.filter(
        Q(pk__in=assignees.values("pk")) | Q(pk__in=subscribers.values("pk"))
    ).exclude(kept)
    order = (Lower("full_name"), "email")
    return (
        User.objects.filter(pk__in=added.values("pk")).order_by(*order),
        dropped.order_by(*order),
    )


def copy_title(title, project):
    """The list's own title, " (copy)", " (copy 2)" … only when ``project``
    has a list of that name already, ignoring case (decided 2026-11-22);
    lists in the trash don't count. Cut for the suffix before a mention,
    not inside its syntax (found 2026-12-11, verification round 25), as
    doc titles' ``_cut()``. Titles are compared as shown, mentions by
    person, not label (``_title_key()``)."""
    taken = {
        _title_key(t)
        for t in Item.objects
        .filter(project=project, kind=Kind.LIST, parent=None)
        .exclude(status=Status.TRASHED)
        .values_list("title", flat=True)
    }
    candidate, number = title, 1
    while _title_key(candidate) in taken:
        suffix = (
            gettext(" (copy)")
            if number == 1
            else gettext(" (copy %(number)d)") % {"number": number}
        )
        candidate = _cut_title(
            title, Item._meta.get_field("title").max_length - len(suffix)
        )
        candidate += suffix
        number += 1
    return candidate


def _title_key(title):
    """A list's title for comparing names: ignoring case, each mention by
    the person it names, whatever its label (decided 2026-12-11 by the
    user, verification round 26: "Ask @Bob" written before Bob's rename
    and "Ask @Robert" are shown alike)"""
    return mentions.sub(lambda m: f"[@](person:{m[2]})", title, markdown=False).lower()


def _cut_title(title, chars):
    """At most ``chars`` characters of the title, before a mention the cut
    would fall into"""
    if len(title) <= chars:
        return title
    cut = title[:chars]
    for match in mentions.MENTION.finditer(title):
        if match.start() < chars < match.end():
            cut = title[: match.start()].rstrip()
            break
    return cut


def open_todos(list_item):
    """The open to-dos of a list, in the order of the list: ungrouped ones
    first, then group by group"""
    return (
        Item.objects
        .filter(parent=list_item, kind=Kind.TODO, todo__completed_at__isnull=True)
        .exclude(status=Status.TRASHED)
        .select_related("todo")
        .order_by(
            F("todo__group__position").asc(nulls_first=True),
            "todo__group",
            "position",
            "pk",
        )
    )


def copy_people(list_item, project, *, visible):
    """``people_plan()`` of copying the list's open to-dos into
    ``project``: those assignees added there, those left out"""
    return people_plan(
        User.objects.filter(assigned_todos__item__in=open_todos(list_item)),
        User.objects.none(),
        project,
        visible,
    )


def _share_attachments(text, source, target):
    """``text`` of ``source`` referencing rows of ``target``'s own for the
    attachments it references, pointing at the same stored files (the next
    to-do of a repeating one, decided 2026-11-28, specs/files.md): new
    keys, the same uploader; a file is deleted with its last row"""
    keys = set(references.keys(text))
    for attachment in Attachment.objects.filter(key__in=keys, item=source):
        shared = Attachment.objects.create(
            project=target.project,
            item=target,
            key=new_key(),
            file=attachment.file.name,
            name=attachment.name,
            size=attachment.size,
            content_type=attachment.content_type,
            uploaded_by=attachment.uploaded_by,
        )
        text = references.replace(text, attachment.key, shared.key)
    return text


def _copy_attachments(text, source, target, *, actor):
    """``text`` of ``source`` with the attachments it references copied
    (new files, not shared rows) for ``target``, and referencing those"""
    keys = set(references.keys(text))
    for attachment in Attachment.objects.filter(key__in=keys, item=source):
        copy = Attachment(
            project=target.project,
            item=target,
            key=new_key(),
            name=attachment.name,
            size=attachment.size,
            content_type=attachment.content_type,
            uploaded_by=actor,
        )
        with attachment.file.open("rb") as file:
            attachments.store(copy.file, attachment.name, File(file))
        copy.save()
        text = references.replace(text, attachment.key, copy.key)
    return text


@attachments.cleans_up_files
@transaction.atomic
def copy_list(
    item,
    *,
    project,
    title,
    actor,
    dates=Dates.KEEP,
    days=0,
    visible=False,
    quiet=False,
):
    """A copy of the list's open work in ``project`` (the same or another):
    its description, groups in order (with their color and how long they
    keep untouched to-dos) and open to-dos in order with their
    notes, checklists, recurrence and the assignees who are members of
    ``project`` or added to it (``copy_people()``; clients who aren't are
    left out). Not completed to-dos,
    comments, events, subscribers, reactions or public links. ``dates``
    keeps, shifts by ``days`` or removes the due dates. The copy gets
    ``project``'s visibility: internal unless ``visible``. One ``created``
    event for the list, the copier subscribed to it.

    ``quiet`` (a new project from a template, specs/templates.md): the
    title as it is and no event, the copier subscribed. Nobody is added
    to a template: assignees who don't see the copy there are left out."""
    # Both projects' locks first (specs/access.md, "One lock per project");
    # moved meanwhile to another project, refused (``MovedAway``, decided
    # 2026-11-29 by the user, verification round 10)
    lock_projects(item.project_id, project.pk)
    lock_projects_of(item)
    if item.kind != Kind.LIST:
        raise ValueError("Only lists are copied")
    # Read again under the locks, as archiving takes them (verification
    # round 7, 2026-11-29: copied into a project archived meanwhile)
    locked = lock_lists(item.pk)[item.pk]
    # Trashed meanwhile, or moved to a project the copier can't open:
    # refused like creating in it (verification round 9, 2026-11-29: it
    # was copied all the same)
    if locked.status == Status.TRASHED and not is_importing():
        raise Gone
    refuse_moved_away(item, locked, actor)
    project = lock_projects(project.pk)[project.pk]
    if project.archived_at is not None:
        raise ArchivedProject
    source = item.todolist
    copy = create_item(
        project=project,
        kind=Kind.LIST,
        title=title if quiet else copy_title(title, project),
        creator=actor,
        visible=visible,
    )
    description = _copy_attachments(source.description, item, copy, actor=actor)
    TodoList.objects.create(item=copy, description=description, view=source.view)
    groups = {
        group.pk: Group.objects.create(
            todolist=copy.todolist,
            title=group.title,
            color=group.color,
            position=group.position,
            stale_after=group.stale_after,
        )
        for group in source.groups.all()
    }
    if not project.is_template:
        # Nobody is added to a template (specs/templates.md)
        added, _dropped = copy_people(item, project, visible=visible)
        for user in added:
            project_ops.add_member(project, user, actor=actor)
    staying_ids = set(
        User.objects.filter(staying(project, visible)).values_list("pk", flat=True)
    )
    now = timezone.now()
    positions = {}
    for todo_item in open_todos(item).prefetch_related("todo__assignment_set"):
        todo = todo_item.todo
        group = groups.get(todo.group_id)
        positions[group] = position = positions.get(group, 0) + 1
        new = Item(
            project=project,
            parent=copy,
            kind=Kind.TODO,
            title=todo_item.title,
            creator=actor,
            position=position,
            is_client_visible=copy.is_client_visible,
        )
        new.save()
        due_on = todo.due_on
        starts_on = todo.starts_on
        ends_on = todo.recurrence_ends_on
        anchor = todo.recurrence_anchor
        if dates == Dates.SHIFT:
            # As "Move by" (``date_todos()``): too far is refused
            delta = dt.timedelta(days=days)
            due_on = shift_date(due_on, delta)
            starts_on = shift_date(starts_on, delta)
            ends_on = shift_date(ends_on, delta)
            anchor = shift_date(anchor, delta)
        elif dates == Dates.REMOVE:
            # A start date needs a due date (start-dates.md); the series
            # counts from the first one given
            due_on = starts_on = anchor = None
        notes = _copy_attachments(todo.notes, todo_item, new, actor=actor)
        Todo.objects.create(
            item=new,
            group=group,
            notes=notes,
            due_on=due_on,
            starts_on=starts_on,
            recurrence=todo.recurrence,
            recurrence_ends_on=ends_on,
            recurrence_count=todo.recurrence_count,
            recurrence_anchor=anchor,
        )
        mentions.copied(new, mentions.titled(new.title, notes), actor=actor)
        # Who assigned them stays (decided 2026-11-29 by the user,
        # verification round 4)
        assigners = {
            a.user_id: a.assigned_by_id
            for a in todo.assignment_set.all()
            if a.user_id in staying_ids
        }
        assignees = list(assigners)
        Assignment.objects.bulk_create([
            Assignment(todo_id=new.pk, user_id=pk, assigned_by_id=by, assigned_at=now)
            for pk, by in assigners.items()
        ])
        # Assigned means subscribed (specs/subscribers.md), told by nobody:
        # one event for the copy. Deactivated people stay assigned
        # (specs/handover.md) but can't be subscribed
        for user in User.objects.filter(pk__in=assignees, is_active=True):
            subscribe(user, new, explicit=False)
    if quiet:
        subscribe(actor, copy)
    else:
        event = created(copy, actor)
        # Mentions the list's own title didn't have are told as in a new
        # list's title, to whoever sees the copy; the copied ones aren't,
        # nor what the description has (decided 2026-12-11 by the user,
        # verification round 25)
        mentions.update(
            copy,
            mentions.titled(copy.title, ""),
            actor=actor,
            event=event,
            previous=mentions.titled(locked.title, ""),
        )
    # The copied ones stored silently (decided 2026-12-13 by the user,
    # verification round 27: search found copies by the labels only)
    mentions.copied(copy, mentions.titled(copy.title, description), actor=actor)
    return copy


def move_people(item, project):
    """``people_plan()`` of moving the item into ``project``
    (``moving_people()`` of it and what's in it)"""
    return moving_people(
        Item.objects.descendants(item, include_self=True),
        project,
        visible=item.is_client_visible,
    )


def moving_people(items, project, *, visible):
    """``people_plan()`` of moving ``items`` (visible to clients or not)
    into ``project``: the assignees of their open to-dos and the people
    asked on their check-ins who see them now (as if active), like
    assignees (decided 2026-11-29, specs/merging-projects.md), added there,
    those and their subscribers dropped (people asked stay in "People
    asked", not asked while they don't see it); inactive ones added as
    inactive members. People asked who left or lost sight of it aren't
    counted: added nowhere, they stay listed, not asked (decided
    2026-11-29 by the user, verification round 9: they became members of
    the target)."""
    questions = items.filter(kind=Kind.QUESTION)
    asked = Q(pk__in=[])
    for project_id, shown in (
        questions.order_by().values_list("project", "is_client_visible").distinct()
    ):
        asked |= Q(
            pk__in=User.objects
            .filter(
                questions_asked__item__in=questions.filter(
                    project=project_id, is_client_visible=shown
                )
            )
            .filter(staying(Project.objects.get(pk=project_id), shown))
            .values("pk")
        )
    return people_plan(
        User.objects.filter(
            Q(
                assigned_todos__item__in=items.filter(
                    kind=Kind.TODO, todo__completed_at__isnull=True
                )
            )
            | asked
        ),
        User.objects.filter(subscriptions__item__in=items),
        project,
        visible,
        inactive=True,
    )


class PlanChanged(ValueError):
    """What a move to another project does to people changed between
    asking and confirming (``move_key()``, ``todos_move_key()``, compared
    under the locks): nothing moved, the form asks again (decided
    2026-11-29 by the user, verification round 10: somebody assigned
    meanwhile was added to a limited project unannounced)"""

    def __init__(self):
        super().__init__(
            gettext(
                "Who this adds or drops changed meanwhile: nothing was moved."
                " Check again."
            )
        )


def plan_key(project, added, dropped, clients=(), *, opened=False):
    """What moving into ``project`` asked about, as a short key: who's
    added and dropped, the clients who'd see it, all staff seeing it
    (``opened``); like ``MergePlan.key()``"""
    data = [
        project.pk,
        sorted(user.pk for user in added),
        sorted(user.pk for user in dropped),
        sorted(user.pk for user in clients),
        opened,
    ]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]


def move_key(item, project):
    """``plan_key()`` of moving the item to ``project`` (what
    ``across.move_notes()`` says)"""
    added, dropped = move_people(item, project)
    return plan_key(
        project,
        added,
        dropped,
        new_clients(item, project),
        opened=not item.project.is_all_access and project.is_all_access,
    )


def todos_move_key(items, project, *, visible):
    """``plan_key()`` of moving the to-dos into a list of ``project``
    (what ``assigning.move_notes()`` says)"""
    added, dropped = todos_move_people(items, project, visible=visible)
    return plan_key(
        project,
        added,
        dropped,
        opened=project.is_all_access
        and Project.objects
        .filter(is_all_access=False)
        .filter(pk__in={item.project_id for item in items} - {project.pk})
        .exists(),
    )


def new_clients(item, project):
    """The clients of ``project`` (``client_members()``: also those
    waiting to be activated) who would see the item there and don't see it
    now (no members of its project): moving asks first"""
    if not item.is_client_visible:
        return User.objects.none()
    return project.client_members().exclude(memberships__project=item.project_id)


@transaction.atomic
def move_to_project(item, *, project, actor, trace=True, trashed=False, key=None):
    """Moves a top-level list, message, folder, doc, file or check-in
    question with everything in it (a question's occurrences and answers),
    comments, reactions, events and history to the top level of
    another project. Assignees who don't see it there are added as members
    or, clients, dropped; subscribers who don't are dropped
    (``move_people()``); the item keeps its switch, its public links (and
    those of what's in it) end. Records a ``moved``
    event naming both projects, notifying nobody, and a trace in the old
    project (an event without item, for its staff; not while merging the
    project, ``trace``: the merge's event says it). Staff only
    (``can_move_to_project()``). Something in the trash moves only with
    ``trashed`` (the merge moves what's in the trash too): trashed after
    the request read it, ``Gone`` (found 2026-11-29, verification round
    9: the page moved it, the API answered 404). ``key``: what the person
    confirmed (``move_key()``), ``PlanChanged`` when it's another under
    the locks."""
    # Both projects' locks first (specs/access.md, "One lock per project");
    # moved meanwhile to another project, refused (``MovedAway``, decided
    # 2026-11-29 by the user, verification round 10)
    lock_projects(item.project_id, project.pk)
    lock_projects_of(item)
    if not can_move_to_project(actor):
        raise PermissionDenied
    # Its row locked and read again under the projects' locks before
    # what's in it is collected: a to-do, doc or file created in it at the
    # same moment waits for the lock, and is created in the new project
    # (found 2026-11-29, verification round 6: it stayed in the old one,
    # its clients seeing it); both projects read again, as archiving takes
    # their locks (verification round 7: a move into a project archived
    # meanwhile went through)
    locked = lock_lists(item.pk)[item.pk]
    if locked.status == Status.TRASHED and not trashed:
        raise Gone
    pks = list(
        Item.objects.descendants(item, include_self=True).values_list("pk", flat=True)
    )
    source_pk = locked.project_id
    projects = lock_projects(source_pk, project.pk)
    # The typing in it saved under the locks, before anybody loses access
    _save_typing(item)
    # The switch as it is now too (verification round 7: a list hidden
    # while it moved was stored visible in the new project); shown
    # meanwhile, the request didn't ask about the new project's clients
    refuse_shown(item.is_client_visible, locked.is_client_visible)
    item.parent_id, item.project = locked.parent_id, projects[source_pk]
    item.visible_to_clients = locked.visible_to_clients
    item.is_client_visible = locked.is_client_visible
    project = projects[project.pk]
    if item.kind not in MOVABLE or item.parent_id is not None:
        raise ValueError(gettext("Only what's at the top of a project moves there."))
    source = item.project
    if project.pk == source.pk:
        raise ValueError(gettext("It's in this project already."))
    if source.archived_at is not None or project.archived_at is not None:
        raise ValueError(gettext("Nothing moves into or out of an archived project."))
    if source.is_template or project.is_template:
        # Templates change slowly and take nobody (specs/templates.md)
        raise ValueError(gettext("Nothing moves into or out of a template."))
    if key is not None and move_key(item, project) != key:
        raise PlanChanged
    # Its public links (and those of what's in it) end, like trashing
    # (decided 2026-11-28, specs/public-links.md)
    end_links(item=item)
    added, dropped = (list(people) for people in move_people(item, project))
    if item.kind == Kind.QUESTION:
        from biwak.checkins import operations as checkin_ops

        # People asked who see it there and didn't are subscribed, as any
        # change giving them sight of it again (specs/checkins.md)
        seen = checkin_ops.asked_sight(project=source, question=item)
    for user in added:
        project_ops.add_member(project, user, actor=actor, inactive=True)
    if dropped:
        todos = Item.objects.filter(
            pk__in=pks,
            kind=Kind.TODO,
            todo__completed_at__isnull=True,
            todo__assignees__in=dropped,
        ).distinct()
        for todo in todos.select_related("todo", "project"):
            # The list's move, not the to-dos': no activity for stale to-dos
            # (decided 2026-12-03 by the user, verification round 14)
            unassign(todo, dropped, actor=actor, incidental=True)
        Subscription.objects.filter(item__in=pks, user__in=dropped).delete()
    # Those who don't see it there: their lantern loses it, those who see it
    # there again find it, pinged
    live.lantern_moved(pks)
    Item.objects.filter(pk__in=pks).update(project=project)
    Event.objects.filter(item__in=pks).update(project=project)
    Attachment.objects.filter(item__in=pks).update(project=project)
    item.project = project
    item.position = _next_position(
        Item.objects.filter(project=project, parent=None, kind=item.kind)
    )
    item.save(update_fields=["project", "position"])
    visibility.recompute(item)
    hide_past(pks)
    if item.kind == Kind.QUESTION:
        checkin_ops.subscribe_regaining(seen, project=project)
    from biwak.collab import live as collab

    # The open editors of docs in it check again (specs/collaboration.md)
    collab.check_access(project=source.pk)
    if trace:
        # The trace in the old project (decided 2026-11-22: hard to find
        # otherwise), for its staff: what moved stays out of clients' sight
        record(
            actor=actor,
            action=Action.MOVED,
            project=source,
            title=item.title,
            kind=item.kind,
            to_project=project.name,
            to_project_id=project.pk,
        )
    return record(
        actor=actor,
        action=Action.MOVED,
        project=project,
        item=item,
        from_project=source.name,
        from_project_id=source.pk,
        to_project=project.name,
        to_project_id=project.pk,
    )


def hide_past(pks):
    """Items arriving internal in another project take their earlier
    events out of clients' sight (decided 2026-11-28 by the user,
    verification round 2): shown there later, its clients don't get the
    old project's visible past. Arriving visible keeps it (asked first)."""
    Event.objects.filter(
        item__in=pks, item__is_client_visible=False, is_client_visible=True
    ).update(is_client_visible=False)


def todos_move_people(items, project, *, visible):
    """``people_plan()`` of moving the to-dos into a list of ``project``
    (``visible`` to clients or not): the assignees of the open ones and the
    subscribers of those coming from other projects; inactive ones added
    as inactive members"""
    foreign = [item.pk for item in items if item.project_id != project.pk]
    return people_plan(
        User.objects.filter(
            assigned_todos__item__in=foreign,
            assigned_todos__completed_at__isnull=True,
        ),
        User.objects.filter(subscriptions__item__in=foreign),
        project,
        visible,
        inactive=True,
    )


@transaction.atomic
def move_todos_to(items, *, todolist, group=None, index=None, actor, key=None):
    """``move_todos()`` into a list of any project (the selection's
    "Move…", specs/handover.md): to-dos from other projects come along
    with their comments, reactions, events and attachments, completed ones
    too. Their assignees who don't see them there are added as members or,
    clients, dropped; subscribers who don't are dropped
    (``todos_move_people()``, as ``move_to_project()``), and their public
    links end. Each to-do's
    ``moved`` event names both projects; each project they left keeps one
    line for all of them (an event without item, for its staff) pointing
    to the list. The target list's watchers are told (``move_todos()``'s
    events, decided 2026-11-28), nobody else. Into another project staff
    only (``can_move_to_project()``); ``key``: what the person confirmed
    (``todos_move_key()``), ``PlanChanged`` when it's another under the
    locks."""
    # All their projects' locks first (specs/access.md, "One lock per project")
    lock_projects(todolist.project_id, *(item.project_id for item in items))
    # Moved meanwhile to another project: refused (``MovedAway``, decided
    # 2026-11-29 by the user, verification round 10)
    lock_projects_of(todolist, *items)
    # Locked before anybody is added or dropped; the target's status and
    # project read again (``lock_lists()``; verification round 6,
    # 2026-11-29: its project was taken before), the to-dos too, and the
    # projects, as archiving takes their locks (verification round 7:
    # moved into a project archived meanwhile)
    locked = lock_lists(todolist.pk, *(item.parent_id for item in items))
    _read_again(items, locked, todolist.pk)
    _refuse_target_shown(items, todolist, locked, actor=actor)
    _refuse_target_moved(todolist, locked)
    todolist = locked[todolist.pk]
    foreign = [item for item in items if item.project_id != todolist.project_id]
    if not foreign:
        return move_todos(
            items, todolist=todolist, group=group, index=index, actor=actor
        )
    projects = lock_projects(todolist.project_id, *(i.project_id for i in foreign))
    project = todolist.project = projects[todolist.project_id]
    # Refused here too, not only by the callers, like ``move_to_project()``
    # (found 2026-11-29, verification)
    if not can_move_to_project(actor):
        raise PermissionDenied
    sources = {item.project_id: projects[item.project_id] for item in foreign}
    counts = Counter(item.project_id for item in foreign)
    if project.archived_at is not None or any(
        source.archived_at is not None for source in sources.values()
    ):
        raise ValueError(gettext("Nothing moves into or out of an archived project."))
    if project.is_template or any(s.is_template for s in sources.values()):
        raise ValueError(gettext("Nothing moves into or out of a template."))
    # Before anybody is added or dropped
    refuse_closed(todolist)
    if (
        key is not None
        and todos_move_key(items, project, visible=todolist.is_client_visible) != key
    ):
        raise PlanChanged
    added, dropped = (
        list(people)
        for people in todos_move_people(
            items, project, visible=todolist.is_client_visible
        )
    )
    for user in added:
        project_ops.add_member(project, user, actor=actor, inactive=True)
    pks = [item.pk for item in foreign]
    # Their public links end, as with move_to_project()
    for item in foreign:
        end_links(item=item)
    if dropped:
        todos = Item.objects.filter(
            pk__in=pks,
            todo__completed_at__isnull=True,
            todo__assignees__in=dropped,
        ).distinct()
        for todo in todos.select_related("todo", "project"):
            unassign(todo, dropped, actor=actor)
        Subscription.objects.filter(item__in=pks, user__in=dropped).delete()
    # Those who don't see it there: their lantern loses it, those who see it
    # there again find it, pinged
    live.lantern_moved(pks)
    Item.objects.filter(pk__in=pks).update(project=project)
    Event.objects.filter(item__in=pks).update(project=project)
    Attachment.objects.filter(item__in=pks).update(project=project)
    came_from = {item.pk: sources[item.project_id] for item in foreign}
    # As stored now, which ``move_todos()`` reads again
    for item in foreign:
        item.project_id = project.pk
    move_todos(
        items,
        todolist=todolist,
        group=group,
        index=index,
        actor=actor,
        _from=came_from,
    )
    hide_past(pks)
    # One line for all in each project they left (decided 2026-11-22)
    for source_id, source in sources.items():
        record(
            actor=actor,
            action=Action.MOVED,
            project=source,
            todos=counts[source_id],
            to=todolist.title,
            to_id=todolist.pk,
            to_project=project.name,
            to_project_id=project.pk,
        )
    return None


# Merging lists (specs/merging-lists.md) ------------------------------------


def can_merge_lists(user):
    """Whether the person merges lists: staff, like moving and copying
    lists (``can_move_to_project()``); clients don't"""
    return can_move_to_project(user)


def list_merge_targets(user, item):
    """The lists ``item`` can be merged into by the person: the other
    active lists of its project they see, none for a list in the trash, in
    an archived project or a template (specs/merging-lists.md). Lists of
    other projects never: the list moves there first."""
    if (
        not can_merge_lists(user)
        or item.kind != Kind.LIST
        or item.status == Status.TRASHED
        or item.project.is_quiet
    ):
        return Item.objects.none()
    return (
        Item.objects
        .visible_to(user)
        .filter(project=item.project_id, kind=Kind.LIST, parent=None)
        .filter(status=Status.ACTIVE)
        .exclude(pk=item.pk)
        .order_by(Lower("title"), "pk")
    )


@dataclass
class ListMergePlan:
    """What merging the list ``source`` into ``target`` does
    (``list_merge_plan()``): the to-dos counted (``open`` and
    ``completed`` not in the trash, ``trashed``), the ``groups``,
    ``shown`` (``visibility.shown_by_moving_into()``: what clients newly
    see, None if nothing, with the ``groups`` an internal list's merge into
    a visible one shows, decided 2026-12-02 by the user, verification
    round 13) with ``shown_ids`` (those to-dos), ``hidden``
    (a list clients see into an internal one) and ``unassigned`` (the
    clients taken off its open to-dos then)."""

    source: Item
    target: Item
    open: int
    completed: int
    groups: int
    trashed: int
    shown: dict | None
    shown_ids: list
    hidden: bool
    unassigned: list

    def key(self):
        """What the person confirmed, for comparing it under the locks
        (like ``MergePlan.key()``)"""
        data = [
            self.target.pk,
            self.open,
            self.completed,
            self.groups,
            self.trashed,
            self.source.is_client_visible,
            self.target.is_client_visible,
            self.shown["clients"] if self.shown else 0,
            self.shown_ids,
            sorted(user.pk for user in self.unassigned),
        ]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]


def list_merge_plan(source, target):
    """``ListMergePlan`` of merging the list ``source`` into ``target``"""
    todos = Item.objects.filter(parent=source, kind=Kind.TODO)
    present = list(todos.exclude(status=Status.TRASHED).select_related("todo"))
    shown = visibility.shown_by_moving_into(
        present, target.project, visible=target.is_client_visible
    )
    groups = Group.objects.filter(todolist_id=source.pk).count()
    # Its groups' titles too, into a list clients see
    shown_groups = (
        groups if target.is_client_visible and not source.is_client_visible else 0
    )
    if shown_groups and shown is None:
        shown = {
            "items": 0,
            "comments": 0,
            "clients": visibility.clients_of(target.project),
        }
    if shown is not None:
        shown["groups"] = shown_groups
    hidden = source.is_client_visible and not target.is_client_visible
    unassigned = []
    if hidden:
        # The rule of ``unassign_hidden()``: clients can't open them then
        unassigned = [
            user
            for user in User.objects
            .filter(
                assigned_todos__item__in=todos.filter(todo__completed_at__isnull=True)
            )
            .distinct()
            .order_by(Lower("full_name"), "email")
            if user.is_client
        ]
    completed = sum(1 for todo in present if todo.todo.completed_at is not None)
    return ListMergePlan(
        source=source,
        target=target,
        open=len(present) - completed,
        completed=completed,
        groups=groups,
        trashed=todos.filter(status=Status.TRASHED).count(),
        shown=shown,
        shown_ids=sorted(t.pk for t in present if not t.is_client_visible)
        if shown
        else [],
        hidden=hidden,
        unassigned=unassigned,
    )


def list_merge_refused(source, target):
    """Why the list ``source`` can't be merged into ``target`` as the
    request read them, or "" """
    if source.pk == target.pk:
        return gettext("A list can't be merged into itself.")
    if source.project_id != target.project_id:
        return gettext(
            "Only lists of the same project are merged. Move the list there first."
        )
    if source.project.is_template:
        return gettext("Nothing moves into or out of a template.")
    if not takes_todos(target):
        return gettext("No to-dos can be added to this list.")
    return ""


class ListMergeChanged(ValueError):
    """The plan under the locks isn't what the person confirmed"""

    def __init__(self, source, target):
        super().__init__(
            gettext("%(source)s or %(target)s changed meanwhile: nothing was merged.")
            % {"source": source.shown_title, "target": target.shown_title}
        )


@transaction.atomic
def merge_list(source, *, into, actor, key=None):
    """Merges the list ``source`` into the list ``into`` of the same
    project (specs/merging-lists.md): its groups are appended to the
    target's, in order; its to-dos (completed ones and those in the trash
    too) go into the target, ungrouped ones after the target's, each with
    a ``moved`` event telling nobody (``merged``); its subscribers who see
    the target subscribe to it, with their level for it; a ``merged``
    event in both lists, and the source goes to the trash, empty. The
    project's lock first, with both lists as the request read them
    (``MovedAway`` for one moved to another project meanwhile), then
    their rows: one in the trash meanwhile is ``Gone``, a target archived
    meanwhile refused, and so is a ``key`` (``ListMergePlan.key()``)
    differing from the plan now (``ListMergeChanged``). Returns the
    target."""
    if not can_merge_lists(actor):
        raise PermissionDenied
    if refused := list_merge_refused(source, into):
        raise ValueError(refused)
    lock_projects_of(source, into)
    locked = lock_lists(source.pk, into.pk)
    source, target = locked[source.pk], locked[into.pk]
    if source.status == Status.TRASHED:
        raise Gone
    refuse_closed(target)
    if key is not None and list_merge_plan(source, target).key() != key:
        raise ListMergeChanged(source, target)
    hidden = source.is_client_visible and not target.is_client_visible
    # The groups after the target's, in their order, the same rows
    last = (
        Group.objects.filter(todolist_id=target.pk).aggregate(last=Max("position"))[
            "last"
        ]
        or 0
    )
    for offset, pk in enumerate(
        Group.objects
        .filter(todolist_id=source.pk)
        .order_by("position", "pk")
        .values_list("pk", flat=True),
        start=1,
    ):
        Group.objects.filter(pk=pk).update(
            todolist_id=target.pk, position=last + offset
        )
    todos = list(
        Item.objects
        .filter(parent=source, kind=Kind.TODO)
        .select_related("todo", "project")
        .order_by("position", "pk")
    )
    pks = [todo.pk for todo in todos]
    # Those outside groups after the target's
    after = (
        Item.objects.filter(parent=target, kind=Kind.TODO, todo__group=None).aggregate(
            last=Max("position")
        )["last"]
        or 0
    )
    for offset, todo in enumerate(
        (todo for todo in todos if todo.todo.group_id is None), start=1
    ):
        todo.position = after + offset
        Item.objects.filter(pk=todo.pk).update(position=todo.position)
    Item.objects.filter(pk__in=pks).update(parent=target)
    # To-dos have the visibility of their list (no switch, nothing in them)
    Item.objects.filter(pk__in=pks).exclude(
        is_client_visible=target.is_client_visible
    ).update(is_client_visible=target.is_client_visible)
    batch = uuid.uuid4().hex
    for todo in todos:
        todo.parent = target
        todo.is_client_visible = target.is_client_visible
        group = todo.todo.group_id
        # Tells nobody (``notify.moved_in()``): the merge's event says it
        record(
            actor=actor,
            action=Action.MOVED,
            project=target.project,
            item=todo,
            to=target.title,
            to_id=target.pk,
            to_was=source.pk,
            group_id=group,
            group_was=group,
            merged=True,
            batch=batch,
        )
    # The target's watchers follow them, as to-dos moved in
    subscribe_watchers(target, [t for t in todos if t.status != Status.TRASHED])
    if hidden:
        # The merge's, not activity for stale to-dos (decided 2026-12-02 by
        # the user, verification round 13)
        unassign_hidden(pks, actor=actor, incidental=True)
    # Before the merge's subscriptions: those it makes are later than the
    # carry (``_carry_additions()``'s ``carried_at``)
    carried_at = timezone.now()
    _merge_subscribers(source, target)
    _carry_additions(source, target, pks, at=carried_at)
    names = {
        "from_list": source.title,
        "from_list_id": source.pk,
        "to_list": target.title,
        "to_list_id": target.pk,
    }
    record(
        actor=actor, action=Action.MERGED, project=source.project, item=source, **names
    )
    record(
        actor=actor, action=Action.MERGED, project=target.project, item=target, **names
    )
    for merged in LISTS_MERGED:
        merged(source, target)
    # Only the source: its followers (an imported list's "(internal)" twin,
    # which may be the target) stay (found 2026-12-02, verification round
    # 12: merging into the twin trashed everything)
    trash(source, actor=actor, followers=False)
    live.changed(target, action="reordered", actor=actor)
    return target


def _carry_additions(source, target, merged, *, at):
    """The source's to-dos added from text whose mail hasn't gone yet
    (``added_todos`` events with a notification still waiting, or none
    mailed and no older than a mail waits, ``MERGE_AFTER``) are the
    target's adding: their event moves to the target, whose watchers are
    told after the commit, those of the source told already once (decided
    2026-12-08 by the user, verification round 21: to-dos were added
    there; the trashed source's event told nobody). Also when others were
    mailed already, who aren't told again (decided 2026-12-09 by the
    user, verification round 23: those waiting for their digest, quiet
    hours or a retry were never told).
    Waiting: unsent, unread, not marked unread, of a person who gets mails
    (found 2026-12-09, verification round 22: one read in the lantern, or
    of a person without mails, was taken for waiting days later), or
    marked sent without a mail and unread (decided 2026-12-11 by the
    user, verification round 25) of someone who sees the list or the
    target now, whatever the skip's reason (decided 2026-12-13 by the
    user, verification round 28), of a person who gets mails, as their
    unread (decided 2026-12-13 by the user, verification round 29: a skip
    by unsubscribing of a person without mails waited), for
    ``WAITING_FOR`` after the adding (decided 2026-12-13 by the user,
    verification round 29: at any age). A mail
    failed and waiting for its retry isn't mailed: the adding is carried,
    the mail built again for the target (``outbox.sending.build_again()``;
    decided 2026-12-09 by the user, verification round 22: the retry was
    dropped with the trashed source, nobody was told).
    It counts only the to-dos that came with the merge (``merged``, IDs):
    those of the adding elsewhere then (``not_carried``) count only where
    they mention the reader (``mails.added_count()``), one moved into the
    target before told its watchers "moved in" already (decided 2026-12-10
    by the user, verification round 24). ``at``: when the merge began,
    before it subscribed the source's watchers to the target
    (``carried_at``): watching the target since doesn't count as watching
    it before the carry (decided 2026-12-11 by the user, verification
    round 26)."""
    from biwak.accounts.models import MailDelivery
    from biwak.activity.mails import (
        MAILABLE,
        MERGE_AFTER,
        SKIPPED_UNREAD,
        WAITING_FOR,
    )
    from biwak.activity.models import Notification
    from biwak.outbox.sending import build_again

    now = timezone.now()
    recent = now - MERGE_AFTER
    gets_mails = Q(
        ~Q(user__mail_delivery=MailDelivery.NONE), user__mail_undeliverable_at=None
    )
    # Skipped and unread (``Notification.skipped`` says no why: the list
    # hidden or trashed for now, unsubscribing, a bounce): waiting for
    # whoever sees the list now, or the target, where it comes back with
    # the to-dos, not for one who left the project (decided 2026-12-13 by
    # the user, verification round 28)
    skipped = User.objects.filter(
        is_active=True,
        pk__in=Notification.objects.filter(
            gets_mails,
            **SKIPPED_UNREAD,
            event__item=source,
            event__action=Action.ADDED_TODOS,
            event__created_at__gte=now - WAITING_FOR,
        ).values("user"),
    )
    seeing = [
        user.pk
        for user in skipped
        if Item.objects.visible_to(user).filter(pk__in=[source.pk, target.pk]).exists()
    ]
    # Locked: ``notify.forget_mentions()`` of a to-do of it in another
    # project (whose lock this doesn't hold) changes its ``data`` too (the
    # risks of verification round 24: written back as read before)
    for event in (
        Event.objects
        .select_for_update(of=("self",))
        .filter(item=source, action=Action.ADDED_TODOS)
        .order_by("pk")
    ):
        notifications = Notification.objects.filter(event=event)
        retrying = notifications.filter(
            sent_at__isnull=False,
            skipped=False,
            mail__isnull=False,
            mail__sent_at=None,
            mail__next_attempt_at__isnull=False,
        )
        mailed = (
            notifications
            .filter(sent_at__isnull=False, skipped=False)
            .exclude(pk__in=retrying.values("pk"))
            .exists()
        )
        # Or marked sent without a mail and unread, which comes back unread
        # with the to-dos (decided 2026-12-11 by the user, verification
        # round 25: it stayed with the trashed source), of someone who
        # sees the list or the target now (decided 2026-12-13 by the user,
        # verification round 28: round 27's "hidden at the merge" lost one
        # skipped while hidden and shown again before, and counted a
        # client who left)
        # Of a person who gets mails (round 22), a skipped one for
        # ``WAITING_FOR`` after the adding (decided 2026-12-13 by the user,
        # verification round 29)
        waiting = notifications.filter(
            Q(**MAILABLE)
            | Q(
                **SKIPPED_UNREAD,
                user__in=seeing if event.created_at >= now - WAITING_FOR else [],
            ),
            gets_mails,
            user__is_active=True,
        )
        # Emptied (``notify.forget_emptied()``): its notifications were
        # forgotten, not "not mailed yet" (found 2026-12-11, verification
        # round 25: restored, then merged, it told everyone)
        if (
            (mailed or event.created_at < recent or event.data.get("emptied"))
            and not waiting.exists()
            and not retrying.exists()
        ):
            continue
        build_again(
            list(retrying.values_list("pk", flat=True)),
            "Not sent: its list was merged into another, the mail is built again.",
        )
        # The lists it was carried from: their watchers before the adding
        # are told anyway (``notify.told_anyway()``)
        event.data["carried_from"] = [*event.data.get("carried_from", ()), source.pk]
        # When: watching the target before counts too (found 2026-12-11,
        # verification round 25)
        event.data["carried_at"] = at.isoformat()
        if "added" in event.data:
            event.data["not_carried"] = sorted(set(event.data["added"]) - set(merged))
        Event.objects.filter(pk=event.pk).update(item=target, data=event.data)
        transaction.on_commit(lambda pk=event.pk: _tell_carried(pk), robust=True)


def _tell_carried(event_pk):
    """The carried adding's event tells those it didn't tell yet: the
    target's watchers, not again who has its notification (read in the
    lantern, or waiting: found 2026-12-09, verification round 22, a
    reader the merge made a watcher of the target got it unread and
    mailed again). Nor those with nothing of it left (``mails.added_count()``,
    as ``notify.forget_emptied()``): nothing left, nothing is told, also
    after a restore (found 2026-12-10, verification round 24: an adding
    emptied by trashing, then merged, told the target's watchers after a
    restore). Emptied once (``emptied``, ``notify.forget_emptied()``), it
    tells nobody new, the target's watchers neither: restored or moved
    back, nobody is told again (decided 2026-12-11 by the user,
    verification round 25); carried for those still waiting only.

    After the merge's commit, under the event's lock, read then: what
    changes who is told of it (its to-dos trashed or moved,
    ``notify.forget_left()``, a mention edited out,
    ``notify.forget_mentions()``) locks it too, so it waits and forgets
    what was written, or came first and is read (found 2026-12-11,
    verification round 26: read unlocked, a trashing emptying it meanwhile
    left the target's watcher a notification, mailed after a restore). No
    project's lock: nothing else is locked meanwhile, as the events' rows
    come after the projects' and items' locks (specs/notifications.md).

    A watcher counts as ``notify.told_anyway()`` says of one watching
    since the adding: the target's before the carry, a list it was carried
    from before the adding; a watcher the merge made, watching the source
    only since the adding, isn't told (decided 2026-12-11 by the user,
    verification round 26)."""
    from biwak.activity.mails import added_count
    from biwak.activity.models import Notification
    from biwak.activity.notify import candidates, notify, told_anyway

    with transaction.atomic():
        event = (
            Event.objects
            .select_for_update(of=("self",))
            .select_related("item")
            .filter(pk=event_pk)
            .first()
        )
        if event is None or event.item is None or event.data.get("emptied"):
            return
        told = set(
            Notification.objects.filter(event=event).values_list("user", flat=True)
        )
        mentioned = set(event.data.get("mentioned", ()))
        notify(
            event_pk,
            only={
                user.pk
                for user in candidates(event).exclude(pk__in=told)
                if added_count(event, user)
                and (
                    user.pk in mentioned
                    or told_anyway(event, user.pk, event.created_at)
                )
            },
        )


def _merge_subscribers(source, target):
    """The source's subscribers who see the target subscribe to it
    (automatically: an earlier unsubscribing stays), with their level for
    the source where they have none for the target (specs/merging-lists.md,
    like a project merge's members joining with their choice)"""
    for user in User.objects.active().filter(subscriptions__item=source).order_by("pk"):
        if Item.objects.visible_to(user).filter(pk=target.pk).exists():
            subscribe(user, target, explicit=False)
    for override in LevelOverride.objects.filter(item=source).select_related("user"):
        user = override.user
        if (
            not LevelOverride.objects.filter(user=user, item=target).exists()
            and Item.objects.visible_to(user).filter(pk=target.pk).exists()
        ):
            LevelOverride.objects.create(user=user, item=target, level=override.level)


class FromTextRefused(ValueError):
    """Nothing added from the text; the message says why
    (``from_text.Plan.problem``)"""


def may_add_to(user, todolist_item):
    """Whether the person adds to-dos to the list (seeing it is the
    caller's check): an active list in a project that isn't archived"""
    return (
        can_create(user, Kind.TODO)
        and todolist_item.kind == Kind.LIST
        and takes_todos(todolist_item)
    )


def takes_todos(todolist_item):
    """Whether new and moved to-dos go into the list: an active list in a
    project that isn't archived (specs/archiving.md)"""
    return (
        todolist_item.status == Status.ACTIVE
        and todolist_item.project.archived_at is None
    )


def takes_messages(project):
    """Whether new messages go into the project: not archived
    (specs/archiving.md, decided 2026-11-29 by the user, like to-dos)"""
    return project.archived_at is None


def refuse_closed(todolist_item):
    """``ValueError`` unless the list ``takes_todos()``: archived, or in an
    archived project (a 400 in the API); ``Gone`` when it's in the trash
    (a 410, decided 2026-11-29 by the user, verification round 9: gone
    meanwhile is 410 everywhere). The import brings the source's to-dos
    wherever they are."""
    if is_importing() or takes_todos(todolist_item):
        return
    if todolist_item.status == Status.TRASHED:
        raise Gone
    raise ValueError(gettext("No to-dos can be added to this list."))


def text_plan(todolist_item, text, user):
    """``from_text.plan()`` of the text for the list and the person: new
    groups only where they may create groups (``can_change()``)"""
    from biwak.items import from_text

    return from_text.plan(
        todolist_item.todolist,
        text,
        may_add_groups=can_change(user, todolist_item),
    )


@transaction.atomic
def add_from_text(todolist, text, *, actor):
    """The to-dos of the text (``biwak/items/from_text.py``) added to the
    list (its item): headings become groups (existing ones matched,
    ``create_group()`` for the others), the to-dos are appended to their
    group in order, ticked ones completed. Created with the list's
    visibility; the adder subscribed to each as its creator; one
    ``added_todos`` event on the list, which tells its watchers and the
    people the to-dos mention (stored as ``create_todo()`` stores them),
    once each. Their
    notes link files as ``create_todo()``'s (``attachments.link()``). Returns
    the plan; ``FromTextRefused`` with its problem, nothing added
    (``Gone`` for a list trashed or moved out of sight meanwhile)."""
    if not may_add_to(actor, todolist):
        raise FromTextRefused(gettext("No to-dos can be added to this list."))
    # The switch read under the root's lock, as ``create_item()`` does: a
    # switch meanwhile waits or is seen (verification round 4, 2026-11-29);
    # its status too: trashed meanwhile, nothing is added (round 6)
    root = lock_lists(todolist.pk)[todolist.pk]
    if root.status == Status.TRASHED and not is_importing():
        # Gone, a 410 in the API (decided 2026-11-29 by the user,
        # verification round 9)
        raise Gone
    if not takes_todos(root):
        raise FromTextRefused(gettext("No to-dos can be added to this list."))
    # Moved to a project the adder can't open, or hidden from a client,
    # meanwhile: refused like ``create_todo()`` (found 2026-11-29,
    # verification round 8), ``Gone`` as there (round 9)
    refuse_moved_away(todolist, root, actor)
    visible = root.visible_to_clients and root.has_switch
    # The locked list as it is now: moved to another project meanwhile, the
    # request's was in the old one (verification round 6, 2026-11-29)
    todolist = root
    todolist.is_client_visible = visible
    plan = text_plan(todolist, text, actor)
    if plan.problem:
        raise FromTextRefused(plan.problem)
    now = timezone.now()
    added = []
    # Who the to-dos newly mention, and which mention them: told once, by
    # the list's event (decided 2026-12-07 by the user: no longer silent)
    mentioned, mentioning = set(), []
    for section in plan.sections:
        group = section.group
        if section.is_new:
            group = section.group = create_group(
                todolist=todolist.todolist, title=section.title
            )
            section.created = True
        position = _next_position(_todos_in(todolist, group))
        for todo in section.todos:
            # The title's labels were made safe for every reader by the
            # parser, before a long title was cut (``from_text._plain()``)
            item = Item(
                project=todolist.project,
                parent=todolist,
                kind=Kind.TODO,
                title=todo.title,
                creator=actor,
                position=position,
                is_client_visible=visible,
            )
            item.save()
            position += 1
            todo.id = item.pk
            notes = mentions.safe_labels(todo.notes)
            Todo.objects.create(
                item=item,
                group=group,
                # Linked like the to-do form's, references credited to the
                # adder (decided 2026-12-07 by the user, verification round
                # 19: other items' files stayed "attachment", an own
                # upload was deleted the next day)
                notes=attachments.link(item, notes, actor=actor, before=""),
                completed_at=now if todo.completed else None,
                completed_by=actor if todo.completed else None,
            )
            added.append(item)
            text = mentions.titled(item.title, notes)
            # Stored like ``create_todo()``'s, so a later edit doesn't tell
            # them again; the newly mentioned subscribed
            if mentions.mentioned_ids(text) and (
                newly := mentions.update(item, text, actor=actor)
            ):
                mentioned.update(user.pk for user in newly)
                mentioning.append(item.pk)
    # The adder follows them as their creator (``created()``); new items,
    # nobody unsubscribed yet
    Subscription.objects.bulk_create(
        [
            Subscription(user=actor, item=item)
            for item in added
            if not actor.is_integration
        ],
        ignore_conflicts=True,
    )
    # The list's watchers too, like new to-dos (decided 2026-11-28); told
    # by the one event below
    subscribe_watchers(todolist, added)
    # The one event tells the watchers and those mentioned, one
    # notification each (``mentioning``: the to-dos whose mentions it tells
    # of, ``notify.event_mentions()``)
    told = {"mentioned": sorted(mentioned), "mentioning": mentioning}
    record(
        actor=actor,
        action=Action.ADDED_TODOS,
        project=todolist.project,
        item=todolist,
        todos=len(added),
        # Which: the mails count those the reader sees now
        # (``mails.add_added_counts()``, decided 2026-12-08)
        added=[item.pk for item in added],
        **(told if mentioned else {}),
    )
    return plan


# New projects from templates (specs/templates.md) ---------------------------


def _copy_message(item, project, actor):
    message = item.message
    copy = create_item(
        project=project,
        kind=Kind.MESSAGE,
        title=item.title,
        creator=actor,
        visible=item.visible_to_clients,
    )
    content = _copy_attachments(message.content, item, copy, actor=actor)
    Message.objects.create(
        item=copy,
        content=content,
        category=message.category,
        pinned_at=copy.created_at if message.pinned_at else None,
        last_activity_at=copy.created_at,
    )
    mentions.copied(copy, mentions.titled(copy.title, content), actor=actor)
    subscribe(actor, copy)


def _copy_doc(item, project, parent, actor):
    copy = create_item(
        project=project,
        kind=Kind.DOC,
        title=item.title,
        creator=actor,
        parent=parent,
        visible=item.visible_to_clients and parent is None,
    )
    content = _copy_attachments(item.doc.content, item, copy, actor=actor)
    Doc.objects.create(item=copy, content=content, read_only=item.doc.read_only)
    DocVersion.objects.create(
        doc_id=copy.pk, title=copy.title, content=content, created_by=actor
    )
    mentions.copied(copy, mentions.titled(copy.title, content), actor=actor)
    subscribe(actor, copy)


def _copy_upload(item, project, parent, actor):
    """The newest version only, as a new file"""
    version = item.upload.versions.first()
    if version is None:
        return
    copy = create_item(
        project=project,
        kind=Kind.FILE,
        title=item.title,
        creator=actor,
        parent=parent,
        visible=item.visible_to_clients and parent is None,
    )
    upload = Upload.objects.create(
        item=copy,
        description=_copy_attachments(item.upload.description, item, copy, actor=actor),
    )
    mentions.copied(copy, mentions.titled(copy.title, upload.description), actor=actor)
    new = FileVersion(
        upload=upload,
        name=version.name,
        size=version.size,
        content_type=version.content_type,
        uploaded_by=actor,
    )
    with version.file.open("rb") as file:
        attachments.store(new.file, version.name, File(file))
    new.save()
    subscribe(actor, copy)


def _copy_files(items, project, parent, actor):
    """Folders (with what's in them), docs and files of ``items``, in
    their order"""
    for item in items:
        if item.kind == Kind.FOLDER:
            copy = create_item(
                project=project,
                kind=Kind.FOLDER,
                title=item.title,
                creator=actor,
                parent=parent,
                visible=item.visible_to_clients and parent is None,
            )
            Folder.objects.create(
                item=copy, color=item.folder.color, ordering=item.folder.ordering
            )
            # Silently, as the other copies (decided 2026-12-13 by the
            # user, verification round 28)
            mentions.copied(copy, mentions.titled(copy.title, ""), actor=actor)
            _copy_files(_template_children(item.project, item), project, copy, actor)
        elif item.kind == Kind.DOC:
            _copy_doc(item, project, parent, actor)
        elif item.kind == Kind.FILE:
            _copy_upload(item, project, parent, actor)


def _template_children(template, parent, kinds=None):
    """What's copied of a template's level: not trashed, no drafts, in
    order"""
    items = (
        Item.objects
        .filter(project=template, parent=parent, is_draft=False)
        .exclude(status=Status.TRASHED)
        .order_by("position", "pk")
    )
    if kinds is not None:
        items = items.filter(kind__in=kinds)
    return items


def template_contents(template):
    """What a new project gets of the template: its active lists and
    check-in questions, messages, folders, docs and files at the top
    level"""
    return _template_children(
        template,
        None,
        [Kind.LIST, Kind.QUESTION, Kind.MESSAGE, Kind.FOLDER, Kind.DOC, Kind.FILE],
    ).filter(Q(status=Status.ACTIVE) | ~Q(kind=Kind.LIST))


@attachments.cleans_up_files
@transaction.atomic
def copy_template(template, project, *, actor):
    """Copies the template's top level into ``project`` as it is
    (specs/templates.md): lists through ``copy_list()`` (open to-dos,
    their assignees, added as members where they wouldn't see them, dates
    as they are), check-in questions (``checkins.operations
    .copy_question()``), messages
    (title, text, category, pinned), folders with their docs and files
    (new files), and the client visibility. No comments, reactions,
    history or events: created silently, the actor subscribed to what a
    creator is. Archived lists, trashed items and drafts are left out."""
    # Both projects' locks first (specs/access.md, "One lock per project")
    lock_projects(template.pk, project.pk)
    if not template.is_template:
        raise ValueError("Only templates are copied into new projects.")
    # The docs as their editors show them (found 2026-11-29, verification)
    from biwak.files.operations import save_typing

    save_typing(project=template)
    project.files_ordering = template.files_ordering
    project.messages_order = template.messages_order
    project.save(update_fields=["files_ordering", "messages_order"])
    contents = list(template_contents(template).select_related("project"))
    for item in contents:
        if item.kind == Kind.LIST:
            copy_list(
                item,
                project=project,
                title=item.title,
                actor=actor,
                visible=item.visible_to_clients,
                quiet=True,
            )
        elif item.kind == Kind.MESSAGE:
            _copy_message(item, project, actor)
        elif item.kind == Kind.QUESTION:
            from biwak.checkins import operations as checkin_ops

            checkin_ops.copy_question(item, project, actor=actor)
    _copy_files(
        [item for item in contents if item.kind in {Kind.FOLDER, Kind.DOC, Kind.FILE}],
        project,
        None,
        actor,
    )
