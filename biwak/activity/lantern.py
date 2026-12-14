"""The lantern: the notifications in the app (specs/lantern.md)

The same notifications as the mails (``notify()`` writes them), listed
with the rules of mailing them (``mails._deliverable()``): only about
items the person sees now (subscribing is the switch: the level doesn't
hide anything), and of completing and reopening only the net change.
Others stay in the database, unseen. Only the lantern reads them
(decided 2026-11-21): following an entry (a link posting ``views.lantern_open``
in the background)
or marking them read, not opening the item some other way; read before
its mail goes, a notification isn't mailed (``mails.send_mails()``).
"""

import copy

from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from biwak import cursors
from biwak.activity import feed
from biwak.activity.models import Action, Notification
from biwak.items.models import Item
from biwak.live import announce as live


# The menu shows the unread notifications and this many read ones
MENU_READ = 30
# More unread ones than this: the menu says so, the page has them all
MENU_UNREAD = 100


def notifications_for(user, *, unread=None, mentions=False):
    """The person's notifications about items they see now, newest first;
    ``unread`` True or False: only those; ``mentions``: only those where
    they were mentioned. Clients only those of the time clients saw the
    item (they're never told about others, this makes sure)."""
    notifications = Notification.objects.filter(
        user=user, event__item__in=Item.objects.visible_to(user)
    )
    if user.is_client:
        notifications = notifications.filter(event__is_client_visible=True)
    if unread is not None:
        notifications = notifications.filter(read_at__isnull=unread)
    if mentions:
        notifications = notifications.filter(event__data__mentioned__contains=[user.pk])
    return notifications.select_related(
        "event__item__project",
        "event__item__answer",
        "event__item__parent",
        "event__actor",
    ).order_by("-created_at", "-pk")


def wanted(notifications, user, *, mentions=False):
    """Those the person may still get (``mails._deliverable()``: the item
    visible to them now, of the unread ones only the net change of
    completing and reopening, counting those outside ``notifications``;
    the rest is in ``notifications_for()``). ``mentions``: of to-dos added
    from text only those mentioning them now (``mails.adding_mentions()``;
    ``notifications_for(mentions=True)`` goes by the event's data)"""
    from biwak.activity.mails import _deliverable, adding_mentions, done_neighbours

    # The neighbours beyond a page's edge or the menu's limit count too
    others = done_neighbours(notifications_for(user, unread=True), notifications)
    found = _deliverable(notifications, user, others=others)
    if mentions:
        found = [
            n
            for n in found
            if n.event.action != Action.ADDED_TODOS or adding_mentions(n.event, user)
        ]
    return found


# The keys of to-dos assigned by one "Assign…", dated by one "Due date…"
# and moved into a list by one "Move…" (``batch_key()``)
ASSIGNED = "assigned"
DATED = "dated"
MOVED = "moved"

# The actions of to-dos changed together, across projects
# (specs/handover.md), and their keys
TODO_BATCHES = {Action.ASSIGNED: ASSIGNED, Action.EDITED: DATED, Action.MOVED: MOVED}


def todo_batch(action, actor, to_id=None):
    """The key of to-dos ``actor`` changed together by ``action``, or None:
    moved into the list ``to_id`` (its watchers are told, decided
    2026-11-28); moves between a list's groups aren't one"""
    kind = TODO_BATCHES.get(action)
    if kind == MOVED:
        return (MOVED, actor, to_id) if to_id is not None else None
    return (kind, actor) if kind else None


def batch_key(notification):
    """For files uploaded in a batch: who uploaded them where (the project
    and the folder, or the top level); for to-dos assigned by one
    "Assign…", dated by one "Due date…" (specs/handover.md) or moved into
    a list by one "Move…" (and into the same list): who did it, across
    projects; None for anything else"""
    event = notification.event
    if not event.data.get("batch"):
        return None
    if key := todo_batch(event.action, event.actor_id, event.data.get("to_id")):
        return key
    if event.action != Action.CREATED:
        return None
    return (event.actor_id, event.project_id, event.item.parent_id)


def chain(chains, key, batch, at):
    """The number of the entry (and mail) an upload belongs to, the uploads
    taken oldest first: one person's uploads into one folder (``key``) are
    one chain while each comes within ``mails.MERGE_AFTER`` of the one
    before; a batch's files stay in the chain it started in, whatever came
    in between (still going up, however long a file takes, another tab's
    batch). ``chains`` keeps the state, one dict per run. The one rule of
    the lantern and the mails (decided 2026-11-22)."""
    from biwak.activity.mails import MERGE_AFTER

    state = chains.setdefault(key, {"count": 0, "last": None, "batches": {}})
    if batch in state["batches"]:
        number = state["batches"][batch]
    elif state["last"] is not None and at - state["last"][0] <= MERGE_AFTER:
        number = state["last"][1]
    else:
        number = state["count"]
        state["count"] += 1
    state["last"] = (at, number)
    state["batches"][batch] = number
    return number


def group_batches(notifications):
    """Sets ``batch_entry`` on the notifications of files uploaded in
    batches: one person's uploads into one folder (or the top level), each
    within ``mails.MERGE_AFTER`` of the one before or of its batch, are one
    entry, also from separate rounds (decided 2026-11-21, like the feed
    merges; ``chain()``). To-dos one person assigned with "Assign…" the
    same (specs/handover.md). Returns the notifications."""
    chains = {}
    for notification in sorted(notifications, key=lambda n: (n.created_at, n.pk)):
        key = batch_key(notification)
        if key is None:
            continue
        number = chain(
            chains, key, notification.event.data["batch"], notification.created_at
        )
        notification.batch_entry = (*key, number)
    return notifications


def entry_key(notification):
    """What the lantern's entry of a notification is: its item, or the
    files uploaded together (specs/files.md, "Uploading files";
    ``group_batches()`` ran)"""
    if entry := getattr(notification, "batch_entry", None):
        return ("batch", entry)
    return ("item", notification.event.item_id)


def entry_items(user, notification):
    """The items of the notification's entry: its item, or the files
    uploaded together (``group_batches()`` among the person's
    notifications of that person's uploads there). A bookmarked item is an
    entry of its own, as the menu shows it, also one of a batch, and not in
    the batch's (found 2026-12-10, verification round 24: following one
    read the other). Chained on the notification's side of the menu, as
    ``menu()`` does: among the unread ones with the read ones of items
    still unread, or among the read ones of the items read (found
    2026-12-11, verification round 25: chained with a batch read alone in
    between, following one entry read the next one too)."""
    key = batch_key(notification)
    if key is None:
        return [notification.event.item]
    marked = bookmarked_items(user)
    if notification.event.item_id in marked:
        return [notification.event.item]
    if key[0] in TODO_BATCHES.values():
        action = next(a for a, kind in TODO_BATCHES.items() if kind == key[0])
        same = notifications_for(user).filter(event__actor=key[1], event__action=action)
        if key[0] == MOVED:
            same = same.filter(event__data__to_id=key[2])
    else:
        actor, project, parent = key
        same = notifications_for(user).filter(
            event__actor=actor,
            event__project=project,
            event__item__parent=parent,
            event__action=Action.CREATED,
        )
    same = wanted(
        list(same.filter(event__data__has_key="batch").exclude(event__item__in=marked)),
        user,
    )
    unread = unread_items(user, {n.event.item_id for n in same})
    side = notification.event.item_id in unread
    same = group_batches([n for n in same if (n.event.item_id in unread) == side])
    entry = next(
        (n.batch_entry for n in same if n.pk == notification.pk),
        None,
    )
    if entry is None:
        # Not shown (completing and reopening cancelled out): its item
        return [notification.event.item]
    return [n.event.item for n in same if n.batch_entry == entry]


def unread_items(user, item_ids):
    """The IDs of those items with unread notifications the lantern shows:
    their entries are among the unread ones, with their read
    notifications (``entries()``)"""
    return {
        n.event.item_id
        for n in wanted(
            list(notifications_for(user, unread=True).filter(event__item__in=item_ids)),
            user,
        )
    }


def entries(notifications, unread):
    """``(unread groups, read groups)``: the notifications grouped as the
    menu shows them, ``by_item()`` on each side apart: the notifications
    of the items in ``unread`` (IDs, with their read notifications, one
    entry per item, decided 2026-11-23), and the others. Batches chain on
    their side only (``entry_items()`` reads them so; decided 2026-12-11
    by the user, verification round 25: the page too)."""
    notifications = sorted(
        notifications, key=lambda n: (n.created_at, n.pk), reverse=True
    )
    return (
        by_item([n for n in notifications if n.event.item_id in unread]),
        by_item([n for n in notifications if n.event.item_id not in unread]),
    )


def unread_counts(user):
    """``(notifications, entries)``: how many unread notifications the
    person has, and about how many items (the menu groups by item, and a
    batch of files is one entry). Counted in the database (consistent,
    2026-11-28): only what needs the order of events is loaded, the
    notifications of items with completing, reopening, visibility switches
    or moves among them (which may cancel out, ``wanted()``), those of batches
    (``group_batches()``) and of to-dos added from text (whose count of
    what the person sees now may be none, ``mails.added_count()``; found
    2026-12-08, verification round 21: the badge counted them, the menu
    hid them); the same numbers as the menu's."""
    from biwak.activity.mails import NETTED, _deliverable

    unread = notifications_for(user, unread=True).order_by()
    batched = models.Q(event__data__has_key="batch") & models.Q(
        event__action__in=[*TODO_BATCHES, Action.CREATED]
    )
    ordered = models.Q(
        event__item__in=unread.filter(event__action__in=[*NETTED, Action.MOVED]).values(
            "event__item"
        )
    )
    added = models.Q(event__action=Action.ADDED_TODOS)
    loaded_ones = ordered | batched | added
    # ``wanted()`` without looking for neighbours: those of the items
    # completed or reopened are all here
    loaded = group_batches(_deliverable(list(unread.filter(loaded_ones)), user))
    # A bookmarked item is an entry of its own, also one of a batch (found
    # 2026-11-28, verification round 2), as ``menu()`` shows it
    from biwak.bookmarks.models import Bookmark

    in_batches = [n.event.item_id for n in loaded if getattr(n, "batch_entry", None)]
    marked = in_batches and set(
        # Visible, since deliverable: one query, only with batches
        Bookmark.objects.filter(user=user, item__in=in_batches).values_list(
            "item", flat=True
        )
    )
    entries = {
        ("item", n.event.item_id) if n.event.item_id in marked else entry_key(n)
        for n in loaded
    }
    items = [key for kind, key in entries if kind == "item"]
    rest = unread.exclude(loaded_ones).aggregate(
        count=models.Count("pk"),
        items=models.Count(
            "event__item",
            distinct=True,
            filter=~models.Q(event__item__in=items),
        ),
    )
    return len(loaded) + rest["count"], len(entries) + rest["items"]


def unread_count(user):
    """The number of entries the menu shows as unread: the items (and
    batches) with unread notifications, not the notifications (decided
    2026-11-21)"""
    return unread_counts(user)[1]


def prepare(notifications, user, *, partners=None):
    """What the entries show: the excerpts, the list a to-do moved to,
    whether the person was mentioned. A to-do's creation says the one line
    of it and the assignments made with it, which are left out of the
    entry (``by_item()``); with ``partners`` (``prepare_joined()``) each of
    the ``notifications`` says it, the partners being the person's
    notifications of the rest."""
    from biwak.activity.mails import (
        adding_mentions,
        describe,
        join_creations,
        joined_line,
        mentions_in,
    )

    events = [n.event for n in notifications]
    feed.add_excerpts(events)
    feed.add_target_lists(events, user)
    # Assigned as it was created: one line in place of the creation and
    # every assignment made with it, at the creation's place (decided
    # 2026-12-13 by the user, UI review and verification rounds 27 and 28)
    if partners is None:
        saying = {
            created.pk: group
            for created, group in join_creations(notifications).items()
        }
    else:
        saying = {
            n.pk: group
            for group in join_creations([*notifications, *partners]).values()
            for n in group
        }
    hidden = (
        set()
        if partners is not None
        else {n.pk for group in saying.values() for n in group[1:]}
    )
    lines = {}
    for notification in notifications:
        event = notification.event
        # An assignment's line says it itself ("and mentioned you"); to-dos
        # added from text by a to-do of theirs the person sees now
        # (``mails.adding_mentions()``). The notification's own, as the
        # API says it (decided 2026-12-13 by the user, verification round
        # 27); ``shows_mentioned`` is the menu's.
        notification.mentioned = (
            adding_mentions(event, user)
            if event.action == Action.ADDED_TODOS
            else user.pk in event.data.get("mentioned", ())
            and event.action != Action.ASSIGNED
        )
        notification.shows_mentioned = notification.mentioned
        if group := saying.get(notification.pk):
            if id(group) not in lines:
                lines[id(group)] = joined_line(group, user)
            notification.line = lines[id(group)]
            if partners is None:
                notification.with_creation = group[1:]
            # Mentioned in the to-do or by an assignment: still said, with
            # the one line
            notification.shows_mentioned = mentions_in(group, user)
        elif notification.pk in hidden:
            # Said by the creation's line, never shown
            notification.line = ""
        else:
            # The mails' wording; a reaction (never mailed) with what it says
            notification.line = (
                _("%(actor)s reacted %(content)s")
                % {
                    "actor": event.actor_name,
                    "content": event.data.get("content", ""),
                }
                if event.action == Action.REACTED
                else describe(event, user)
            )
        # A link to where it applies (its address shows on hovering, it
        # opens in a new tab); following it posts to ``read_url`` in the
        # background, which reads the item's notifications
        notification.url = anchor(notification)
        notification.read_url = reverse("lantern_open", args=[notification.pk])
    return notifications


def prepare_joined(notifications, user):
    """``prepare()`` of notifications shown without the rest of their item's
    (a bookmarked item's latest, a push): an assignment, or a creation,
    says the one line of its to-do's creation and the assignments made with
    it (``mails.join_creations()``) from the person's notifications of
    them, also those not among ``notifications`` (decided 2026-12-13 by
    the user, verification round 27)"""
    near = models.Q()
    for notification in notifications:
        event = notification.event
        if event.action in {Action.CREATED, Action.ASSIGNED} and event.actor_id:
            near |= models.Q(event__item=event.item_id, event__actor=event.actor_id)
    partners = (
        list(
            notifications_for(user)
            .filter(near, event__action__in=[Action.CREATED, Action.ASSIGNED])
            .exclude(pk__in=[n.pk for n in notifications])
        )
        if near
        else []
    )
    return prepare(notifications, user, partners=partners)


def unread_by_item(user, item_ids):
    """``{item ID: newest unread notification}`` of the items among
    ``item_ids``, with ``read_url`` (following a link to the item posts
    there, which reads its notifications, only the item's: never the rest
    of a batch the notification is in, decided 2026-12-11 by the user,
    verification round 25); the same rules as the menu. Two queries at
    most, for any number of items. Home marks its rows with it
    (specs/dashboard.md)."""
    if not item_ids:
        return {}
    found = wanted(
        list(notifications_for(user, unread=True).filter(event__item__in=item_ids)),
        user,
    )
    result = {}
    for notification in found:
        notification.read_url = reverse("lantern_open_item", args=[notification.pk])
        result.setdefault(notification.event.item_id, notification)
    return result


class Batch:
    """Files uploaded together (``group_batches()``), one entry of the
    lantern in place of an item's: "Ada uploaded 5 files to Minutes", each
    file linked; or the to-dos of one "Assign…" (specs/handover.md): "Ada
    assigned you 23 to-dos", of one "Due date…": "Ada changed the dates
    of 23 to-dos", or of one "Move…" into a list: "Ada moved 23 to-dos to
    Launch", each to-do linked"""

    is_batch = True

    def __init__(self, entries):
        from biwak.search.views import KIND_ICONS

        newest = entries[0]
        files = {}
        for notification in reversed(entries):
            item = notification.event.item
            item.read_url = getattr(notification, "read_url", "")
            files.setdefault(item.pk, item)
        self.files = list(files.values())
        # What frontend/lantern.js tells the entries apart by
        self.pk = f"{self.files[0].pk}-batch"
        self.has_unread = any(n.read_at is None for n in entries)
        projects = {item.project_id for item in self.files}
        # Across projects for to-dos: none to name
        self.project = self.files[0].project if len(projects) == 1 else None
        event = newest.event
        if event.action == Action.ASSIGNED:
            self.kind_icon = "person-plus"
            self.item_icon = KIND_ICONS[self.files[0].kind]
            you = any(
                newest.user_id in n.event.data.get("assignees", ()) for n in entries
            )
            self.title = _("To-dos")
            self.url = reverse("todos")
            self.line = assigned_line(
                event.actor_name,
                len(self.files),
                you=you,
                took_on=all(feed.is_self_assigned(n.event) for n in entries),
            )
            self.subject = self.line.removesuffix(".")
            return
        if event.action == Action.MOVED:
            # The list, as the reader sees it now (its watchers do)
            self.kind_icon = "arrow-right"
            self.item_icon = KIND_ICONS[self.files[0].kind]
            todolist = (
                Item.objects
                .visible_to(newest.user)
                .filter(pk=event.data.get("to_id"))
                .first()
            )
            self.title = todolist.shown_title if todolist else _("To-dos")
            self.url = todolist.get_absolute_url() if todolist else reverse("todos")
            self.line = moved_line(
                event.actor_name,
                len(self.files),
                todolist.shown_title if todolist else "",
            )
            self.subject = self.line.removesuffix(".")
            return
        if event.action == Action.EDITED:
            self.kind_icon = "calendar-event"
            self.item_icon = KIND_ICONS[self.files[0].kind]
            self.title = _("To-dos")
            self.url = reverse("todos")
            self.line = dated_line(event.actor_name, len(self.files))
            self.subject = self.line.removesuffix(".")
            return
        self.kind_icon = "upload"
        self.item_icon = "file-earmark"
        folder = self.files[0].parent
        self.title = folder.shown_title if folder else _("Docs and files")
        self.subject = self.title
        self.url = (
            folder.get_absolute_url()
            if folder
            else reverse("project_files", args=[self.project.pk])
        )
        self.line = batch_line(event.actor_name, len(self.files), self.title)


def batch_line(actor, count, where):
    return ngettext(
        "%(actor)s uploaded a file to %(where)s.",
        "%(actor)s uploaded %(count)s files to %(where)s.",
        count,
    ) % {"actor": actor, "count": count, "where": where}


def assigned_line(actor, count, *, you, took_on=False):
    """ "Ada assigned you 23 to-dos.", or for those told who weren't
    assigned (subscribed to the to-dos) "Ada assigned people to 23 to-dos.";
    ``took_on``: she assigned only herself, "Ada took on 23 to-dos." (as
    the feed, decided 2026-12-13 by the user, verification round 27)"""
    if took_on:
        text = ngettext(
            "%(actor)s took on a to-do.",
            "%(actor)s took on %(count)s to-dos.",
            count,
        )
    elif you:
        text = ngettext(
            "%(actor)s assigned you a to-do.",
            "%(actor)s assigned you %(count)s to-dos.",
            count,
        )
    else:
        text = ngettext(
            "%(actor)s assigned people to a to-do.",
            "%(actor)s assigned people to %(count)s to-dos.",
            count,
        )
    return text % {"actor": actor, "count": count}


def dated_line(actor, count):
    """ "Ada changed the dates of 23 to-dos." (one "Due date…")"""
    return ngettext(
        "%(actor)s changed the dates of a to-do.",
        "%(actor)s changed the dates of %(count)s to-dos.",
        count,
    ) % {"actor": actor, "count": count}


def moved_line(actor, count, where):
    """ "Ada moved 23 to-dos to Launch." (one "Move…" into a list), without
    the list when the reader doesn't see it"""
    if not where:
        return ngettext(
            "%(actor)s moved a to-do.", "%(actor)s moved %(count)s to-dos.", count
        ) % {"actor": actor, "count": count}
    return ngettext(
        "%(actor)s moved a to-do to %(where)s.",
        "%(actor)s moved %(count)s to-dos to %(where)s.",
        count,
    ) % {"actor": actor, "count": count, "where": where}


def by_item(notifications, *, batches=True):
    """``[(item, [notification, …])]``, in the order of each item's newest
    notification (the notifications are newest first); files uploaded
    together are one ``(Batch, [newest notification])`` (unless not
    ``batches``: the bookmarked items are items)"""
    from biwak.search.views import KIND_ICONS

    groups = {}
    if batches:
        group_batches(notifications)
    for notification in notifications:
        key = (
            entry_key(notification) if batches else ("item", notification.event.item_id)
        )
        groups.setdefault(key, []).append(notification)
    result = []
    for (kind, _key), entries in groups.items():
        if kind == "batch":
            result.append((Batch(entries), entries[:1]))
            continue
        joined = {
            other.pk for n in entries for other in getattr(n, "with_creation", ())
        }
        item = entries[0].event.item
        item.kind_icon = KIND_ICONS[item.kind]
        item.has_unread = any(n.read_at is None for n in entries)
        result.append((item, [n for n in entries if n.pk not in joined]))
    return result


def bookmarked_items(user):
    """The IDs of the items the person bookmarked (and sees now)"""
    from biwak.bookmarks.models import Bookmark

    return set(
        Bookmark.objects
        .visible_to(user)
        .filter(item__isnull=False)
        .values_list("item", flat=True)
    )


def bookmarked(user, items=None):
    """The bookmarked items with notifications, each with its latest one, read
    or not, newest first: ``[(item, [notification])]``"""
    items = bookmarked_items(user) if items is None else items
    if not items:
        return []
    notifications = notifications_for(user).filter(event__item__in=items)
    # The unread ones and the latest read one of each item go through
    # wanted(), then the latest left of each item: the latest may cancel
    # out against another, an older one still shows the item (an unread
    # one is in the badge's count)
    candidates = [
        *notifications.filter(read_at__isnull=True),
        *notifications
        .filter(read_at__isnull=False)
        .order_by("event__item_id", "-created_at", "-pk")
        .distinct("event__item_id"),
    ]
    latest = {}
    for notification in sorted(
        wanted(candidates, user),
        key=lambda n: (n.created_at, n.pk),
        reverse=True,
    ):
        latest.setdefault(notification.event.item_id, notification)
    latest = list(latest.values())
    groups = by_item(prepare_joined(latest, user), batches=False)
    for item, _entries in groups:
        item.is_bookmarked = True
    return groups


def menu(user):
    """``(bookmarked groups, unread groups, read groups, more unread)`` for
    the menu; the bookmarked items aren't in the others"""
    items = bookmarked_items(user)
    marks = bookmarked(user, items)
    # Reading on past those wanted() leaves out until it has its limit, as
    # a page (decided 2026-12-09, verification round 22)
    unread, more = read_on(
        notifications_for(user, unread=True).exclude(event__item__in=items),
        user,
        MENU_UNREAD,
    )
    read = wanted(
        list(
            notifications_for(user, unread=False).exclude(event__item__in=items)[
                :MENU_READ
            ]
        ),
        user,
    )
    prepare(unread + read, user)
    return marks, *entries(unread + read, {n.event.item_id for n in unread}), more


@transaction.atomic
def bookmark(user, item):
    """Bookmarks the item: its notifications go to the top"""
    from biwak.bookmarks.operations import add_bookmark

    added = add_bookmark(user, item=item)
    live.lantern_changed([user.pk], item=item)
    return added


@transaction.atomic
def unbookmark(user, item):
    """Removes the bookmark"""
    from biwak.bookmarks.operations import remove_bookmark

    removed = remove_bookmark(user, item=item)
    live.lantern_changed([user.pk], item=item)
    return removed


def anchor(notification):
    """Where the entry opens the item: at the comment where it applies, at
    the reactions to completing it"""
    url = notification.event.item.get_absolute_url()
    if comment := notification.event.data.get("comment"):
        return f"{url}#comment-{comment}"
    if notification.event.action == Action.REACTED and (
        completed := notification.event.data.get("event")
    ):
        return f"{url}#reactions-event-{completed}"
    return url


def newest(user, *, mentions=False):
    """When the person's newest notification (``mentions``: mentioning
    them) was created, or None: what "Mark all as read" reads up to, so
    that what arrives after the menu or the page was shown stays unread
    (decided 2026-12-10 by the user, verification round 24)"""
    return (
        notifications_for(user, mentions=mentions)
        .values_list("created_at", flat=True)
        .first()
    )


def any_unread(user, *, mentions=False):
    """Whether "Mark all as read" is offered: the badge counts something
    (``unread_count()``, bookmarked items too), or with ``mentions`` an
    unread mention shows (decided 2026-12-10 by the user, verification
    round 24: the page offered it with nothing unread)"""
    if mentions:
        rows, _more = read_on(
            notifications_for(user, unread=True, mentions=True),
            user,
            1,
            mentions=True,
        )
        return bool(rows)
    return unread_count(user) > 0


def read(user, *, item=None, items=None, until=None, mentions=False):
    """Marks the person's notifications read (no longer marked unread):
    those of the item (and its comments, which are the item's events) or
    the items, or all; returns how many. Only those the person sees (``notifications_for()``): the
    others aren't counted, and stay unread and unseen. ``until``: only
    those created up to then (``newest()`` when the menu or the page was
    shown); ``mentions``: only those mentioning them (the page's "Mentions
    only"). One query when there's nothing to read."""
    notifications = notifications_for(user, unread=True, mentions=mentions)
    if until is not None:
        notifications = notifications.filter(created_at__lte=until)
    if item is not None:
        items = [item]
    if items is not None:
        notifications = notifications.filter(event__item__in=items)
    count = Notification.objects.filter(
        pk__in=notifications.order_by().values("pk")
    ).update(
        read_at=timezone.now(),
        # Reading clears "marked unread": a merged edit after it is mailed
        # and pushed as usual (decided 2026-11-29 by the user,
        # verification round 4)
        marked_unread_at=None,
    )
    if count:
        # Only notifications the person sees were read: no item to check
        live.lantern_changed([user.pk])
    return count


def _to_mark_unread(user, item):
    """The newest read notification of the item the lantern would show
    unread, or None: of those it shows (``wanted()``), the newest not
    cancelling out once unread with those read together with it and the
    unread ones (decided 2026-12-10 by the user, verification round 24: a
    completing and reopening read together changed nothing visible)"""
    read = wanted(
        list(notifications_for(user, unread=False).filter(event__item=item)), user
    )
    if not read:
        return None
    unread = list(notifications_for(user, unread=True).filter(event__item=item))
    tried = set()
    for newest in read:
        if newest.read_at in tried:
            continue
        tried.add(newest.read_at)
        together = [copy.copy(n) for n in read if n.read_at == newest.read_at]
        for notification in together:
            notification.read_at = None
        shown = {n.pk for n in wanted([*unread, *together], user)}
        if any(n.pk in shown for n in together):
            return newest
    return None


@transaction.atomic
def unread(user, *, item):
    """Marks the item's notifications the person sees
    (``notifications_for()``) unread again, those read together with the
    newest one the lantern shows (``_to_mark_unread()``; ``read()`` reads
    an item's at once, so the entry comes back as it was, decided
    2026-11-21), and never to be mailed; returns whether there was one"""
    newest = _to_mark_unread(user, item)
    if newest is None:
        return False
    read = notifications_for(user, unread=False).filter(event__item=item)
    Notification.objects.filter(
        pk__in=read.filter(read_at=newest.read_at).order_by().values("pk")
    ).update(
        read_at=None,
        # Marked by hand: never mailed (decided 2026-11-21)
        marked_unread_at=timezone.now(),
    )
    live.lantern_changed([user.pk], item=item)
    return True


def read_on(notifications, user, size, *, mentions=False):
    """``(rows, more)``: ``size`` of the ``notifications`` (newest first)
    ``wanted()`` keeps (``mentions`` as there), reading on past the others, and whether one is left
    below them (the page's "Older", the menu's "More unread")"""
    rows = []
    while True:
        batch = list(notifications[: size + 1])
        rows += wanted(batch, user, mentions=mentions)
        if len(rows) > size or len(batch) <= size:
            break
        last = batch[-1]
        notifications = notifications.filter(
            cursors.older("created_at", last.created_at, last.pk)
        )
    return rows[:size], len(rows) > size


def _to_creations(rows, last, notifications, user, mentions):
    """The ``notifications`` (newest first) below ``last`` down to the
    oldest creation an assignment among ``rows`` may join
    (``mails.join_creations()``): a page doesn't split the one line of a
    creation and its assignments (decided 2026-12-13 by the user,
    verification round 28). The menu's cuts stay."""
    near = models.Q()
    for notification in rows:
        event = notification.event
        if event.action == Action.ASSIGNED and event.actor_id:
            near |= models.Q(
                event__item=event.item_id,
                event__actor=event.actor_id,
                event__created_at__gte=event.created_at - feed.WITH_CREATION,
            )
    if not near:
        return []
    beyond = notifications.filter(cursors.older("created_at", last.created_at, last.pk))
    creation = (
        beyond
        .filter(near, event__action=Action.CREATED)
        .order_by("created_at", "pk")
        .first()
    )
    if creation is None:
        return []
    return wanted(
        list(
            beyond.exclude(
                cursors.older("created_at", creation.created_at, creation.pk)
            )
        ),
        user,
        mentions=mentions,
    )


def page(user, *, unread=None, mentions=False, before=None, size=50):
    """A page of the lantern page: ``(groups, cursor of the next page)``;
    ``before`` the cursor of this page. The bookmarked items aren't in
    it (``bookmarked()``)."""
    notifications = notifications_for(user, unread=unread, mentions=mentions).exclude(
        event__item__in=bookmarked_items(user)
    )
    if before:
        at, pk = cursors.decode(before)
        notifications = notifications.filter(cursors.older("created_at", at, pk))
    # A cursor only when one is left below them: "Older" never leads to an
    # empty page (decided 2026-12-08, verification round 21)
    rows, more = read_on(notifications, user, size, mentions=mentions)
    # Ends below the creations its assignments joined, and those the rows
    # added for them joined, to-dos added and assigned interleaved (decided
    # 2026-12-13 by the user, verification rounds 28 and 29)
    added, extended = rows, False
    while more and (
        added := _to_creations(added, rows[-1], notifications, user, mentions)
    ):
        rows += added
        extended = True
    if extended:
        _rows, more = read_on(
            notifications.filter(
                cursors.older("created_at", rows[-1].created_at, rows[-1].pk)
            ),
            user,
            0,
            mentions=mentions,
        )
    cursor = cursors.encode(rows[-1].created_at, rows[-1].pk) if more else None
    # Grouped as the menu, unread and read apart, in one list by each
    # entry's newest notification (decided 2026-12-11 by the user,
    # verification round 25: a batch read alone chained the unread ones
    # around it into one entry, which following didn't read)
    unread, read = entries(
        prepare(rows, user), unread_items(user, {n.event.item_id for n in rows})
    )
    groups = sorted(
        [*unread, *read],
        key=lambda group: (group[1][0].created_at, group[1][0].pk),
        reverse=True,
    )
    return groups, cursor
