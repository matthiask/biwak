"""Integrations (specs/integrations.md): accounts of tools working with
Biwak unattended, made and managed by admins, with API tokens that never
expire. Deactivating and activating go through
``biwak.organizations.activation`` like people's (admins only for
integrations); adding them to projects through
``projects.operations.add_member()`` (admins only). Managing them records
no event, like managing teams and tokens: the audit log has it."""

import datetime as dt
import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from biwak.accounts import operations as accounts_ops
from biwak.accounts.languages import language_for
from biwak.accounts.models import APIToken, User
from biwak.api_conventions import absolute
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind
from biwak.projects import locks


logger = logging.getLogger(__name__)

NAME_LENGTH = User._meta.get_field("full_name").max_length
TITLE_LENGTH = APIToken._meta.get_field("title").max_length
# The admins hear of a token unused this long (decided 2026-12-16 by the
# user, issue #15)
UNUSED_AFTER = dt.timedelta(days=30)


def can_manage(user):
    """Admins only (decided 2026-12-16 by the user, issue #15)"""
    return bool(
        user.is_authenticated
        and user.is_active
        and user.is_admin
        and not user.is_integration
    )


def _check(actor):
    if not can_manage(actor):
        raise PermissionError(_("Only admins manage integrations."))


def integrations():
    return User.objects.filter(is_integration=True)


def clean_name(name):
    """The name stripped; ``ValidationError`` when empty or too long"""
    name = (name or "").strip()
    if not name:
        raise ValidationError(_("An integration needs a name."))
    if len(name) > NAME_LENGTH:
        raise ValidationError(
            _("At most %(count)s characters.") % {"count": NAME_LENGTH}
        )
    return name


def clean_title(title):
    title = (title or "").strip()
    if not title:
        raise ValidationError(_("A token needs a title."))
    if len(title) > TITLE_LENGTH:
        raise ValidationError(
            _("At most %(count)s characters.") % {"count": TITLE_LENGTH}
        )
    return title


def _locked(integration):
    """The integration read again under its row's lock"""
    return integrations().select_for_update(no_key=True).get(pk=integration.pk)


@transaction.atomic
def create(*, name, actor, image=None):
    """A new integration named ``name``, with the image in ``image``
    (bytes, ``accounts.operations.InvalidImage``) if given: no address, no
    organization, its mark a plug. ``PermissionError`` for anybody but
    admins."""
    _check(actor)
    integration = User(is_integration=True, email=None, full_name=clean_name(name))
    integration.set_unusable_password()
    integration.save()
    if image is not None:
        accounts_ops.store_image(integration, image)
    return integration


@transaction.atomic
def rename(integration, *, name, actor):
    _check(actor)
    integration = _locked(integration)
    integration.full_name = clean_name(name)
    integration.save(update_fields=["full_name"])
    return integration


@transaction.atomic
def set_image(integration, data, *, actor):
    """Its image (the profile images' rules, specs/people.md)"""
    _check(actor)
    return accounts_ops.store_image(_locked(integration), data)


@transaction.atomic
def remove_image(integration, *, actor):
    """Back to the plug"""
    _check(actor)
    return accounts_ops.remove_image(_locked(integration), actor=actor)


@transaction.atomic
def create_token(integration, *, title, access, actor):
    """A token of the integration, ``(token, secret)``: the secret can't be
    shown again. Read only or read and write, the admin decides (no
    default). ``PermissionDenied`` when the integration was deactivated
    meanwhile (``APIToken.create_for()`` under its lock)."""
    _check(actor)
    if not integration.is_integration:
        raise ValueError("Not an integration")
    return APIToken.create_for(
        user=integration,
        title=clean_title(title),
        access=APIToken.Access(access),
        created_by=actor,
    )


@transaction.atomic
def revoke_token(token, *, actor):
    """Deletes an integration's token; its requests are refused at once or
    at their first lock (``locks.check_actor()``). Returns whether it was
    still there."""
    _check(actor)
    if not token.user.is_integration:
        raise ValueError("Not an integration's token")
    # What ending its access deletes, first (``locks.lock_sign_in()``)
    locks.lock_sign_in([token.user_id])
    deleted, _rows = APIToken.objects.filter(pk=token.pk).delete()
    return bool(deleted)


def tokens(integration):
    return integration.api_tokens.select_related("created_by").order_by(
        "-created_at", "-pk"
    )


# The mail about an unused token (decided 2026-12-17 by the user, issue #15)


def _cutoff(day):
    """The last day of a last use (or making) that counts as unused on
    ``day``"""
    return day - UNUSED_AFTER


def unused_tokens(day):
    """The tokens of active integrations whose last use, or their making
    when never used, was 30 days or more before ``day`` (in the
    installation's time zone, as tokens count) and whose admins weren't
    told since"""
    cutoff = _cutoff(day)
    made_by = timezone.make_aware(
        dt.datetime.combine(cutoff + dt.timedelta(days=1), dt.time.min),
        timezone.get_default_timezone(),
    )
    return APIToken.objects.filter(
        Q(last_used_on__lte=cutoff)
        | Q(last_used_on__isnull=True, created_at__lt=made_by),
        user__is_integration=True,
        user__is_active=True,
        unused_told_on__isnull=True,
    )


def tell_unused(*, now=None):
    """The daily mail (``fairy_tasks``) to the active admins about the
    integrations' tokens unused for 30 days (``unused_tokens()``): one mail
    per admin and run listing them all, in the admin's language, held for
    their working time like other mails, also for those on "No mails"
    and those whose address bounced (it's about the installation; decided
    2026-12-17 by the user, verification round 34); then each token's ``unused_told_on``
    is set, so it's told once, again only after it was used and stopped
    again. One transaction. Returns how many tokens it told about."""
    now = now or timezone.now()
    day = timezone.localdate(now, timezone=timezone.get_default_timezone())
    with transaction.atomic():
        found = list(
            unused_tokens(day)
            .select_for_update(of=("self",), skip_locked=True)
            .select_related("user")
            .order_by(Lower("user__full_name"), "user", "title", "pk")
        )
        if not found:
            return 0
        admins = list(User.objects.active().filter(is_admin=True).order_by("pk"))
        for admin in admins:
            _mail(admin, found, now)
        APIToken.objects.filter(pk__in=[token.pk for token in found]).update(
            unused_told_on=day
        )
    return len(found)


def token_line(token):
    """What the mail says of a token"""
    values = {
        "title": token.title,
        "integration": token.user,
    }
    if token.last_used_on:
        return _(
            "The token “%(title)s” of %(integration)s was last used on %(day)s."
        ) % (values | {"day": date_format(token.last_used_on, "DATE_FORMAT")})
    made = timezone.localdate(token.created_at, timezone.get_default_timezone())
    return _(
        "The token “%(title)s” of %(integration)s was never used since"
        " it was made on %(day)s."
    ) % (values | {"day": date_format(made, "DATE_FORMAT")})


def unused_mail(admin, found):
    """The mail to ``admin`` about the tokens ``found``"""
    from biwak.activity.mails import build_mail

    subject = ngettext(
        "[Biwak] An integration's token wasn't used for 30 days",
        "[Biwak] %(count)d tokens of integrations weren't used for 30 days",
        len(found),
    ) % {"count": len(found)}
    return build_mail(
        admin,
        subject=subject,
        template="mails/integration_unused",
        context={
            "tokens": [
                {
                    "line": token_line(token),
                    "url": absolute(reverse("integration", args=[token.user_id])),
                }
                for token in found
            ]
        },
    )


def _mail(admin, found, now):
    from biwak.accounts.quiet import next_release

    release = next_release(admin, now)
    with translation.override(language_for(admin)):
        message = unused_mail(admin, found)
    outbox.send(
        message,
        MailKind.INTEGRATION,
        person=admin,
        now=now,
        held_until=release if release > now else None,
    )
