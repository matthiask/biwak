"""Push notifications (specs/web-push.md): being mentioned and being
assigned, pushed to the person's devices through the browsers' push
services once the mails' merge window has passed. ``send_mails`` runs
``send_due()`` every minute; nothing is pushed on requests or in threads,
but the test push of the settings' "Send a test" (``send_test()``).

Not pushed: what the person read in the lantern already, their own
actions. Judged when it would go (decided 2026-11-28 by the user,
verification round 2): outside the working time it waits for its start,
while away it's dropped (nothing later: the lantern has it). At most one
push per notification, given up 12 hours after it's due at the latest
(``mails.WAIT_AT_MOST`` after it was made) or, held by quiet hours, after
the next start of the working time (decided 2026-12-17 by the user, review
of the notification code; counted from when it's due, verification round
36: ``expired()``)."""

import datetime as dt
import json
import logging
from typing import NamedTuple

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, F, Func, JSONField, OuterRef, Q
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone, translation

from biwak.accounts.languages import language_for
from biwak.accounts.models import PushSubscription, User
from biwak.activity import mails, mentions
from biwak.activity.models import Action, Notification
from biwak.activity.reading import read_url
from biwak.api_conventions import absolute


logger = logging.getLogger(__name__)

# How long a push service keeps a push for a device which is offline
# (decided 2026-11-22); a push not delivered meanwhile is dropped. A
# notification isn't pushed any more this long after it's due at the
# latest, or after the next start of the working time when that's later
# (``expired()``, decided 2026-12-17 by the user, review of the
# notification code, and verification round 36)
TTL = dt.timedelta(hours=12)
# How far back ``pending()`` looks: the 12 hours after the next start of
# the working time, a week away at most (``quiet.next_release()``)
LOOK_BACK = TTL + dt.timedelta(days=8)
# The test push: a late "it works" says nothing (decided 2026-11-23)
TEST_TTL = dt.timedelta(minutes=1)
# One request to a push service
TIMEOUT = 10


def enabled():
    """Pushes need the VAPID key pair (``WEBPUSH_VAPID_*``); without it the
    setting isn't offered and nothing is sent"""
    return bool(
        settings.WEBPUSH_VAPID_PUBLIC_KEY and settings.WEBPUSH_VAPID_PRIVATE_KEY
    )


def wanted(notification):
    """Whether the notification is for the person in particular: the event
    mentions them, or assigns them (the tests of the lantern's "You were
    mentioned." and ``mails.describe()``). Not when read, not about their
    own actions."""
    event = notification.event
    user_id = notification.user_id
    if notification.read_at is not None or event.actor_id == user_id:
        return False
    if event.action == Action.ASSIGNED and user_id in event.data.get("assignees", ()):
        return True
    if event.action == Action.ADDED_TODOS:
        # By a to-do of the adding they see now (found 2026-12-09,
        # verification round 22)
        return mails.adding_mentions(event, notification.user)
    return user_id in event.data.get("mentioned", ())


class _ToJsonb(Func):
    function = "to_jsonb"
    output_field = JSONField()


def _wanted():
    """``wanted()`` in SQL"""
    me = _ToJsonb(F("user"))
    return (
        Q(event__data__mentioned__contains=me)
        | Q(event__action=Action.ASSIGNED, event__data__assignees__contains=me)
    ) & ~Q(event__actor=F("user"))


def pending(now=None):
    """The notifications still to push: wanted, not pushed, not read or
    marked unread in the lantern, recent (``LOOK_BACK``; ``expired()``
    decides when pushing), for people with a device (subscribing marks
    what was before pushed, ``accounts.operations.add_device()``)"""
    now = now or timezone.now()
    return Notification.objects.filter(
        _wanted(),
        Exists(PushSubscription.objects.filter(user=OuterRef("user"))),
        pushed_at__isnull=True,
        read_at__isnull=True,
        marked_unread_at__isnull=True,
        created_at__gt=now - LOOK_BACK,
    )


def expired(notification, user, now):
    """Whether it's past pushing: ``TTL`` after it was due or, held by quiet
    hours, after the next start of the person's working time (decided
    2026-12-17 by the user, review of the notification code: a mention at
    18:30 is pushed the next working morning). Counted from when it's due
    at the latest, ``mails.WAIT_AT_MOST`` after it was made: a mention at
    17:55, due after the working time's end, goes the next morning too
    (found 2026-12-18, verification round 36)."""
    from biwak.accounts.quiet import next_release

    due = notification.created_at + mails.WAIT_AT_MOST
    return now >= next_release(user, due) + TTL


def send_due(now=None):
    """Pushes what's due: one push per person and item (or the to-dos of
    one "Assign…") when its mail would go (``mails.due()``: the newest
    ``MERGE_AFTER`` old, or the oldest ``WAIT_AT_MOST``); returns how many pushes went
    to at least one device. Judged when they'd go (specs/web-push.md,
    decided 2026-11-28): those due while the person is away are marked
    pushed without a push, those outside their working time wait for its
    start; given up ``TTL`` after they're due at the latest or after that
    start (``expired()``)."""
    from biwak.accounts.quiet import is_away, mails_held

    if not enabled():
        return 0
    now = now or timezone.now()
    groups = mails._groups(pending(now))
    due = [
        (user_id, kind, group["pks"])
        for (user_id, (kind, _key)), group in groups.items()
        if mails.due(group, now)
    ]
    if not due:
        return 0
    users = User.objects.in_bulk({user_id for user_id, _kind, _pks in due})
    today = timezone.localdate(now)
    dropped = [
        pk
        for user_id, _kind, pks in due
        if is_away(users[user_id], today)
        for pk in pks
    ]
    if dropped:
        Notification.objects.filter(pk__in=dropped).update(pushed_at=now)
    due = [
        (user_id, kind, pks)
        for user_id, kind, pks in due
        if not mails_held(users[user_id], now)
    ]
    key = _parsed_key()
    count = 0
    for user_id, kind, pks in due:
        try:
            count += _push(users[user_id], pks, kind, now, key)
        except Exception:
            logger.exception("Pushing a notification failed")
    return count


def _parsed_key():
    """The private key, parsed once per run; None (logged once) when it
    doesn't parse, so the run's pushes fail and the ``TTL`` drops them
    instead of them piling up until the key is fixed"""
    try:
        return _vapid_key()
    except Exception:
        logger.exception("WEBPUSH_VAPID_PRIVATE_KEY doesn't parse: nothing is pushed")
        return None


def _push(user, pks, kind, now, key):
    """Claims the notifications (marks them pushed in a short transaction,
    so no other run takes them), pushes them as one to the person's
    devices outside it, so nothing waits for the push services, and gives
    them back for the next run when no device took it and none is gone;
    those ``expired()`` stay marked pushed. ``key``: the parsed private key,
    None when it didn't parse (failing like every device)."""
    claimed = _claim(pks, now)
    if not claimed:
        return 0
    # Still for them in particular: a mention of to-dos added from text
    # judged now (``wanted()``); the rest stays marked pushed
    claimed = [n for n in claimed if not expired(n, user, now)]
    deliverable = [n for n in mails._deliverable(claimed, user) if wanted(n)]
    payload = None
    if deliverable:
        with (
            translation.override(language_for(user)),
            mentions.reading_as(user),
        ):
            payload = content(user, deliverable, batch=kind == "batch")
    pushed = deliver(user, payload, key) if payload else False
    if pushed is None:
        # Every device failed for now: the next run tries again (unless
        # read meanwhile, which pending() leaves out anyway)
        Notification.objects.filter(
            pk__in=[n.pk for n in deliverable], pushed_at=now
        ).update(pushed_at=None)
        return 0
    return int(bool(pushed))


@transaction.atomic
def _claim(pks, now):
    """The notifications still to push among ``pks``, marked pushed at
    ``now``; those another run holds are skipped"""
    claimed = list(
        Notification.objects
        .select_for_update(skip_locked=True, of=("self",))
        .filter(
            pk__in=pks,
            pushed_at__isnull=True,
            read_at__isnull=True,
            marked_unread_at__isnull=True,
        )
        .select_related(
            "event__item__project",
            "event__item__parent",
            "event__actor",
            "user",
        )
    )
    Notification.objects.filter(pk__in=[n.pk for n in claimed]).update(pushed_at=now)
    return claimed


def content(user, notifications, *, batch=False):
    """What the push shows: the item's title, the lantern's line of the
    newest notification ("You were mentioned." where the lantern says it),
    the excerpt of a comment or message and the project; ``tag`` replaces
    an earlier push about the same item on the device, ``url`` is opened
    on a tap and reads the item (``reading``, decided 2026-12-11 by the
    user)"""
    from biwak.activity import lantern

    icon = absolute(static("biwak/icon-192.png"))
    newest = max(notifications, key=lambda n: (n.created_at, n.pk))
    if batch:
        entry = lantern.Batch(
            sorted(notifications, key=lambda n: (n.created_at, n.pk), reverse=True)
        )
        return {
            "title": str(entry.title),
            "body": "\n".join(
                str(line) for line in [entry.line, entry.project or ""] if line
            ),
            "tag": f"biwak-{entry.pk}",
            # Reads what it told about (reading.read())
            "url": read_url(absolute(entry.url), batch=notifications),
            "icon": icon,
            "actions": actions(),
        }
    # The lantern's one line for a creation and its assignments, also with
    # the creation not pushed (``lantern.prepare_joined()``)
    (notification,) = lantern.prepare_joined([newest], user)
    event = notification.event
    item = event.item
    line = notification.line
    if notification.shows_mentioned:
        line = f"{line} {translation.gettext('You were mentioned.')}"
    return {
        "title": mentions.title(item.title, item),
        "body": "\n".join(
            part for part in [line, event.excerpt, str(item.project)] if part
        ),
        "tag": f"biwak-item-{item.pk}",
        "url": read_url(absolute(notification.url), notification),
        "icon": icon,
        "actions": actions(),
    }


def actions():
    """A button on the push (where browsers show them): turning pushes off
    on the device without signing in, for a browser signed out
    (frontend/sw.js; the next push's 410 deletes the device)"""
    return [{"action": "off", "title": translation.gettext("Turn off on this device")}]


def _vapid_key():
    """The private key as py_vapid takes it: PEM, or base64url (DER or
    raw) on one line"""
    from py_vapid import Vapid

    key = settings.WEBPUSH_VAPID_PRIVATE_KEY.strip()
    if key.startswith("-----BEGIN"):
        return Vapid.from_pem(key.encode())
    return Vapid.from_string(key)


def deliver(user, payload, key):
    """Sends the payload to each of the person's devices: True when one
    took it, False when there's none left (a 404 or 410 deletes the
    subscription: the browser dropped it), None when all failed otherwise
    (logged) or ``key`` is None (the private key didn't parse)"""
    subscriptions = list(user.push_subscriptions.all())
    if not subscriptions:
        return False
    if key is None:
        return None
    delivered = failed = False
    for subscription in subscriptions:
        outcome, _status = send(subscription, payload, key)
        delivered |= outcome == SENT
        failed |= outcome == FAILED
    if delivered:
        return True
    return None if failed else False


# What ``send()`` reports
SENT, GONE, FAILED = "sent", "gone", "failed"


def send(subscription, payload, key, *, ttl=TTL):
    """Sends the payload to one device; returns the outcome and the push
    service's HTTP status (None when there's none): ``SENT`` (its
    ``last_success_at`` updated), ``GONE`` (a 404 or 410: the browser
    dropped the subscription, which is deleted) or ``FAILED`` (logged)"""
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription.info(),
            data=json.dumps(payload),
            vapid_private_key=key,
            # webpush() adds to the claims: a new dict each time
            vapid_claims={"sub": settings.WEBPUSH_SUBJECT},
            ttl=int(ttl.total_seconds()),
            timeout=TIMEOUT,
        )
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        if status in {404, 410}:
            subscription.delete()
            return GONE, status
        logger.warning("Push to %s failed: %s", subscription.endpoint, exc)
        return FAILED, status
    except Exception:
        logger.exception("Push to %s failed", subscription.endpoint)
        return FAILED, None
    PushSubscription.objects.filter(pk=subscription.pk).update(
        last_success_at=timezone.now()
    )
    return SENT, None


# The test push (specs/web-push.md) ------------------------------------------


def _test_payload():
    """The test push: the usual shape (``content()``), a ``tag`` of its own
    so it never replaces an item's push; a tap opens the settings' devices"""
    return {
        "title": "Biwak",
        "body": translation.gettext("Push notifications work on this device."),
        "tag": "biwak-test",
        "url": absolute(reverse("settings") + "#devices"),
        "icon": absolute(static("biwak/icon-192.png")),
        "actions": actions(),
    }


class Tested(NamedTuple):
    """What ``send_test()`` reports: whether the push service took it,
    whether the device was removed (its subscription gone) and what to
    tell the person"""

    sent: bool
    removed: bool
    message: str


def send_test(subscription):
    """Sends the test push to the device at once, from the request (the
    one exception to pushing only from ``send_mails``, decided 2026-11-23:
    a test must arrive at once and say whether it worked), whatever the
    quiet hours or being away. Returns ``Tested``, its message in the
    active language (the push in the device owner's)."""
    gettext = translation.gettext
    key = _parsed_key()
    if key is None:
        return Tested(
            sent=False,
            removed=False,
            message=gettext("That didn't work: the server's push key is broken."),
        )
    with translation.override(language_for(subscription.user)):
        payload = _test_payload()
    outcome, status = send(subscription, payload, key, ttl=TEST_TTL)
    if outcome == SENT:
        message = gettext("Sent. It should show up in a few seconds.")
    elif outcome == GONE:
        message = gettext(
            "This device's subscription had expired and was removed."
            " Turn push notifications on again on it."
        )
    elif status:
        message = gettext("That didn't work: the push service answered %(status)s.") % {
            "status": status
        }
    else:
        message = gettext("That didn't work: the push couldn't be sent.")
    return Tested(sent=outcome == SENT, removed=outcome == GONE, message=message)
