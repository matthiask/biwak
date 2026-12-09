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
from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Greatest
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
    added=None,
    source=None,
    tried_for=None,
    now=None,
    held_until=None,
    language=None,
):
    """Queues the message (a Django ``EmailMessage``) and sends it after the
    commit; returns the row. ``item``: the item it's about, if one, which
    its recipients must still see for a retry (``_undeliverable()``).
    ``person``: who a mail to one person is for, whom a retry checks
    (``_recipient()``). ``projects``: their IDs, the recipient must still be in one of them.
    ``added``: an "added you" mail's actor and message (``_narrow()``).
    ``source``: what a check-in summary or stale to-dos mail tells about
    (``_rebuild_from_source()``). ``tried_for``: how long the mails it
    continues were tried (``tried()``), given up after 24 hours of trying
    in all.
    ``now``: when it was made (the notification mails' run), also the
    first attempt's time. ``held_until``: not sent before then (the
    recipient's quiet hours or time away), by ``retry()``, dated then.
    ``language``: the one it's built in, the person's (``language_for()``)
    unless given; a retry after they switched is built again."""
    from biwak.accounts.languages import language_for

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
        added=added,
        source=source,
        tried_for=tried_for or dt.timedelta(),
        language=(
            language
            if language is not None
            else language_for(person)
            if hasattr(person, "language")
            else ""
        ),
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
    returns what it did (``SENT``, ``FAILED``, ...), or None. ``fresh``: the attempt right
    after the commit of its sender, who checked.

    Two steps: what to do with it is decided under the locks of its
    notifications' projects and its row's (``_lock_projects()``,
    ``_check()``) and committed; then it's sent under its row's lock
    alone, if nobody changed it since (``_send()``): the mailer may take
    up to 10 seconds, requests in those projects don't wait for it (found
    2026-12-04, verification round 16). Sent at most once: the second
    step finds it only while it waits as the first left it."""
    now = now or timezone.now()
    with transaction.atomic():
        if not fresh and not _lock_projects(pk):
            return BUSY
        row = _locked(pk)
        if row is None:
            return None
        if result := _check(row, now=now, fresh=fresh):
            return result
        decided = {"attempts": row.attempts, "next_attempt_at": row.next_attempt_at}
    with transaction.atomic():
        row = _locked(pk, **decided)
        if row is None:
            return None
        return _send(row, now=now, fresh=fresh)


def _locked(pk, **state):
    """The waiting row, locked, unless somebody else holds it"""
    return (
        OutgoingMail.objects
        .pending()
        .select_for_update(skip_locked=True)
        .filter(pk=pk, **state)
        .first()
    )


def _lock_projects(pk):
    """The locks of the projects of the items the row's notifications are
    about, without waiting (``locks.try_lock_projects_of()``); whether it
    got them. A retry may count them as never mailed and forget the
    mentions removed meanwhile (``_give_up()``), rewriting their events'
    ``data`` like the edits, which hold the project's lock (found
    2026-12-04, the risks of verification round 15: an edit at the same
    moment lost its change, or the outbox its forgetting). Before the
    row's lock, like every project lock; a project somebody holds waits for
    the next run, as ``send_mails``' other jobs do. The row's notifications
    are those it was made with (``Notification.mail``), and only the
    outbox changes them while it waits."""
    from biwak.activity.models import Notification
    from biwak.projects.locks import try_lock_projects_of

    items = set(
        Notification.objects.filter(mail=pk).values_list("event__item", flat=True)
    )
    items.discard(None)
    return not items or try_lock_projects_of(*items, job="outbox") is not None


SENT = "sent"
FAILED = "failed"
RATE_LIMITED = "rate-limited"
GIVEN_UP = "given-up"
EXPIRED = "expired"
DROPPED = "dropped"
HELD = "held"
REBUILT = "rebuilt"
# A project of its notifications held by somebody else: the next run
BUSY = "busy"

# The kinds an address marked undeliverable stops (specs/mail-sending.md),
# and "No mails" (``MailDelivery.NONE``, decided 2026-11-28); what somebody
# asked for (login codes, invitations, refused replies) and sign-in mails
# still go
STOPPED_BY_UNDELIVERABLE = {Kind.NOTIFICATION, Kind.DIGEST, Kind.CHECKIN, Kind.STALE}


def _undeliverable(row):
    """Why the row isn't to be tried again, or "": every recipient is a
    person deactivated since, or one whose address was marked undeliverable
    or who switched to "No mails" (for the kinds that stops; decided
    2026-11-28), or who can't see the item it's about any more (decided
    2026-11-29 by the user, verification round 4) or who isn't in any of
    the projects it tells about (an "added you" mail held for their working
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
    # A summary waits for its question in the trash (``_rebuild_from_source()``)
    summary = row.kind == Kind.CHECKIN and bool((row.source or {}).get("occurrences"))
    if row.item_id and not _seeing(row.item_id, pks, even_trashed=summary):
        return "Not sent: the recipient can't see it any more."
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


def _mailed(row):
    """``(person, notifications)`` of a notification mail or digest to one
    person: those it tells about, claimed when it was made
    (``Notification.mail``, ``activity.mails._prepare()``; found by their
    ``sent_at`` before, the run's time, two mails of one run took each
    other's: found 2026-12-03, verification round 14); ``(None, [])`` for
    other mails"""
    from biwak.activity.models import Notification

    if row.kind not in {Kind.NOTIFICATION, Kind.DIGEST}:
        return None, []
    person = _recipient(row)
    if person is None or person is DELETED:
        return None, []
    return person, list(
        Notification.objects
        .filter(user=person, mail=row, skipped=False)
        .select_related("event")
        .order_by("pk")
    )


def _not_wanted(row):
    """Why a notification mail's retry isn't wanted any more, or "" (decided
    2026-11-29 by the user, verification round 9): its recipient read all
    it tells about in Biwak meanwhile, or unsubscribed from its item
    after the last change it tells about."""
    from biwak.activity.models import Unsubscription
    from biwak.activity.notify import answers_not_wanted

    person, notifications = _mailed(row)
    if not notifications:
        return ""
    if all(n.read_at for n in notifications):
        return "Not sent: the recipient read it in Biwak."
    if (
        row.item_id
        and Unsubscription.objects.filter(
            user=person,
            item=row.item_id,
            created_at__gt=max(n.created_at for n in notifications),
        ).exists()
    ):
        return "Not sent: the recipient unsubscribed."
    # A mail per answer of a question switched to the summary or to none
    # since (decided 2026-12-05 by the user, verification round 18); with
    # more in it, it's built again without them (``_rebuild()``)
    if len(answers_not_wanted(person, notifications)) == len(notifications):
        return "Not sent: the recipient doesn't get a mail for each answer any more."
    return ""


def _not_due(row):
    """Why a check-in question mail's retry isn't wanted any more, or "":
    its person isn't due for the occurrence any more, as
    ``checkins.operations.due()`` decides (no longer asked, the question
    paused or its project archived, answered, a newer occurrence; decided
    2026-12-04 by the user, the risks of verification round 16). Rows
    made before ``source`` was stored go as they are."""
    from biwak.checkins.operations import due

    occurrence = (row.source or {}).get("occurrence")
    if row.kind != Kind.CHECKIN or occurrence is None:
        return ""
    person = _recipient(row)
    if person is None or person is DELETED:
        return ""
    if any(each.pk == occurrence for each in due(person)):
        return ""
    return "Not sent: the question isn't due for them any more."


def _not_theirs(row):
    """Why a check-in summary's or stale to-dos mail's retry isn't wanted
    any more, or "" (decided 2026-12-04 by the user, verification round
    17): a summary once its person doesn't get the question's summaries
    (unsubscribed, another mode; ``checkins.operations.summary_recipients()``,
    as ``send_held_summaries()`` decides), the stale to-dos mail once its
    person isn't staff (``stale._deliverable()``)"""
    from biwak.checkins.models import Question
    from biwak.checkins.operations import summary_recipients

    if row.kind not in {Kind.CHECKIN, Kind.STALE}:
        return ""
    person = _recipient(row)
    if person is None or person is DELETED:
        return ""
    if row.kind == Kind.STALE:
        return (
            "Not sent: the recipient isn't staff any more." if person.is_client else ""
        )
    if not (occurrences := (row.source or {}).get("occurrences")):
        return ""
    questions = Question.objects.filter(occurrences__in=occurrences).distinct()
    if any(
        person in summary_recipients(question, even_trashed=True)
        for question in questions
    ):
        return ""
    return "Not sent: the recipient doesn't get the question's summaries any more."


def dropped_summaries(person, *, now=None):
    """Gives up the person's check-in summaries waiting for a retry which
    ``_not_theirs()`` drops now (switched to a mail each), quietly; returns
    their occurrences, whose answers go as their own mails
    (``checkins.operations._tell_unsummarized()``, decided 2026-12-08 by
    the user, verification round 20: lost). Given up at the switch, not
    left for the retry to drop (found 2026-12-09, verification round 22:
    switched back to the summary after the answers' mails went, the retry
    went too; and the summary's first attempt right after its commit,
    which doesn't ask ``_not_theirs()``, went besides the answers' mails).
    Waits for a row being sent: sent, its answers were in it."""
    now = now or timezone.now()
    rows = OutgoingMail.objects.filter(
        kind=Kind.CHECKIN,
        person=person,
        sent_at=None,
        given_up_at=None,
        source__has_key="occurrences",
    )
    found = set()
    for pk in rows.order_by("pk").values_list("pk", flat=True):
        row = OutgoingMail.objects.pending().select_for_update().filter(pk=pk).first()
        if row is None or row.sent_at is not None:
            continue
        if reason := _not_theirs(row):
            _give_up(row, now, " ".join(p for p in [reason, row.last_error] if p))
            found.update(row.source["occurrences"])
    return found


def _changed_comments(notifications, built_at):
    """``(changed, deleted)``: whether a notification tells of a comment
    (``commented``) deleted, or edited after ``built_at`` (``updated_at``:
    a box ticked too, decided 2026-12-07 by the user, verification round
    19), or gone; the notifications of those deleted or gone"""
    from biwak.activity.models import Action
    from biwak.items.models import Comment

    about = {
        n.pk: n.event.data.get("comment")
        for n in notifications
        if n.event.action == Action.COMMENTED
    }
    if not about:
        return False, []
    comments = dict(
        Comment.objects.filter(pk__in=set(about.values())).values_list(
            "pk", "deleted_at"
        )
    )
    edited = Comment.objects.filter(
        pk__in=set(about.values()), deleted_at=None, updated_at__gt=built_at
    ).exists()
    deleted = [
        pk
        for pk, comment in about.items()
        if comments.get(comment, built_at) is not None
    ]
    return edited or bool(deleted), deleted


def tried(row, now):
    """How long the mail the row is (and those it continues) has been tried
    by ``now``, which a mail built again from it carries on
    (``tried_for``): it's given up after 24 hours of trying in all (found
    2026-12-04, the risks of verification round 16: each mail built again
    while its recipient's mails waited restarted the 24 hours, so while the
    mailer was down one was never given up and the admins never told). The
    time it waits for its recipient (quiet hours, away) isn't trying: a
    held mail's row is made for its release (decided 2026-12-04 by the
    user: "Holding a mail is great, but expiring a mail which didn't go
    out when the contents still would be interesting to the recipient is
    worse"). The time getting only 429s is trying too, as ``_check()``
    counts it (decided 2026-12-04 by the user, the risks of verification
    round 17: not carried on, a lasting quota block was never given up)."""
    return row.tried_for + max(now - row.created_at, dt.timedelta())


def _wait(row):
    """The wait after the row's failed attempt: the backoff goes on where
    the mails it continues stopped (``tried_for``), as if one row had been
    tried that long (found 2026-12-04, building verification round 17's
    decisions: every digest's retry is built again, and each new row
    started at a minute, tried every minute or two while the mailer was
    down)"""
    step = row.attempts - 1
    passed = dt.timedelta()
    for wait in BACKOFF[:-1]:
        passed += wait
        if passed > row.tried_for:
            break
        step += 1
    return BACKOFF[min(step, len(BACKOFF) - 1)]


def _carry(queryset, tried_for):
    """``tried_for`` on the rows of ``queryset``, the longer one where they
    have one"""
    if tried_for:
        queryset.update(tried_for=Greatest("tried_for", Value(tried_for)))


def _put_back(person, notifications, *, held_at=None, tried_for=None):
    """The notifications wait to be mailed again, as never mailed; one
    whose event has an unsent notification for the person since (a
    mention added meanwhile, ``notify._tell()``) goes, that one tells
    about the event (one unsent notification per person and event),
    carrying ``tried_for`` on.
    ``held_at``: held from then; else when they were held, if they were,
    stays: what waited for the working time goes as it would have, the
    digest at its start, held mails per change as one (found 2026-12-04,
    verification round 16: put back as never held, a quiet-hours
    person's digest waited a day, held mails went separately). Those of
    items the person unsubscribed from since are skipped, as unsubscribing
    skips what waits (``activity.operations.skip_unsubscribed()``, found
    2026-12-05, verification round 18)."""
    from biwak.activity.models import Notification
    from biwak.activity.operations import skip_unsubscribed

    pks = [n.pk for n in notifications]
    waiting = Notification.objects.filter(
        user=OuterRef("user"), event=OuterRef("event"), sent_at=None
    )
    # The one going instead carries how long this mail was tried (found
    # 2026-12-04, the risks of verification round 17)
    put_back = Notification.objects.filter(
        pk__in=pks, user=OuterRef("user"), event=OuterRef("event")
    )
    _carry(Notification.objects.filter(Exists(put_back), sent_at=None), tried_for)
    Notification.objects.filter(Exists(waiting), pk__in=pks).delete()
    held = {"held_at": held_at} if held_at else {}
    Notification.objects.filter(pk__in=pks).update(sent_at=None, mail=None, **held)
    # The mail built from them carries on how long this one was tried
    _carry(Notification.objects.filter(pk__in=pks), tried_for)
    skip_unsubscribed(person, notifications)


# The texts the mails quote (``activity.mails._item()``), by the name an
# edit records them under (``data["fields"]``)
QUOTED_TEXTS = ["content", "notes", "description"]


def _edited_texts(notifications, built_at):
    """Whether a text the mail quotes of an item a notification is about
    was edited after ``built_at``: an edit of it recorded since (merged
    edits move their event's time). An answer's edits are of its text, a
    list's don't say what changed: any (decided 2026-12-05 by the user,
    verification round 18: to-do notes, docs, lists' and files'
    descriptions too, not only answers and messages)"""
    from functools import reduce
    from operator import or_

    from biwak.activity.models import Action, Event
    from biwak.items.models import Kind

    items = {n.event.item_id for n in notifications} - {None}
    if not items:
        return False
    texts = reduce(or_, (Q(data__fields__contains=[name]) for name in QUOTED_TEXTS))
    return Event.objects.filter(
        Q(item__kind__in=[Kind.ANSWER, Kind.LIST]) | texts,
        item__in=items,
        action=Action.EDITED,
        created_at__gt=built_at,
    ).exists()


def _unseen_now(person, notifications):
    """Whether the person can't see what a notification is about any more:
    its item (trashed, hidden from clients, moved into an internal list,
    not a member), or for clients an event internal when it happened; or
    to-dos added from text tell them nothing any more, or as mentioned only
    by a to-do they don't see now (``activity.mails._adding_wanted()``,
    found 2026-12-09, verification round 22: the to-do's list left a
    client's sight, the retry still told them)"""
    from biwak.activity.mails import _adding_wanted
    from biwak.items.models import Item

    items = {n.event.item_id for n in notifications}
    visible = set(
        Item.objects
        .visible_to(person)
        .filter(pk__in=items)
        .values_list("pk", flat=True)
    )
    return any(
        n.event.item_id not in visible
        or (person.is_client and not n.event.is_client_visible)
        or not _adding_wanted(n.event, person)
        for n in notifications
    )


def _changed_additions(notifications, built_at):
    """Whether a to-do an ``added_todos`` notification counts ("Ada added
    2 to-dos.", ``activity.mails.added_count()``) was trashed, moved or
    restored after ``built_at``: the count, and who is mentioned, may
    differ now (found 2026-12-08, verification round 21: a client
    mentioned in a to-do moved into an internal list was still told,
    staff got the old count). Likewise the list a to-do of it is in now
    trashed, restored, moved, merged or switched, or somebody leaving its
    project (found
    2026-12-09, verification round 22: a to-do counted where it was
    moved, its list trashed since, was still counted). And a to-do of it
    mentioning people whose title or notes were edited since: a mention
    edited out of one moved away no longer counts it (found 2026-12-09,
    verification round 23: the retry kept the old count)."""
    from biwak.activity.models import Action, Event
    from biwak.items.models import Item

    additions = [n.event for n in notifications if n.event.action == Action.ADDED_TODOS]
    added = {
        pk
        for event in additions
        for key in ("added", "mentioning")
        for pk in event.data.get(key, ())
    }
    mentioning = {pk for event in additions for pk in event.data.get("mentioning", ())}
    if not added:
        return False
    found = Item.objects.filter(pk__in=added).values_list("parent", "project")
    lists = {parent for parent, _project in found} - {None}
    projects = {project for _parent, project in found}
    moved = [Action.TRASHED, Action.MOVED, Action.RESTORED]
    return Event.objects.filter(
        Q(item__in=added, action__in=moved)
        | Q(
            item__in=lists,
            action__in=[*moved, Action.VISIBILITY_CHANGED, Action.MERGED],
        )
        # People leaving its project
        | Q(project__in=projects, item=None, action__in=[Action.REMOVED, Action.LEFT])
        # Mentions edited out
        | Q(
            Q(data__fields__contains=["title"]) | Q(data__fields__contains=["notes"]),
            item__in=mentioning,
            action=Action.EDITED,
        ),
        created_at__gt=built_at,
    ).exists()


def _rebuild(row, now):
    """A notification mail's or digest's retry with a comment deleted, or
    edited after it was built, meanwhile isn't sent with the old text but
    built again: the notifications of deleted comments go, the rest wait
    again for the next ``send_mails``, held while the recipient's mails
    wait, else as they were (``_put_back()``) (decided 2026-12-03 by the
    user, verification round 14, replacing 2026-12-02's giving up: a typo
    fixed dropped the mention's mail). A digest likewise, built again with
    its to-dos; nothing left, no mail. The same when a text it quotes was
    edited since (``_edited_texts()``), or when its person can't see some of what
    it tells about any more, which the next mail leaves out (decided
    2026-12-04 by the user, verification round 16: a client's digest
    named a to-do moved into an internal list). Every digest's retry is
    built again, with its "Needs you today" and "Waiting on others" as
    they are then (decided 2026-12-04 by the user, verification round 17:
    one whose notifications hadn't changed named a to-do moved into an
    internal list, or one of a project its person left). Likewise a mail
    about several items (files uploaded together) naming one its person
    unsubscribed from since, which the next mail leaves out (found
    2026-12-05, verification round 18), and one counting to-dos added
    from text of which one was trashed, moved, restored or edited since
    (``_changed_additions()``, found 2026-12-08, verification round 21). The row is given up quietly,
    saying so. Returns whether it rebuilt."""
    from biwak.activity.models import Notification
    from biwak.activity.notify import answers_not_wanted
    from biwak.activity.operations import unsubscribed_since

    person, notifications = _mailed(row)
    if not notifications:
        return False
    changed, deleted = _changed_comments(notifications, row.created_at)
    if changed:
        reason = (
            "Not sent: a comment was edited or deleted since, the mail is built again."
        )
    elif _edited_texts(notifications, row.created_at):
        reason = "Not sent: a text it quotes was edited since, the mail is built again."
    elif answers_not_wanted(person, notifications):
        reason = (
            "Not sent: the recipient doesn't get a mail for each answer any more,"
            " the mail is built again."
        )
    elif _unseen_now(person, notifications):
        reason = (
            "Not sent: the recipient can't see some of it any more, the mail is"
            " built again."
        )
    elif _changed_additions(notifications, row.created_at):
        reason = (
            "Not sent: to-dos it counts were trashed, moved, restored or edited"
            " since, the mail is built again."
        )
    elif unsubscribed_since(person, notifications):
        reason = (
            "Not sent: the recipient unsubscribed from some of it, the mail is built"
            " again."
        )
    elif row.kind == Kind.DIGEST:
        reason = "Not sent: a digest's retry is built again with what's current."
    else:
        return False
    Notification.objects.filter(pk__in=deleted).delete()
    _build_again(row, person, notifications, now, reason, deleted=deleted)
    return True


def _build_again(row, person, notifications, now, reason, *, deleted=()):
    """``_rebuild()``'s end: the notifications (but ``deleted``) wait again
    for the next ``send_mails``, the row is given up quietly, saying
    ``reason``"""
    from biwak.accounts.quiet import mails_held

    held_at = None
    if mails_held(person, now):
        held_at = now
    elif row.kind == Kind.DIGEST:
        from django.db.models import F
        from django.db.models.functions import Coalesce

        # A digest's are put back held, so after a switch to a mail per
        # change they go as one mail, as what piled up does; held since
        # they were due, so the digest isn't put off to the next day
        # (decided 2026-12-07 by the user, verification round 19)
        held_at = Coalesce(F("held_at"), F("created_at"))
    _put_back(
        person,
        [n for n in notifications if n.pk not in deleted],
        held_at=held_at,
        tried_for=tried(row, now),
    )
    _give_up(
        row,
        now,
        " ".join(part for part in [reason, row.last_error] if part),
        notifications=[n.pk for n in notifications],
    )


def build_again(notifications, reason, *, now=None):
    """The mails waiting for a retry which tell about these notifications
    (their IDs) aren't sent but built again, as ``_rebuild()`` does: all
    their notifications wait again, as never mailed, for the next
    ``send_mails``. A list merged into another carries an adding whose
    mail waits for its retry this way (``items.operations._carry_additions()``,
    decided 2026-12-09 by the user, verification round 22: the retry was
    dropped with the trashed source, nobody was told). Waits for a row
    being sent (its second step): sent, it's left alone. Returns the IDs
    of the notifications put back."""
    now = now or timezone.now()
    rows = (
        OutgoingMail.objects
        .pending()
        .filter(sent_at=None, notifications__in=notifications)
        .distinct()
        .order_by("pk")
    )
    put_back = []
    for pk in rows.values_list("pk", flat=True):
        row = OutgoingMail.objects.pending().select_for_update().filter(pk=pk).first()
        if row is None:
            continue
        person, mailed = _mailed(row)
        if person is None:
            continue
        _build_again(row, person, mailed, now, reason)
        put_back += [n.pk for n in mailed]
    return put_back


def _narrow(row, now):
    """An "added you" mail naming several projects whose recipient left
    some of them meanwhile (held for their working time) isn't sent but
    built again naming only those they're still in, from the same actor
    with the same message (``projects.operations.tell_added()``, decided
    2026-12-03 by the user, verification round 14); none left was dropped
    before (``_undeliverable()``). The row is given up quietly, saying so.
    Rows made before ``added`` was stored go as they are. Returns whether
    it built it again."""
    from biwak.projects.models import Membership

    if row.added is None or not row.projects:
        return False
    person = _recipient(row)
    if person is None or person is DELETED:
        return False
    still = set(
        Membership.objects.filter(user=person, project__in=row.projects).values_list(
            "project", flat=True
        )
    )
    if still >= set(row.projects):
        return False
    reason = (
        "Not sent: the recipient left some of its projects, the mail is built again."
    )
    _give_up(row, now, " ".join(part for part in [reason, row.last_error] if part))
    _tell_added_again(row, person, still, now)
    return True


def _tell_added_again(row, person, projects, now):
    """The "added you" mail of the row built again, naming those of its
    ``projects`` (IDs) that exist, from the same actor with the same
    message; held for the person's working time (``tell_added()``)"""
    from biwak.accounts.models import User
    from biwak.projects.models import Project
    from biwak.projects.operations import tell_added

    found = Project.objects.in_bulk(projects)
    tell_added(
        [found[pk] for pk in row.projects if pk in found],
        person,
        actor=User.objects.filter(pk=row.added.get("actor")).first(),
        message=row.added.get("message", ""),
        now=now,
        tried_for=tried(row, now),
    )


REPLACED_REASON = "Not sent: a later mail about the project replaces it."


def replace_added(row, *, now=None):
    """A new "added you" mail (``row``) replaces the person's waiting ones
    naming one of its projects (removed and added again overnight: two
    identical mails; decided 2026-12-05 by the user, verification round
    18), held or retried (the risks of verification round 19: a retry
    during the working time went with the new one): given up quietly,
    saying so; one naming other projects too is built again naming those
    (``_tell_added_again()``). The new row carries on how long they were
    tried. One a retry is deciding about (locked) stays."""
    if row.added is None or not row.projects or not row.person_id:
        return
    now = now or timezone.now()
    earlier = (
        OutgoingMail.objects
        .pending()
        .select_for_update(skip_locked=True)
        .filter(
            person=row.person_id,
            added__isnull=False,
            projects__overlap=row.projects,
        )
        .exclude(pk=row.pk)
        .select_related("person")
    )
    for each in earlier:
        _carry(OutgoingMail.objects.filter(pk=row.pk), tried(each, now))
        _give_up(
            each, now, " ".join(p for p in [REPLACED_REASON, each.last_error] if p)
        )
        if rest := [pk for pk in each.projects if pk not in row.projects]:
            _tell_added_again(each, each.person, rest, now)


def _hold(row, now):
    """A notification mail's or digest's retry while its recipient's mails
    wait (quiet hours, away; ``quiet.mails_held()``) isn't sent: what it
    tells about waits again, held, and goes with the mail at the start of
    their working time or after their return, like what happened meanwhile
    (``activity.mails.hold()``; decided 2026-11-29 by the user, verification
    round 9). An "added you" mail, held or retried, is built again for then
    (``projects.operations.tell_added()``, decided 2026-12-04 by the user,
    verification round 15: one held for Monday morning went to somebody
    away since, its retries at night); rows made before ``added`` was
    stored go as they are. Check-in and stale to-dos mails wait too
    (``_hold_again()``). The row is given up quietly, saying so. Returns
    whether it held."""
    from biwak.accounts.quiet import mails_held

    if row.added is not None:
        return _hold_added(row, now)
    if row.kind in {Kind.CHECKIN, Kind.STALE}:
        return _hold_again(row, now)
    person, notifications = _mailed(row)
    if not notifications or not mails_held(person, now):
        return False
    _put_back(person, notifications, held_at=now, tried_for=tried(row, now))
    _give_up(
        row,
        now,
        " ".join(part for part in [HELD_REASON, row.last_error] if part),
        notifications=[n.pk for n in notifications],
    )
    return True


HELD_REASON = "Not sent: the recipient's mails wait, it goes with the mail after."


HELD_AGAIN_REASON = "Not sent: the recipient's mails wait, it goes again then."


def _hold_again(row, now):
    """A check-in or stale to-dos mail's retry while its recipient's mails
    wait (decided 2026-12-04 by the user, verification round 16: they
    went at night and while away): a summary waits with the summaries
    held (``HeldSummary``, built then), a question or the stale to-dos
    mail goes again at the start of their working time or after their
    return (``quiet.next_release()``), checked then like any retry"""
    from biwak.accounts.quiet import mails_held, next_release

    person = _recipient(row)
    if person is None or person is DELETED or not mails_held(person, now):
        return False
    if occurrences := (row.source or {}).get("occurrences"):
        _give_up(row, now, " ".join(p for p in [HELD_REASON, row.last_error] if p))
        _hold_summary(person, occurrences, tried_for=tried(row, now))
        return True
    _give_up(row, now, " ".join(p for p in [HELD_AGAIN_REASON, row.last_error] if p))
    send(
        row.email_message(),
        row.kind,
        person=person,
        item=row.item_id,
        source=row.source,
        tried_for=tried(row, now),
        held_until=next_release(person, now),
        # The same message: its language, built again at its release if
        # theirs changed (``_relanguage()``)
        language=row.language,
    )
    return True


def follow_release(person, *, now=None):
    """The person's mails held for their working time or return (question,
    stale to-dos and "added you" mails, made for their release: a row
    never tried made for later) go at their release now: after "I'm back",
    the time away or the working time changed, like their notifications
    (``activity.mails.hold_before_release()``; found 2026-12-04,
    verification round 17: held for the old release, a daily question
    was dropped as not due then, never mailed). Call it after the change.
    Returns how many moved."""
    from biwak.accounts.quiet import next_release

    now = now or timezone.now()
    release = next_release(person, now)
    rows = (
        OutgoingMail.objects
        .pending()
        .select_for_update(skip_locked=True)
        .filter(person=person, attempts=0, created_at__gt=now)
        .exclude(created_at=release)
    )
    return rows.update(created_at=release, next_attempt_at=release)


def _hold_summary(person, occurrences, *, tried_for=None):
    """The summary of ``occurrences`` (IDs) waits for the person with the
    summaries held, which ``checkins.operations.send_held_summaries()``
    builds and checks when their mails may go"""
    from biwak.checkins.models import HeldSummary, Occurrence

    HeldSummary.objects.bulk_create(
        [
            HeldSummary(occurrence_id=pk, user=person)
            for pk in Occurrence.objects.filter(pk__in=occurrences).values_list(
                "pk", flat=True
            )
        ],
        ignore_conflicts=True,
    )
    _carry(
        HeldSummary.objects.filter(user=person, occurrence__in=occurrences),
        tried_for,
    )


def _rebuild_from_source(row, now):
    """A check-in summary's retry with an answer edited or trashed since
    it was built is built again with the answers as they are then (with
    the summaries held, ``_hold_summary()``); the stale to-dos mail's
    without the to-dos its person can't see or which aren't stale any
    more, as it's built (``stale.still_warned()``), none left, no mail
    (decided 2026-12-04 by the user, verification round 16). The row is
    given up quietly, saying so. Rows made before ``source`` was stored
    go as they are. Returns whether it built it again."""
    source = row.source or {}
    person = _recipient(row)
    if person is None or person is DELETED:
        return False
    if row.kind == Kind.CHECKIN and (occurrences := source.get("occurrences")):
        if not _answers_changed(occurrences, row.created_at):
            return False
        reason = (
            "Not sent: an answer was edited or deleted since, the mail is built again."
        )
        _give_up(row, now, " ".join(p for p in [reason, row.last_error] if p))
        _hold_summary(person, occurrences, tried_for=tried(row, now))
        return True
    if row.kind == Kind.STALE and (todos := source.get("todos")) is not None:
        return _rebuild_stale(row, person, todos, now)
    return False


def _answers_changed(occurrences, built_at):
    """Whether an answer of the occurrences (IDs) was edited or trashed
    after ``built_at``, or their question trashed (found 2026-12-07,
    verification round 19: dropped for good instead of waiting)"""
    from biwak.activity.models import Action, Event
    from biwak.checkins.models import Answer

    answers = Answer.objects.filter(occurrence__in=occurrences)
    return (
        answers.filter(item__trashed_at__gt=built_at).exists()
        or answers.filter(occurrence__question__item__trashed_at__gt=built_at).exists()
        or Event.objects.filter(
            item__in=answers.values("item"),
            action=Action.EDITED,
            created_at__gt=built_at,
        ).exists()
    )


def _rebuild_stale(row, person, todos, now):
    from biwak.accounts.quiet import next_release
    from biwak.items import stale

    items = stale.still_warned(person, todos, now)
    if {item.pk for item in items} == set(todos):
        return False
    reason = (
        "Not sent: a to-do it names isn't seen or stale any more, the mail is"
        " built again."
    )
    _give_up(row, now, " ".join(p for p in [reason, row.last_error] if p))
    release = next_release(person, now)
    if items:
        stale.mail_again(
            person,
            items,
            now=now,
            held_until=release if release > now else None,
            tried_for=tried(row, now),
        )
    return True


def _hold_added(row, now):
    from biwak.accounts.quiet import mails_held

    if not row.projects:
        return False
    person = _recipient(row)
    if person is None or person is DELETED or not mails_held(person, now):
        return False
    _give_up(row, now, " ".join(p for p in [HELD_REASON, row.last_error] if p))
    _tell_added_again(row, person, row.projects, now)
    return True


LANGUAGE_REASON = "Not sent: the recipient's language changed, the mail is built again."


def _relanguage(row, now):
    """A retry whose person switched their language since it was built is
    built again in theirs (decided 2026-12-05 by the user, verification
    round 18): a notification mail's notifications are put back
    (``_put_back()``), an "added you" mail is told again
    (``_tell_added_again()``), a summary waits with the summaries held
    (``_hold_summary()``), a question and the stale to-dos mail are built
    again at once. After the other checks: held mails are built for their
    release, and checked again then. The row is given up quietly, saying
    so. Rows made before ``language`` was stored, and other kinds, go as
    they are. Returns whether it built it again."""
    from biwak.accounts.languages import language_for

    if not row.language:
        return False
    person = _recipient(row)
    if person is None or person is DELETED or language_for(person) == row.language:
        return False
    source = row.source or {}
    error = " ".join(p for p in [LANGUAGE_REASON, row.last_error] if p)
    if row.added is not None and row.projects:
        _give_up(row, now, error)
        _tell_added_again(row, person, row.projects, now)
    elif row.kind in {Kind.NOTIFICATION, Kind.DIGEST}:
        person, notifications = _mailed(row)
        if not notifications:
            return False
        _put_back(person, notifications, tried_for=tried(row, now))
        _give_up(row, now, error, notifications=[n.pk for n in notifications])
    elif row.kind == Kind.CHECKIN and (occurrences := source.get("occurrences")):
        _give_up(row, now, error)
        _hold_summary(person, occurrences, tried_for=tried(row, now))
    elif row.kind == Kind.CHECKIN and source.get("occurrence") is not None:
        _give_up(row, now, error)
        _ask_again(row, person, source["occurrence"], now)
    elif row.kind == Kind.STALE and (todos := source.get("todos")) is not None:
        from biwak.items import stale

        _give_up(row, now, error)
        if items := stale.still_warned(person, todos, now):
            stale.mail_again(person, items, now=now, tried_for=tried(row, now))
    else:
        return False
    return True


def _ask_again(row, person, occurrence, now):
    """The check-in question mail of the row built again for its person
    (``checkins.mails.question_mail()``), in their language now"""
    from django.utils import translation

    from biwak.accounts.languages import language_for
    from biwak.activity import mentions
    from biwak.checkins.mails import question_mail
    from biwak.checkins.models import Occurrence

    found = (
        Occurrence.objects
        .select_related("question__item__project")
        .filter(pk=occurrence)
        .first()
    )
    if found is None:
        return
    with translation.override(language_for(person)), mentions.reading_as(person):
        message = question_mail(person, found)
    send(
        message,
        row.kind,
        person=person,
        item=row.item_id,
        source=row.source,
        now=now,
        tried_for=tried(row, now),
    )


def _seeing(item_id, people, *, even_trashed=False):
    """Whether one of ``people`` (IDs) can still see the item
    (``notify.who_can_see()``; none when it was deleted)"""
    from biwak.activity.notify import who_can_see
    from biwak.items.models import Item

    item = Item.objects.select_related("project").filter(pk=item_id).first()
    if item is None:
        return False
    return who_can_see(item, even_trashed=even_trashed).filter(pk__in=people).exists()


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
    None: it's to be sent"""
    if row.expires_at and now >= row.expires_at:
        # The last error stays: why it wasn't sent
        error = " ".join(
            part
            for part in ["Not sent before the login code expired.", row.last_error]
            if part
        )
        _give_up(row, now, error[:2000])
        return EXPIRED
    # 24 hours of trying in all (``tried()``); the admins are told by
    # ``retry()``
    if now >= row.created_at + GIVE_UP_AFTER - row.tried_for:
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
    if reason := (
        _undeliverable(row) or _not_wanted(row) or _not_due(row) or _not_theirs(row)
    ):
        # Quietly, like expired login codes: nothing for the admins to do
        _give_up(row, now, " ".join(part for part in [reason, row.last_error] if part))
        return DROPPED
    if _rebuild(row, now) or _narrow(row, now) or _rebuild_from_source(row, now):
        return REBUILT
    if _hold(row, now):
        return HELD
    if _relanguage(row, now):
        return REBUILT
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


def _give_up(row, now, error, *, notifications=None):
    """Its notifications (``notifications``, their IDs, when they're put
    back) count as never mailed: mentions removed meanwhile are forgotten
    (``notify.forget_after_mail()``, decided 2026-12-03 by the user)"""
    from biwak.activity.notify import forget_after_mail

    row.given_up_at = now
    row.next_attempt_at = None
    row.last_error = error
    row.save()
    if notifications is None:
        notifications = list(row.notifications.values_list("pk", flat=True))
    forget_after_mail(notifications)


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
    Returns how many it told about. Nothing locked without such rows: a
    run's start, before its projects' locks (``_lock_projects()``)."""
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
        f" {timezone.localtime(row.created_at):%Y-%m-%d %H:%M}{_before(row)};"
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


def _before(row):
    """How long the mails it continues were tried, for the admins"""
    if not row.tried_for:
        return ""
    hours = round(row.tried_for.total_seconds() / 3600, 1)
    return f" (and {hours:g} hours before it was held or built again)"


def prune(*, now=None):
    """Deletes rows older than ``RETENTION`` (``fairy_tasks``); returns how
    many"""
    cutoff = (now or timezone.now()) - RETENTION
    return OutgoingMail.objects.filter(created_at__lt=cutoff).delete()[0]
