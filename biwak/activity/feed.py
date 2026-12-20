"""The activity feed (specs/feed.md): the events a person can see, newest
first, merged into entries and grouped by day.

Everything starts from ``Event.objects.visible_to()``; the filters only
narrow it down. Pagination is by time with a cursor, not by offset: the
cursor of a page is the time and ID of its last event.
"""

import copy
import dataclasses
import datetime as dt
import itertools

from django.db.models import Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext, ngettext

from biwak import cursors
from biwak.accounts.models import User
from biwak.activity import mentions
from biwak.activity.models import Action, Event
from biwak.items.models import Comment, Group, Item, Kind, Message
from biwak.organizations.names import display_name
from biwak.projects.models import Project


PAGE_SIZE = 50
# Entries on a person's page (decided 2026-11-22)
PREVIEW = 5
# Consecutive events within this time of each other can be merged
MERGE_WINDOW = dt.timedelta(hours=1)


def feed_events(
    user,
    *,
    project=None,
    person=None,
    team=None,
    kind=None,
    action=None,
    visible_to_clients=False,
    since=None,
):
    """The events the person can see, newest first, narrowed down by the
    filters (all optional): the project, the actor, a team the actor is in
    (the members the person may know, specs/teams.md), the kind of item,
    the action, only items clients can see, only events from ``since`` on"""
    # An answer's link needs its occurrence (``Item.get_absolute_url()``)
    events = Event.objects.visible_to(user).select_related(
        "actor", "project", "item", "item__parent", "item__answer"
    )
    if project is not None:
        events = events.filter(project=project)
    else:
        # Archived projects and templates are out of the feeds across
        # projects (specs/templates.md)
        events = events.filter(
            project__archived_at__isnull=True, project__is_template=False
        )
    if person is not None:
        events = events.filter(actor=person)
    if team is not None:
        from biwak.teams.filtering import team_members

        events = events.filter(actor__in=team_members(user, team))
    if kind:
        events = events.filter(item__kind=kind)
    if action:
        events = events.filter(action=action)
    if visible_to_clients:
        # What clients see (``Event.objects.visible_to()``)
        events = events.filter(item__is_client_visible=True, is_client_visible=True)
    if since is not None:
        events = events.filter(created_at__gte=since)
    return events


def people_visible_to(user, project=None):
    """The people the viewer shares a project with (in ``project``, if
    given); a person's feed and the person filter only reveal these"""
    projects = Project.objects.accessible_to(user)
    if project is not None:
        projects = projects.filter(pk=project.pk)
    return User.objects.filter(memberships__project__in=projects).distinct()


def filter_people(user, project=None):
    """Whom the person filter takes (decided 2026-11-22): anybody whose
    page the viewer may open (``known_people()``); in a project, the
    people the viewer shares it with as members (``people_visible_to()``)"""
    if project is not None:
        return people_visible_to(user, project)
    from biwak.organizations.people import known_people

    return known_people(user)


def cursor_for(event, until=None):
    """``<microseconds>,<id>`` of the event, followed by ``,<id>`` of
    ``until`` (``page()``) if given"""
    cursor = cursors.encode(event.created_at, event.pk)
    if until is not None:
        cursor += f",{until}"
    return cursor


# Times a cursor may have: a local day around them stays in ``datetime``'s
# range, IDs in the database's (decided 2026-12-08, verification round 20)
EARLIEST = dt.datetime.min.replace(tzinfo=dt.UTC) + dt.timedelta(days=2)
LATEST = dt.datetime.max.replace(tzinfo=dt.UTC) - dt.timedelta(days=2)
LARGEST_ID = 2**63 - 1


def _decode(before):
    """The time and ID of a cursor and its ``until`` (None in cursors
    without it); ``ValueError`` if it isn't one. Cursors from before
    2026-12-08 have a time as ``until``: as an ID it's larger than any, so
    they count every comment above them, like those without it."""
    at, pk, *rest = before.split(",")
    if len(rest) > 1:
        raise ValueError(before)
    created_at, pk = cursors.decode(f"{at},{pk}")
    until = int(rest[0]) if rest else None
    if not EARLIEST <= created_at <= LATEST:
        raise ValueError(before)
    if any(abs(n) > LARGEST_ID for n in [pk, until or 0]):
        raise ValueError(before)
    return created_at, pk, until


def newest_id():
    """The ID of the newest event: IDs grow with every event recorded,
    whatever its time (the importer's are Basecamp's)"""
    return Event.objects.order_by("-pk").values_list("pk", flat=True).first()


def _day_range(day):
    """The start of the local day and of the next one"""
    start = timezone.make_aware(dt.datetime.combine(day, dt.time.min))
    end = timezone.make_aware(
        dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min)
    )
    return start, end


def _below(created_at, pk):
    return cursors.older("created_at", created_at, pk)


# Reads of a page at most while conversations' older comments take the
# place of its own events
READS = 4


def page(events, before=None, *, user):
    """One page of events and the cursor of the next one (or None). With
    ``before`` only older events than the cursor's.

    A conversation (``conversations()``) is complete on the page with its
    newest comment (decided 2026-12-08): the older comments of its day come
    along even from beyond the page's end, and the following pages leave
    them out. Those are the comments on items which have a comment of the
    same day above the cursor, as of ``until``, the newest event's ID when
    the first page was read, which the cursor carries along: a comment
    recorded later, at any time, doesn't take away from the next pages a
    conversation the earlier ones didn't show.

    A page has ``PAGE_SIZE`` events of its own, those which aren't older
    comments of a conversation further up, and reads on for them; a cursor
    only when a next page has events (decided 2026-12-08, verification
    round 20)."""
    base = events
    until = None
    if before:
        created_at, pk, until = _decode(before)
    if until is None:
        # Before reading the page: what's recorded in between counts as
        # not shown, which at worst shows a comment twice
        until = newest_id()
    if before:
        events = _following(base, created_at, pk, until)
    found, complete = _read(events)
    own = list(itertools.accumulate(_own(found)))
    if complete and (not own or own[-1] <= PAGE_SIZE):
        # Everything left, with the conversations' older comments
        attach(found, user)
        return found, None
    # The page ends between entries (decided 2026-11-22), after its own
    # events, looking ahead for where it can
    size = own.index(PAGE_SIZE) + 1 if own[-1] >= PAGE_SIZE else len(found)
    edge = _edge(found if complete else found[:-1], size)
    more = own[-1] > own[edge - 1]
    if not more and not complete:
        last = found[edge - 1]
        more = _following(base, last.created_at, last.pk, until).exists()
    found = found[:edge]
    cursor = cursor_for(found[-1], until) if more else None
    found += _older_comments(events, found)
    attach(found, user)
    return found, cursor


def _following(events, created_at, pk, until):
    """The events of the page after the cursor ``created_at``, ``pk``,
    ``until``: older ones, without the comments of conversations shown
    above it"""
    start, end = _day_range(timezone.localtime(created_at).date())
    shown = events.filter(
        ~_below(created_at, pk),
        action=Action.COMMENTED,
        created_at__gte=start,
        created_at__lt=end,
    )
    if until is not None:
        shown = shown.filter(pk__lte=until)
    return events.filter(_below(created_at, pk)).exclude(
        action=Action.COMMENTED,
        created_at__gte=start,
        item__in=shown.values("item_id"),
    )


def _read(events):
    """The events for a page and the look ahead (another page of its own
    events beyond its ``PAGE_SIZE``-th), newest first, and whether
    that's all of them: reading on (up to ``READS`` times) while the
    conversations' older comments leave the page fewer than ``PAGE_SIZE``
    of its own, and once more where the look ahead falls short
    (verification round 21)"""
    found = []
    for n in itertools.count(1):
        if found:
            events = events.filter(_below(found[-1].created_at, found[-1].pk))
        batch = list(events[: 2 * PAGE_SIZE + 1])
        found += batch
        if len(batch) <= 2 * PAGE_SIZE:
            return found, True
        own = sum(_own(found))
        if own >= PAGE_SIZE:
            # Beyond the page's own events another page of its own, and one
            # more to tell whether anything is left: older comments of the
            # conversations further up don't count (decided 2026-12-09,
            # verification round 22); reading them is bounded by the
            # conversations, which their pages load whole anyway
            if own > 2 * PAGE_SIZE:
                break
        elif n >= READS:
            break
    return found, False


def _own(events):
    """Per event (newest first): whether it's its own, not an older comment
    of a conversation further up (on the same item, the same day)"""
    talks = set()
    for event in events:
        if event.action == Action.COMMENTED and event.item_id is not None:
            talk = (event.item_id, local_day(event))
            yield talk not in talks
            talks.add(talk)
        else:
            yield True


def _older_comments(events, found):
    """The comments of ``events`` older than ``found`` (a page) of the
    conversations on it, those on the same items on the same days"""
    days = {}
    for event in found:
        if event.action == Action.COMMENTED and event.item_id is not None:
            days.setdefault(local_day(event), set()).add(event.item_id)
    if not days:
        return []
    same = Q()
    for day, items in days.items():
        start, end = _day_range(day)
        same |= Q(item__in=items, created_at__gte=start, created_at__lt=end)
    last = found[-1]
    return list(
        events.filter(_below(last.created_at, last.pk), same, action=Action.COMMENTED)
    )


def _people_of(event, *, taken_off=True):
    """The people an event is about: those assigned (without those taken
    off again within the creation's minute unless ``taken_off``,
    ``assigned_ids()``), those it was shared with"""
    match event.action:
        case Action.ASSIGNED if not taken_off:
            return assigned_ids(event)
        case Action.ASSIGNED | Action.UNASSIGNED:
            return event.data.get("assignees", [])
        case Action.SHARED:
            return event.data.get("people", [])
        case Action.EDITED if "people_was" in event.data:
            # Who was added to and removed from a check-in's people asked
            added, removed = _people_changed(event)
            return sorted(added | removed)
    return []


def assigned_ids(event):
    """The IDs an assignment assigned, without those taken off again within
    its creation's minute (``taken_off``, ``mark_taken_off()``):
    alone (Home, the activity filtered) it names them no more than joined
    to its creation (decided 2026-12-14 by the user, verification round
    32: "Ada assigned Bob, Dan to Asked")"""
    taken_off = set(event.data.get("taken_off", ()))
    return [pk for pk in event.data.get("assignees", ()) if pk not in taken_off]


def _people_changed(event):
    """The IDs added to and removed from a check-in's people asked"""
    now = set(event.data.get("people", []))
    was = set(event.data.get("people_was", []))
    return now - was, was - now


def _named(person, viewer):
    """The person's name as the viewer knows it, "(inactive)" after it for
    people who left (specs/handover.md)"""
    name = display_name(person, viewer)
    if not person.is_active:
        return gettext("%(name)s (inactive)") % {"name": name}
    return name


def attach(events, user, *, taken_off=False):
    """What rendering needs besides the event: the assigned people's names
    (``event.assignee_names``, also those something was shared with, and
    ``event.assignee_links``, by ID, linked to their pages where the viewer
    may open them; ``event.people_added`` and ``event.people_removed`` of
    a check-in's people asked), the target list of moves the viewer may see
    (``event.target_list``) and the project on the item, which saves a
    query per link. Assignments don't name those taken off again within
    the creation's minute (``assigned_ids()``), unless ``taken_off`` (the
    timeline, which tells the taking off too)"""
    from biwak.organizations.people import known_ids, linked_name

    ids = {pk for event in events for pk in _people_of(event)}
    people = {u.pk: u for u in User.objects.filter(pk__in=ids)} if ids else {}
    # Whom the viewer may know, per project (clients and externals: members)
    known = {}
    pages = known_ids(user) if people else set()
    for event in events:
        if event.item is not None:
            event.item.project = event.project
        if event.project_id not in known and _people_of(event):
            known[event.project_id] = {
                u.pk: _named(u, user)
                for u in event.project.people_known_to(user, people.values())
            }
        names = known.get(event.project_id, {})
        shown = _people_of(event, taken_off=taken_off)
        event.assignee_names = [names[pk] for pk in shown if pk in names]
        # By ID, for what puts several events together (specs/timeline.md)
        event.assignee_links = {
            pk: linked_name(people[pk], names[pk], pages) for pk in shown if pk in names
        }
        # "took it on" (decided 2026-12-13 by the user, UI review), "gave
        # it up" (decided 2026-12-14 by the user, verification round 32)
        event.is_self_assigned = (
            is_self_assigned(event) if taken_off else took_it_on(event)
        )
        # Everybody taken off again: the creation's line, which a mention
        # would have been on without the assignment
        event.nobody_left = (
            not taken_off
            and event.action == Action.ASSIGNED
            and bool(event.data.get("taken_off"))
            and not assigned_ids(event)
        )
        # Not news, unless it mentions the reader (Home brings it in for
        # that): out of the entries (``merge()``; decided 2026-12-16 by the
        # user, verification round 33: "Ada created Pack" under the action
        # filter, a row "Pack" with nobody in "assigned 2 to-dos")
        event.left_out = event.nobody_left and user.pk not in event.data.get(
            "mentioned", ()
        )
        event.is_self_removal = is_self_removal(event)
        if event.action == Action.EDITED and "people_was" in event.data:
            added, removed = _people_changed(event)
            event.people_added = [
                link for pk, link in event.assignee_links.items() if pk in added
            ]
            event.people_removed = [
                link for pk, link in event.assignee_links.items() if pk in removed
            ]
    add_member_names(events, user)
    add_excerpts(events)
    add_target_lists(events, user)


def is_self_assigned(event):
    """An assignment of its actor alone: "Ada took it on", not "Ada assigned
    Ada to …" (decided 2026-12-13 by the user, UI review)"""
    return (
        event.action == Action.ASSIGNED
        and event.actor_id is not None
        and event.data.get("assignees") == [event.actor_id]
    )


def took_it_on(event):
    """``is_self_assigned()`` for the feed's lines: of its actor alone once
    those taken off again within the creation's minute are left out
    (``assigned_ids()``, decided 2026-12-14 by the user, verification round
    32)"""
    return (
        event.action == Action.ASSIGNED
        and event.actor_id is not None
        and assigned_ids(event) == [event.actor_id]
    )


def is_self_removal(event):
    """A removal of its actor alone: "Ada gave up Pack", not "Ada removed
    Ada from …", as the timeline's "Ada gave this up" (decided 2026-12-14
    by the user, verification round 32)"""
    return (
        event.action == Action.UNASSIGNED
        and event.actor_id is not None
        and event.data.get("assignees") == [event.actor_id]
    )


def add_member_names(events, user):
    """``event.member_name``, ``event.member_link`` (linked where the
    viewer may open their page) and ``event.member_known`` of a project's "added" and "removed"
    events: the person's name now, "Someone" to readers who may not know
    them (decided 2026-11-29 by the user, verification round 5: externals
    saw the names of people removed from the project). By
    ``data["user"]``, like mentions; the name at the time stays in the
    data, unread."""
    from biwak.organizations.people import known_ids, linked_name
    from biwak.projects.models import known_ids_for

    members = [e for e in events if e.action in {Action.ADDED, Action.REMOVED}]
    ids = {e.data.get("user") for e in members} - {None}
    people = {u.pk: u for u in User.objects.filter(pk__in=ids)} if ids else {}
    pages = known_ids(user) if people else set()
    for event in members:
        person = people.get(event.data.get("user"))
        known = known_ids_for(user, event) if person is not None else set()
        event.member_known = person is not None and (
            known is None or person.pk in known
        )
        if event.member_known:
            event.member_name = _named(person, user)
            event.member_link = linked_name(person, event.member_name, pages)
        else:
            event.member_name = event.member_link = gettext("Someone")


EXCERPT_CHARS = 200


def add_excerpts(events):
    """``event.excerpt`` (specs/glance.md): the text as it is now, for
    events of comments (the comment's) and for every other event of a
    message (the message's: created, edited, archived and so on; decided
    2026-11-20; not reactions, which would repeat it under every one: decided
    2026-12-13 by the user, UI review), two queries at most for all events;
    empty if the comment is gone, "Deleted comment" once deleted (decided
    2026-12-02, verification round 12; pushes show it too). The events
    are the viewer's, so the items are
    visible to them."""
    from biwak.templatetags.biwak import excerpt

    comment_ids = {
        event.data.get("comment")
        for event in events
        if event.action == Action.COMMENTED and event.item is not None
    } - {None}
    comments = {c.pk: c for c in Comment.objects.filter(pk__in=comment_ids)}
    message_ids = {event.item_id for event in events if _is_message_text(event)}
    messages = {m.pk: m.content for m in Message.objects.filter(pk__in=message_ids)}
    for event in events:
        text = ""
        if event.action == Action.COMMENTED and event.item is not None:
            comment = comments.get(event.data.get("comment"))
            # Only a comment of the event's own item
            if comment is not None and comment.item_id == event.item_id:
                if comment.deleted_at is not None:
                    event.excerpt = gettext("Deleted comment")
                    continue
                text = comment.content
        elif _is_message_text(event):
            text = messages.get(event.item_id, "")
        event.excerpt = excerpt(text, EXCERPT_CHARS, event.item) if text else ""


def add_target_lists(events, user):
    """``event.target_list``: the name of the list a to-do moved to, or ""
    if the viewer may not see it (specs/feed.md). Checked now, not when the
    event was recorded, in one query for all events. Clients see the list's
    current title if it is visible to them, and nothing for events without
    the list's ID (recorded before it was stored); the own organization
    staff fall back to the title at the time for lists they can't find any
    more, externals (who may not see that project) don't. Not for a list
    in a project the viewer can't open (a limited one; found 2026-11-28,
    verification round 2). The title is the stored one (the API's);
    ``event.target_list_shown`` as the viewer reads it (``shown_titles()``)."""
    moves = [e for e in events if e.action == Action.MOVED and e.data.get("to")]
    ids = {e.data.get("to_id") for e in moves} - {None}
    found = {
        item.pk: item
        for item in Item.objects
        .visible_to(user)
        .filter(pk__in=ids, kind=Kind.LIST)
        .select_related("project")
    }
    lists = {pk: item.title for pk, item in found.items()}
    shown = shown_titles(found.values(), user)
    old_titles = None  # Whether the viewer gets them, asked once if needed
    closed = None  # The lists in projects the viewer can't open, likewise
    for event in moves:
        title = lists.get(event.data.get("to_id"))
        if title is None:
            if old_titles is None:
                old_titles = user.sees_all_access
            if old_titles and closed is None:
                closed = set(
                    Item.objects
                    .filter(pk__in=ids - set(lists))
                    .exclude(project__in=Project.objects.accessible_to(user))
                    .values_list("pk", flat=True)
                )
            if old_titles and event.data.get("to_id") not in closed:
                title = event.data["to"]
        event.target_list = title or ""
        # The title at the time with its labels, without its list
        event.target_list_shown = shown.get(event.data.get("to_id")) or (
            mentions.plain(title, markdown=False) if title else ""
        )
    for event in events:
        if not hasattr(event, "target_list"):
            event.target_list = event.target_list_shown = ""
    add_target_groups(events, user)
    add_projects(events, user)
    add_merged_lists(events, user)


def add_merged_lists(events, user):
    """``event.source_list`` and ``event.target_list_name`` of a list
    merged into another (specs/merging-lists.md): their current titles,
    each only if the viewer sees the list now (the source in the trash
    too), else "". One query for all events. The titles are the stored
    ones (the API's); ``event.source_list_shown`` and
    ``event.target_list_name_shown`` as the viewer reads them
    (``shown_titles()``)."""
    merges = [e for e in events if e.action == Action.MERGED and "to_list_id" in e.data]
    ids = {e.data.get(key) for e in merges for key in ("from_list_id", "to_list_id")}
    ids -= {None}
    found = (
        list(
            Item.objects
            .visible_to(user, with_trashed=True)
            .filter(pk__in=ids, kind=Kind.LIST)
            .select_related("project")
        )
        if ids
        else []
    )
    titles = {item.pk: item.title for item in found}
    shown = shown_titles(found, user)
    for event in events:
        source, target = event.data.get("from_list_id"), event.data.get("to_list_id")
        event.source_list = titles.get(source, "")
        event.target_list_name = titles.get(target, "")
        event.source_list_shown = shown.get(source, "")
        event.target_list_name_shown = shown.get(target, "")


def shown_titles(items, user):
    """``{ID: title}`` of the lists as ``user`` reads them
    (``Item.shown_title``: mentions with the current name for those who may
    know the person, else the label; found 2026-12-11, verification round
    26: the moves' and merges' lines showed the stored labels). A query or
    two per title with a mention."""
    with mentions.reading_as(user):
        return {item.pk: item.shown_title for item in items}


def add_target_groups(events, user):
    """``event.target_group`` of a move between the groups of a list (a
    board column): the group's title at the time if the viewer sees its
    list now, ``None`` if not (a to-do moved in from a project they can't
    open or a list they don't see: "another group"; found 2026-11-28,
    verification round 2), "" for out of its group. The list is the group's
    (``group_id``, or the one it came from, ``group_was``); a group deleted
    since, or a move recorded before the IDs, counts as not seen.
    ``event.group_list_seen`` says whether the list was found."""
    moves = [e for e in events if e.action == Action.MOVED and "group" in e.data]
    if not moves:
        return

    def group_of(event):
        return event.data.get("group_id") or event.data.get("group_was")

    ids = {group_of(e) for e in moves} - {None}
    seen = set(
        Group.objects.filter(
            pk__in=ids, todolist__item__in=Item.objects.visible_to(user)
        ).values_list("pk", flat=True)
    )
    for event in moves:
        event.group_list_seen = group_of(event) in seen
        title = event.data["group"]
        event.target_group = title if event.group_list_seen or not title else None


def add_projects(events, user):
    """``event.source_project`` and ``event.target_project``: the names of
    the projects an item moved from and to (specs/lists-across-projects.md),
    or a project was merged from and into (specs/merging-projects.md),
    each only if the viewer may open it now, else "". Checked now, in one
    query for all events, with the project's current name. The same for
    ``event.template_name``, the template a project was created from
    (specs/templates.md)."""
    moves = [
        e
        for e in events
        if e.action in {Action.MOVED, Action.MERGED} and "to_project" in e.data
    ]
    ids = {
        e.data.get(key) for e in moves for key in ("from_project_id", "to_project_id")
    }
    ids |= {e.data.get("template_id") for e in events}
    ids -= {None}
    names = (
        dict(
            Project.objects
            .accessible_to(user)
            .filter(pk__in=ids)
            .values_list("pk", "name")
        )
        if ids
        else {}
    )
    for event in events:
        event.source_project = names.get(event.data.get("from_project_id"), "")
        event.target_project = names.get(event.data.get("to_project_id"), "")
        event.template_name = names.get(event.data.get("template_id"), "")


def _is_message_text(event):
    return (
        event.item is not None
        and event.item.kind == Kind.MESSAGE
        and event.action != Action.REACTED
    )


# What a merged entry counts besides items: a project's members ("added 2
# people"), projects merged into this one
PERSON = "person"
PROJECT = "project"


def _noun(kind, count):
    if kind == PERSON:
        return ngettext("%(count)d person", "%(count)d people", count)
    if kind == PROJECT:
        return ngettext("%(count)d project", "%(count)d projects", count)
    if kind == Kind.TODO:
        return ngettext("%(count)d to-do", "%(count)d to-dos", count)
    if kind == Kind.LIST:
        return ngettext("%(count)d list", "%(count)d lists", count)
    if kind == Kind.MESSAGE:
        return ngettext("%(count)d message", "%(count)d messages", count)
    if kind == Kind.FOLDER:
        return ngettext("%(count)d folder", "%(count)d folders", count)
    if kind == Kind.DOC:
        return ngettext("%(count)d doc", "%(count)d docs", count)
    if kind == Kind.QUESTION:
        return ngettext("%(count)d check-in", "%(count)d check-ins", count)
    if kind == Kind.ANSWER:
        return ngettext("%(count)d answer", "%(count)d answers", count)
    return ngettext("%(count)d item", "%(count)d items", count)


@dataclasses.dataclass
class Entry:
    """One or more events by the same person doing the same in the same
    list or project, newest first"""

    events: list

    @property
    def is_conversation(self):
        return False

    @property
    def latest(self):
        return self.events[0]

    @property
    def rows(self):
        """One event per item, newest first, saying the item's final state
        (``final_state()``): a to-do moved twice is one row with where it
        went in the end (decided 2026-12-14 by the user)"""
        by_item = {}
        for event in self.events:
            by_item.setdefault(_row_key(event), []).append(event)
        rows = (final_state(events) for events in by_item.values())
        return [row for row in rows if row is not None]

    @property
    def count(self):
        """How many items, not events: a bulk move's to-dos each"""
        return sum(_row_count(row) for row in self.rows)

    @property
    def is_merged(self):
        return len(self.rows) > 1

    @property
    def what(self):
        """ "5 to-dos" for merged entries, "2 people" added or removed"""
        kinds = {_row_kind(e) for e in self.events}
        kind = kinds.pop() if len(kinds) == 1 else None
        return _noun(kind, self.count) % {"count": self.count}

    @property
    def took_on(self):
        """Assignments of their actor alone: "Ada took on 4 to-dos" """
        return all(took_it_on(row) for row in self.rows)

    @property
    def gave_up(self):
        """Removals of their actor alone: "Ada gave up 4 to-dos" """
        return all(is_self_removal(row) for row in self.rows)

    @property
    def contents(self):
        """What a person reacted with, oldest first, each once"""
        return list(
            dict.fromkeys(
                e.data.get("content", "")
                for e in reversed(self.events)
                if e.action == Action.REACTED
            )
        )

    @property
    def where(self):
        """The list or project the events happened in"""
        key = container(self.latest)
        return key[2]


class Conversation(Entry):
    """Comments on one item by anyone, newest first (``merge()``); the page
    shows them oldest first, as they were said"""

    @property
    def is_conversation(self):
        return True

    @property
    def count(self):
        return len(self.events)

    @property
    def item(self):
        return self.latest.item

    @property
    def comments(self):
        return self.events[::-1]

    def faces(self, viewer=None):
        """The mark's faces, front first: who took part besides the
        ``viewer``, each once, in the order they first commented, then the
        viewer if they commented too (decided 2026-12-14 by the user: the
        viewer's own face in front told them nothing, but they took part,
        so behind the others); the viewer alone if nobody else did. The
        comments are those the viewer may see, so nobody whose comments
        they may not see shows. Without a viewer (rendered outside a
        request) in the order they first commented; comments without an
        actor ("Biwak") have no face."""
        people = list(
            dict.fromkeys(e.actor for e in self.comments if e.actor is not None)
        )
        others = [p for p in people if viewer is None or p.pk != viewer.pk]
        return others + [p for p in people if p not in others]


def _row_key(event):
    """What a merged entry's row is about: the item, a project's member, a
    move to another project (to-dos, or an item: the trace in the one they
    left) or a project merged into this one each a row of its own, the
    project itself (its settings, archiving it and so on); a list merged
    into another, each pair of lists (two lists merged into the same one
    within the hour both, found 2026-12-14, verification round 31; the
    event in each list once the source is restored one, decided
    2026-12-14 by the user, verification round 32)"""
    if event.action == Action.MERGED and event.item_id is not None:
        pair = (event.data.get("from_list_id"), event.data.get("to_list_id"))
        return ("merge", *pair) if None not in pair else ("merge", event.pk)
    if event.item_id is not None:
        return ("item", event.item_id)
    if event.action in {Action.ADDED, Action.REMOVED} and event.data.get("user"):
        return ("member", event.data["user"])
    if event.action in {Action.ADDED, Action.REMOVED, Action.MOVED, Action.MERGED}:
        return ("event", event.pk)
    return ("project", event.project_id)


def _row_kind(event):
    """What a row counts as: its item's kind; for events without an item a
    project's member, the to-dos of a move to another project (one line
    for all in the project they left), the kind of the item it moved"""
    if event.item is not None:
        return event.item.kind
    if event.action in {Action.ADDED, Action.REMOVED}:
        return PERSON
    if event.action == Action.MOVED:
        return Kind.TODO if event.data.get("todos") else event.data.get("kind")
    if event.action == Action.MERGED:
        return PROJECT
    return None


def _row_count(row):
    """How many a row counts: a move's line for all to-dos it moved to
    another project all of them, every other row one"""
    if row.item is None and row.action == Action.MOVED:
        return row.data.get("todos") or 1
    return 1


# Where the people of the events are (``_people_of()``)
PEOPLE_KEYS = {
    Action.ASSIGNED: "assignees",
    Action.UNASSIGNED: "assignees",
    Action.SHARED: "people",
}


def final_state(events):
    """One event saying what the ``events`` (of one item in one entry,
    newest first) did together (decided 2026-12-14 by the user): the newest,
    a move's target the last one's and its source project the first move
    to another project's, also one ``moved_back()`` hid (``run_span``),
    none for moves back into the project they started from (a move within
    it), also across runs (found 2026-12-16 in verification round 33);
    assignments, removals and shares naming everybody once, oldest first;
    a check-in's people asked from before the first change to after the
    last; to-dos added summed up. A copy where it differs from the newest,
    with what ``attach()`` added for the viewer, so it says nothing the
    events wouldn't. None for a list, message, doc … back in its project
    across runs: a round trip (decided 2026-12-17 by the user, verification
    round 34)."""
    latest = events[0]
    if len(events) == 1 and not getattr(latest, "run_span", None):
        return latest
    oldest = events[-1]
    row = copy.copy(latest)
    row.data = dict(latest.data)
    if key := PEOPLE_KEYS.get(latest.action):
        row.data[key] = list(
            dict.fromkeys(
                pk
                for event in reversed(events)
                for pk in (
                    assigned_ids(event)
                    if event.action == Action.ASSIGNED
                    else event.data.get(key, ())
                )
            )
        )
        # Those taken off again are out of it already (``assigned_ids()``)
        row.data.pop("taken_off", None)
        row.nobody_left = latest.action == Action.ASSIGNED and not row.data[key]
        row.assignee_links = {}
        for event in reversed(events):
            row.assignee_links |= getattr(event, "assignee_links", {})
        row.assignee_names = list(row.assignee_links.values())
        row.is_self_assigned = took_it_on(row)
        row.is_self_removal = is_self_removal(row)
    elif latest.action == Action.MOVED and (
        spans := [e.run_span for e in reversed(events) if getattr(e, "run_span", None)]
    ):
        # Runs to another project one after another (found 2026-12-16 in
        # verification round 33: two runs, another person's move between
        # them left out, read "from Website to Website"): from where the
        # first began to where the last ended
        start, first = spans[0][0], spans[0][2]
        if start == spans[-1][1] and not {"to_id", "group"} & latest.data.keys():
            # A list, message, doc … back in its project: a round trip,
            # left out (decided 2026-12-17 by the user, verification round
            # 34: "Ada moved Plans", naming nowhere)
            return None
        if start == spans[-1][1]:
            # Back in the project it started in: the move within it
            # (decided 2026-12-14 by the user, verification round 32:
            # "from Website to Website")
            for key in (
                "from_project",
                "from_project_id",
                "to_project",
                "to_project_id",
            ):
                row.data.pop(key, None)
            row.source_project = row.target_project = ""
        else:
            # From the first move to another project, also one
            # ``moved_back()`` hid, the target the last move's (decided
            # 2026-12-14 by the user, verification round 31: "moved Open
            # point from Website", the column it went on into lost)
            row.source_project = getattr(first, "source_project", "")
            row.data["from_project_id"] = start
    elif latest.action == Action.EDITED:
        if all("people_was" in event.data for event in events):
            row.data["people_was"] = oldest.data["people_was"]
            links = {}
            for event in reversed(events):
                links |= getattr(event, "assignee_links", {})
            added, removed = _people_changed(row)
            row.people_added = [link for pk, link in links.items() if pk in added]
            row.people_removed = [link for pk, link in links.items() if pk in removed]
        else:
            # Edits of more than the people asked: "edited Daily check-in"
            row.data.pop("people_was", None)
    elif latest.action == Action.ADDED_TODOS:
        row.data["todos"] = sum(event.data.get("todos") or 0 for event in events)
    return row


def container(event):
    """What counts as "the same list or project": a to-do's list, otherwise
    the project; as (kind, id, name)"""
    item = event.item
    if item is not None and item.parent_id is not None:
        return (
            "item",
            item.parent_id,
            mentions.plain(item.parent.title, item.parent, markdown=False),
        )
    return ("project", event.project_id, event.project.name)


def local_day(event):
    return timezone.localtime(event.created_at).date()


def same_place(last, event):
    """Reactions merge per item ("Ada reacted to Order the tent: 👍 🎉",
    specs/reactions.md), the rest per list or project"""
    if last.action == Action.REACTED:
        return last.item_id == event.item_id
    if (last.item_id is None) != (event.item_id is None):
        # A project's events don't merge with its items' ("created Website
        # from the template …" and "created Launch", specs/templates.md)
        return False
    return container(last)[:2] == container(event)[:2]


def conversations(events):
    """Events newest first, with the comments on one item on the same day
    (decided 2026-12-08: not only those within an hour of each other)
    gathered into one ``Conversation`` at the place of the newest; other
    events in between don't break it up. Comments with no one to talk to
    stay events. Entries and events, newest first."""
    open_ones = {}  # (item ID, day) -> the entry of the comments on it
    result = []
    for event in events:
        if event.action == Action.COMMENTED and event.item_id is not None:
            key = (event.item_id, local_day(event))
            if key in open_ones:
                open_ones[key].events.append(event)
                continue
            entry = open_ones[key] = Conversation([event])
            result.append(entry)
        else:
            result.append(event)
    return [
        e.events[0] if isinstance(e, Conversation) and e.count == 1 else e
        for e in result
    ]


def _together(older, newer):
    """Within the merge window and on the same day"""
    return (
        local_day(older) == local_day(newer)
        and newer.created_at - older.created_at <= MERGE_WINDOW
    )


# Toggles and moves of an item a later one may cancel (``merge()``)
NET_CHANGES = {
    Action.COMPLETED,
    Action.MARKED_OBSOLETE,
    Action.REOPENED,
    Action.MOVED,
    Action.VISIBILITY_CHANGED,
    Action.TRASHED,
    Action.RESTORED,
}


def _edge(events, size):
    """Where a page of ``events`` (newest first) ends: after ``size``
    events or later, where no entry of ``merge()`` and nothing cancelling
    out would be split; ``len(events)`` if there's no such place.
    Conversations don't count: ``page()`` completes them. What may cancel
    out links a person's toggles and moves of an item each within the
    hour of the one before, through those the viewer doesn't get
    (``_others()``): a client's moves through an internal list and back
    stay on one page, as staff's (found 2026-12-14, verification round 32:
    "moved … to Shared" on one page, "to Plans" on the next)."""
    position = {event.pk: n for n, event in enumerate(events)}
    reach = list(range(len(events)))  # the furthest partner of each event

    def link(a, b):
        a, b = sorted((position[a.pk], position[b.pk]))
        reach[a] = max(reach[a], b)

    others = _others(events)
    for entry in merge(events, others=others):
        if entry.is_conversation:
            continue
        for newer, older in itertools.pairwise(entry.events):
            link(newer, older)
    for assigned, created in _created_with(events)[0].items():
        link(assigned, created)
    changes = sorted(
        [
            *((e, False) for e in events if e.action in NET_CHANGES and e.item_id),
            *((e, True) for e in others),
        ],
        key=lambda pair: (pair[0].created_at, pair[0].pk),
    )
    # Item ID and actor -> the last event of what may cancel, and the last
    # of those on the page (None after a gap)
    last, shown = {}, {}
    for event, unseen in changes:
        key = (event.item_id, event.actor_id)
        if key not in last or not _together(last[key], event):
            shown[key] = None
        if not unseen:
            if shown[key] is not None:
                link(shown[key], event)
            shown[key] = event
        last[key] = event
    furthest = -1
    for n, partner in enumerate(reach):
        furthest = max(furthest, partner)
        if n + 1 >= size and furthest <= n:
            return n + 1
    return len(events)


def _others(events):
    """The toggles and moves of the items of ``events`` which aren't in
    ``events``, from an hour before the first of them to an hour after the
    last, and on along a run reaching beyond that (``_run_reach()``):
    another person's (a person's feed leaves out the others') still breaks
    up what cancels out, so a person's feed shows that person's events as
    the whole feed does; the same person's are part of their run
    (``timeline._runs()``), those out of clients' sight (found 2026-12-14,
    verification round 31: a client saw a move staff saw cancelled out),
    also where the run through them began more than an hour before (found
    2026-12-16 in verification round 33: read a fixed hour back), and
    those the filters leave out, also after the page's newest (decided
    2026-12-16 by the user, verification round 33: under the action
    filter a completion reopened within the hour showed). One query: the
    items' toggles and moves of the changes' days (a run doesn't cross
    midnight, ``_beyond()``), the runs followed in memory (the project
    page's queries growing with a chain's steps, a risk of verification
    round 33)."""
    changes = [e for e in events if e.action in NET_CHANGES and e.item_id]
    if not changes:
        return []
    known = {e.pk for e in changes}
    low = min(e.created_at for e in changes) - MERGE_WINDOW
    high = max(e.created_at for e in changes) + MERGE_WINDOW
    midnight = {"hour": 0, "minute": 0, "second": 0, "microsecond": 0}
    start = timezone.localtime(low).replace(**midnight)
    end = timezone.localtime(high).replace(**midnight) + dt.timedelta(days=1)
    pool = _changes_between(
        [(item_id, start, end) for item_id in {e.item_id for e in changes}], known
    )
    # As far as each item's runs may reach
    read = dict.fromkeys({e.item_id for e in changes}, (low, high))

    def within(event):
        start, end = read[event.item_id]
        return start <= event.created_at <= end

    found = [e for e in pool if within(e)]
    while True:
        wider = False
        for item_id, (start, end) in _run_reach(changes, found).items():
            first, last = read[item_id]
            if start < first or end > last:
                read[item_id] = (min(start, first), max(end, last))
                wider = True
        if not wider:
            return found
        more = [e for e in pool if within(e)]
        if len(more) == len(found):
            return found
        found = more


def _changes_between(ranges, known):
    """The toggles and moves of items in their ``ranges`` (``[(item ID,
    start, end)]``), not ``known`` (IDs)"""
    within = Q()
    for item_id, start, end in ranges:
        within |= Q(item=item_id, created_at__range=(start, end))
    return list(
        Event.objects
        .filter(within, action__in=NET_CHANGES)
        .exclude(pk__in=known)
        .only(
            "pk",
            "item_id",
            "actor_id",
            "action",
            "created_at",
            "data",
            "is_client_visible",
        )
    )


def _net_group(event):
    """What an event may cancel out with: the moves, or a group of
    ``timeline.NET_TOGGLES``"""
    from biwak.activity.timeline import NET_TOGGLES

    if event.action == Action.MOVED:
        return "moved"
    return next(
        (
            group
            for group, (actions, _s) in NET_TOGGLES.items()
            if event.action in actions
        ),
        None,
    )


def _time(event):
    return (event.created_at, event.pk)


def _beyond(event, sign):
    """An hour before (``sign`` -1) or after (1) the event, not beyond its
    local day (``_together()``); an hour of real time, also the night the
    clocks change (decided 2026-12-17 by the user, verification round 34)"""
    day = timezone.localtime(event.created_at).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if sign < 0:
        return max(event.created_at - MERGE_WINDOW, day)
    return min(event.created_at + MERGE_WINDOW, day + dt.timedelta(days=1))


def _run_reach(changes, found):
    """``{item ID: (start, end)}``: how far an item's runs with one of
    ``changes`` may reach beyond the toggles and moves known (``changes``
    and ``found``): ``_beyond()`` the oldest and the newest known where
    their runs (the same person's, each within ``_together()`` of the one
    before) have one of ``changes``, else the oldest's and newest's time;
    only the moves ``timeline._move_kind()`` takes"""
    from biwak.activity.timeline import _move_kind, who

    sequences = {}
    for event in sorted([*changes, *found], key=_time):
        if event.action == Action.MOVED and _move_kind(event) is None:
            # Left out of the runs as the timeline leaves them out (folder
            # moves, decided 2026-12-17 by the user, verification round 34)
            continue
        sequences.setdefault((event.item_id, _net_group(event)), []).append(event)
    ids = {e.pk for e in changes}

    def run_has_change(sequence):
        """Whether the run of the sequence's first event has a change"""
        n = 0
        while True:
            if sequence[n].pk in ids:
                return True
            if not (
                n + 1 < len(sequence)
                and who(sequence[n + 1]) == who(sequence[n])
                and _together(*sorted(sequence[n : n + 2], key=_time))
            ):
                return False
            n += 1

    reach = {}
    for (item_id, _group), sequence in sequences.items():
        oldest, newest = sequence[0], sequence[-1]
        start = _beyond(oldest, -1) if run_has_change(sequence) else oldest.created_at
        end = (
            _beyond(newest, 1) if run_has_change(sequence[::-1]) else newest.created_at
        )
        if item_id in reach:
            start, end = min(start, reach[item_id][0]), max(end, reach[item_id][1])
        reach[item_id] = (start, end)
    return reach


# An assignment this close after its creation was made with it
WITH_CREATION = dt.timedelta(minutes=1)


def _is_trace(event):
    """The line a project keeps for the to-dos moved out of it to another
    project (``items.operations.move_todos_to()``), or for a list, message,
    doc … (``move_to_project()``, its ``kind``)"""
    return (
        event.item_id is None
        and event.action == Action.MOVED
        and bool(event.data.get("todos") or event.data.get("kind"))
    )


def _of_trace(trace, move):
    """Whether the move of an item (``kind`` loaded) may be one of the
    trace's: its actor's, between the same projects, into the same list
    (to-dos) or of the same kind (an item at the top)"""
    data = move.data
    return (
        trace.actor_id == move.actor_id
        and trace.project_id == data.get("from_project_id")
        and trace.data.get("to_project_id") == data.get("to_project_id")
        and (
            trace.data.get("to_id") == data.get("to_id")
            if trace.data.get("todos")
            else "to_id" not in data and move.item.kind == trace.data.get("kind")
        )
    )


def _filled(moves):
    """The IDs of the ``moves`` of lists, messages, docs … to another project
    and back (hidden as a round trip) something was moved into between the
    first and the last of an item's: shown after all, as each move (decided
    2026-12-17 by the user, verification round 34: "moved Open point from
    Website to Shop" left standing alone, untrue). A query, only where
    there are such moves."""
    trips = {}
    for move in moves:
        if (
            move.action == Action.MOVED
            and "from_project_id" in move.data
            and "to_id" not in move.data
        ):
            trips.setdefault(move.item_id, []).append(move)
    if not trips:
        return set()
    within = Q()
    for item_id, its in trips.items():
        times = [move.created_at for move in its]
        within |= Q(data__to_id=item_id, created_at__range=(min(times), max(times)))
    into = set(
        Event.objects.filter(within, action=Action.MOVED).values_list(
            "data__to_id", flat=True
        )
    )
    return {move.pk for its in trips.values() if its[0].item_id in into for move in its}


def without_round_trips(events):
    """``events`` without the projects' lines of to-dos moved to another
    project which came back to it within the hour, or which only passed
    through it (``timeline.passed_through()``; decided 2026-12-14 by the
    user, verification rounds 31 and 32: "moved 1 to-do to Inbox in Shop"
    after it came back, kept when it moved on there); one of several back
    counts the others ("moved 1 to-do", a copy). The same for the lines of
    lists, messages, docs … (decided 2026-12-16 by the user, verification
    round 33). Each line's own moves are those of its actor, between the
    same projects into the same list (to-dos) or of the same kind,
    recorded with it (within ``WITH_CREATION``, ``_of_trace()``); the
    moves of their items are read
    for the line's days, so a project's own feed, without them, hides its
    line too. Two queries, only for pages with such lines."""
    from biwak.activity.timeline import passed_through

    traces = [event for event in events if _is_trace(event)]
    if not traces:
        return events
    near = Q()
    for trace in traces:
        near |= Q(
            Q(data__to_id=trace.data.get("to_id"))
            if trace.data.get("todos")
            else Q(item__kind=trace.data.get("kind")),
            actor=trace.actor_id,
            data__from_project_id=trace.project_id,
            data__to_project_id=trace.data.get("to_project_id"),
            created_at__range=(
                trace.created_at - WITH_CREATION,
                trace.created_at + WITH_CREATION,
            ),
        )
    fields = ("pk", "item_id", "actor_id", "action", "created_at", "data")
    own = list(
        Event.objects
        .filter(near, action=Action.MOVED, item__isnull=False)
        .select_related("item")
        .only(*fields, "item__kind")
    )
    if not own:
        return events
    days = [timezone.localtime(trace.created_at) for trace in traces]
    start = min(days).replace(hour=0, minute=0, second=0, microsecond=0)
    end = max(days).replace(hour=0, minute=0, second=0, microsecond=0)
    hidden = passed_through(
        list(
            Event.objects.filter(
                item__in={move.item_id for move in own},
                action=Action.MOVED,
                created_at__gte=start,
                created_at__lt=end + dt.timedelta(days=1),
            ).only(*fields)
        ),
        together=_together,
    )
    hidden -= _filled([move for move in own if move.pk in hidden])
    back = {}  # trace -> how many of its to-dos came back
    for move in own:
        if move.pk not in hidden:
            continue
        matching = [trace for trace in traces if _of_trace(trace, move)]
        if matching:
            trace = min(matching, key=lambda t: abs(t.created_at - move.created_at))
            back[trace] = back.get(trace, 0) + 1
    result = []
    for event in events:
        if event not in back:
            result.append(event)
        elif (left := (event.data.get("todos") or 1) - back[event]) > 0:
            others = copy.copy(event)
            others.data = {**event.data, "todos": left}
            result.append(others)
    return result


def _created_with(events):
    """``{assigned event: created event}`` for to-dos assigned by their
    creator when they were created (``joined_with()``, decided 2026-12-13
    by the user, verification round 27: all of them, not only the first),
    and ``{created event: people left out}``"""
    created = {
        (e.item_id, e.actor_id): e
        for e in events
        if e.action == Action.CREATED and e.item_id is not None
    }
    candidates = {}
    for event in events:
        if event.action != Action.ASSIGNED:
            continue
        creation = created.get((event.item_id, event.actor_id))
        if creation is not None and made_with(event, creation.created_at):
            candidates.setdefault(creation, []).append(event)
    found = removals(candidates)
    pairs, left_out = {}, {}
    for creation, assignments in candidates.items():
        joined, left_out[creation] = joined_with(
            creation, assignments, found.get(creation.item_id, ())
        )
        pairs |= dict.fromkeys(joined, creation)
    return pairs, left_out


def made_with(assigned, created_at):
    """Whether the assignment was made with the creation at ``created_at``:
    within ``WITH_CREATION`` after it"""
    return dt.timedelta(0) <= assigned.created_at - created_at <= WITH_CREATION


def removals(creations):
    """``{item ID: [unassigned events]}`` within ``WITH_CREATION`` of the
    ``creations`` (events), oldest first, in one query. Taking somebody off
    tells nobody (``notify.SILENT``): the notifications don't have them."""
    within = Q()
    for creation in creations:
        within |= Q(
            item=creation.item_id,
            created_at__range=(
                creation.created_at,
                creation.created_at + WITH_CREATION,
            ),
        )
    if not within:
        return {}
    found = {}
    for event in (
        Event.objects
        .filter(within, action=Action.UNASSIGNED)
        .only("pk", "item_id", "created_at", "data")
        .order_by("created_at", "pk")
    ):
        found.setdefault(event.item_id, []).append(event)
    return found


def joined_with(creation, assignments, removals):
    """``(joined, left out)``: the ``assignments`` (events of the to-do)
    made with the ``creation`` (its creator's within ``WITH_CREATION``),
    oldest first, up to the first removal from the to-do within the minute:
    one assigned again after giving it up isn't hidden behind it in the
    creation's line, which sits at the creation's place; and the IDs of
    those the minute's ``removals`` took off again, which the line doesn't
    name (decided 2026-12-13 by the user, verification round 28)"""
    end = creation.created_at + WITH_CREATION
    removals = [r for r in removals if creation.created_at <= r.created_at <= end]
    first = min(((r.created_at, r.pk) for r in removals), default=None)
    joined = sorted(
        (
            a
            for a in assignments
            if a.action == Action.ASSIGNED
            and a.item_id == creation.item_id
            and a.actor_id == creation.actor_id
            and made_with(a, creation.created_at)
            and (first is None or (a.created_at, a.pk) < first)
        ),
        key=lambda a: (a.created_at, a.pk),
    )
    return joined, {pk for r in removals for pk in r.data.get("assignees", ())}


def mark_taken_off(item, removed):
    """``removed`` (IDs) were taken off the to-do: within the minute of its
    creation, the assignments made with it (``joined_with()``) that
    assigned them say so (``taken_off``), which the feed and Home read
    (``assigned_ids()``). Nothing else: they were told of the assignment
    (decided 2026-12-17 by the user, review of the notification code). A
    query after the creation's minute."""
    creation = (
        Event.objects
        .filter(
            item=item,
            action=Action.CREATED,
            created_at__gte=timezone.now() - WITH_CREATION,
        )
        .order_by("created_at", "pk")
        .first()
    )
    if creation is None:
        return
    assignments = Event.objects.filter(
        item=item,
        action=Action.ASSIGNED,
        actor=creation.actor_id,
        created_at__range=(creation.created_at, creation.created_at + WITH_CREATION),
    ).order_by("pk")
    joined, _left_out = joined_with(
        creation, list(assignments), removals([creation]).get(item.pk, ())
    )
    for event in joined:
        if people := set(event.data.get("assignees", ())) & set(removed):
            event.data["taken_off"] = sorted(
                set(event.data.get("taken_off", ())) | people
            )
            event.save(update_fields=["data"])


def joined_assignees(assignments, left_out=()):
    """The IDs of the people the assignments assigned, each once, in their
    order, without those ``left_out``"""
    return list(
        dict.fromkeys(
            pk
            for e in assignments
            for pk in e.data.get("assignees", ())
            if pk not in left_out
        )
    )


@dataclasses.dataclass
class Assigned:
    """The assignments made with a creation, oldest first, as one: "created
    Pack and assigned it to Bob, Dan", "… and took it on" when they assigned
    only their actor; not naming those ``left_out`` (taken off again within
    the minute)"""

    events: list
    left_out: set = dataclasses.field(default_factory=set)

    @property
    def is_self_assigned(self):
        actor = self.events[0].actor_id
        return actor is not None and joined_assignees(self.events, self.left_out) == [
            actor
        ]

    @property
    def assignee_links(self):
        """The names linked (``attach()``), each once"""
        links = {}
        for event in self.events:
            links |= getattr(event, "assignee_links", {})
        return {pk: link for pk, link in links.items() if pk not in self.left_out}


def with_assignments(events):
    """Events without the assignments made with a creation, which the
    created event carries as ``assigned_with`` (``Assigned``): "created
    Pack and assigned it to Bob" is one line (decided 2026-11-27). Nobody
    left to name (all taken off again within the minute): "created Pack"."""
    pairs, left_out = _created_with(events)
    joined = {}
    for assigned, created in pairs.items():
        assigned.is_self_assigned = is_self_assigned(assigned)
        joined.setdefault(created, []).append(assigned)
    for created, assignments in joined.items():
        if joined_assignees(assignments, left_out[created]):
            created.assigned_with = Assigned(
                sorted(assignments, key=lambda e: (e.created_at, e.pk)),
                left_out[created],
            )
    return [event for event in events if event not in pairs]


def _unjoined(events):
    """The ``events`` without the assignments their creation may join
    (``with_assignments()`` without the removals: it may join fewer)"""
    created = {
        (e.item_id, e.actor_id): e
        for e in events
        if e.action == Action.CREATED and e.item_id is not None
    }
    return [
        event
        for event in events
        if not (
            event.action == Action.ASSIGNED
            and (creation := created.get((event.item_id, event.actor_id)))
            and made_with(event, creation.created_at)
        )
    ]


# The most events ``latest()`` reads: a busy minute (an "Assign…" of 150
# to-dos, 302 events for 8 lines) isn't read whole; past it an assignment
# may show without its creation (decided 2026-12-14 by the user,
# verification round 30)
LATEST_AT_MOST = 100


def latest(events, count):
    """The latest of ``events`` (a queryset, newest first) for ``count``
    lines after ``netted()`` and ``with_assignments()``: read on until that
    many are left after netting (with the others' events, as the page,
    found 2026-12-14 in verification round 32) and joining, and down to ``WITH_CREATION`` below the last of them, so
    that no assignment among them misses its creation (decided 2026-12-13
    by the user, verification round 29: the project page cut its 8 before
    joining, "Ada assigned Bob" without "Ada created …"). A query, more
    only where joining left fewer lines than ``count`` from twice as many
    events: the first reads those and the minute below them at once
    (found 2026-12-13 in CI: a second query whenever the events were
    within a minute, the project page's queries growing). Never more than
    ``LATEST_AT_MOST`` events."""
    size = count * 2
    nth = events.order_by("-created_at", "-pk").values("created_at")[size - 1 : size]
    bound = Coalesce(Subquery(nth), Value(EARLIEST)) - WITH_CREATION
    loaded = list(events.filter(created_at__gte=bound)[:LATEST_AT_MOST])
    more = size <= len(loaded) < LATEST_AT_MOST
    floor = loaded[size - 1].created_at - WITH_CREATION if more else None
    while more:
        last = loaded[-1]
        below = events.filter(cursors.older("created_at", last.created_at, last.pk))
        room = LATEST_AT_MOST - len(loaded)
        # Netted as the page nets them, with the others' events, which
        # also join runs (``timeline._runs()``): a line they hide isn't
        # counted (found 2026-12-14 in verification round 32: 7 lines)
        others = _others(loaded)
        lines = _unjoined(netted(loaded, others=others))
        if len(lines) >= count:
            edge = lines[count - 1].created_at - WITH_CREATION
            # And down to the older half of what a loaded event may cancel
            # out, as ``_edge()`` keeps them on one page (found 2026-12-14
            # in verification round 32: "Ada reopened X" on the project
            # page, the activity nothing)
            edge = min(edge, _paired_below(loaded, others) or edge)
            if last.created_at < edge or edge >= floor:
                break
            # Read on to the edge, and check again: a creation read joins
            # its assignment, and the next line moving up may need its
            # creation too (found 2026-12-14 in verification round 31), a
            # completion read its own undoing
            loaded += below.filter(created_at__gte=edge)[:room]
            floor = edge
            more = len(loaded) < LATEST_AT_MOST
            continue
        batch = list(below[: min(size, room)])
        loaded += batch
        more = len(batch) == size and len(loaded) < LATEST_AT_MOST
    return loaded


def _paired_below(loaded, others):
    """When the oldest toggle or move is which a person's toggle or move of
    ``loaded`` may cancel out with: the same item, the same person
    (``timeline.who()``), each within ``_together()`` of the one after it,
    through ``others`` (``_others()``) as ``_edge()`` links them, so a
    client's first move is reached through the move into an internal list
    they don't get (found 2026-12-16 in verification round 33: "Ada moved
    Open point to Shared" on the client's project page). ``others``
    follows the runs as far as they reach, so the chain is followed in
    memory: the page's queries don't grow with its steps (a risk of
    verification round 33). None without any."""
    from biwak.activity.timeline import who

    changes = [e for e in loaded if e.action in NET_CHANGES and e.item_id]
    oldest = {}
    for event in changes:
        oldest[event.item_id, who(event)] = event
    if not oldest:
        return None

    def ends(pool):
        """The oldest event reached from each person's oldest loaded one"""
        chains = {}
        for other in sorted(pool, key=lambda e: (e.created_at, e.pk), reverse=True):
            chains.setdefault((other.item_id, who(other)), []).append(other)
        reached = {}
        for key, start in oldest.items():
            current = start
            for other in chains.get(key, ()):
                if other.created_at <= current.created_at and _together(other, current):
                    current = reached[key] = other
        return reached

    reached = ends(others)
    return min((e.created_at for e in reached.values()), default=None)


def netted(events, *, others=None, user=None, as_client=False):
    """``events`` (newest first) as ``merge()`` takes them before joining:
    without the completing, reopening and moves a later one cancels out
    (``timeline.cancelled()``, ``moved_back()``), the moves shown carrying
    where their run to another project began and ended (``run_span``,
    ``timeline.run_spans()``; a first move among ``others``, beyond the
    page's edge, named for ``user`` by ``add_projects()``, found 2026-12-17
    in verification round 34: "from Website" lost), without the
    projects' lines of round trips (``without_round_trips()``). Also the
    project page's latest events (found 2026-12-14 in verification rounds
    31 and 32: they showed every one, the line "moved 1 to-do to Inbox in
    Shop" after it came back, and no "from Website"). ``others`` from
    ``_others()`` unless given, a query where there are any."""
    from biwak.activity.timeline import cancelled, moved_back, run_spans

    if others is None:
        others = _others(events)
    hidden = cancelled(events, together=_together, others=others) | moved_back(
        events, together=_together, others=others
    )
    spans = run_spans(events, together=_together, others=others)
    kept = _filled([e for e in [*events, *others] if e.pk in hidden])
    hidden -= kept
    for pk in kept:
        spans.pop(pk, None)
    if as_client or (user is not None and user.is_client):
        # A run whose first move the client didn't get (internal, among
        # ``others``): no run, each move as it is (decided 2026-12-18 by
        # the user, verification round 36: "from Website" of an internal
        # to-do's first move), also under staff's "Visible to clients"
        # (decided 2026-12-20 by the user, verification round 37). A run
        # back in the project it began in stays: its line, the move within
        # it, names no project (decided 2026-12-20 by the user, verification
        # round 37: the client read "from Shop to Website", staff a move
        # within Website)
        for pk, (start, end, first) in list(spans.items()):
            if not first.is_client_visible and start != end:
                del spans[pk]
    for event in events:
        # None where there's none: none left over from an earlier netting
        # of fewer events (``latest()``)
        event.run_span = spans.get(event.pk)
    if user is not None and (
        beyond := [
            first
            for _start, _end, first in spans.values()
            if not hasattr(first, "source_project")
        ]
    ):
        add_projects(beyond, user)
    return without_round_trips([event for event in events if event.pk not in hidden])


def merge(events, *, others=None, user=None, as_client=False):
    """Entries from events newest first (``others`` from ``_others()``
    unless given, ``user`` the viewer, ``as_client``, ``netted()``): comments on the same item become
    conversations (``conversations()``); consecutive events of the same
    person (``timeline.who()``: Biwak and the import are two) with the
    same action in the same list or project (reactions: on
    the same item), each within an hour of the one before and on the same
    day, become one entry. A person's completing and reopening an item
    back and forth (each within an hour of the one before, on the same
    day) shows as the net change (``timeline.cancelled()``). Assignments
    with everybody taken off again within the creation's minute not made
    with it (the action filter) are out, unless they mention the reader
    (``attach()``, ``left_out``)."""
    from biwak.activity.timeline import who

    events = [
        event
        for event in with_assignments(
            netted(events, others=others, user=user, as_client=as_client)
        )
        if not getattr(event, "left_out", False)
    ]
    entries = []
    for event in conversations(events):
        if isinstance(event, Conversation):
            entries.append(event)
            continue
        if entries and not entries[-1].is_conversation:
            last = entries[-1].events[-1]
            if (
                who(last) == who(event)
                and last.action == event.action
                and same_place(last, event)
                and local_day(last) == local_day(event)
                and last.created_at - event.created_at <= MERGE_WINDOW
            ):
                entries[-1].events.append(event)
                continue
        entries.append(Entry([event]))
    # Without those left with no rows (``final_state()``)
    return [entry for entry in entries if entry.is_conversation or entry.rows]


def by_day(entries):
    """``[(date, [entry, …]), …]``, days in the local time zone (TIME_ZONE)"""
    days = []
    for entry in entries:
        day = local_day(entry.latest)
        if days and days[-1][0] == day:
            days[-1][1].append(entry)
        else:
            days.append((day, [entry]))
    return days


def preview(user, person):
    """A person's last ``PREVIEW`` entries the viewer sees, merged as the
    activity merges them with the person filter, grouped by day (the
    person's page)"""
    found = list(feed_events(user, person=person)[:PAGE_SIZE])
    attach(found, user)
    today = timezone.localdate()
    return [
        (day, day_label(day, today), entries)
        for day, entries in by_day(merge(found, user=user)[:PREVIEW])
    ]


def day_label(day, today=None):
    today = today or timezone.localdate()
    if day == today:
        return gettext("Today")
    if day == today - dt.timedelta(days=1):
        return gettext("Yesterday")
    return None
