"""Posting replies by mail (specs/notifications.md, stage 2)

``receive()`` takes an ``InboundMail`` from any provider and decides, in
this order:

1. Each mail once per provider and ID (providers retry webhooks).
2. Auto-replies, out-of-office and bounces are dropped, never answered.
3. Without a known reply token, dropped; mails to the inbox go to
   ``biwak.forwarding`` (specs/forwarding.md).
4. At most 20 mails per token and hour, the rest dropped.
5. Posted as the token's person only if the ``From`` address is theirs,
   the receiving server's authentication passed, the token is valid and
   they can still see (and comment on, or answer) the item **now**.
   Otherwise one short answer per token says why.
6. The reply without quotes and signature, its attachments (at most
   25 MB each), through ``add_comment()`` or the check-in's ``answer()``;
   nothing left to post gets the short answer too.
"""

import datetime as dt
import logging

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from biwak.accounts.languages import language_for
from biwak.accounts.middleware import set_user_name
from biwak.activity import mentions
from biwak.activity.mails import sender
from biwak.activity.notify import can_see
from biwak.files import attachments, references
from biwak.files.models import markdown_name
from biwak.forwarding import operations as forwarding
from biwak.inbound.models import InboundMessage, InboundStatus, ReplyToken
from biwak.inbound.strip import reply_text
from biwak.inbound.tokens import token_in
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind
from biwak.projects.locks import lock_projects_of


logger = logging.getLogger(__name__)

# At most this many mails per token and hour (decided 2026-11-20)
RATE_LIMIT = 20
RATE_WINDOW = dt.timedelta(hours=1)
# Attachments of replies, each (decided 2026-11-20)
MAX_ATTACHMENT_SIZE = 25 * 2**20

# Answered with why, at most once per token
REJECTIONS = {
    InboundStatus.WRONG_SENDER,
    InboundStatus.UNAUTHENTICATED,
    InboundStatus.EXPIRED,
    InboundStatus.NO_ACCESS,
    InboundStatus.SHOWN,
    InboundStatus.RESTORING_SHOWS,
    # Nothing left after stripping (decided 2026-11-28 by the user,
    # verification round 2: a reply written below the quote is cut at the
    # quote's header)
    InboundStatus.EMPTY,
}


def is_automatic(mail):
    """Auto-replies, out-of-office notices and bounces"""
    auto_submitted = mail.header("Auto-Submitted").strip().lower()
    return bool(
        (auto_submitted and auto_submitted != "no")
        or mail.header("Precedence").strip().lower() in {"bulk", "junk", "list"}
        or (mail.envelope_sender is not None and not mail.envelope_sender)
        or "X-Autoreply" in mail.headers
        or "X-Autorespond" in mail.headers
        # Delivery status notifications (bounces)
        or mail.headers.get_content_type() == "multipart/report"
    )


def is_authenticated(mail):
    """What the receiving server reports for the ``From`` domain: DMARC
    passed, or DKIM passed (Resend reports DKIM as passed only when the
    signing domain is the ``From`` domain). SPF alone isn't enough: it's
    about the envelope sender, and Resend doesn't say whether that is
    aligned with ``From``."""
    return mail.dmarc == "pass" or mail.dkim == "pass"


def can_reply(user, token):
    """Whether the person may post this reply now: active, the item visible
    to them now, commentable; for check-ins asked the question"""
    from biwak.checkins.operations import can_answer

    item = token.item
    if not can_see(user, item):
        return False
    if token.occurrence_id:
        return can_answer(user, item)
    return item.is_commentable


def receive(mail, *, provider, provider_id, now=None):
    """Records and handles the mail; None if it was received before"""
    now = now or timezone.now()
    with transaction.atomic():
        try:
            with transaction.atomic():
                message = InboundMessage.objects.create(
                    provider=provider,
                    provider_id=provider_id,
                    received_at=now,
                    sender=mail.sender[:300],
                )
        except IntegrityError:
            return None
        message.status = _handle(message, mail, now)
        message.save()
    logger.info("Mail %s from %s: %s", provider_id, mail.sender, message.status)
    return message


def _handle(message, mail, now):
    if is_automatic(mail):
        return InboundStatus.LOOP
    value = token_in(mail.recipients)
    if value is None and forwarding.is_inbox(mail.recipients):
        return forwarding.receive(message, mail, now)
    # The token's row locked (two deliveries of one reply wait for each
    # other), not the project's: its attachments are stored first, outside
    # that lock (``_post_content()``; the row is exempt from the order
    # check, ``locks.OUTSIDE_PROJECTS``)
    token = (
        ReplyToken.objects
        .select_for_update(of=("self",))
        .select_related("user", "item__project", "occurrence")
        .filter(token=value)
        .first()
        if value
        else None
    )
    if token is None:
        return InboundStatus.UNKNOWN_TOKEN
    message.token = token
    recent = (
        InboundMessage.objects
        .filter(token=token, received_at__gt=now - RATE_WINDOW)
        .exclude(pk=message.pk)
        .count()
    )
    if recent >= RATE_LIMIT:
        return InboundStatus.RATE_LIMITED

    user = token.user
    authenticated = is_authenticated(mail)
    if not mail.sender or mail.sender != user.email.lower():
        status = InboundStatus.WRONG_SENDER
    elif not authenticated:
        status = InboundStatus.UNAUTHENTICATED
    elif not token.is_valid(now):
        status = InboundStatus.EXPIRED
    elif not can_reply(user, token):
        status = InboundStatus.NO_ACCESS
    elif _shown_since(token, token.item):
        status = InboundStatus.SHOWN
    else:
        status = _post(message, mail, token)
        if status not in REJECTIONS:
            return status
    _reject(token, mail, status, authenticated=authenticated, now=now)
    return status


def _shown_since(token, item):
    """The mail quoted what was internal then and clients see it now
    (decided 2026-11-28); an answer to a check-in question's mail goes
    through (decided 2026-11-28 by the user, verification round 3).
    Decided again under the lock (``ShownSince``)."""
    return token.internal and item.is_client_visible and token.occurrence_id is None


class ShownSince(Exception):
    """Shown to clients after the first check, before the lock (found
    2026-11-29, verification round 11: the reply was posted)"""


def _post(message, mail, token):
    from biwak.checkins.operations import (
        NotAllowed,
        RestoringShows,
        restorable_answer,
    )
    from biwak.items import visibility
    from biwak.items.operations import Gone

    user = token.user
    # The pages ask first, a reply can't (decided 2026-11-28)
    if (
        token.occurrence_id
        and (trashed := restorable_answer(token.occurrence, user))
        and visibility.shown_by_restoring(trashed)
    ):
        return InboundStatus.RESTORING_SHOWS
    text = reply_text(mail)
    files = []
    skipped = []
    for attachment in mail.attachments:
        if len(attachment.content) > MAX_ATTACHMENT_SIZE:
            skipped.append(attachment.name)
            continue
        files.append(attachment)
    if not text and not files and not skipped:
        return InboundStatus.EMPTY

    set_user_name(user)
    try:
        return _post_content(message, token, text, files, skipped)
    except Gone, NotAllowed:
        # The question trashed since ``can_reply()`` (found 2026-11-29,
        # after verification round 6), or access to it lost (verification
        # round 7): as if it had been before
        return InboundStatus.NO_ACCESS
    except ShownSince:
        return InboundStatus.SHOWN
    except RestoringShows:
        # The answer trashed after the check above (verification round 8,
        # 2026-11-29): refused as the check refuses
        return InboundStatus.RESTORING_SHOWS


@attachments.cleans_up_files
def _post_content(message, token, text, files, skipped):
    """Posts it, the attachments stored first (``attachments.stored()``),
    outside the project's lock (decided 2026-11-29 by the user), their rows
    saved under the lock of the project the item is in now; a refused
    answer takes them back"""
    uploaded = [
        attachments.stored(
            project=token.item.project,
            file=ContentFile(attachment.content, name=attachment.name),
            uploaded_by=token.user,
        )
        for attachment in files
    ]
    return _post_stored(message, token, text, uploaded, skipped)


@transaction.atomic
def _post_stored(message, token, text, uploaded, skipped):
    from biwak.checkins.operations import answer
    from biwak.items.models import Item
    from biwak.items.operations import Gone, add_comment

    user = token.user
    # By its id: moved to another project meanwhile, the reply follows it
    # (the new project locked in id order, else ``Busy`` without waiting:
    # the webhook fails and Resend delivers it again), and ``add_comment()``
    # and ``answer()`` decide under the lock whether the person sees it
    # there (decided 2026-11-29 by the user, after verification round 10:
    # refused "no access" before, ``MovedAway``)
    if not lock_projects_of(token.item_id):
        raise Gone
    item = Item.objects.select_related("project").get(pk=token.item_id)
    if _shown_since(token, item):
        raise ShownSince
    for upload in uploaded:
        upload.project = item.project
        upload.save()
    with translation.override(language_for(user)):
        too_large = [
            _("An attachment was too large and is not included: %(name)s")
            % {"name": markdown_name(name)}
            for name in skipped
        ]
    # Read as the person writing, like the API: their ``@localpart`` of a
    # person without a name (found 2026-11-29, verification round 8), the
    # labels in their language
    with mentions.reading_as(user), translation.override(language_for(user)):
        text = mentions.resolve(item, text, author=user)
    # The files below, linked by their rows: below a fence the text leaves
    # open, or in code, they're no references (decided 2026-12-04 by the
    # user, verification round 17: never linked, deleted the next day)
    content = "\n\n".join(
        part
        for part in [
            references.closed(text),
            "\n".join(upload.markdown for upload in uploaded),
            "\n".join(too_large),
        ]
        if part
    )
    if token.occurrence_id:
        message.answer = answer(
            item, user=user, content=content, occurrence=token.occurrence
        )
        attachments.attach(message.answer, uploaded)
    else:
        message.comment = add_comment(item, author=user, content=content)
        attachments.attach(message.comment.item, uploaded)
    if skipped:
        message.error = "Larger than 25 MB, left out: " + ", ".join(skipped)
    return InboundStatus.POSTED


def _reject(token, mail, status, *, authenticated, now):
    """One short answer per token saying why. To the ``From`` address only
    when the receiving server confirmed it (else the answer could go to
    whoever was impersonated), otherwise to the token's person, who got
    the mail replied to."""
    if token.error_sent_at is not None:
        return
    user = token.user
    to_user = not (authenticated and mail.sender)
    if to_user and not user.is_active:
        return
    recipient = user.email if to_user else mail.sender
    # Somebody else's address: they never chose
    language = (
        language_for(user)
        if recipient.lower() == user.email.lower()
        else settings.LANGUAGE_CODE
    )
    with translation.override(language):
        reasons = {
            InboundStatus.WRONG_SENDER: _(
                "Replies are only posted when they come from the address the"
                " notification was sent to."
            ),
            InboundStatus.UNAUTHENTICATED: _(
                "The receiving mail server couldn't confirm that the reply"
                " came from your address (SPF, DKIM and DMARC)."
            ),
            InboundStatus.EXPIRED: _(
                "The reply address isn't valid any more. Reply to a newer"
                " notification or in the app."
            ),
            InboundStatus.NO_ACCESS: _(
                "You can't see or answer what you replied to any more."
            ),
            InboundStatus.SHOWN: _("Clients see this now: reply in the app."),
            InboundStatus.RESTORING_SHOWS: _(
                "Your answer is in the trash and would show clients what they"
                " didn't see: answer in the app."
            ),
            InboundStatus.EMPTY: _(
                "Nothing was found to post above the quoted mail. Write your"
                " reply above it."
            ),
        }
        headers = {"Auto-Submitted": "auto-replied"}
        if mail.message_id:
            headers |= {"In-Reply-To": mail.message_id, "References": mail.message_id}
        message = EmailMessage(
            _("Your reply couldn't be posted"),
            render_to_string(
                "inbound/rejection.txt",
                {"reason": reasons[status], "subject": mail.subject},
            ),
            sender("Biwak"),
            [recipient],
            headers=headers,
        )
    token.error_sent_at = now
    token.save(update_fields=["error_sent_at"])
    # Through the outbox: sent once this commits
    # Their person when it's their address (a retry checks them), not an
    # address the receiving server confirmed
    mine = recipient.lower() == user.email.lower()
    outbox.send(message, MailKind.REPLY_REFUSED, person=user if mine else None)
