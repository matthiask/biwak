from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.mfa.models import Authenticator
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.providers.base import AuthProcess
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _

from biwak.accounts import sso
from biwak.accounts.languages import language_for
from biwak.accounts.middleware import set_user_name
from biwak.accounts.models import User


def read_again(user):
    """The person read again under their row (``FOR NO KEY UPDATE``), in
    place, after their sign-in rows (``locks.lock_sign_in()``): a sign-in
    waiting there for a deactivation went on with the person read before,
    ``is_active`` still true, signed in after it and again once they were
    activated (found 2026-12-11, verification round 25). Their row, too:
    a deactivation of somebody without sign-in rows holds only that. An
    account deleted meanwhile counts as inactive. Outside a transaction
    (as ``lock_sign_in()``) only read."""
    from django.db import connection

    queryset = User.objects.all()
    if connection.in_atomic_block:
        queryset = queryset.select_for_update(no_key=True, of=("self",))
    try:
        user.refresh_from_db(from_queryset=queryset)
    except User.DoesNotExist:
        user.is_active = False
    return user


class AccountAdapter(DefaultAccountAdapter):
    """Nobody signs up: people are invited (specs/access.md)"""

    def is_open_for_signup(self, request):
        return False

    def get_from_email(self):
        """ "Biwak" <DEFAULT_FROM_EMAIL>, like the other mails without a
        person acting"""
        from biwak.activity.mails import sender

        return sender("Biwak")

    def send_mail(self, template_prefix, email, context):
        """Through the outbox (specs/mail-sending.md): login codes, and the
        mail to an address without an account asking for one, aren't sent
        any more once a code would have expired"""
        from allauth.core import context as allauth_context
        from django.contrib.sites.shortcuts import get_current_site

        from biwak.outbox import sending as outbox
        from biwak.outbox.models import Kind

        request = allauth_context.request
        # In the recipient's language if they have one, else in the page's:
        # they asked for it right now, in their browser
        user = User.objects.filter(email__iexact=email).first()
        language = (
            language_for(user)
            if user and (user.language or user.invitation_language)
            else translation.get_language()
        )
        with translation.override(language):
            message = self.render_mail(
                template_prefix,
                email,
                {
                    "request": request,
                    "email": email,
                    "current_site": get_current_site(request),
                }
                | context,
            )
        kind = (
            Kind.LOGIN_CODE
            if template_prefix.rsplit("/", 1)[-1] in {"login_code", "unknown_account"}
            else Kind.ACCOUNT
        )
        outbox.send(message, kind)

    def send_notification_mail(self, template_prefix, user, context=None, email=None):
        """allauth's notifications of changes to how somebody signs in: a
        passkey added or removed, the authenticator app turned on or off
        (specs/two-factor.md, decided 2026-11-21); the others stay off
        (``ACCOUNT_EMAIL_NOTIFICATIONS`` is unset)"""
        from biwak.accounts import security_mails

        security_mails.send(template_prefix.rsplit("/", 1)[-1], user)

    def get_reauthentication_methods(self, user):
        """Confirming who one is: not by a code by mail for people with an
        authenticator app (specs/two-factor.md), the app or a passkey"""
        from biwak.accounts import two_factor

        methods = super().get_reauthentication_methods(user)
        if user.is_authenticated and not two_factor.code_confirms(user):
            methods = [m for m in methods if m["id"] != "reauthenticate_by_code"]
        return methods

    def pre_login(self, request, user, **kwargs):
        """People whose organization requires single sign-on sign in only
        through its identity provider (specs/sso.md): every way allauth signs
        somebody in comes here, after recording the method (codes, passkeys,
        social logins); deactivated people are allauth's (``super()``). The
        same for organizations requiring a second factor
        (specs/two-factor.md): a code isn't enough for people with only a
        passkey.

        First their sign-in rows, before anything writes their row
        (``last_login``) and deletes their expired sessions, the order a
        sign-in reset or a deactivation takes (``locks.lock_sign_in()``;
        found 2026-12-10, verification round 24: a deadlock). Signing in
        by code, with the app or a passkey locked them already. Then the
        person read again (``read_again()``), refused as allauth refuses
        an inactive account when deactivated meanwhile."""
        from biwak.projects import locks

        locks.lock_sign_in([user])
        read_again(user)
        response = super().pre_login(request, user, **kwargs)
        if response is not None:
            return response
        from allauth.account.internal.flows.login import clear_authentication_records
        from allauth.account.internal.stagekit import clear_login

        from biwak.accounts import two_factor

        if (message := sso.refuse_login(request, user)) is not None:
            clear_login(request)
            clear_authentication_records(request)
            messages.error(request, message)
            return redirect(sso.idp_login_url(user))
        # Organizations requiring a second factor (specs/two-factor.md)
        sociallogin = (kwargs.get("signal_kwargs") or {}).get("sociallogin")
        if (message := two_factor.refuse_login(request, user, sociallogin)) is not None:
            clear_login(request)
            clear_authentication_records(request)
            messages.error(request, message)
            return redirect(reverse("account_login"))
        return None


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    """Google and Microsoft sign-in per organization (specs/sso.md): only for
    existing, active people, matched by the address the provider vouches
    for; whether it counts is ``sso.check_social()``'s"""

    def is_open_for_signup(self, request, sociallogin):
        return False

    def authenticate_by_email(self, sociallogin):
        """The person with the provider's address: Google's only verified,
        Microsoft's as given (Entra ID doesn't verify it), which counts only
        with the organization's tenant (``pre_social_login``)"""
        address = sso.claimed_address(
            sociallogin.account.provider, sociallogin.account.extra_data
        )
        if address and (
            user := User.objects.filter(email__iexact=address.strip()).first()
        ):
            return user, user.email
        return None

    def pre_social_login(self, request, sociallogin):
        """Every social login allauth completes comes here after looking the
        person up (by the connected account, else by address): signing in,
        Google's token login, connecting an account to oneself"""
        process = sociallogin.state.get("process")
        # Also allauth's "redirect" process, which signs nobody in but
        # updates the connected account: checked like signing in
        if process == AuthProcess.CONNECT:
            person = request.user if request.user.is_authenticated else None
        else:
            person = sociallogin.user if sociallogin.is_existing else None
        if person is not None and process != AuthProcess.CONNECT:
            # Their sign-in rows before their row (a first sign-in by address
            # writes it and ends their other sessions, signing in writes
            # ``last_login`` and deletes their expired sessions), the order
            # of a sign-in reset or a deactivation (``locks.lock_sign_in()``;
            # found 2026-12-10, verification round 24: a deadlock). Then the
            # person read again, before judging them: one deactivated while
            # this waited is refused as inactive; a first sign-in by address
            # saved the person read before, active again (found 2026-12-11,
            # verification round 25)
            from biwak.projects import locks

            locks.lock_sign_in([person])
            read_again(person)
        try:
            sso.check_social(
                person, sociallogin.account.provider, sociallogin.account.extra_data
            )
        except sso.Refused as exc:
            messages.error(request, exc.message)
            if process == AuthProcess.CONNECT and person is not None:
                raise ImmediateHttpResponse(
                    redirect(reverse("settings") + "#sign-in")
                ) from exc
            raise ImmediateHttpResponse(redirect(reverse("account_login"))) from exc
        if person is not None:
            # The request was anonymous: connecting the account on a first
            # sign-in is the person's change (found 2026-11-28, verification)
            set_user_name(person)

    def validate_disconnect(self, account, accounts):
        """Not for people whose organization requires single sign-on: it's
        their only way in (the settings page doesn't offer it either)"""
        if sso.requires_sso(account.user):
            raise ValidationError(
                _("Your organization signs in with %(provider)s: it stays connected.")
                % {"provider": sso.required_organization(account.user).idp_name}
            )


class MFAAdapter(DefaultMFAAdapter):
    """Passkeys are a way in, not a second factor; authenticator apps (TOTP)
    are the optional second factor (specs/two-factor.md, decided 2026-11-21)"""

    def is_mfa_enabled(self, user, types=None):
        """Whether the person has a second factor, the question of the
        two-factor step after signing in by code or through Google or
        Microsoft (``AuthenticateStage``, its page): an authenticator app
        only, never a passkey. Asked about passkeys alone (allauth's
        reauthentication offering them), passkeys count. People whose
        organization requires single sign-on have none: the identity
        provider does that (``sso.enforce_required()`` deletes them)."""
        if user.is_anonymous:
            return False
        wanted = set(types) if types is not None else set(Authenticator.Type)
        if wanted == {Authenticator.Type.WEBAUTHN}:
            return super().is_mfa_enabled(user, types=list(wanted))
        wanted.discard(Authenticator.Type.WEBAUTHN)
        if not wanted or sso.requires_sso(user):
            return False
        return super().is_mfa_enabled(user, types=sorted(wanted))
