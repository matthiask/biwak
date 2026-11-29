"""What Resend's webhooks report about the mails we sent
(specs/mail-sending.md): delivered, bounced, marked as spam. A hard bounce
or a complaint marks the address undeliverable (``User.mail_undeliverable_at``):
no more notification mails, digests and check-in mails go to it. A mail
sent after the bounced one and delivered clears it (decided 2026-11-28 by
the user, verification rounds 2 and 3: a sign-in code got through). A bounce
of a mail sent before the mark was last cleared (``User.mail_cleared_at``:
by a delivery, the delivered mail's ``sent_at``) is ignored (decided
2026-11-29 by the user, verification, and round 6)."""

import logging
from email.utils import parseaddr

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from biwak.accounts.models import User
from biwak.outbox.models import Delivery, OutgoingMail


logger = logging.getLogger(__name__)

EVENTS = {
    "email.delivered": Delivery.DELIVERED,
    "email.bounced": Delivery.BOUNCED,
    "email.complained": Delivery.COMPLAINED,
}
# The worst so far stays: a complaint after the delivery, not the other way
RANK = {"": 0, Delivery.DELIVERED: 1, Delivery.BOUNCED: 2, Delivery.COMPLAINED: 3}


def _addresses(values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return set()
    return {
        parseaddr(value)[1].lower() for value in values if isinstance(value, str)
    } - {""}


def record(event, *, now=None):
    """Records a delivery event (Resend's webhook payload, its signature
    checked); returns whether it was about a mail of ours"""
    now = now or timezone.now()
    data = event.get("data")
    if not isinstance(data, dict):
        return False
    email_id = data.get("email_id")
    if not isinstance(email_id, str) or not email_id:
        return False
    delivery = EVENTS[event["type"]]
    bounce = data.get("bounce") if isinstance(data.get("bounce"), dict) else {}
    # Resend: "Permanent" or "Temporary"; only a permanent one is hard
    hard = delivery == Delivery.COMPLAINED or (
        delivery == Delivery.BOUNCED and bounce.get("type") == "Permanent"
    )
    with transaction.atomic():
        row = (
            OutgoingMail.objects
            .select_for_update()
            .filter(provider_id=email_id)
            .first()
        )
        if row is None:
            # Not ours (another app on the account), or deleted after
            # ``sending.RETENTION``
            return False
        if delivery == Delivery.BOUNCED:
            row.delivery_detail = " ".join(
                str(bounce.get(key) or "") for key in ("type", "subType", "message")
            ).strip()[:2000]
        if (delivery != Delivery.BOUNCED or hard) and RANK[delivery] >= RANK[
            row.delivery
        ]:
            row.delivery = delivery
            row.delivery_at = now
        row.save()
        recipients = {address.lower() for address in row.recipients}
        # The addresses Resend names, if they're the mail's
        addresses = (_addresses(data.get("to")) & recipients) or recipients
        if delivery == Delivery.DELIVERED:
            _clear(addresses, row)
        if hard:
            sent_at = row.sent_at or row.created_at
            for address in addresses - _delivered_since(row):
                # Not when the mail went before the mark was last cleared
                # (decided 2026-11-29 by the user, verification)
                marked = (
                    User.objects
                    .filter(email__iexact=address, mail_undeliverable_at__isnull=True)
                    .filter(
                        Q(mail_cleared_at__isnull=True) | Q(mail_cleared_at__lt=sent_at)
                    )
                    .update(mail_undeliverable_at=now)
                )
                if marked:
                    logger.warning(
                        "Mail to %s is undeliverable (%s)", address, delivery
                    )
    return True


def _spellings(row):
    """The row's addresses (lowercase) and the spellings mails to them may
    have: the row's and the people's"""
    addresses = {address.lower() for address in row.recipients}
    people = Q()
    for address in addresses:
        people |= Q(email__iexact=address)
    spellings = {*row.recipients, *addresses} | set(
        User.objects.filter(people).values_list("email", flat=True)
    )
    return addresses, list(spellings)


def _delivered_since(row):
    """The addresses of ``row`` a mail sent after it was delivered to: a
    bounce or complaint reported after that doesn't mark them (decided
    2026-11-28 by the user, verification round 3)"""
    addresses, spellings = _spellings(row)
    delivered = OutgoingMail.objects.filter(
        delivery=Delivery.DELIVERED,
        sent_at__gt=row.sent_at or row.created_at,
        recipients__overlap=spellings,
    ).values_list("recipients", flat=True)
    return {
        address.lower() for recipients in delivered for address in recipients
    } & addresses


def _clear(addresses, row):
    """The mark of the addresses, if the delivered ``row`` was sent after
    the last mail to them that bounced or was complained about, whichever
    was reported first (decided 2026-11-28 by the user, verification round
    3; the row itself, bounced, never clears); after the mark when no such
    mail is kept any more (``sending.RETENTION``). The address works
    again. Saved like the admin's "Mail to the selected people works
    again", which drops the mails that piled up (``User.save()``)."""
    sent_at = row.sent_at or row.created_at
    _, spellings = _spellings(row)
    failed = OutgoingMail.objects.filter(
        delivery__in=[Delivery.BOUNCED, Delivery.COMPLAINED],
        recipients__overlap=spellings,
    ).values_list("recipients", "sent_at", "created_at")
    last_failed = {}
    for recipients, failed_sent_at, created_at in failed:
        for address in {address.lower() for address in recipients} & addresses:
            at = failed_sent_at or created_at
            last_failed[address] = max(last_failed.get(address, at), at)
    for address in addresses:
        users = User.objects.filter(
            email__iexact=address, mail_undeliverable_at__isnull=False
        )
        if address in last_failed:
            if last_failed[address] >= sent_at:
                continue
        else:
            users = users.filter(mail_undeliverable_at__lt=sent_at)
        for user in users:
            user.mail_undeliverable_at = None
            # Cleared as of the delivered mail: a bounce of one sent after
            # it counts (decided 2026-11-29 by the user, verification round
            # 6: the report's time ignored those sent in between)
            user.mail_cleared_by = sent_at
            user.save(update_fields=["mail_undeliverable_at"])
            logger.info("Mail to %s is delivered again", address)
