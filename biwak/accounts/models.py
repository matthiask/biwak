import datetime as dt
import hashlib
import json
import secrets

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy as _


def verify_email(user):
    """The person's address as allauth's verified primary address: codes
    and invitations go there, so it's proven, and allauth only confirms
    who someone is (before adding a passkey) by codes to verified
    addresses; without one it answers 403 (no passwords here). A changed
    address replaces the old one: it doesn't log in anymore and can be
    given to somebody else"""
    from allauth.account.models import EmailAddress

    EmailAddress.objects.filter(user=user).exclude(email__iexact=user.email).delete()
    EmailAddress.objects.update_or_create(
        user=user,
        email__iexact=user.email,
        defaults={"email": user.email, "verified": True, "primary": True},
    )


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **kwargs):
        user = self.model(email=self.normalize_email(email), **kwargs)
        # No passwords (specs/access.md): codes by mail, passkeys, Google
        user.set_unusable_password()
        user.save()
        verify_email(user)
        return user

    def create_superuser(self, email, password=None, **kwargs):
        """Admins are own staff (decided 2026-11-21)"""
        from biwak.organizations.models import Organization

        kwargs.setdefault("organization", Organization.objects.own())
        return self.create_user(email, password, is_admin=True, **kwargs)

    def active(self):
        return self.filter(is_active=True)

    def invited(self):
        """Invitations (specs/activation.md, "Inviting"): active people who were
        invited and have never signed in, the oldest invitation first. Never
        integrations: one invited before that was refused (found 2026-12-17
        in verification round 34) has no address to list."""
        return self.filter(
            is_active=True,
            invited_at__isnull=False,
            last_login__isnull=True,
            is_integration=False,
        ).order_by("invited_at", "pk")


class NotificationLevel(models.TextChoices):
    """Which notifications somebody gets (specs/notifications.md)"""

    EVERYTHING = "everything", _("Everything")
    CONCERNS_ME = "concerns_me", _("Only what concerns me")


class MailDelivery(models.TextChoices):
    EACH = "each", _("A mail for each change")
    DIGEST = "digest", _("A daily digest")
    # In the lantern only (specs/lantern.md)
    NONE = "none", _("No mails")


def default_working_days():
    """Monday to Friday (``date.weekday()``), the preset (specs/quiet-hours.md)"""
    return [0, 1, 2, 3, 4]


class Theme(models.TextChoices):
    """The stored choice follows the person to other devices; AUTO is the
    system's (specs/keyboard.md)"""

    AUTO = "auto", _("As the system")
    LIGHT = "light", _("Light")
    DARK = "dark", _("Dark")


class Color(models.TextChoices):
    """The palette: the one list of names, stored as such (specs/keyboard.md,
    "The palette"); the tokens are ``--wb-palette-<name>-*`` in
    ``frontend/styles/main.css``. The accent colors and the project colors
    (specs/project-colors.md) are chosen from it. The clients' amber is
    reserved and not in the palette."""

    HEATHER = "heather", _("Heather")
    LAKE = "lake", _("Lake")
    FOREST = "forest", _("Forest")
    GLACIER = "glacier", _("Glacier")
    EMBER = "ember", _("Ember")
    ALPENGLOW = "alpenglow", _("Alpenglow")
    MOSS = "moss", _("Moss")
    SLATE = "slate", _("Slate")
    BARK = "bark", _("Bark")
    BERRY = "berry", _("Berry")


# The colors people may pick as their accent; the others are for projects
# only. The default first (decided 2026-12-13 by the user, UI review)
ACCENT_NAMES = ["lake", "heather", "forest", "glacier", "ember", "alpenglow"]
Accent = models.TextChoices(
    "Accent", [(Color(name).name, (name, Color(name).label)) for name in ACCENT_NAMES]
)
Accent.__doc__ = "The accent colors people choose from, a part of ``Color``"
PALETTE = Color.values


def own_staff(prefix=""):
    """``Q()`` for the people who see all-access projects
    (``User.sees_all_access``); ``prefix`` for lookups through a relation,
    e.g. ``"user__"``. Never integrations (specs/integrations.md)."""
    return Q(**{
        f"{prefix}is_client": False,
        f"{prefix}is_integration": False,
        f"{prefix}organization__kind": "own",
    })


def shows_email(viewer, user):
    """Whether ``viewer`` sees ``user``'s address: staff and externals
    everybody's they see, clients only those of their own organization,
    everybody their own (decided 2026-11-29 by the user, verification:
    everywhere, the People page, a project's people page and the API);
    nobody (no reader, not signed in) none; nobody an address that isn't
    there (integrations', verification round 35)"""
    if viewer is None or not viewer.is_authenticated or not user.email:
        return False
    return (
        not viewer.is_client
        or viewer.pk == user.pk
        or (
            viewer.organization_id is not None
            and user.organization_id == viewer.organization_id
        )
    )


# Integrations' mark (``.wb-mark-integration`` in ``frontend/styles/main.css``,
# a plug), not one of the drawn marks people choose from
INTEGRATION_MARK = "integration"

EMAIL_TAKEN = _("Another account has this address already (capitals don't count).")


class User(AbstractBaseUser):
    """Staff or client (specs/access.md). Everybody can belong to an
    organization (specs/organizations.md); staff of an organization other
    than the own one are externals. Integrations (``is_integration``,
    specs/integrations.md) are accounts of tools: no address, no sign-in,
    reaching only their projects."""

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"

    # Unique ignoring case too (``accounts_user_email_ci``, decided
    # 2026-12-04 by the user, verification round 15: every lookup is
    # ``iexact``). Empty only for integrations, which nothing finds by
    # address (``accounts_user_email_unless_integration``); NULL, not "",
    # so it stays unique among those set
    email = models.EmailField(  # noqa: DJ001
        _("email"),
        max_length=254,
        unique=True,
        null=True,
        error_messages={"unique": EMAIL_TAKEN},
    )
    full_name = models.CharField(_("full name"), max_length=200, blank=True)
    short_name = models.CharField(_("short name"), max_length=30, blank=True)
    # Chosen in the settings; empty is "Automatic": pages follow the
    # browser, mails ``invitation_language`` (specs/languages.md)
    language = models.CharField(
        _("language"), max_length=10, choices=settings.LANGUAGES, blank=True
    )
    # The language of the last invitation mail, the inviter's at the time:
    # mails use it until the person chooses one (``language_for()``)
    invitation_language = models.CharField(
        _("invitation's language"),
        max_length=10,
        choices=settings.LANGUAGES,
        blank=True,
    )
    is_active = models.BooleanField(_("is active"), default=True)
    is_admin = models.BooleanField(_("is admin"), default=False)
    is_client = models.BooleanField(
        _("is client"),
        default=False,
        help_text=_(
            "Clients only see projects they're members of, and in them only"
            " what is visible to clients."
        ),
    )
    # An account of a tool (specs/integrations.md): set when it's made,
    # never changed; never a client or an admin, no address, can't sign in
    is_integration = models.BooleanField(_("is integration"), default=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.PROTECT,
        related_name="people",
        verbose_name=_("organization"),
        null=True,
        blank=True,
    )
    # Who invited the person and when (specs/activation.md, "Inviting"): set by
    # ``invite_people()`` when it creates them. An invitation is somebody
    # invited who has never signed in (``User.objects.invited()``).
    invited_by = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("invited by"),
    )
    invited_at = models.DateTimeField(_("invited at"), null=True, blank=True)
    # The inviter's personal message, plain text, sent with the invitation
    # mail again by "Resend"; cleared when the invitation ends (signing in,
    # activating, deactivating; decided 2026-11-29 by the user, GitHub issue
    # #5, specs/activation.md, "Personal message")
    invitation_message = models.TextField(_("invitation's message"), blank=True)
    # The account was created by inviting (``invite_people()``), not by the
    # import and activated with the mail: only such invitations can be
    # withdrawn (decided 2026-11-28 by the user, verification round 2)
    created_by_invitation = models.BooleanField(
        _("created by an invitation"), default=False
    )
    # When they were staff, for people made a client (and maybe staff
    # again): ``[from, until]`` as ISO times, ``from`` None for staff from
    # the start, ``until`` None while they're staff. Of what they created
    # as staff, a client changes only what clients create
    # (``items.operations.can_change()``, decided 2026-11-28 by the user,
    # verification round 2); periods, so a client made staff and client
    # again keeps what they created as a client (verification round 4,
    # 2026-11-29). Set by ``org_ops.made_client()`` and ``made_staff()``;
    # empty for clients from the start.
    staff_periods = models.JSONField(_("staff periods"), default=list, blank=True)
    # The day the person left (specs/activation.md, "People who left"): set
    # by deactivating and by the importer for people Basecamp no longer has,
    # cleared by activating. Inactive people without it wait to be activated.
    left_at = models.DateField(_("left on"), null=True, blank=True)
    # Set together with ``left_at`` by the importer (gone from Basecamp's
    # account): only such a date is cleared when they are back in Basecamp;
    # a date set by deactivating stays
    left_in_basecamp = models.BooleanField(_("left in Basecamp"), default=False)
    # Overridable per project and item (biwak.activity.models.LevelOverride)
    notification_level = models.CharField(
        _("notifications"),
        max_length=20,
        choices=NotificationLevel,
        # Not everything (decided 2026-11-22): a post to everybody would
        # subscribe everybody to its comments
        default=NotificationLevel.CONCERNS_ME,
    )
    mail_delivery = models.CharField(
        _("mail delivery"),
        max_length=20,
        choices=MailDelivery,
        default=MailDelivery.EACH,
    )
    # A dot on the tab's icon while there are unread notifications
    # (specs/lantern.md),
    # on by default (decided 2026-11-21)
    lantern_in_favicon = models.BooleanField(
        _("unread notifications on the tab's icon"), default=True
    )

    # Quiet hours (specs/quiet-hours.md): off by default; on, notification
    # mails and digests wait outside the working days and hours, in the
    # installation's time zone (decided 2026-11-22: no time zone per person)
    quiet_hours = models.BooleanField(_("quiet hours"), default=False)
    working_days = ArrayField(
        models.PositiveSmallIntegerField(),
        verbose_name=_("working days"),
        default=default_working_days,
        blank=True,
    )
    working_from = models.TimeField(_("working from"), default=dt.time(8))
    working_until = models.TimeField(_("working until"), default=dt.time(18))
    # Out of office: away up to and including this day, in the installation's
    # time zone; ends by itself the day after (``is_away``)
    away_until = models.DateField(_("away until"), null=True, blank=True)
    away_note = models.CharField(_("away note"), max_length=200, blank=True)

    # The offer to add a passkey after logging in by code (specs/access.md)
    # stops for good once the person dismissed it or added a passkey
    passkey_offer_done = models.BooleanField(_("passkey offer done"), default=False)
    # The last reset of the person's sign-in (``activation.reset_sign_in()``):
    # a code asked for before it doesn't sign in anymore
    # (``signin.ConfirmLoginCodeView``, decided 2026-12-10 by the user,
    # the risks of verification round 23)
    sign_in_reset_at = models.DateTimeField(
        _("sign-in reset at"), null=True, blank=True
    )

    # Resend reported a hard bounce or a complaint for the address
    # (specs/mail-sending.md): no notification mails, digests and check-in
    # mails go to it; cleared when the address changes, or by an admin
    mail_undeliverable_at = models.DateTimeField(
        _("mail undeliverable since"),
        null=True,
        blank=True,
        help_text=_(
            "Mail to the address bounced or was marked as spam. Clear it once"
            " the address works again."
        ),
    )

    # When the mark was last cleared (an admin, a delivery: its mail's
    # ``sent_at``, a new address): bounces of mails sent before it are
    # ignored (decided 2026-11-29 by the user, verification and round 6;
    # ``outbox.events.record()``)
    mail_cleared_at = models.DateTimeField(
        _("mail undeliverable mark cleared at"), null=True, blank=True
    )

    # Single-key shortcuts, on by default (decided 2026-11-21); Ctrl+K
    # always works
    keyboard_shortcuts = models.BooleanField(_("keyboard shortcuts"), default=True)
    theme = models.CharField(
        _("theme"), max_length=10, choices=Theme, default=Theme.AUTO
    )
    accent = models.CharField(
        _("accent color"), max_length=10, choices=Accent, default=Accent.LAKE
    )

    # The profile image (specs/people.md): 256 pixel WebP in the default
    # storage as people/<id>/<version>.webp, served by ``person_image``
    image = models.CharField(_("profile image"), max_length=200, blank=True)
    # The drawn mark shown without an image (specs/people.md): a name of
    # ``biwak.accounts.marks.MARKS``, given when the account is created
    mark = models.CharField(_("mark"), max_length=30, blank=True)

    objects = UserManager()

    class Meta:
        ordering = [Lower("full_name"), "email"]
        verbose_name = _("person")
        verbose_name_plural = _("people")
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="accounts_user_email_ci",
                violation_error_message=EMAIL_TAKEN,
                violation_error_code="email_taken",
            ),
            # A person has an address, an integration none
            # (specs/integrations.md)
            models.CheckConstraint(
                condition=Q(is_integration=False, email__isnull=False)
                | Q(is_integration=True, email__isnull=True),
                name="accounts_user_email_unless_integration",
            ),
            # An integration is never a client and never an admin
            models.CheckConstraint(
                condition=Q(is_integration=False) | Q(is_client=False, is_admin=False),
                name="accounts_user_integration_not_client_or_admin",
            ),
        ]

    def __str__(self):
        from biwak.accounts.readers import reader

        return self.name_for(reader())

    def name_for(self, viewer):
        """The full name; without one the address for those who see it
        (``shows_email()``), "Someone at Example Ltd" for the others,
        "Someone" for an individual (decided 2026-11-29 by the user,
        verification round 6: clients read other organizations' addresses).
        ``__str__()`` for who reads now (``readers.reader()``: nobody reads
        like a client)."""
        if self.full_name:
            return self.full_name
        if self.email and shows_email(viewer, self):
            return self.email
        return self.someone()

    def name_has_organization(self, viewer):
        """Whether ``name_for(viewer)`` names the organization already
        ("Someone at Example Ltd"): lists adding it don't add it again
        (verification rounds 7 and 8)"""
        return bool(
            self.organization_id
            and not self.full_name
            and not (self.email and shows_email(viewer, self))
        )

    def someone(self):
        """The name of a person without one for those who may not see their
        address"""
        if self.organization_id:
            return gettext("Someone at %(organization)s") % {
                "organization": self.organization.name
            }
        return gettext("Someone")

    def save(self, *args, **kwargs):
        if self._state.adding and not self.mark:
            # Everybody has one, whoever creates the account (sign-up,
            # invitation, the importer, the admin); integrations a plug,
            # not a drawn mark (decided 2026-12-17 by the user, issue #15)
            from biwak.accounts.marks import mark_for

            self.mark = (
                INTEGRATION_MARK
                if self.is_integration
                else mark_for(self.organization_id)
            )
        fields = kwargs.get("update_fields")
        stored = None
        if self.pk and (
            fields is None
            or {"email", "mail_undeliverable_at", "organization"} & set(fields)
        ):
            stored = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("email", "mail_undeliverable_at", "organization_id")
                .first()
            )
        if (
            stored
            and self.mail_undeliverable_at
            and (stored["email"] or "").lower() != (self.email or "").lower()
            and (fields is None or "email" in fields)
        ):
            # A new address may work (specs/mail-sending.md)
            self.mail_undeliverable_at = None
            if fields is not None:
                fields = kwargs["update_fields"] = [*fields, "mail_undeliverable_at"]
        cleared = (
            stored
            and stored["mail_undeliverable_at"]
            and not self.mail_undeliverable_at
            and (fields is None or "mail_undeliverable_at" in fields)
        )
        if cleared:
            # A delivery clears as of its mail's ``sent_at``
            # (``outbox.events._clear()``), the rest now
            self.mail_cleared_at = (
                getattr(self, "mail_cleared_by", None) or timezone.now()
            )
            if fields is not None:
                fields = kwargs["update_fields"] = [*fields, "mail_cleared_at"]
        super().save(*args, **kwargs)
        if cleared:
            self._drop_waiting_mails()
        if (
            stored
            and stored["organization_id"] != self.organization_id
            and (fields is None or "organization" in fields)
        ):
            # Moved into an organization requiring single sign-on
            # (specs/sso.md): what it doesn't allow ends
            from biwak.accounts import sso

            sso.enforce_required_now_and_after_commit([self.pk])
        if (fields is None or "email" in fields) and self.email:
            # A changed address (the Django admin) stays allauth's verified
            # one; integrations have none
            verify_email(self)

    def _drop_waiting_mails(self):
        """What piled up while the address was undeliverable is never
        mailed: it's in the lantern (decided 2026-11-21). Marked as sent
        without a mail (``Notification.skipped``), so a later change to the
        same event tells them again."""
        from biwak.activity.models import Notification

        Notification.objects.filter(user=self, sent_at__isnull=True).update(
            sent_at=timezone.now(), skipped=True
        )

    def clean(self):
        super().clean()
        if self.is_integration and (self.is_admin or self.is_client):
            # Never changed after it's made (specs/integrations.md)
            raise ValidationError(_("An integration is neither a client nor an admin."))
        if self.is_admin and self.is_external:
            # Admins are own staff (decided 2026-11-21)
            raise ValidationError(
                _(
                    "Admins belong to your own organization, an"
                    " external can't be an admin: move them into it first."
                )
            )
        if self.is_admin and self.is_client:
            # Found 2026-11-28, verification round 2: the Django admin
            # took both
            raise ValidationError(
                _(
                    "Admins are staff of your own organization: a client can't be an admin."
                )
            )

    def validate_constraints(self, exclude=None):
        """An address another account has in other case is the address
        field's error, like the same address exactly"""
        try:
            super().validate_constraints(exclude=exclude)
        except ValidationError as exc:
            errors = exc.update_error_dict({})
            general = errors.pop(NON_FIELD_ERRORS, [])
            taken = [error for error in general if error.code == "email_taken"]
            if rest := [error for error in general if error.code != "email_taken"]:
                errors[NON_FIELD_ERRORS] = rest
            if taken:
                errors.setdefault("email", []).extend(taken)
            raise ValidationError(errors) from exc

    def get_full_name(self):
        return str(self)

    def get_short_name(self):
        from biwak.accounts.readers import reader

        return self.short_name_for(reader())

    def short_name_for(self, viewer):
        """The short name, else the full name's first word, else the
        address's local part for those who see the address, else
        ``someone()``; an integration's is its full name, a tool has no
        first name (specs/integrations.md)"""
        if self.is_integration:
            return self.full_name or self.someone()
        if name := self.short_name or self.full_name.split(" ")[0]:
            return name
        if self.email and shows_email(viewer, self):
            return self.email.split("@")[0]
        return self.someone()

    @property
    def is_away(self):
        """Away today (specs/quiet-hours.md)"""
        from biwak.accounts.quiet import is_away

        return is_away(self)

    @property
    def away_text(self):
        """ "Away until 3 Dec: back on the 4th" while away, else "" """
        from biwak.accounts.quiet import away_text

        return away_text(self)

    def was_staff_at(self, moment):
        """Whether the person was staff at ``moment`` (``staff_periods``);
        for clients, who may have been staff before"""
        for start, end in self.staff_periods:
            if (start is None or dt.datetime.fromisoformat(start) <= moment) and (
                end is None or moment < dt.datetime.fromisoformat(end)
            ):
                return True
        return False

    @property
    def deactivated_here(self):
        """Deactivated in Biwak (specs/activation.md): not waiting to be
        activated, nor marked as left by the importer"""
        return (
            not self.is_active
            and self.left_at is not None
            and not self.left_in_basecamp
        )

    @property
    def is_external(self):
        """Staff who aren't in the own organization: of
        another one (external agencies) or of none (individuals, e.g.
        freelancers, decided 2026-11-21). They see only the projects
        they're members of. Not integrations, which reach as externals do
        but aren't staff of anybody (specs/integrations.md)."""
        if self.is_client or self.is_integration:
            return False
        if self.organization_id is None:
            return True
        # The own organization's ID, not the person's organization: no query
        # per person (``own_pk()`` is remembered for the request)
        from biwak.organizations.models import own_pk

        return self.organization_id != own_pk()

    @property
    def sees_all_access(self):
        """Opens all-access projects without being a member: the
        own staff (``own_staff()`` for querysets); never integrations,
        whatever their organization (specs/integrations.md)"""
        return not self.is_client and not self.is_integration and not self.is_external

    @property
    def image_version(self):
        """The part of the image's storage name that changes with it, for
        the URL (cached for good)"""
        return self.image.rsplit("/", 1)[-1].removesuffix(".webp")

    @property
    def image_url(self):
        """The image's URL, whoever may see it (``person_image`` answers 404
        to those who may not know the person), or None"""
        if not self.image:
            return None
        from django.urls import reverse

        return reverse("person_image", args=[self.pk, self.image_version])

    @property
    def avatar_color(self):
        """One of the palette's names, from the ID: the same every time;
        slate for integrations (specs/integrations.md)"""
        if self.is_integration:
            return Color.SLATE.value
        return PALETTE[self.pk % len(PALETTE)]

    @property
    def avatar_data(self):
        """What the scripts need to draw the mark (``frontend/avatar.js``);
        ``away`` only for people away (specs/quiet-hours.md)"""
        data = {
            "name": str(self),
            "mark": self.mark,
            "color": self.avatar_color,
            "image_url": self.image_url,
            "inactive": not self.is_active,
        }
        if away := self.away_text:
            data["away"] = away
        return data

    @property
    def avatar_json(self):
        """``avatar_data`` for a ``data-avatar`` attribute"""
        return json.dumps(self.avatar_data)

    @property
    def organization_name(self):
        if not self.organization_id:
            return ""
        from biwak.organizations.models import own_values

        # The own organization's without a query per person
        pk, name = own_values()
        return name if self.organization_id == pk else self.organization.name

    @property
    def display_name(self):
        """With the organization for clients and externals: "Ada, Example
        Ltd"; own staff without it, and nameless people whose address the
        reader may not see: "Someone at Example Ltd" has it already
        (verification round 7)"""
        from biwak.accounts.readers import reader

        if (
            self.organization_id
            and not self.sees_all_access
            and not self.name_has_organization(reader())
        ):
            return f"{self}, {self.organization.name}"
        return str(self)

    @property
    def is_invited(self):
        """Invited and never signed in (``UserManager.invited()``)"""
        return (
            self.is_active
            and self.invited_at is not None
            and not self.last_login
            and not self.is_integration
        )

    @property
    def is_staff(self):
        """Django's admin, not the staff/client distinction"""
        return self.is_admin

    def check_password(self, raw_password):
        """Passwords are never checked (decided 2026-11-29 by the user,
        verification round 6): people sign in by code, passkey or their
        organization's provider, the admin too (specs/access.md)"""
        return False

    async def acheck_password(self, raw_password):
        return False

    def has_usable_password(self):
        """Not even one set with ``changepassword``: allauth would offer to
        confirm with it (reauthenticating)"""
        return False

    def has_perm(self, perm, obj=None):
        return self.is_active and self.is_admin

    def has_module_perms(self, app_label):
        return self.is_active and self.is_admin


# Created on the API tokens page or by `biwak login` (/cli-login/), which
# asks for a new one through the browser when the old one expired. Each use
# extends it: a token in use stays valid, one nobody uses expires. By days:
# a token works until the end of its ``expires_on``, and a request writes
# its token at most once a day, so most requests never lock its row
# (decided 2026-12-08 by the user, verification round 21).
API_TOKEN_LIFETIME = dt.timedelta(days=30)


def today():
    """The day in the installation's time zone, which API tokens count in
    (whatever time zone the person's request activated)"""
    return timezone.localdate(timezone=timezone.get_default_timezone())


def _api_token_expiry():
    # The default of migration 0002's ``expires_at``
    return timezone.now() + API_TOKEN_LIFETIME


def _api_token_expires_on():
    return today() + API_TOKEN_LIFETIME


def lock_active(user, *, others=()):
    """Before making something of the person's sign-in (an API token, a
    calendar link, a push device, an authenticator app or a passkey,
    ``signin.lock_own_sign_in()``): their sign-in rows
    (``locks.lock_sign_in()``, with those of ``others`` whose rows it
    changes), then their row (``FOR NO KEY UPDATE``), and the person read
    again under it; ``PermissionDenied`` when they're inactive. A
    deactivation (or a move into single sign-on) either waits for it or
    is waited for: rows made by a request that waited for it were left over
    after its after-commit run, working again once the person came back
    (found 2026-12-08, verification round 21; decided by the user: refused
    under the person's row lock). A web request whose session or API
    token is gone (a sign-in reset it waited for) is refused there
    (``locks.check_actor()`` at the first lock of a person's row, decided
    2026-12-09 by the user, verification round 22)."""
    from biwak.projects import locks

    locks.lock_sign_in([user, *others])
    person = (
        User.objects
        .select_for_update(no_key=True, of=("self",))
        .select_related("organization")
        .filter(pk=user.pk, is_active=True)
        .first()
    )
    if person is None:
        raise PermissionDenied(
            gettext("%(name)s has been deactivated.") % {"name": user}
        )
    return person


def _hash_api_token(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class APITokenQuerySet(models.QuerySet):
    def for_secret(self, secret):
        """The valid token of an active person, or None. Tokens of people
        whose organization requires single sign-on are valid for three days
        after the day they were made, checked here whatever ``expires_on``
        says (specs/sso.md). Integrations' tokens have no ``expires_on``:
        they never expire (specs/integrations.md)."""
        from biwak.accounts import sso

        token = (
            self
            .filter(
                Q(expires_on__gte=today())
                | Q(expires_on__isnull=True, user__is_integration=True),
                key_hash=_hash_api_token(secret),
                user__is_active=True,
            )
            .select_related("user", "user__organization")
            .first()
        )
        return token if token is not None and sso.token_counts(token) else None

    def extend(self, token):
        """The first use of a day extends the token, but never past three
        days after the day it was made for people whose organization
        requires single sign-on; returns whether it's still there (deleted
        by a deactivation or a sign-in reset this request waited for:
        refused). The day's other uses write nothing: they don't lock its
        row (decided 2026-12-08 by the user, verification round 21; a
        request is judged again at its first project lock,
        ``locks.check_actor()``)."""
        from biwak.accounts import sso
        from biwak.projects import locks

        day = today()
        if token.last_used_on == day:
            return True
        if token.expires_on is None:
            # An integration's: only its last use, and the mail about it
            # unused may come again once it stops again
            # (specs/integrations.md)
            token.last_used_on, token.unused_told_on = day, None
            if not self.filter(pk=token.pk).update(
                last_used_on=day, unused_told_on=None
            ):
                return False
            locks.token_written(token.user_id)
            return True
        expires_on = day + API_TOKEN_LIFETIME
        if limit := sso.token_expiry(token.user, created_at=token.created_at):
            expires_on = min(expires_on, limit)
        token.last_used_on, token.expires_on = day, expires_on
        if not self.filter(pk=token.pk).update(last_used_on=day, expires_on=expires_on):
            return False
        # Its row held: the request locks nobody's sign-in waiting
        # (``locks.lock_sign_in()``, found 2026-12-09, verification round
        # 22: two admins resetting each other, a deadlock)
        locks.token_written(token.user_id)
        if limit is None:
            # Moved into an organization requiring single sign-on while
            # this waited for the token's row, which the move cut first
            # (``sso.enforce_required()``): cut again, it would live on
            # after they moved out (found 2026-12-08, the risks of
            # verification round 21)
            user = User.objects.select_related("organization").get(pk=token.user_id)
            limit = sso.token_expiry(user, created_at=token.created_at)
            if limit is not None and limit < expires_on:
                token.expires_on = limit
                self.filter(pk=token.pk).update(expires_on=limit)
        return True


class APIToken(models.Model):
    """Personal API tokens (specs/api-cli.md), only their hash is stored. A
    client's token sees what the client sees. An integration's tokens
    (specs/integrations.md) are made by admins and never expire."""

    class Access(models.TextChoices):
        READ = "read", _("read only")
        WRITE = "write", _("read and write")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="api_tokens",
        verbose_name=_("person"),
    )
    title = models.CharField(_("title"), max_length=100)
    # No default: people decide which access their tools get
    access = models.CharField(_("access"), max_length=10, choices=Access)
    key_hash = models.CharField(
        _("key hash"), max_length=64, unique=True, editable=False
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Days in the installation's time zone (``today()``): it works until
    # the end of ``expires_on``
    last_used_on = models.DateField(_("last used on"), blank=True, null=True)
    # Empty: never expires, only integrations' tokens (``create_for()``)
    expires_on = models.DateField(
        _("expires on"), default=_api_token_expires_on, blank=True, null=True
    )
    # The admin who made an integration's token (specs/integrations.md)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("created by"),
    )
    # The day the admins were told an integration's token wasn't used for
    # 30 days (``integrations.operations.tell_unused()``); its next use
    # clears it
    unused_told_on = models.DateField(_("unused told on"), blank=True, null=True)

    objects = APITokenQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("API token")
        verbose_name_plural = _("API tokens")

    def __str__(self):
        return self.title

    @classmethod
    @transaction.atomic
    def create_for(cls, *, user, title, access, created_by=None):
        """Creates a token and returns it with its secret, which can't be
        shown again. Expired tokens of the person are removed.
        ``PermissionDenied`` for an inactive person (``lock_active()``).
        An integration's never expires (``created_by``: the admin making
        it, specs/integrations.md)."""
        from biwak.accounts import sso

        user = lock_active(user)
        cls.objects.filter(user=user, expires_on__lt=today()).delete()

        secret = f"biwak_{secrets.token_urlsafe(32)}"
        now = timezone.now()
        token = cls.objects.create(
            user=user,
            title=title,
            access=cls.Access(access),
            key_hash=_hash_api_token(secret),
            created_at=now,
            created_by=created_by,
            expires_on=None
            if user.is_integration
            else sso.token_expiry(user, created_at=now) or today() + API_TOKEN_LIFETIME,
        )
        return token, secret


def prune_api_tokens():
    """Expired tokens go after another lifetime (fairy_tasks); those
    without ``expires_on`` (integrations') never expire"""
    return APIToken.objects.filter(expires_on__lt=today() - API_TOKEN_LIFETIME).delete()


class CalendarToken(models.Model):
    """The secret in a person's iCal feed URL (specs/todos.md). Stored as is,
    the page shows the link again; "Make a new link" replaces it and the old
    one stops working. Not in the audit log, which would repeat the secret."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="calendar_token",
        verbose_name=_("person"),
    )
    token = models.CharField(_("token"), max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)

    class Meta:
        verbose_name = _("calendar link")
        verbose_name_plural = _("calendar links")

    def __str__(self):
        return f"{self.user}"

    @classmethod
    @transaction.atomic
    def renew(cls, user):
        """A new link for the person; the old one stops working.
        ``PermissionDenied`` for an inactive person (``lock_active()``) and
        where single sign-on is required (``enforce_required()`` deletes
        them; moved in meanwhile)."""
        from biwak.accounts import sso

        user = lock_active(user)
        if org := sso.required_organization(user):
            raise PermissionDenied(
                gettext(
                    "%(organization)s requires single sign-on: a calendar link"
                    " would work without signing in, so there is none."
                )
                % {"organization": org}
            )
        cls.objects.filter(user=user).delete()
        return cls.objects.create(user=user, token=secrets.token_urlsafe(32))


class PushSubscription(models.Model):
    """One device getting push notifications (specs/web-push.md): what the
    browser's ``PushSubscription.toJSON()`` gave, the browser's push
    service delivering to ``endpoint``. A 404 or 410 from it deletes the
    subscription."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
        verbose_name=_("person"),
    )
    endpoint = models.URLField(_("endpoint"), max_length=1000, unique=True)
    p256dh = models.CharField(_("public key"), max_length=200)
    auth = models.CharField(_("authentication secret"), max_length=100)
    user_agent = models.CharField(_("user agent"), max_length=500, blank=True)
    # What the person calls it; empty: the browser and system (``label``)
    name = models.CharField(_("name"), max_length=100, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    last_success_at = models.DateTimeField(_("last success at"), null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = _("push subscription")
        verbose_name_plural = _("push subscriptions")

    def __str__(self):
        return f"{self.user}: {self.user_agent or self.endpoint}"

    @property
    def label(self):
        """The name, or the browser and system ("Firefox on Linux")"""
        from biwak.accounts.signin import describe_agent

        return self.name or describe_agent(self.user_agent)

    def info(self):
        """What ``pywebpush.webpush()`` takes"""
        return {
            "endpoint": self.endpoint,
            "keys": {"p256dh": self.p256dh, "auth": self.auth},
        }
