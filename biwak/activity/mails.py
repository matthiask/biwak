"""Notification mails (specs/notifications.md): one mail per person and
item once its newest notification is 10 minutes old, or a daily digest at
07:00. ``./manage.py send_mails`` runs ``send_mails()`` every minute."""

import datetime as dt
import logging
import re
from collections import UserList
from email.utils import formataddr, make_msgid, parseaddr
from itertools import groupby
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from biwak.accounts.languages import language_for
from biwak.accounts.models import MailDelivery, User
from biwak.activity import digest, feed, mentions, timeline
from biwak.activity.models import Action, Mention, Notification
from biwak.activity.operations import is_subscribed
from biwak.activity.reading import read_url
from biwak.api_conventions import absolute
from biwak.files import references
from biwak.files.models import REFERENCE, Attachment
from biwak.inbound.tokens import reply_to
from biwak.items import stale
from biwak.items.models import Comment, Item, Kind, Status
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind


logger = logging.getLogger(__name__)

# Quick edits and several comments merge into one mail (decided 2026-11-20;
# 10 minutes since 2026-11-21: urgent things get a call, the lantern is
# immediate)
MERGE_AFTER = dt.timedelta(minutes=10)
# A busy thread (or an edit merging again and again) is mailed at the
# latest this long after its oldest waiting change (decided 2026-11-28 by
# the user, verification round 2: it waited without an upper bound)
WAIT_AT_MOST = dt.timedelta(minutes=30)
# A notification marked sent without a mail and still unread makes a merge
# carry its adding (``items.operations._carry_additions()``) only this long
# after the adding, at every merge (decided 2026-12-13 by the user,
# verification round 29: it waited at any age)
WAITING_FOR = dt.timedelta(days=7)
# Files of a batch still going up (``more`` on the newest one's event):
# its mail waits for them, but no longer than this after the newest
# arrived (the rest failed, or the tab was closed)
BATCH_WAIT = dt.timedelta(hours=1)
# Digests in the installation's time zone (decided 2026-11-20)
DIGEST_AT = dt.time(7, 0)

_SALT = "biwak.unsubscribe"


# Unsubscribing with one click, without logging in -------------------------


def unsubscribe_token(user, item):
    return signing.dumps([user.pk, item.pk], salt=_SALT)


def read_unsubscribe_token(token):
    """``(person ID, item ID)``, or None for a token we didn't sign"""
    try:
        user_pk, item_pk = signing.loads(token, salt=_SALT)
    except signing.BadSignature, ValueError, TypeError:
        return None
    return user_pk, item_pk


def unsubscribe_url(user, item):
    """For the item the person follows: the item, or for a new item the
    container they're subscribed to. A to-do always: its list's watchers
    hear about its moves between the list's groups, unsubscribing from
    the to-do stops that, the list stays (decided 2026-11-28)"""
    if not is_subscribed(user, item) and item.parent_id and item.kind != Kind.TODO:
        parent = item.parent
        if is_subscribed(user, parent):
            item = parent
    return absolute(reverse("unsubscribe", args=[unsubscribe_token(user, item)]))


# What the mails show --------------------------------------------------------


def host():
    return urlsplit(settings.BASE_URL).hostname or "localhost"


def sender(name):
    """``"Ada Lovelace (Biwak)" <DEFAULT_FROM_EMAIL>``"""
    return formataddr((name, parseaddr(settings.DEFAULT_FROM_EMAIL)[1]))


# ``[name](attachment:KEY)`` and ``![name](attachment:KEY)`` as a whole
LABELLED_REFERENCE = re.compile(rf"!?\[(?:\\.|[^\]\\])*\]\({REFERENCE.pattern}\)")


_TASK = re.compile(
    r"^((?:[ \t]|>)*(?:[-*+]|\d+[.)])[ \t]+)\[([ xX])\](?=[ \t])", re.MULTILINE
)


def _task_glyphs(text):
    """Task lists in the plain text part: ``- [ ] a`` as ``- ☐ a``"""
    return _TASK.sub(lambda m: m[1] + ("\u2610" if m[2] == " " else "\u2611"), text)


def plain_text(text, item):
    """A text for the plain text part: mentions as ``@`` and the current
    name, the item's attachments (``attachment:KEY``) as their download
    URLs; the download checks access, as on the pages. References to other
    items' attachments become a plain "attachment", without their names
    (``render_markdown()``). References first: the current names may
    have backticks, which would make code (verification round 19's
    risks)."""
    text = str(text or "")
    keys = set(references.keys(text))
    if keys:
        text = _attachment_urls(text, item, keys)
    return _task_glyphs(mentions.plain(text, item))


def _attachment_urls(text, item, keys):
    urls = {
        a.key: absolute(a.get_absolute_url())
        for a in Attachment.objects.filter(key__in=keys, item=item)
    }

    def foreign(match):
        if match[1] in urls:
            return match[0]
        return _("attachment")

    text = references.sub(LABELLED_REFERENCE, foreign, text)
    return references.sub(REFERENCE, lambda m: urls.get(m[1], _("attachment")), text)


def _names(ids, user, item):
    """The people the reader may know (clients and externals: members,
    specs/access.md), in the order of ``ids``"""
    order = {pk: n for n, pk in enumerate(ids)}
    people = sorted(
        item.project.people_known_to(user, User.objects.filter(pk__in=ids)),
        key=lambda person: order[person.pk],
    )
    return ", ".join(_("you") if person == user else str(person) for person in people)


def _moved(event, user):
    """The text of a move and where to: the list, or the group's, only if
    the viewer may see it now (like the feed)"""
    if not hasattr(event, "target_list"):
        feed.add_target_lists([event], user)
    if event.data.get("group"):
        to = mentions.plain(event.target_group or "", markdown=False) or _(
            "another group"
        )
    else:
        # As the recipient reads it (``feed.shown_titles()``)
        to = event.target_list_shown
    if to:
        return _("%(actor)s moved it to %(to)s."), to
    if "group" in event.data:
        return _("%(actor)s moved it out of its group."), ""
    return _("%(actor)s moved it."), ""


def _assignment(event, user, actor):
    """Assigned or unassigned, and whom. Assigned and mentioned by the same
    change: one line. Nobody they may know, or accounts deleted since (a
    withdrawn invitation's): "someone", like the history (found
    2026-11-28)"""
    data = event.data
    if event.action == Action.ASSIGNED and user.pk in data.get("taken_off", ()):
        # Made with the creation and taken off again within the minute,
        # told of the mention alone: "Ada added it (and mentioned you)."
        # (decided 2026-12-13 by the user, verification round 29)
        return created_and_assigned(
            [event],
            user,
            mentioned=user.pk in data.get("mentioned", ()),
            left_out=data["taken_off"],
        )
    people = _names(data.get("assignees", ()), user, event.item)
    if event.action == Action.UNASSIGNED:
        text = (
            _("%(actor)s removed %(people)s.")
            if people
            else _("%(actor)s removed someone.")
        )
    elif feed.is_self_assigned(event):
        # "Dan took it on.", not "Dan assigned Dan." (decided 2026-12-13 by
        # the user, UI review)
        text = (
            _("%(actor)s took it on (and mentioned you).")
            if user.pk in data.get("mentioned", ())
            else _("%(actor)s took it on.")
        )
    elif user.pk in data.get("mentioned", ()):
        text = (
            _("%(actor)s assigned %(people)s (and mentioned you).")
            if people
            else _("%(actor)s assigned someone (and mentioned you).")
        )
    else:
        text = (
            _("%(actor)s assigned %(people)s.")
            if people
            else _("%(actor)s assigned someone.")
        )
    return text % {"actor": actor, "people": people}


def created_and_assigned(assignments, user, *, mentioned=False, left_out=()):
    """One line for a to-do and its assignments made with it (``feed.
    WITH_CREATION``, oldest first): "Dan added it and assigned you." (decided
    2026-12-13 by the user, UI review: "Dan assigned you." and "Dan added
    it." for one change), everybody they assigned named once ("… assigned
    you, Cleo.", decided 2026-12-13 by the user, verification round 27),
    not those ``left_out`` (taken off again within the minute, decided
    2026-12-13 by the user, verification round 28); ``mentioned``: "(and
    mentioned you)", as an assignment's line says it"""
    first = assignments[0]
    actor = first.actor_name
    ids = feed.joined_assignees(assignments, left_out)
    if not ids:
        text = (
            _("%(actor)s added it (and mentioned you).")
            if mentioned
            else _("%(actor)s added it.")
        )
        return text % {"actor": actor}
    if first.actor_id is not None and ids == [first.actor_id]:
        text = (
            _("%(actor)s added it and took it on (and mentioned you).")
            if mentioned
            else _("%(actor)s added it and took it on.")
        )
        return text % {"actor": actor}
    people = _names(ids, user, first.item)
    if mentioned:
        text = (
            _("%(actor)s added it and assigned %(people)s (and mentioned you).")
            if people
            else _("%(actor)s added it and assigned someone (and mentioned you).")
        )
    else:
        text = (
            _("%(actor)s added it and assigned %(people)s.")
            if people
            else _("%(actor)s added it and assigned someone.")
        )
    return text % {"actor": actor, "people": people}


class Joined(UserList):
    """A to-do's creation and the assignments made with it, notifications
    oldest first (``join_creations()``); ``left_out``: the IDs of the people
    taken off again within the minute"""

    def __init__(self, notifications, left_out=()):
        super().__init__(notifications)
        self.left_out = set(left_out)


def join_creations(notifications):
    """The to-dos' creations among ``notifications`` with the assignments
    their creator made with them (``feed.joined_with()``), told as one line
    (``created_and_assigned()``): ``{creation: Joined([creation,
    assignments oldest first …])}``, the line at the creation's place
    (decided 2026-12-13 by the user, verification round 28), the others
    left out. The lantern, the mails, the digest and the pushes say it so
    (decided 2026-12-13 by the user, verification round 27)."""
    creations = {
        (n.event.item_id, n.event.actor_id): n
        for n in notifications
        if n.event.action == Action.CREATED and n.event.actor_id is not None
    }
    candidates = {}
    for notification in notifications:
        event = notification.event
        created = creations.get((event.item_id, event.actor_id))
        if (
            event.action == Action.ASSIGNED
            and created is not None
            and feed.made_with(event, created.event.created_at)
        ):
            candidates.setdefault(created, []).append(notification)
    removals = feed.removals([created.event for created in candidates])
    joined = {}
    for created, assigned in candidates.items():
        events, left_out = feed.joined_with(
            created.event,
            [n.event for n in assigned],
            removals.get(created.event.item_id, ()),
        )
        by_event = {n.event.pk: n for n in assigned}
        if events:
            joined[created] = Joined(
                [created, *(by_event[e.pk] for e in events)], left_out
            )
    return joined


def joined_line(group, user, *, mentioned=False):
    """The line of ``join_creations()``'s group; ``mentioned``: said when
    one of its events mentions the person"""
    return created_and_assigned(
        [n.event for n in group[1:]],
        user,
        mentioned=mentioned and mentions_in(group, user),
        left_out=group.left_out,
    )


def mentions_in(group, user):
    """Whether one of the notifications' events mentions the person"""
    return any(user.pk in n.event.data.get("mentioned", ()) for n in group)


def describe(event, user):
    """The line saying what happened"""
    data = event.data
    actor = event.actor_name
    to = data.get("to", "")
    match event.action:
        case Action.CREATED if event.item.kind == Kind.ANSWER:
            text = _("%(actor)s answered.")
        case Action.CREATED:
            text = _("%(actor)s added it.")
        case Action.EDITED:
            text = _("%(actor)s changed it.")
        case Action.COMPLETED:
            text = _("%(actor)s completed it.")
        case Action.REOPENED:
            text = _("%(actor)s reopened it.")
        case Action.ASSIGNED | Action.UNASSIGNED:
            return _assignment(event, user, actor)
        case Action.SHARED:
            text = (
                _("%(actor)s wants you to see this: %(note)s")
                if data.get("note")
                else _("%(actor)s wants you to see this.")
            )
            return text % {"actor": actor, "note": data.get("note", "")}
        case Action.COMMENTED:
            text = _("%(actor)s commented:")
        case Action.MOVED:
            text, to = _moved(event, user)
        case Action.VISIBILITY_CHANGED:
            text = (
                _("%(actor)s made it visible to clients.")
                if data.get("visible")
                else _("%(actor)s hid it from clients.")
            )
        case Action.ARCHIVED:
            text = _("%(actor)s archived it.")
        case Action.UNARCHIVED:
            text = _("%(actor)s brought it back from the archive.")
        case Action.RESTORED:
            text = _("%(actor)s restored it from the trash.")
        case _:
            return _other(event, user, actor)
    return text % {"actor": actor, "to": to or ""}


def added_count(event, user):
    """How many of the to-dos an ``added_todos`` event added the person
    sees in the list now, not trashed nor moved away (decided 2026-12-08
    by the user, verification round 20), and those mentioning them they
    see where they were moved (mentions follow the to-do, decided
    2026-12-08 by the user, verification round 21): the adding's own
    mentions only, of those it told (``data["mentioned"]``), not a later
    edit's (decided 2026-12-09 by the user, verification round 22); the
    count of the adding for events from before (no ``added``). Carried by
    a merge, only those that came with it count in the list
    (``not_carried``: decided 2026-12-10 by the user, verification round
    24)"""
    add_added_counts([event], user)
    return event.added_counts[user.pk]


def adding_left(event, user):
    """Whether anything of the ``added_todos`` event is left for the
    person (``notify.forget_emptied()``): what they see of it now
    (``added_count()``), or, while its list is hidden from them for now
    (trashed, made internal, they removed from its project), its to-dos
    still in the list, which come back with it (decided 2026-12-10 by the
    user, verification round 24: a to-do trashed or moved away meanwhile
    deleted the adding for good, nothing being seen now). A to-do
    mentioning them moved out of their sight counts as gone
    (``forget_left()``)."""
    if added_count(event, user):
        return True
    if (
        "added" not in event.data
        or Item.objects.visible_to(user).filter(pk=event.item_id).exists()
    ):
        return False
    return left_in_list(event)


def left_in_list(event):
    """Whether a to-do the ``added_todos`` event added is still in its
    list, not trashed, whoever sees it (those of it elsewhere since a merge,
    ``not_carried``, don't count)"""
    return (
        Item.objects
        .filter(
            pk__in=set(event.data["added"]) - set(event.data.get("not_carried", ())),
            parent=event.item_id,
        )
        .exclude(status=Status.TRASHED)
        .exists()
    )


def adding_mentions(event, user):
    """Whether the ``added_todos`` event mentions the person now: it told
    them as mentioned (``data["mentioned"]``) and a to-do of the adding
    mentioning them is one they see now, wherever it is (judged when
    delivered, found 2026-12-09, verification round 22: the to-do's list
    made internal, trashed, merged or moved away, or the person removed
    from its project, still told a client "You were mentioned"). False for
    other events."""
    if event.action != Action.ADDED_TODOS:
        return False
    add_added_counts([event], user)
    return event.added_mentions[user.pk]


def add_added_counts(events, user):
    """``added_count()`` and ``adding_mentions()`` of the ``added_todos``
    events for the person, kept on the events (``added_counts``,
    ``added_mentions``, by person). One query for all."""
    events = [
        event
        for event in events
        if event.action == Action.ADDED_TODOS
        and user.pk not in getattr(event, "added_counts", {})
    ]
    ids = {
        pk
        for event in events
        for key in ("added", "mentioning")
        for pk in event.data.get(key, ())
    }
    parents = dict(
        Item.objects.visible_to(user).filter(pk__in=ids).values_list("pk", "parent")
        if ids
        else ()
    )
    mentioning = set(
        Mention.objects.filter(user=user, item__in=parents, comment=None).values_list(
            "item", flat=True
        )
        if parents
        else ()
    )
    for event in events:
        if not hasattr(event, "added_counts"):
            event.added_counts = {}
            event.added_mentions = {}
        own = (
            {pk for pk in event.data.get("mentioning", ()) if pk in mentioning}
            if user.pk in event.data.get("mentioned", ())
            else set()
        )
        event.added_mentions[user.pk] = bool(own)
        elsewhere = set(event.data.get("not_carried", ()))
        event.added_counts[user.pk] = (
            sum(
                pk in parents
                and (
                    (parents[pk] == event.item_id and pk not in elsewhere) or pk in own
                )
                for pk in event.data["added"]
            )
            if "added" in event.data
            else event.data.get("todos", 0)
        )


def _other(event, user, actor):
    """``describe()`` of the rest: to-dos marked obsolete
    (specs/stale-todos.md), to-dos added from text
    (specs/todos-from-text.md), else the action's name"""
    if event.action == Action.MARKED_OBSOLETE:
        return _("%(actor)s marked it as obsolete.") % {"actor": actor}
    if event.action == Action.KEPT:
        return _("%(actor)s kept it open.") % {"actor": actor}
    if event.action == Action.ADDED_TODOS:
        count = added_count(event, user)
        return ngettext(
            "%(actor)s added %(count)d to-do.",
            "%(actor)s added %(count)d to-dos.",
            count,
        ) % {"actor": actor, "count": count}
    return f"{actor} {event.get_action_display()}."


def joined_lines(notifications, user):
    """``(lines, left out)``: the one line of each creation and its
    assignments (``join_creations()``) by the creation's notification, and
    the IDs of the notifications it says too, as the lantern does (decided
    2026-12-13 by the user, verification round 27)"""
    joined = join_creations(notifications)
    return (
        {
            created.pk: joined_line(group, user, mentioned=True)
            for created, group in joined.items()
        },
        {n.pk for group in joined.values() for n in group[1:]},
    )


def _entries(notifications, user):
    """What happened, oldest first, comments with their text; a creation
    and its assignments one line (``joined_lines()``)"""
    lines, left_out = joined_lines(notifications, user)
    notifications = [n for n in notifications if n.pk not in left_out]
    comment_ids = [
        n.event.data.get("comment")
        for n in notifications
        if n.event.action == Action.COMMENTED
    ]
    comments = Comment.objects.in_bulk([pk for pk in comment_ids if pk])
    feed.add_target_lists([n.event for n in notifications], user)
    entries = []
    for notification in sorted(notifications, key=lambda n: n.event.created_at):
        event = notification.event
        comment = comments.get(event.data.get("comment"))
        if comment is None:
            text = ""
        elif comment.deleted_at:
            # Deleted before the mail went (GitHub issue #12)
            text = _("Deleted comment")
        else:
            text = plain_text(comment.content, event.item)
        entries.append({
            "event": event,
            "line": lines.get(notification.pk) or describe(event, user),
            "comment": comment,
            "comment_text": text,
        })
    return entries


OPEN = {
    Kind.LIST: gettext_lazy("Open this to-do list"),
    Kind.TODO: gettext_lazy("Open this to-do"),
    Kind.MESSAGE: gettext_lazy("Open this message"),
    Kind.FOLDER: gettext_lazy("Open this folder"),
    Kind.DOC: gettext_lazy("Open this doc"),
    Kind.QUESTION: gettext_lazy("Open this check-in question"),
    Kind.ANSWER: gettext_lazy("Open this check-in answer"),
    Kind.FILE: gettext_lazy("Open this file"),
}


def _item(item, user):
    """The item with its full text"""
    context = {
        "item": item,
        "title": mentions.title(item.title, item),
        "url": absolute(item.get_absolute_url()),
        "project": item.project,
        "kind": Kind(item.kind).label,
        "open": OPEN[item.kind],
        "text": "",
        "unsubscribe_url": unsubscribe_url(user, item),
    }
    if item.kind == Kind.TODO:
        todo = item.todo
        context |= {
            "text": todo.notes,
            "todo": todo,
            "assignees": ", ".join(
                str(a) for a in item.project.people_known_to(user, todo.assignees.all())
            ),
            "list": mentions.plain(item.parent.title, item.parent, markdown=False),
        }
    elif item.kind == Kind.LIST:
        context["text"] = item.todolist.description
    elif item.kind in {Kind.MESSAGE, Kind.DOC, Kind.ANSWER}:
        context["text"] = item.detail.content
    elif item.kind == Kind.FILE:
        context["text"] = item.upload.description
    context["text_plain"] = plain_text(context["text"], item)
    return context


# What cancels out (``timeline.NET_TOGGLES``): completing and reopening,
# switching the visibility (found 2026-12-14, verification round 32: a
# switch at 23:50 and back at 00:10 was in both days' digests)
NETTED = tuple(
    action for actions, _state in timeline.NET_TOGGLES.values() for action in actions
)


def done_neighbours(queryset, notifications):
    """The unread notifications of ``queryset`` completing, reopening or
    switching the visibility of the items completed, reopened or switched
    among the unread ``notifications`` (``NETTED``), but not those: what
    cancels out may be split by a page's edge, a menu's limit or a
    digest's midnight (``_deliverable(others=)``)"""
    items = {
        n.event.item_id
        for n in notifications
        if n.read_at is None and n.event.action in NETTED
    }
    if not items:
        return []
    return list(
        queryset
        .filter(read_at__isnull=True, event__item__in=items, event__action__in=NETTED)
        .exclude(pk__in=[n.pk for n in notifications])
        .select_related("event")
    )


def _move_partners(events):
    """The moves of the to-dos ``events`` moved into another list, by
    anybody, within ``timeline.MERGE_WINDOW`` of them, which aren't among
    ``events``: a move into a list tells its watchers, the move back the
    other list's, so each holds one half of it (decided 2026-11-28 by the
    user, verification round 2). One query, none without such moves."""
    from biwak.activity.models import Event
    from biwak.activity.notify import moved_in
    from biwak.activity.timeline import MERGE_WINDOW

    moves = [e for e in events if moved_in(e)]
    if not moves:
        return []
    near = Q()
    for event in moves:
        near |= Q(
            item_id=event.item_id,
            created_at__range=(
                event.created_at - MERGE_WINDOW,
                event.created_at + MERGE_WINDOW,
            ),
        )
    return list(
        Event.objects.filter(near, action=Action.MOVED).exclude(
            pk__in=[e.pk for e in events]
        )
    )


def _untold_halves(events, user):
    """The events nobody told the person of, within ``feed.MERGE_WINDOW``
    (an hour) before the same person's undoing them among ``events``,
    which aren't among them, counted by ``timeline.cancelled()`` as that
    person's run (``timeline._runs()``): for clients the switches to
    internal before a switch back, the missing half of "made it visible to
    clients" (decided 2026-12-14 by the user, verification round 32), and
    for everybody the trashing before a restoring, which tells nobody, so
    an Undo doesn't say "restored it from the trash" (decided 2026-12-16
    by the user, verification round 33, as the feed nets them out). One
    query, none without such events."""
    from biwak.activity.models import Event

    near = Q()
    for event in events:
        if event.action == Action.RESTORED:
            missing = Q(action=Action.TRASHED)
        elif (
            user.is_client
            and event.action == Action.VISIBILITY_CHANGED
            and event.data.get("visible")
        ):
            missing = Q(action=Action.VISIBILITY_CHANGED, is_client_visible=False)
        else:
            continue
        near |= missing & Q(
            item_id=event.item_id,
            actor_id=event.actor_id,
            created_at__range=(event.created_at - feed.MERGE_WINDOW, event.created_at),
        )
    if not near:
        return []
    return list(Event.objects.filter(near).exclude(pk__in=[e.pk for e in events]))


def _cancelled(notifications, others, user):
    """The events not to tell of the unread ones: completing and reopening
    which cancel out, the visibility switched back (for clients also
    after the same person's switch to internal they weren't told of),
    restoring after the same person's trashing (``_untold_halves()``),
    and moves back to where the to-do was
    (``timeline.moved_back()``, decided 2026-11-26), also a move into a
    list and back told to the watchers of each list (``_move_partners()``),
    whoever made them, within ``timeline.MERGE_WINDOW`` of each other
    (decided 2026-11-28 by the user, verification round 3)"""
    from biwak.activity.timeline import MERGE_WINDOW, cancelled, moved_back

    events = [n.event for n in [*notifications, *others] if n.read_at is None]
    moves = [*events, *_move_partners(events)]
    return (
        cancelled(events, others=_untold_halves(events, user))
        | moved_back(moves)
        | moved_back(
            moves,
            anybody=True,
            together=lambda older, newer: (
                newer.created_at - older.created_at <= MERGE_WINDOW
            ),
        )
    )


def _deliverable(notifications, user, *, others=()):
    """Those the person may still get: the item visible to them now (which
    excludes the inactive), and for clients only events which were visible
    to clients when they happened (the same rule as ``notify()``, in case a
    notification exists anyway). Levels decided who was told
    (``notify()``); subscribing is the switch (specs/notifications.md,
    "Subscriptions"), so a level changed since doesn't hold the mail back. Item
    mails and digests both pass here, and the lantern (``lantern.wanted()``).
    Of the unread ones, those of completing and reopening which cancel out
    aren't (``timeline.cancelled()``, decided 2026-11-21), nor moves back
    to where the to-do was (``_cancelled()``): the net change,
    if any, is the last one; ``others`` (``done_neighbours()``) are the
    neighbours to count with, outside ``notifications``. The same number of
    queries for any number of items."""
    items = {n.event.item_id: n.event.item for n in notifications if n.event.item}
    visible = set(
        Item.objects.visible_to(user).filter(pk__in=items).values_list("pk", flat=True)
    )
    hidden = _cancelled(notifications, others, user)
    # To-dos added from text all trashed or moved away: nothing left to
    # tell of (decided 2026-12-08, the count of what the reader sees now)
    add_added_counts([n.event for n in notifications], user)
    return [
        notification
        for notification in notifications
        if notification.event.item_id in visible
        and (notification.event.is_client_visible or not user.is_client)
        and not (notification.read_at is None and notification.event_id in hidden)
        and _adding_wanted(notification.event, user)
    ]


def _adding_wanted(event, user):
    """For an ``added_todos`` event: something of it left to tell the
    person (``added_count()``), and, told as mentioned, mentioned still
    (``adding_mentions()``) or told anyway, watching the list (found
    2026-12-09, verification round 22: a client mentioned in a to-do whose
    list left their sight was still told). True for other events."""
    from biwak.activity.notify import told_anyway

    if event.action != Action.ADDED_TODOS:
        return True
    if added_count(event, user) == 0:
        return False
    return (
        user.pk not in event.data.get("mentioned", ())
        or adding_mentions(event, user)
        or told_anyway(event, user.pk, event.created_at)
    )


def _unseen(notifications, user):
    """The IDs of those about items the active person can't see now
    (trashed, hidden from clients, not a member any more) but may see
    again; not events internal when clients' notifications were written,
    which they never see"""
    if not user.is_active:
        return set()
    visible = set(
        Item.objects
        .visible_to(user)
        .filter(pk__in={n.event.item_id for n in notifications})
        .values_list("pk", flat=True)
    )
    return {
        n.pk
        for n in notifications
        if n.event.item_id not in visible
        and (n.event.is_client_visible or not user.is_client)
    }


# Notifications still to mail: not sent, not read in the lantern, not
# marked unread by hand there (specs/lantern.md)
MAILABLE = {
    "sent_at__isnull": True,
    "read_at__isnull": True,
    "marked_unread_at__isnull": True,
}

# Marked sent without a mail (``Notification.skipped``), still unread in
# the lantern
SKIPPED_UNREAD = {
    "skipped": True,
    "read_at__isnull": True,
    "marked_unread_at__isnull": True,
}


def _claim(pks, now):
    """Locks and marks the notifications as sent (skipping those another
    run is sending, and those read or marked unread in the lantern
    meanwhile); returns those claimed"""
    claimed = list(
        Notification.objects
        .select_for_update(skip_locked=True, of=("self",))
        .filter(pk__in=pks, **MAILABLE)
        .select_related("event__item__project", "event__actor", "user")
    )
    Notification.objects.filter(pk__in=[n.pk for n in claimed]).update(sent_at=now)
    return claimed


def sender_name(event):
    """The mail's sender: "Ada Example (Biwak)", or "Biwak" for an event
    without an actor"""
    if event.actor_id is None:
        return "Biwak"
    return _("%(name)s (Biwak)") % {"name": event.actor}


def build_mail(user, *, subject, template, context, from_name="Biwak", headers=None):
    """A mail to the person, plain text and HTML (``template`` plus ``.txt``
    and ``.html``), from ``"from_name" <DEFAULT_FROM_EMAIL>``, with a
    ``Message-ID`` (unless ``headers`` bring one) and ``Auto-Submitted``.
    The templates' ``can_reply`` says whether it has a ``Reply-To``,
    ``to_client`` whether it goes to a client, who isn't told "Clients can
    see this." (decided 2026-12-13 by the user: everything a client sees
    is visible to them)."""
    headers = {
        "Message-ID": make_msgid(domain=host()),
        "Auto-Submitted": "auto-generated",
    } | (headers or {})
    context = context | {
        "can_reply": "Reply-To" in headers,
        "to_client": user.is_client,
    }
    message = EmailMultiAlternatives(
        subject,
        render_to_string(f"{template}.txt", context),
        sender(from_name),
        [user.email],
        headers=headers,
    )
    message.attach_alternative(
        render_to_string(f"{template}.html", context), "text/html"
    )
    return message


def unsubscribe_headers(url, *, one_click=True):
    """``List-Unsubscribe``, with ``List-Unsubscribe-Post`` (RFC 8058) when
    a POST to the URL unsubscribes"""
    headers = {"List-Unsubscribe": f"<{url}>"}
    if one_click:
        headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    return headers


def _newest(notifications):
    return max(notifications, key=lambda n: (n.created_at, n.pk))


def _read_url(item, notifications):
    """The item's link, reading it when followed by the person signed in
    (``reading``, decided 2026-12-11 by the user): the token of the
    newest of its notifications"""
    return read_url(absolute(item.get_absolute_url()), _newest(notifications))


def item_mail(user, item, notifications):
    """One mail about one item, threaded per item"""
    entries = _entries(notifications, user)
    context = _item(item, user) | {
        "url": _read_url(item, notifications),
        "user": user,
        "entries": entries,
        "settings_url": absolute(reverse("settings")),
    }
    thread = f"<item-{item.pk}@{host()}>"
    return build_mail(
        user,
        subject=_("[%(project)s] %(title)s") % context,
        template="mails/notification",
        context=context,
        from_name=sender_name(entries[-1]["event"]),
        headers={"In-Reply-To": thread, "References": thread}
        | unsubscribe_headers(context["unsubscribe_url"])
        | (
            reply_to(user, item, events=[n.event for n in notifications])
            if item.is_commentable
            else {}
        ),
    )


def _batch(notifications, user):
    """Files uploaded together (``lantern.Batch``) for a mail: the line and
    the files, each linked; None when none is left"""
    from biwak.activity.lantern import Batch

    if not notifications:
        return None
    batch = Batch(
        sorted(notifications, key=lambda n: (n.created_at, n.pk), reverse=True)
    )
    by_item = {}
    for notification in notifications:
        by_item.setdefault(notification.event.item_id, []).append(notification)
    return {
        "batch": batch,
        "title": batch.title,
        "subject": batch.subject,
        # Reads what it told about (reading.read())
        "url": read_url(absolute(batch.url), batch=notifications),
        # To-dos assigned together may be of several projects
        "project": batch.project or "Biwak",
        "line": batch.line,
        "files": [
            {
                "title": mentions.title(item.title, item),
                "url": _read_url(item, by_item[item.pk]),
            }
            for item in batch.files
        ],
        "is_client_visible": any(item.is_client_visible for item in batch.files),
        "entries": [],
    }


def batch_mail(user, notifications):
    """One mail about files uploaded together (specs/files.md, "Uploading files"):
    "Ada uploaded 5 files to Minutes", the files linked; or about the to-dos
    of one "Assign…", "Due date…" or "Move…" (specs/handover.md): "Ada
    assigned you 23 to-dos", "Ada changed the dates of 23 to-dos", "Ada
    moved 23 to-dos to Launch" """
    context = _batch(notifications, user)
    if context is None:
        return None
    context |= {"user": user, "settings_url": absolute(reverse("settings"))}
    return build_mail(
        user,
        subject=_("[%(project)s] %(subject)s") % context,
        template="mails/batch",
        context=context,
        from_name=sender_name(notifications[0].event),
        # No item to unsubscribe from: the settings
        headers=unsubscribe_headers(context["settings_url"], one_click=False),
    )


def digest_heading(notifications):
    """ "What happened on 19. November 2026", or the days it covers when
    there's more than one (after a downtime, or switching to digests)"""
    days = sorted({timezone.localdate(n.created_at) for n in notifications})
    first, last = (
        date_format(days[0], "DATE_FORMAT"),
        date_format(days[-1], "DATE_FORMAT"),
    )
    if first == last:
        return _("What happened on %(day)s") % {"day": first}
    return _("What happened from %(first)s to %(last)s") % {
        "first": first,
        "last": last,
    }


def digest_mail(user, notifications, *, todos=None, short=True):
    """The digest (specs/notifications.md, "Digest"): with ``todos``
    (``digest.todos()``, the daily digest's) the person's to-dos needing
    them today and those they wait on first; then the notifications,
    those mentioning or assigning them in full (``digest.for_you()``),
    the rest one line per item (``short``; in full for the mail after
    quiet hours or being away of people getting a mail per change),
    grouped by project. None when there's nothing to say."""
    from biwak.activity.lantern import group_batches

    def key(notification):
        entry = getattr(notification, "batch_entry", None)
        batch = repr(entry) if entry else ""
        return (batch, 0 if batch else notification.event.item_id)

    group_batches(notifications)
    # The to-dos of one "Assign…" or "Due date…" across projects are one
    # entry (decided 2026-11-28), like the lantern's and the mail: under
    # their project, or "Biwak" for several (the mail's subject)
    batch_projects = {}
    for notification in notifications:
        if entry := getattr(notification, "batch_entry", None):
            batch_projects.setdefault(entry, set()).add(notification.event.item.project)

    def section(notification):
        entry = getattr(notification, "batch_entry", None)
        projects = batch_projects[entry] if entry else {notification.event.item.project}
        return next(iter(projects)) if len(projects) == 1 else None

    notifications = sorted(
        notifications,
        key=lambda n: (
            section(n) is None,
            str(section(n)).lower(),
            section(n).pk if section(n) else 0,
            *key(n),
        ),
    )
    for_you = []
    projects = []
    for project, by_project in groupby(notifications, section):
        items = []
        for (batch, _item_id), by_key in groupby(by_project, key):
            group = list(by_key)
            mine = any(digest.for_you(n) for n in group)
            if batch:
                # Files uploaded or to-dos assigned together: one entry
                entry = _batch(group, user) | {"short": short and not mine}
                (for_you if mine else items).append(entry)
                continue
            item = group[0].event.item
            if short and not mine:
                if line := digest.summary(group, user):
                    items.append({
                        "short": True,
                        "title": mentions.title(item.title, item),
                        "url": _read_url(item, group),
                        "line": line,
                        "is_client_visible": item.is_client_visible,
                    })
            elif entries := _entries(group, user):
                entry = _item(item, user) | {
                    "entries": entries,
                    "url": _read_url(item, group),
                }
                (for_you if mine else items).append(entry)
        if items:
            projects.append({"project": project or "Biwak", "items": items})
    # The to-do sections only enrich a digest with notifications (decided
    # 2026-11-23): nothing happened, no mail
    if not (for_you or projects):
        return None
    heading = digest_heading(notifications)
    context = {
        "user": user,
        "heading": heading,
        "for_you": for_you,
        "projects": projects,
        "settings_url": absolute(reverse("settings")),
        **(todos or {}),
    }
    return build_mail(
        user,
        subject=_("[Biwak] %(heading)s") % context,
        template="mails/digest",
        context=context,
        # No one-click unsubscribing from everything: the settings page
        headers=unsubscribe_headers(context["settings_url"], one_click=False),
    )


def _mail(user, pks, now, build, kind):
    """Claims the notifications, drops those the person mustn't get any
    more, builds the mail and puts it into the outbox in the same
    transaction, which sends it after the commit (specs/mail-sending.md).
    A mail which can't be built is logged and rolled back: its
    notifications stay unsent, and the others go out."""
    try:
        with transaction.atomic():
            return _prepare(user, pks, now, build, kind)
    except Exception:
        logger.exception("Building a notification mail failed")
        return False


def _prepare(user, pks, now, build, kind):
    from biwak.activity.notify import answers_not_wanted

    claimed = _claim(pks, now)
    if not claimed:
        return False
    # Completing and reopening not mailed yet, after the digest's midnight
    # too: what cancels out is never mailed, today or tomorrow. Those
    # marked sent without a mail and unread too, as in the lantern (found
    # 2026-11-29, verification: the reopening of a completion skipped
    # while the address bounced was mailed alone)
    others = done_neighbours(
        Notification.objects.filter(Q(**MAILABLE) | Q(**SKIPPED_UNREAD), user=user),
        claimed,
    )
    deliverable = _deliverable(claimed, user, others=others)
    # New answers of a question switched to the summary or to none since:
    # marked sent without a mail, like a dropped retry (decided 2026-12-05
    # by the user, verification round 18)
    unwanted = answers_not_wanted(user, deliverable)
    deliverable = [n for n in deliverable if n.pk not in unwanted]
    if others:
        hidden = _cancelled(claimed, others, user)
        Notification.objects.filter(
            Q(**MAILABLE) | Q(**SKIPPED_UNREAD),
            pk__in=[n.pk for n in others if n.event_id in hidden],
        ).delete()
    message = None
    if deliverable:
        with (
            translation.override(language_for(user)),
            mentions.reading_as(user),
        ):
            message = build(deliverable)
    sent = [n.pk for n in deliverable] if message else []
    # About an item trashed or hidden from them for now: kept, marked sent
    # without a mail (``skipped``), so restoring brings them back unread in the lantern,
    # not mailed late (decided 2026-11-28). The rest never sent: gone.
    unseen = _unseen(claimed, user) | unwanted
    Notification.objects.filter(
        pk__in={n.pk for n in claimed} - set(sent) - unseen
    ).delete()
    if unseen:
        Notification.objects.filter(pk__in=unseen).update(skipped=True)
    if message is None:
        return False
    items = {n.event.item_id for n in deliverable}
    # About one item: a retry checks they still see it (the outbox)
    about = (
        deliverable[0].event.item
        if kind == MailKind.NOTIFICATION and len(items) == 1
        else None
    )
    # Made when the notifications were claimed (``sent_at``); a retry
    # finds them by their ``mail`` (``outbox.sending._mailed()``)
    # Continuing mails the outbox built again (held, rebuilt): given up
    # after 24 hours of trying in all (``outbox.sending.tried()``)
    tried_for = max((n.tried_for for n in deliverable), default=None)
    row = outbox.send(
        message, kind, person=user, item=about, now=now, tried_for=tried_for
    )
    Notification.objects.filter(pk__in=sent).update(mail=row)
    return True


def _groups(notifications):
    """The mails of ``notifications`` for people getting a mail per change:
    per person and item, or one person's files uploaded into one folder
    (specs/files.md) chained as the lantern does (``lantern.chain()``);
    ``{(user ID, ("item" or "batch", key)): {"pks", "newest", "oldest",
    "more", "created"}}``, ``oldest`` the earliest ``waiting_since``,
    ``created`` when its items were created"""
    from biwak.activity.lantern import chain, todo_batch

    groups = {}
    chains = {}
    for (
        pk,
        user_id,
        item_id,
        batch,
        more,
        action,
        actor,
        project,
        parent,
        to_id,
        created_at,
        waiting_since,
        item_created_at,
    ) in notifications.order_by("created_at", "pk").values_list(
        "pk",
        "user",
        "event__item",
        "event__data__batch",
        "event__data__more",
        "event__action",
        "event__actor",
        "event__project",
        "event__item__parent",
        "event__data__to_id",
        "created_at",
        "waiting_since",
        "event__item__created_at",
    ):
        todos = todo_batch(action, actor, to_id) if batch else None
        if todos or (batch and action == Action.CREATED):
            # To-dos of one "Assign…", "Due date…" or "Move…" across
            # projects (specs/handover.md), else files uploaded together
            key = (user_id, *todos) if todos else (user_id, actor, project, parent)
            what = ("batch", (*key, chain(chains, key, batch, created_at)))
        else:
            what = ("item", item_id)
        group = groups.setdefault(
            (user_id, what),
            {
                "pks": [],
                "newest": (created_at, pk),
                "oldest": waiting_since,
                "more": False,
                "created": set(),
            },
        )
        group["pks"].append(pk)
        group["oldest"] = min(group["oldest"], waiting_since)
        group["created"].add(item_created_at)
        if (created_at, pk) >= group["newest"]:
            group["newest"], group["more"] = (created_at, pk), bool(more)
    return groups


def due(group, now):
    """Whether the mail (or push) of a group (``_groups()``) goes now: the
    newest change is ``MERGE_AFTER`` old, or the oldest waiting one
    ``WAIT_AT_MOST`` (a busy thread) and no item of it within its
    creation's minute (``feed.WITH_CREATION``: somebody taken off in it
    is forgotten then; found 2026-12-16 in verification round 33, a chain
    of "Assign…" batches mailed a to-do created seconds before); a batch
    of files still going up waits up to ``BATCH_WAIT`` after its newest
    file"""
    if uploading(group, now):
        return False
    newest = group["newest"][0]
    return newest <= now - MERGE_AFTER or (
        group["oldest"] <= now - WAIT_AT_MOST
        and not any(within_creations_minute(at, now) for at in group["created"])
    )


def within_creations_minute(created_at, now):
    """Whether an item created then is within its creation's minute now
    (``feed.WITH_CREATION``)"""
    return now - feed.WITH_CREATION < created_at <= now


def uploading(group, now):
    """Whether more files of the group's batch are still going up: up to
    ``BATCH_WAIT`` after its newest file"""
    return group["more"] and group["newest"][0] > now - BATCH_WAIT


def _builder(user, kind):
    """What builds the mail of a group (``_groups()``)"""
    if kind == "batch":
        return lambda notifications: batch_mail(user, notifications)
    return lambda notifications: item_mail(
        user, notifications[0].event.item, notifications
    )


def hold(now):
    """Notifications of people whose mails wait now (quiet hours, away;
    specs/quiet-hours.md) are marked as held; returns those people's IDs,
    whose mails don't go now"""
    from biwak.accounts.quiet import mails_held

    people = User.objects.filter(
        Q(quiet_hours=True) | Q(away_until__gte=timezone.localdate(now)),
        mail_delivery__in=[MailDelivery.EACH, MailDelivery.DIGEST],
        mail_undeliverable_at__isnull=True,
        pk__in=Notification.objects.filter(**MAILABLE).values("user"),
    )
    held = [user for user in people if mails_held(user, now)]
    # Held since before the last 07:00 (with quiet hours: the last start of
    # the working time): still held after it, so the digest after it has
    # passed waits for the next (``send_mails()``)
    by_release = {}
    for user in held:
        by_release.setdefault(_last_release(user, now), []).append(user.pk)
    for release, ids in by_release.items():
        Notification.objects.filter(
            Q(held_at__isnull=True) | Q(held_at__lt=release),
            user__in=ids,
            **MAILABLE,
        ).update(held_at=now)
    return {user.pk for user in held}


def hold_before_release(user, now=None):
    """What ``hold()`` does for the person, now, before a change that may
    end the waiting ("I'm back", quiet hours turned off or the working
    time changed): what waited goes at the next release after the change,
    also when no ``send_mails`` run held it since the last one (found
    2026-11-29, verification round 5: cron down, it went at once). Nothing
    when their mails don't wait now."""
    from biwak.accounts.quiet import mails_held

    now = now or timezone.now()
    if user.mail_delivery == MailDelivery.NONE or not mails_held(user, now):
        return
    # Held now, whatever the release was before the change: the one after
    # it may be another (quiet hours off: 07:00, not the working time)
    Notification.objects.filter(user=user, **MAILABLE).update(held_at=now)


def _last_release(user, now):
    """When a digest person's held notifications last could have gone: the
    last start of their working time with quiet hours (decided 2026-11-29
    by the user, verification round 5), else the last 07:00"""
    from biwak.accounts.quiet import last_working_start

    if user.quiet_hours:
        return last_working_start(user, now) or _last_digest_time(now)
    return _last_digest_time(now)


def _last_digest_time(now):
    """The last 07:00 (``DIGEST_AT``) up to ``now``"""
    local = timezone.localtime(now)
    day = local.date()
    if local.time() < DIGEST_AT:
        day -= dt.timedelta(days=1)
    return timezone.make_aware(dt.datetime.combine(day, DIGEST_AT))


def _send_held(unsent, now):
    """What waited for the working time or the return (specs/quiet-hours.md)
    of people getting a mail per change: one mail, the digest's form, or
    the usual mail when it's about one item (or batch) only. A batch of
    files still going up isn't held any more: it waits its usual time
    (``due()``, decided 2026-11-29 by the user, verification: its first
    files went at the working time's start, the rest in a mail of their
    own). Only the groups (an item, a batch) whose newest change is
    ``MERGE_AFTER`` old, what came since its holding included: one with a
    change of the last minutes isn't held any more, and waits as a whole
    from now, as a new change does (found 2026-12-14 in verification round
    32: released at once, a mail went within a to-do's minute, before
    somebody taken off in it was forgotten; decided 2026-12-16 by the user,
    verification round 33: releasing only the older changes split one
    item's into two mails)."""
    count = 0
    by_user = {}
    waiting = []
    held = unsent.filter(held_at__isnull=False, user__mail_delivery=MailDelivery.EACH)
    held_pks = set(held.values_list("pk", flat=True))
    if not held_pks:
        return 0
    their = unsent.filter(
        user__mail_delivery=MailDelivery.EACH, user__in=held.values("user")
    )
    for (user_id, what), group in _groups(their).items():
        if held_pks.isdisjoint(group["pks"]):
            # Nothing of it held: it waits as usual (``due()``)
            continue
        if uploading(group, now) or group["newest"][0] > now - MERGE_AFTER:
            waiting += group["pks"]
            continue
        by_user.setdefault(user_id, []).append((what, group))
    if waiting:
        Notification.objects.filter(
            pk__in=held_pks.intersection(waiting), **MAILABLE
        ).update(held_at=None, waiting_since=now)
    users = User.objects.in_bulk(by_user)
    for user_id, groups in by_user.items():
        user = users[user_id]
        if len(groups) == 1:
            ((kind, _key), group) = groups[0]
            count += _mail(
                user, group["pks"], now, _builder(user, kind), MailKind.NOTIFICATION
            )
        else:
            count += _mail(
                user,
                [pk for _what, group in groups for pk in group["pks"]],
                now,
                lambda notifications, user=user: digest_mail(
                    user, notifications, short=False
                ),
                MailKind.DIGEST,
            )
    return count


def _digest_due(user, local):
    """At 07:00, or with quiet hours at the start of the working time
    (``hold()`` keeps them back outside it)"""
    return user.quiet_hours or local.time() >= DIGEST_AT


def _whole_batches(unsent, pks, now):
    """The digest's notifications with the rest of the batches of files
    among them (those after midnight, or not held), None while one is
    still going up (``uploading()``): the digest waits for it (decided
    2026-11-29 by the user, verification round 6: it took the part held
    or from before midnight, the rest came the next day)"""
    batches = set(
        Notification.objects.filter(
            pk__in=pks, event__action=Action.CREATED, event__data__has_key="batch"
        ).values_list("event__data__batch", flat=True)
    )
    if not batches:
        return pks
    pks = set(pks) | set(
        unsent.filter(
            event__action=Action.CREATED, event__data__batch__in=batches
        ).values_list("pk", flat=True)
    )
    groups = _groups(Notification.objects.filter(pk__in=pks))
    if any(
        what[0] == "batch" and uploading(group, now)
        for (_user, what), group in groups.items()
    ):
        return None
    return sorted(pks)


def _not_too_new(pks, now):
    """The digest's notifications but those about an item within its
    creation's minute (``feed.WITH_CREATION``, as ``due()``), which wait
    for the next digest as held after this one (``held_at``; found
    2026-12-16 in verification round 33: held, a to-do of the last seconds
    was in the digest at the start of the working time, before somebody
    taken off in it was forgotten)"""
    newer = Notification.objects.filter(
        pk__in=pks,
        event__item__created_at__gt=now - feed.WITH_CREATION,
        event__item__created_at__lte=now,
        **MAILABLE,
    )
    left_out = set(newer.values_list("pk", flat=True))
    if left_out:
        Notification.objects.filter(pk__in=left_out).update(held_at=now)
    return [pk for pk in pks if pk not in left_out]


def send_mails(*, now=None):
    """Sends what's due; returns how many mails. Notifications read in the
    lantern before they're due are left out (and kept, the lantern lists
    them); a mail with nothing left isn't sent (specs/lantern.md). Those of
    people in quiet hours or away wait (specs/quiet-hours.md)."""
    now = now or timezone.now()
    # Not to addresses which bounced (specs/mail-sending.md): their
    # notifications wait, like those of people who want no mails
    unsent = Notification.objects.filter(
        **MAILABLE, user__mail_undeliverable_at__isnull=True
    ).exclude(user__in=hold(now))
    count = _send_held(unsent, now)

    # Each change, once the newest of its group is 10 minutes old
    groups = _groups(
        unsent.filter(held_at__isnull=True, user__mail_delivery=MailDelivery.EACH)
    )
    users = User.objects.in_bulk({user_id for user_id, _item_id in groups})
    for (user_id, (kind, _key)), group in groups.items():
        if not due(group, now):
            continue
        user = users[user_id]
        count += _mail(
            user, group["pks"], now, _builder(user, kind), MailKind.NOTIFICATION
        )

    # Digests: at 07:00 (with quiet hours: at the start of the working
    # time), the unsent notifications of the days before and what waited;
    # without quiet hours what waited goes with the first 07:00 after it
    # stopped waiting (``hold()`` moves ``held_at`` past each 07:00 it
    # still waits: decided 2026-11-29 by the user, verification round 4,
    # it went at once on "I'm back" or turning quiet hours off)
    local = timezone.localtime(now)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    waiting = unsent.filter(
        Q(user__quiet_hours=True, held_at__isnull=False)
        | Q(created_at__lt=midnight, held_at__isnull=True)
        | Q(created_at__lt=midnight, user__quiet_hours=True)
        | Q(held_at__lt=_last_digest_time(now)),
        user__mail_delivery=MailDelivery.DIGEST,
    )
    if local.time() < DIGEST_AT:
        waiting = waiting.filter(user__quiet_hours=True)
    digests = {}
    held = {}
    for pk, user_id, held_at in waiting.values_list("pk", "user", "held_at"):
        digests.setdefault(user_id, []).append(pk)
        if held_at is not None:
            held.setdefault(user_id, []).append((pk, held_at))
    users = User.objects.in_bulk(digests)
    today = local.date()
    for user_id, found in digests.items():
        user = users[user_id]
        if not _digest_due(user, local):
            continue
        pks = found
        if user.quiet_hours and held.get(user_id):
            # With quiet hours, what waited goes at the next start of the
            # working time after it stopped waiting, not at once on "I'm
            # back" (decided 2026-11-29 by the user, verification round 5)
            release = _last_release(user, now)
            later = {pk for pk, held_at in held[user_id] if held_at >= release}
            pks = [pk for pk in found if pk not in later]
        pks = _not_too_new(pks, now)
        if not pks:
            continue
        pks = _whole_batches(unsent.filter(user=user), pks, now)
        if pks is None:
            continue
        count += _mail(
            user,
            pks,
            now,
            lambda notifications, user=user: digest_mail(
                user, notifications, todos=digest.todos(user, today)
            ),
            MailKind.DIGEST,
        )
    # Stale to-dos about to be marked obsolete (specs/stale-todos.md),
    # whatever the delivery except none
    count += stale.send_warnings(now)
    return count
