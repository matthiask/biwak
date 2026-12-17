import datetime as dt
from contextlib import contextmanager
from contextvars import ContextVar

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce, Greatest
from django.utils import timezone
from django.utils.translation import gettext

from biwak.accounts.models import MailDelivery, NotificationLevel
from biwak.activity.models import (
    Action,
    Event,
    LevelOverride,
    Notification,
    Subscription,
    Unsubscription,
)
from biwak.items.models import Item, Kind, Todo
from biwak.live import announce
from biwak.projects.locks import lock_projects, lock_projects_of
from biwak.projects.models import Project


# What may take away who sees or edits docs: their open editors check again
# (specs/collaboration.md)
ACCESS_CHANGES = {
    Action.MOVED,
    Action.VISIBILITY_CHANGED,
    Action.TRASHED,
    Action.ARCHIVED,
    Action.EDITED_PROJECT,
    Action.REMOVED,
    Action.LEFT,
}

# Events only staff see, also on items visible to clients: public links
# (specs/public-links.md, decided 2026-11-22). Recorded as internal, so
# every way clients read events (the feeds, the API, live updates) leaves
# them out.
STAFF_ONLY = {Action.SHARED_PUBLICLY, Action.STOPPED_SHARING}

# An edit within this time of the person's last edit of the item updates
# that event instead of writing a new one ("once per editing session")
EDIT_SESSION = dt.timedelta(minutes=10)


def was_internal(event):
    """Whether the event happened out of clients' sight because of its
    item (internal then, or what it reacts to was), for replying by mail
    (``inbound.tokens.reply_to()``): not the staff-only actions, internal
    on visible items too (``STAFF_ONLY``, keeping a stale to-do open,
    Biwak marking one obsolete)"""
    if event.is_client_visible or event.action in STAFF_ONLY:
        return False
    if event.action == Action.KEPT:
        return False
    return not (event.action == Action.MARKED_OBSOLETE and event.actor_id is None)


def _mergeable(earlier, data):
    """Whether an edit merges into the earlier edit event: always, unless
    exactly one of them is part of a batch ("Due date…" of several
    to-dos, told as "changed the dates of 3 to-dos"); then only when the
    other one changed nothing but fields the batch changed too, so no
    other change is hidden in the batch's line (decided 2026-11-23). Never
    an import's own change (``importing(noted=)``) into a person's edit or
    the other way round: the doc's edit undoing its creator's in Biwak is
    in the creator's name too (decided 2026-11-28)."""
    if earlier.get("imported") != data.get("imported"):
        return False
    # A change of a check-in's people asked is a line of its own, naming
    # them (``people_was``; decided 2026-11-28, specs/checkins.md)
    if ("people_was" in earlier) != ("people_was" in data):
        return False
    if ("batch" in earlier) == ("batch" in data):
        return True
    batch, other = (earlier, data) if "batch" in earlier else (data, earlier)
    return set(other.get("fields", [])) <= set(batch.get("fields", []))


# What an import switches (``importing()``): nobody is told, and events carry
# the original time
_quiet = ContextVar("events_quiet", default=False)
_occurred_at = ContextVar("events_occurred_at", default=None)
_importing = ContextVar("events_importing", default=False)
# What the importer changes in its own name, not Basecamp's history: the
# events say where it came from (``data["imported"]``)
_noted = ContextVar("events_noted", default=None)


@contextmanager
def importing(*, at=None, noted=None):
    """For the importer (specs/import-basecamp.md): events recorded inside
    notify nobody, and carry ``at`` (when given) instead of now. Nested
    uses replace ``at``; the quiet part stays. Inside, the operations also
    accept inactive people (assigning, subscribing, memberships): the
    importer creates people without an account inactive (decided
    2026-11-21). The projects' activity times aren't touched per event:
    the importer recomputes them once per project
    (``projects.operations.recompute_activity()``, decided 2026-11-23).
    ``noted`` ("basecamp"): the events are the import's own doing, now,
    and say so (``data["imported"]``, decided 2026-11-27)."""
    quiet = _quiet.set(True)
    importer = _importing.set(True)
    occurred = _occurred_at.set(at if at is not None else _occurred_at.get())
    note = _noted.set(noted)
    try:
        yield
    finally:
        _noted.reset(note)
        _importing.reset(importer)
        _occurred_at.reset(occurred)
        _quiet.reset(quiet)


@contextmanager
def not_importing():
    """Leaves ``importing()`` for a while: what people did themselves in
    the middle of an import (their typing saved before the import's doc
    update, decided 2026-11-29 by the user, verification round 5) is
    theirs, now, and tells people as usual"""
    quiet = _quiet.set(False)
    importer = _importing.set(False)
    occurred = _occurred_at.set(None)
    note = _noted.set(None)
    try:
        yield
    finally:
        _noted.reset(note)
        _importing.reset(importer)
        _occurred_at.reset(occurred)
        _quiet.reset(quiet)


def is_importing():
    """Whether we're inside ``importing()``: inactive people are accepted"""
    return _importing.get()


def read_by_acting(actor, *items):
    """The person acted on the item (completed it, commented, reacted, …):
    their notifications of it (or them) are read (``lantern.read()``, specs/lantern.md,
    "Reading by acting"). Not for the importer, which acts as other people
    (inside ``importing()``)."""
    if is_importing():
        return
    from biwak.activity import lantern

    lantern.read(actor, items=items)


def record(*, actor, action, project, item=None, internal=False, **data):
    """Writes the event; after the commit, ``notify()`` decides who's told
    (project events notify nobody). The event stores whether the item is
    visible to clients now (read from the database, not the instance);
    edits only merge into an event of the same visibility, so an event
    clients see never takes in what happened while the item was internal.
    ``STAFF_ONLY`` events are internal whatever the item, and so are
    ``internal`` ones (a reaction to a completing clients didn't see). An
    item's event goes to the item's project in the database too, not the
    instance's (found 2026-11-28, verification: an edit right after a
    move to another project was recorded in the old one)."""
    visible = False
    project_id = project.pk
    if _noted.get():
        data["imported"] = _noted.get()
    if item is not None:
        data.setdefault("title", item.title)
        stored = (
            Item.objects
            .filter(pk=item.pk)
            .values("project_id", "is_client_visible")
            .first()
        )
        if stored is not None:
            project_id = stored["project_id"]
        visible = (
            not internal
            and action not in STAFF_ONLY
            and stored is not None
            and stored["is_client_visible"]
        )
    # Held already by the operation, which takes it first (before any row
    # lock or write: ``lock_projects()``); taken here otherwise, which the
    # order check refuses in tests when it wrote before
    lock_projects(project_id)
    now = _occurred_at.get() or timezone.now()
    event = None
    # Edits merge, and so do moves between the groups of a list (board
    # columns, decided 2026-11-21): dragging back and forth is one event
    group_move = action == Action.MOVED and "group" in data
    if (action == Action.EDITED or group_move) and item is not None:
        events = Event.objects.filter(
            item=item,
            actor=actor,
            action=action,
            is_client_visible=visible,
            created_at__gte=now - EDIT_SESSION,
            # Never a later one: an import's change at Basecamp's time
            # would take the person's edit of today back with it
            created_at__lte=now,
        ).exclude(
            # Nor one mailed already (``mails.WAIT_AT_MOST``, the digest):
            # what follows is new, told and mailed again (decided
            # 2026-11-28, verification round 3). Marked sent without a mail
            # isn't mailed (decided 2026-11-29 by the user, verification
            # round 5: somebody unsubscribing split the edits)
            Exists(
                Notification.objects.filter(
                    event=OuterRef("pk"), sent_at__isnull=False, skipped=False
                )
            )
        )
        if action == Action.EDITED:
            # A change of a check-in's people asked merges only with the
            # actor's last one, other edits with theirs: the form saving
            # both never merged with its next save (decided 2026-11-29 by
            # the user, verification round 4, ``_mergeable()``)
            events = events.filter(
                Q(data__has_key="people_was")
                if "people_was" in data
                else ~Q(data__has_key="people_was")
            )
        if group_move:
            # Only into the actor's newest move of the item, and only when
            # that one is a column move: never across a move to another
            # list (found 2026-11-28, verification)
            latest = (
                Event.objects
                .filter(item=item, actor=actor, action=action, created_at__lte=now)
                .order_by("-created_at", "-pk")
                .values_list("pk", "data")
                .first()
            )
            if latest is None or "group" not in latest[1]:
                events = events.none()
            else:
                events = events.filter(pk=latest[0])
        event = events.order_by("-created_at", "-pk").first()
        if event is not None and not _mergeable(event.data, data):
            event = None
    if event is not None:
        event.created_at = now
        # Merged edits list everything they changed
        fields = [*event.data.get("fields", []), *data.get("fields", [])]
        # The first "was" stays
        data = {
            k: v
            for k, v in data.items()
            if not (k.endswith("_was") and k in event.data)
        }
        event.data |= data
        if fields:
            event.data["fields"] = list(dict.fromkeys(fields))
        event.save(update_fields=["created_at", "data"])
    else:
        event = Event.objects.create(
            project_id=project_id,
            item=item,
            actor=actor,
            action=action,
            data=data,
            is_client_visible=visible,
            created_at=now,
        )
    if action != Action.REACTED and actor is not None and not is_importing():
        # A reaction isn't activity of the project (decided by the building
        # agent, 2026-11-20), nor a change by nobody (decided 2026-11-29
        # by the user, verification round 4); an import recomputes them at
        # the end
        _touch_project(event)
    # Before announcing the change (both after the commit, in this order):
    # a page losing access closes before it hears of the change, since the
    # channel layer keeps the order of one sender's messages (the pages
    # check again before passing anything on too). Pinned by
    # biwak/live/test_announce.py. Also while importing: taking access
    # away is never quiet.
    if action in ACCESS_CHANGES:
        from biwak.collab import live

        live.check_access(project=project_id)
    if item is not None and not _quiet.get():
        from biwak.activity.notify import notify

        transaction.on_commit(lambda: notify(event.pk), robust=True)
        # The open pages of the item and its parent (specs/lantern.md)
        announce.changed(
            item, action=action, actor=actor, visible=event.is_client_visible
        )
    return event


def _touch_project(event):
    """The stored activity times (specs/projects-overview.md), one UPDATE:
    every event counts for staff, only events visible to clients for
    clients (not project events, not internal items)"""
    when = event.created_at
    changes = {"last_activity_at": Greatest("last_activity_at", when)}
    if event.is_client_visible:
        changes["last_client_activity_at"] = Greatest("last_client_activity_at", when)
    Project.objects.filter(pk=event.project_id).update(**changes)


def subscribe(user, item, *, added_by=None, explicit=True, even_inactive=False):
    """Subscribes a person. Automatic subscriptions (``explicit=False``,
    e.g. commenting) respect an earlier unsubscribing; explicit ones
    (subscribing, being assigned or mentioned) override it. Inactive people
    only inside ``importing()``, or ``even_inactive`` where their
    subscriptions are judged as if they were active (the people asked
    getting sight back, specs/checkins.md; the to-dos assigned to them when
    activated, specs/activation.md). Integrations never: they poll what
    they made and are never told (decided 2026-12-17 by the user, issue
    #15); returns None."""
    if user.is_integration:
        return None
    if not user.is_active and not is_importing() and not even_inactive:
        raise ValueError("Inactive people can't be subscribed.")
    if explicit:
        Unsubscription.objects.filter(user=user, item=item).delete()
    elif Unsubscription.objects.filter(user=user, item=item).exists():
        return None
    subscription, _created = Subscription.objects.get_or_create(
        user=user,
        item=item,
        defaults={"added_by": added_by if added_by != user else None},
    )
    return subscription


def bring_back(user, item):
    """The item's events leave the person out (``unmentioned``,
    ``notify.forget_mentions()``) only while the removed mention was their
    one reason to be told: subscribing, being assigned or commenting later
    brings them back (decided 2026-12-02 by the user, verification round
    12). The same for those a change took off within the creation's
    minute (``replaced``, ``notify.keep_out()``): a merged edit tells them
    again."""
    keys = ["unmentioned", "replaced"]
    # One query for both keys (the importer's budget, ``QueriesTest``)
    found = Q()
    for key in keys:
        found |= Q(**{f"data__{key}__contains": [user.pk]})
    for event in Event.objects.filter(found, item=item):
        for key in keys:
            if user.pk not in event.data.get(key, ()):
                continue
            rest = [pk for pk in event.data[key] if pk != user.pk]
            if rest:
                event.data[key] = rest
            else:
                del event.data[key]
        event.save(update_fields=["data"])


def locked_seen(user, item):
    """The item's project's lock (``lock_projects_of()``), and ``Gone``
    when the person doesn't see the item anymore (decided 2026-11-29 by the
    user, verification round 10: subscribed meanwhile without access)"""
    lock_projects_of(item)
    if not Item.objects.visible_to(user, drafts=True).filter(pk=item.pk).exists():
        from biwak.items.operations import Gone

        raise Gone


@transaction.atomic
def subscribe_oneself(user, item):
    """The person's own "Subscribe" (the pages, the API): under the item's
    project lock, ``Gone`` when they don't see it anymore"""
    locked_seen(user, item)
    subscription = subscribe(user, item)
    bring_back(user, item)
    return subscription


class StillAssigned(ValueError):
    """Somebody assigned to a to-do can't unsubscribe from it"""

    def __init__(self):
        super().__init__(
            gettext("You're assigned, so you hear about it. Unassign yourself first.")
        )


def is_assigned(user, item):
    """Whether the person is assigned to the to-do (specs/notifications.md,
    "Assigned means subscribed")"""
    return (
        item.kind == Kind.TODO
        and Todo.assignees.through.objects.filter(todo_id=item.pk, user=user).exists()
    )


# The note of "Tell them now" is one line
NOTE_LENGTH = 200


def subscribable_people(item, by):
    """Whom ``by`` may subscribe to the item: the active people who can see
    it (``mentions.mentionable_people()``), and for clients and externals
    only those they may know (``mentions.known_to()``), as everywhere;
    not ``by`` themselves, who has their own button"""
    from biwak.activity import mentions

    people = mentions.known_to(mentions.mentionable_people(item), item.project, by)
    return people.exclude(pk=by.pk)


@transaction.atomic
def share(item, people, *, actor, notify=False, note="", unattended=False):
    """Subscribes people to the item, ``added_by`` the actor (explicitly: it
    overrides an earlier unsubscribing, like assigning); ``ValueError`` for
    anybody who isn't in ``subscribable_people()``. With ``notify`` ("Tell
    them now") the ``shared`` event tells each of them at once, with the
    note (one line, ``NOTE_LENGTH`` characters at most), whatever their
    level. Returns the people, newly subscribed or not. ``Gone`` when the
    actor can't see it anymore, unless it's ``unattended`` (a doc's
    creator who never answered "Tell people about it?",
    ``files.operations.tell_unanswered()``: still the actor when they
    can't, specs/files.md)."""
    from biwak.items import visibility

    note = " ".join(note.split())
    if len(note) > NOTE_LENGTH:
        raise ValueError(f"The note has at most {NOTE_LENGTH} characters.")
    # Who sees it decided on the item read again under its root's lock,
    # as a switch and a move take it (found 2026-11-29, verification round
    # 7: a client was subscribed to an item made internal meanwhile)
    visibility.lock_roots(item)
    item.refresh_from_db(fields=["project", "is_client_visible"])
    # The actor too: a client sharing what was made internal meanwhile
    # told others "Cleo wants you to see this" (found 2026-11-29,
    # verification round 8)
    if (
        not unattended
        and not Item.objects.visible_to(actor).filter(pk=item.pk).exists()
    ):
        from biwak.items.operations import Gone

        raise Gone
    people = list(dict.fromkeys(people))
    allowed = set(
        subscribable_people(item, actor)
        .filter(pk__in=[u.pk for u in people])
        .values_list("pk", flat=True)
    )
    for user in people:
        if user.pk not in allowed:
            raise ValueError(
                gettext("%(person)s can't be subscribed to this.") % {"person": user}
            )
    for user in people:
        subscribe(user, item, added_by=actor)
        bring_back(user, item)
    if people and notify:
        record(
            actor=actor,
            action=Action.SHARED,
            project=item.project,
            item=item,
            people=[u.pk for u in people],
            **({"note": note} if note else {}),
        )
    return people


@transaction.atomic
def unsubscribe(user, item):
    """The one check (decided 2026-11-21): ``StillAssigned`` while the
    person is assigned to the to-do; the pages, the mail link, the API and
    the CLI all come through here. Decided under the item's project lock,
    which assigning takes (decided 2026-11-29 by the user, verification
    round 10: assigned at the same moment, they were left unsubscribed)."""
    lock_projects_of(item)
    if is_assigned(user, item):
        raise StillAssigned
    Subscription.objects.filter(user=user, item=item).delete()
    Unsubscription.objects.get_or_create(user=user, item=item)
    _skip_waiting(user, item)


def _skip_waiting(user, item):
    """What waits to be mailed or pushed about the item isn't sent any
    more, marked sent and pushed without a mail (``Notification.skipped``,
    still in the lantern), like what comes after unsubscribing (decided
    2026-11-29 by the user, verification round 4); what tells them anyway
    still goes: mentions of them, assigning them, reactions to theirs,
    sharing with them (``notify.wanting()``). Also what waits about the
    items in it they'd hear of only through it: a question's answers, a
    list's new to-dos and column moves, a folder's new posts, unless
    they're subscribed to that item themselves (decided 2026-11-29 by the
    user, verification round 5)."""
    _skip(_skipped(user, item, Notification.objects.filter(user=user, sent_at=None)))


def _skipped(user, item, notifications):
    """Those of ``notifications`` (the person's) unsubscribing from the item
    skips (``_skip_waiting()``), their IDs"""
    inside = list(Item.objects.descendants(item).values_list("pk", flat=True))
    waiting = list(
        notifications.filter(
            Q(event__item=item)
            | Q(event__item__in=inside)
            | Q(event__data__to_id=item.pk)
        ).values_list("pk", "event__item", "event__action", "event__data")
    )
    subscribed = set(
        Subscription.objects.filter(
            user=user, item__in={pk for _n, pk, _a, _d in waiting} - {item.pk}
        ).values_list("item", flat=True)
    )
    return [
        pk
        for pk, item_id, action, data in waiting
        # A move into the list tells only its watchers (``notify.moved_in()``)
        if (
            item_id == item.pk
            or item_id not in subscribed
            or data.get("to_id") == item.pk
        )
        and action not in {Action.REACTED, Action.SHARED}
        and user.pk not in data.get("mentioned", ())
        and not (action == Action.ASSIGNED and user.pk in data.get("assignees", ()))
    ]


def _skip(pks):
    if pks:
        now = timezone.now()
        Notification.objects.filter(pk__in=pks).update(
            sent_at=now, skipped=True, pushed_at=Coalesce("pushed_at", now)
        )


def unsubscribed_since(user, notifications):
    """Those of the person's ``notifications`` (mailed, about to be put
    back: ``outbox.sending``) about items they unsubscribed from since the
    notifications were made which unsubscribing would have skipped
    (``_skip_waiting()``), their IDs: they were marked mailed then, and
    unsubscribing passed them by (found 2026-12-05, verification round 18:
    a digest built again after a failed attempt named them)"""
    notifications = list(notifications)
    if not notifications:
        return set()
    since = min(n.created_at for n in notifications)
    among = Notification.objects.filter(pk__in=[n.pk for n in notifications])
    skipped = set()
    for unsubscription in Unsubscription.objects.filter(
        user=user, created_at__gt=since
    ).select_related("item"):
        skipped.update(_skipped(user, unsubscription.item, among))
    return skipped


def skip_unsubscribed(user, notifications):
    """The person's ``notifications`` put back to be mailed again are
    skipped as unsubscribing skips what waits, for the items they
    unsubscribed from since (``unsubscribed_since()``)"""
    _skip(unsubscribed_since(user, notifications))


def is_subscribed(user, item):
    return Subscription.objects.filter(user=user, item=item).exists()


@transaction.atomic
def set_notification_settings(
    user,
    *,
    level=None,
    delivery=None,
    favicon=None,
    quiet_hours=None,
    working_days=None,
    working_from=None,
    working_until=None,
):
    """The person's level, mail delivery, whether the tab's icon shows
    unread notifications and the quiet hours (specs/quiet-hours.md), what's
    given; raises ``ValidationError`` for working hours which end before
    they start or quiet hours without working days"""
    fields = []
    timing = any(
        value is not None
        for value in [quiet_hours, working_days, working_from, working_until]
    )
    if timing:
        from biwak.activity.mails import hold_before_release

        # What waits now goes at the next release after the change
        hold_before_release(user)
    if favicon is not None:
        user.lantern_in_favicon = favicon
        fields.append("lantern_in_favicon")
    if level is not None:
        user.notification_level = NotificationLevel(level)
        fields.append("notification_level")
    if delivery is not None:
        if (
            user.mail_delivery in {MailDelivery.NONE, MailDelivery.DIGEST}
            and delivery == MailDelivery.EACH
        ):
            # What piled up (or waited for the next digest) goes as one
            # mail in the digest's form, a mail per change from then on
            # (decided 2026-11-28): held, like what waited for quiet hours
            # (``mails._send_held()``)
            from biwak.activity.mails import MAILABLE
            from biwak.activity.models import Notification

            Notification.objects.filter(
                user=user, held_at__isnull=True, **MAILABLE
            ).update(held_at=timezone.now())
        elif user.mail_delivery == MailDelivery.EACH and delivery != MailDelivery.EACH:
            # Nothing waits to go at once any more: with the next digest
            # (found 2026-11-28, verification round 2: switching back
            # sent a digest right away)
            from biwak.activity.mails import MAILABLE
            from biwak.activity.models import Notification

            Notification.objects.filter(
                user=user, held_at__isnull=False, **MAILABLE
            ).update(held_at=None)
        user.mail_delivery = MailDelivery(delivery)
        fields.append("mail_delivery")
    if quiet_hours is not None:
        user.quiet_hours = bool(quiet_hours)
        fields.append("quiet_hours")
    if working_days is not None:
        user.working_days = _working_days(working_days)
        fields.append("working_days")
    if working_from is not None:
        user.working_from = working_from
        fields.append("working_from")
    if working_until is not None:
        user.working_until = working_until
        fields.append("working_until")
    if user.working_from >= user.working_until:
        raise ValidationError(gettext("The working hours end after they start."))
    if user.quiet_hours and not user.working_days:
        raise ValidationError(gettext("Choose at least one working day."))
    if fields:
        user.save(update_fields=fields)
    if timing:
        from biwak.outbox.sending import follow_release

        # The mails held for the working time go at the next release now
        follow_release(user)


def _working_days(days):
    """Sorted, without repeats; raises ``ValidationError`` for others than
    0 to 6"""
    days = sorted(set(days))
    if any(day not in range(7) for day in days):
        raise ValidationError(gettext("Working days are 0 (Monday) to 6 (Sunday)."))
    return days


@transaction.atomic
def set_level_override(user, level, *, project=None, item=None):
    """Overrides the person's level for a project or a list (and what's new
    in it); ``level`` None removes the override. Other items have no level:
    subscribing is the switch (specs/notifications.md, "Subscriptions").
    "Everything" for a list subscribes to it too: watching it (decided
    2026-11-26, "Watching a list"); other levels unsubscribe nobody."""
    if (project is None) == (item is None):
        raise ValueError("A project or an item, not both")
    if item is not None and item.kind != Kind.LIST:
        raise ValueError("Only lists have a level")
    if item is not None:
        # Its "Everything" subscribes them: under its project's lock, seen
        # (decided 2026-11-29 by the user, verification round 10)
        locked_seen(user, item)
    target = {"project": project} if project is not None else {"item": item}
    if level is None:
        LevelOverride.objects.filter(user=user, **target).delete()
        return None
    override, _created = LevelOverride.objects.update_or_create(
        user=user, **target, defaults={"level": NotificationLevel(level)}
    )
    if item is not None and level == NotificationLevel.EVERYTHING:
        subscribe(user, item)
    return override
