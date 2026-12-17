"""The outbox (specs/mail-sending.md): every mail the app sends is a row
first, written in the transaction of the change it's about, sent once that
commits and retried until the transport accepted it. ``mail_admins`` goes
around it, through the plain mailer."""

import base64
import datetime as dt

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.mail import EmailMultiAlternatives
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Kind(models.TextChoices):
    """Also the tag in Resend's dashboard"""

    NOTIFICATION = "notification", _("notification")
    DIGEST = "digest", _("digest")
    # To-dos about to be marked obsolete (specs/stale-todos.md)
    STALE = "stale", _("stale to-dos")
    CHECKIN = "checkin", _("check-in")
    LOGIN_CODE = "login-code", _("login code")
    # allauth's other mails (none are on today)
    ACCOUNT = "account", _("account")
    INVITATION = "invitation", _("invitation")
    REPLY_REFUSED = "reply-refused", _("refused reply")
    # An integration's token unused for 30 days (specs/integrations.md)
    INTEGRATION = "integration", _("integration")
    # Only as a tag: mail_admins doesn't go through the outbox
    ADMIN = "admin", _("admin")


class Delivery(models.TextChoices):
    """What Resend's webhooks reported, the worst so far"""

    DELIVERED = "delivered", _("delivered")
    BOUNCED = "bounced", _("bounced")
    COMPLAINED = "complained", _("marked as spam")


class OutgoingMailQuerySet(models.QuerySet):
    def pending(self):
        """Neither accepted nor given up"""
        return self.filter(next_attempt_at__isnull=False)


class OutgoingMail(models.Model):
    kind = models.CharField(_("kind"), max_length=20, choices=Kind)
    # The bare addresses of To, Cc and Bcc, kept for the delivery events
    recipients = ArrayField(models.CharField(max_length=254), verbose_name=_("to"))
    # The message (serialize()); None once the transport accepted it, the
    # content is in Resend's log then (decided 2026-11-21)
    message = models.JSONField(_("message"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    attempts = models.PositiveIntegerField(_("attempts"), default=0)
    # None once sent or given up: nothing more to do
    next_attempt_at = models.DateTimeField(_("next attempt at"), null=True)
    # Login codes: not sent any more after the code expired
    expires_at = models.DateTimeField(_("expires at"), null=True, blank=True)
    sent_at = models.DateTimeField(_("sent at"), null=True, blank=True)
    given_up_at = models.DateTimeField(_("given up at"), null=True, blank=True)
    last_error = models.TextField(_("last error"), blank=True)
    # Resend's ID of the mail, which its webhooks report
    provider_id = models.CharField(_("provider ID"), max_length=200, blank=True)
    delivery = models.CharField(
        _("delivery"), max_length=20, choices=Delivery, blank=True
    )
    delivery_at = models.DateTimeField(_("delivery reported at"), null=True)
    delivery_detail = models.TextField(_("delivery detail"), blank=True)
    # The item a mail is about (notifications of one item, check-ins), so a
    # retry to somebody who can't see it any more is given up (decided
    # 2026-11-29 by the user, verification round 4). No constraint: an
    # item deleted meanwhile gives it up too.
    item = models.ForeignKey(
        "items.Item",
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("item"),
    )
    # The person a mail about their notifications, check-ins, stale to-dos
    # or being added is for: a retry checks them, not whoever has the
    # row's address, and goes to their address then (found 2026-12-04,
    # verification round 15: a retry after the address changed skipped
    # every check). No constraint: somebody deleted meanwhile gives it up.
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("person"),
    )
    # The projects an "added you" mail tells about: not sent once its
    # recipient is in none of them any more (decided 2026-12-03 by the
    # user, verification round 14)
    projects = ArrayField(
        models.IntegerField(), default=list, blank=True, verbose_name=_("projects")
    )
    # What else an "added you" mail is built from, ``{"actor": pk or None,
    # "message": the round's personal message}``: one held for the working
    # time is built again naming only the projects its recipient is still
    # in (decided 2026-12-03 by the user, verification round 14). None for
    # other mails.
    added = models.JSONField(_("added by"), null=True, blank=True)
    # What a check-in summary or stale to-dos mail tells about, so a retry
    # checks it and builds it again (decided 2026-12-04 by the user,
    # verification round 16): ``{"occurrences": [pks]}`` of a summary,
    # ``{"todos": [item pks]}`` of the stale to-dos mail. None for other
    # mails, and those made before it was stored.
    source = models.JSONField(_("built from"), null=True, blank=True)
    # The language it was built in, of a mail to one person (``person``):
    # a retry after they switched theirs is built again in the new one
    # (decided 2026-12-05 by the user, verification round 18). Empty for
    # rows made before it was stored.
    language = models.CharField(_("language"), max_length=10, blank=True)
    # How long the mails it continues were tried before (held or rebuilt by
    # the outbox): it's given up after 24 hours of trying in all
    # (``sending.tried()``; found 2026-12-04, the risks of verification
    # round 16: each new row restarted the 24 hours, never given up while
    # the mailer was down). The time waiting for the recipient (quiet
    # hours, away) doesn't count (decided 2026-12-04 by the user).
    tried_for = models.DurationField(_("tried for"), default=dt.timedelta)
    # Given up after 24 hours of trying, the admins not told yet: every
    # ``retry()`` tells them, at its start and its end, so a run killed or
    # failing after giving it up doesn't lose the notice (found 2026-12-04,
    # verification round 17)
    admins_to_tell = models.BooleanField(_("admins to tell"), default=False)

    objects = OutgoingMailQuerySet.as_manager()

    class Meta:
        verbose_name = _("outgoing mail")
        verbose_name_plural = _("outgoing mails")
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(
                fields=["next_attempt_at"],
                condition=models.Q(next_attempt_at__isnull=False),
                name="outbox_pending",
            ),
            models.Index(
                fields=["provider_id"],
                condition=~models.Q(provider_id=""),
                name="outbox_provider_id",
            ),
            models.Index(fields=["created_at"], name="outbox_created_at"),
            models.Index(
                fields=["id"],
                condition=models.Q(admins_to_tell=True),
                name="outbox_admins_to_tell",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} to {', '.join(self.recipients)}"

    @property
    def state(self):
        if self.sent_at:
            return _("sent")
        if self.given_up_at:
            return _("given up")
        return _("waiting")

    @property
    def subject(self):
        return (self.message or {}).get("subject", "")

    def email_message(self):
        return deserialize(self.message)


# The message as JSON -------------------------------------------------------


def serialize(message):
    """What's needed to build the same message again: addresses, subject,
    bodies, headers, alternatives, attachments (name, content, type)"""
    attachments = []
    for attachment in message.attachments:
        if not isinstance(attachment, tuple):
            raise TypeError("The outbox takes attachments as (name, content, type)")
        filename, content, mimetype = attachment
        if isinstance(content, bytes):
            content = {"base64": base64.b64encode(content).decode()}
        attachments.append([filename, content, mimetype])
    return {
        "subject": str(message.subject),
        "body": str(message.body),
        "content_subtype": message.content_subtype,
        "from_email": str(message.from_email),
        "to": [str(a) for a in message.to],
        "cc": [str(a) for a in message.cc],
        "bcc": [str(a) for a in message.bcc],
        "reply_to": [str(a) for a in message.reply_to],
        "headers": {str(k): str(v) for k, v in message.extra_headers.items()},
        "alternatives": [
            [str(content), mimetype]
            for content, mimetype in getattr(message, "alternatives", ())
        ],
        "attachments": attachments,
    }


def deserialize(data):
    message = EmailMultiAlternatives(
        data["subject"],
        data["body"],
        data["from_email"],
        data["to"],
        cc=data["cc"],
        bcc=data["bcc"],
        reply_to=data["reply_to"],
        headers=data["headers"],
    )
    message.content_subtype = data["content_subtype"]
    for content, mimetype in data["alternatives"]:
        message.attach_alternative(content, mimetype)
    for filename, content, mimetype in data["attachments"]:
        message.attach(
            filename,
            base64.b64decode(content["base64"])
            if isinstance(content, dict)
            else content,
            mimetype,
        )
    return message
