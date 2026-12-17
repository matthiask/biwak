"""Sending through the outbox (specs/mail-sending.md).

``send(message, kind)`` writes the row in the current transaction and
sends it once that commits (nothing on a rollback), one attempt with a
short timeout. What fails waits for ``retry()`` (``send_mails``, every
minute): after 1, 2, 5, 10 and 30 minutes, then hourly; after 24 hours it's
given up and the admins are told. The transport is Django's default mailer
(``EMAIL_URL``, or Resend's API through anymail in production), which
``mail_admins`` uses directly, so telling the admins can't loop.

No double sends: a row is locked (``select_for_update(skip_locked)``) while
it's being sent, so two ``send_mails`` (or one and the attempt after the
commit) never send it both; Resend gets the row's ``Idempotency-Key`` and
drops a repeat after a crash between its answer and our commit, for 24
hours, the time we try at most.
"""

import datetime as dt
import hashlib
import logging
from email.utils import formataddr, parseaddr
from functools import partial

from django.conf import settings
from django.core import mail as django_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from biwak.outbox.models import Kind, OutgoingMail, serialize


logger = logging.getLogger(__name__)

# The waits after the first, second, ... failed attempt, then hourly
BACKOFF = [dt.timedelta(minutes=minutes) for minutes in (1, 2, 5, 10, 30)] + [
    dt.timedelta(hours=1)
]
# Given up after a day (Resend keeps idempotency keys for 24 hours: a mail
# tried later could go out twice)
GIVE_UP_AFTER = dt.timedelta(hours=24)
# Rows deleted after 90 days, like incoming mails (decided 2026-11-24:
# "did she get the invitation?" a few months later)
RETENTION = dt.timedelta(days=90)
# At most this many retries per run
RETRY_BATCH = 200


def send(
    message,
    kind,
    *,
    person=None,
    item=None,
    projects=(),
    now=None,
    held_until=None,
):
    """Queues the message (a Django ``EmailMessage``) and sends it after the
    commit; returns the row. ``item``: the item it's about, if one, which
    its recipients must still see for a retry (``_undeliverable()``).
    ``person``: who a mail to one person is for, whom a retry checks
    (``_recipient()``). ``projects``: their IDs, the recipient must still be
    in one of them. ``now``: when it was made (the notification mails'
    run), also the first attempt's time. ``held_until``: not sent before
    then (the recipient's working time, "added you"), by ``retry()``,
    dated then."""
    given = now
    now = held_until or now or timezone.now()
    kind = Kind(kind)
    expires_at = None
    if kind == Kind.LOGIN_CODE:
        # A code arriving after its ten minutes is no use (the person asks
        # for a new one)
        expires_at = now + dt.timedelta(seconds=settings.ACCOUNT_LOGIN_BY_CODE_TIMEOUT)
    row = OutgoingMail.objects.create(
        kind=kind,
        recipients=[parseaddr(str(a))[1] for a in message.recipients()],
        message=serialize(message),
        created_at=now,
        # The attempt after the commit has the first minute; a retry finds
        # it only if that attempt never happened (a crash in between)
        next_attempt_at=now if held_until else now + BACKOFF[0],
        expires_at=expires_at,
        person=person,
        item_id=getattr(item, "pk", item),
        projects=list(projects),
    )
    if not held_until:
        transaction.on_commit(
            partial(deliver, row.pk, now=given, fresh=True), robust=True
        )
    return row


def idempotency_key(row):
    """The row's ID, with the installation's host (more than one
    installation may share a Resend account), the row's creation time
    (a recreated database starts at the same IDs again, which Resend
    refuses for 24 hours when the body differs) and its recipients,
    hashed: a retry going to its person's address now (``_readdress()``)
    is another mail, which Resend would refuse under the first one's key
    (found 2026-12-04, verification round 15)"""
    from biwak.activity.mails import host

    created = row.created_at.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    to = hashlib.sha256(",".join(row.recipients).lower().encode()).hexdigest()
    return f"{host()}/outgoing-mail/{row.pk}/{created}/{to[:16]}"


def deliver(pk, *, now=None, fresh=False):
    """Sends the row if it's still waiting and nobody else is sending it;
    returns what it did (``SENT``, ``FAILED``, ...), or None. ``fresh``:
    the attempt right after the commit of its sender, who checked."""
    now = now or timezone.now()
    with transaction.atomic():
        row = (
            OutgoingMail.objects
            .pending()
            .select_for_update(skip_locked=True)
            .filter(pk=pk)
            .first()
        )
        if row is None:
            return None
        if result := _check(row, now=now, fresh=fresh):
            return result
        return _send(row, now=now, fresh=fresh)


SENT = "sent"
FAILED = "failed"
RATE_LIMITED = "rate-limited"
GIVEN_UP = "given-up"
EXPIRED = "expired"
DROPPED = "dropped"

# The kinds an address marked undeliverable stops (specs/mail-sending.md),
# and "No mails" (``MailDelivery.NONE``, decided 2026-11-28); what somebody
# asked for (login codes, invitations, refused replies) and sign-in mails
# still go
STOPPED_BY_UNDELIVERABLE = {Kind.NOTIFICATION, Kind.DIGEST, Kind.CHECKIN, Kind.STALE}


def _undeliverable(row):
    """Why the row isn't to be tried again, or "": every recipient is a
    person deactivated since, or one whose address was marked undeliverable
    or who switched to "No mails" (for the kinds that stops; decided
    2026-11-28), or who can't see an item it's about any more (decided
    2026-11-29 by the user, verification round 4; the items of its
    notifications too, decided 2026-12-17) or who isn't in any of the
    projects it tells about (an "added you" mail held for their working
    time, decided 2026-12-03 by the user, verification round 14); its
    person deleted. Addresses which aren't a person's don't stop anything.
    The person of a mail to one person is the row's (``_recipient()``),
    whatever their address now."""
    from django.db.models.functions import Lower

    from biwak.accounts.models import MailDelivery, User

    person = _recipient(row)
    if person is DELETED:
        return "Not sent: the recipient was deleted."
    if person is not None:
        people = [person]
    else:
        addresses = {address.lower() for address in row.recipients}
        people = list(
            User.objects.annotate(address=Lower("email")).filter(address__in=addresses)
        )
        if not addresses or {p.address for p in people} != addresses:
            return ""
    if not any(p.is_active for p in people):
        return "Not sent: the recipient was deactivated."
    if row.kind not in STOPPED_BY_UNDELIVERABLE:
        return ""
    if all(p.mail_undeliverable_at for p in people):
        return "Not sent: the address was marked undeliverable."
    if all(p.mail_delivery == MailDelivery.NONE for p in people):
        return "Not sent: the recipient switched to no mails."
    pks = [p.pk for p in people]
    # The stale to-dos mail names to-dos staff see, no item to check
    if row.kind == Kind.STALE and all(p.is_client for p in people):
        return "Not sent: the recipient isn't staff any more."
    if row.item_id and not _seeing(row.item_id, pks):
        return "Not sent: the recipient can't see it any more."
    if person is not None and not _sees_notified(row, person):
        return "Not sent: the recipient can't see some of it any more."
    if row.projects and not _in_projects(row.projects, pks):
        return "Not sent: the recipient isn't in the project any more."
    return ""


# ``_recipient()``'s answer for a row whose person was deleted
DELETED = object()


def _recipient(row):
    """The person a mail to one person is for: the row's (``person``); for
    rows made before it was stored, the person of its notifications
    (``Notification.mail``) or of its address; ``DELETED`` when the row's
    person was deleted, None when it isn't a person's"""
    from biwak.accounts.models import User
    from biwak.activity.models import Notification

    if len(row.recipients) != 1:
        return None
    if row.person_id:
        return User.objects.filter(pk=row.person_id).first() or DELETED
    user = Notification.objects.filter(mail=row).values_list("user", flat=True).first()
    if user is not None:
        return User.objects.filter(pk=user).first()
    return User.objects.filter(email__iexact=row.recipients[0]).first()


def _in_projects(projects, people):
    """Whether one of ``people`` (IDs) is a member of one of ``projects``"""
    from biwak.projects.models import Membership

    return Membership.objects.filter(project__in=projects, user__in=people).exists()


def _sees_notified(row, person):
    """Whether the person still sees every item the row's notifications
    are about (``Notification.mail``: a notification mail or digest); a
    retry naming one they can't see any more is given up, the lantern
    keeps the rest (decided 2026-12-17 by the user, review of the
    notification code: no rebuilding)"""
    from biwak.activity.models import Notification
    from biwak.items.models import Item

    items = set(
        Notification.objects.filter(mail=row, user=person).values_list(
            "event__item", flat=True
        )
    )
    items.discard(None)
    if not items:
        return True
    seen = Item.objects.visible_to(person).filter(pk__in=items).count()
    return seen == len(items)


def _wait(row):
    """The wait after the row's failed attempt"""
    return BACKOFF[min(row.attempts - 1, len(BACKOFF) - 1)]


def _seeing(item_id, people):
    """Whether one of ``people`` (IDs) can still see the item
    (``notify.who_can_see()``; none when it was deleted)"""
    from biwak.activity.notify import who_can_see
    from biwak.items.models import Item

    item = Item.objects.select_related("project").filter(pk=item_id).first()
    if item is None:
        return False
    return who_can_see(item).filter(pk__in=people).exists()


def _readdress(row):
    """A retry goes to its person's address now (the row's ``person``),
    which may have changed since it was made (decided 2026-12-04,
    verification round 15)"""
    if not row.person_id or not row.message:
        return
    person = _recipient(row)
    if person is None or person is DELETED or not person.email:
        return
    if [person.email.lower()] == [a.lower() for a in row.recipients]:
        return
    to = row.message["to"]
    if len(to) == 1 and not row.message["cc"] and not row.message["bcc"]:
        name, _address = parseaddr(to[0])
        row.message["to"] = [formataddr((name, person.email)) if name else person.email]
        row.recipients = [person.email]


def _check(row, *, now, fresh=False):
    """What becomes of the locked row instead of sending it (saved), or
    None: it's to be sent. A retry goes as it was built (decided
    2026-12-17 by the user, review of the notification code): nothing is
    built again, held or translated again, it's only given up."""
    if row.expires_at and now >= row.expires_at:
        # The last error stays: why it wasn't sent
        error = " ".join(
            part
            for part in ["Not sent before the login code expired.", row.last_error]
            if part
        )
        _give_up(row, now, error[:2000])
        return EXPIRED
    # 24 hours of trying; the admins are told by ``retry()``
    if now >= row.created_at + GIVE_UP_AFTER:
        row.admins_to_tell = True
        _give_up(row, now, row.last_error)
        return GIVEN_UP
    if fresh:
        return None
    # Every attempt but the one right after the commit, which follows the
    # sender's own checks: retries (a 429 undoes its attempt, found
    # 2026-11-28, verification: the retry after it skipped the check) and
    # the first attempt of a held mail, made long before (found 2026-12-03,
    # verification round 14)
    if reason := _undeliverable(row):
        # Quietly, like expired login codes: nothing for the admins to do
        _give_up(row, now, " ".join(part for part in [reason, row.last_error] if part))
        return DROPPED
    return None


def _send(row, *, now, fresh=False):
    """Sends the locked row; saves it"""
    if not fresh:
        _readdress(row)
    message = row.email_message()
    # For the Resend backend (biwak.outbox.resend), ignored by the others
    message.outbox_kind = row.kind
    message.idempotency_key = idempotency_key(row)
    row.attempts += 1
    try:
        if not django_mail.mailers.default.send_messages([message]):
            raise RuntimeError("The mailer sent nothing.")
    except Exception as exc:  # noqa: BLE001 (whatever the transport raises)
        row.last_error = f"{type(exc).__name__}: {exc}"[:2000]
        if getattr(exc, "status_code", None) == 429:
            # Too many requests: not the mail's fault, again next minute
            row.attempts -= 1
            row.next_attempt_at = now + BACKOFF[0]
            result = RATE_LIMITED
        else:
            row.next_attempt_at = now + _wait(row)
            result = FAILED
        logger.warning("Sending mail %s failed: %s", row.pk, row.last_error)
        row.save()
        return result
    status = getattr(message, "anymail_status", None)
    row.provider_id = (status.message_id or "") if status else ""
    row.sent_at = now
    row.next_attempt_at = None
    # Only bookkeeping is kept (decided 2026-11-21)
    row.message = None
    row.last_error = ""
    row.save()
    return SENT


def give_up_to(address, reason, *, now=None):
    """Gives up the waiting mails to ``address`` alone, quietly, ``reason``
    before the last error (a withdrawn invitation's account deleted: the
    retry wouldn't find a person to check, found 2026-11-28,
    verification); returns how many"""
    now = now or timezone.now()
    rows = (
        OutgoingMail.objects
        .pending()
        .select_for_update()
        .filter(recipients__len=1, recipients__0__iexact=address)
    )
    count = 0
    for row in rows:
        _give_up(row, now, " ".join(p for p in [reason, row.last_error] if p))
        count += 1
    return count


def _give_up(row, now, error):
    row.given_up_at = now
    row.next_attempt_at = None
    row.last_error = error
    row.save()


def retry(*, now=None):
    """Sends what's due again (``send_mails``); tells the admins about the
    mails given up, in one mail, at its start (what a run killed or failing
    before its end gave up) and its end (``tell_admins_waiting()``). A row
    raising is logged and skipped, the others go (like
    ``activity.mails._mail()``). Returns ``{result: count}``."""
    now = now or timezone.now()
    tell_admins_waiting()
    due = list(
        OutgoingMail.objects
        .pending()
        .filter(next_attempt_at__lte=now)
        .order_by("next_attempt_at", "pk")
        .values_list("pk", flat=True)[:RETRY_BATCH]
    )
    counts = {}
    for pk in due:
        try:
            result = deliver(pk, now=now)
        except Exception:
            logger.exception("Sending mail %s again failed", pk)
            continue
        if result is None:
            continue
        counts[result] = counts.get(result, 0) + 1
        if result == RATE_LIMITED:
            # The rest next minute
            break
    tell_admins_waiting()
    return counts


def tell_admins_waiting():
    """Tells the admins about the mails given up they haven't heard of
    (``admins_to_tell``), in one mail; those another run is telling about
    are left to it, and those whose notice failed wait for the next run.
    Returns how many it told about."""
    if not OutgoingMail.objects.filter(admins_to_tell=True).exists():
        return 0
    with transaction.atomic():
        rows = list(
            OutgoingMail.objects
            .filter(admins_to_tell=True)
            .select_for_update(skip_locked=True)
            .order_by("pk")
        )
        if not rows or not tell_admins(rows):
            return 0
        OutgoingMail.objects.filter(pk__in=[row.pk for row in rows]).update(
            admins_to_tell=False
        )
    return len(rows)


def tell_admins(rows):
    """One mail to the admins about the mails given up (``rows``); whether
    it went"""
    rows = list(rows)
    logger.error("Gave up sending %s mails", len(rows))
    lines = [
        f"- {row.get_kind_display()} to {', '.join(row.recipients)}:"
        f" {row.subject!r}, {row.attempts} attempts since"
        f" {timezone.localtime(row.created_at):%Y-%m-%d %H:%M};"
        f" {row.last_error}"
        for row in rows
    ]
    url = settings.BASE_URL.rstrip("/") + reverse(
        "admin:outbox_outgoingmail_changelist"
    )
    try:
        # Around the outbox: the plain mailer
        django_mail.mail_admins(
            f"{len(rows)} mails not sent",
            "These mails couldn't be sent in a day of trying, the outbox gave up on"
            f" them:\n\n{'\n'.join(lines)}\n\nTheir content is kept in the"
            f" outbox for {RETENTION.days} days: {url}?state=given_up\n",
        )
    except Exception:
        logger.exception("Telling the admins about mails not sent failed")
        return False
    return True


def prune(*, now=None):
    """Deletes rows older than ``RETENTION`` (``fairy_tasks``); returns how
    many"""
    cutoff = (now or timezone.now()) - RETENTION
    return OutgoingMail.objects.filter(created_at__lt=cutoff).delete()[0]
