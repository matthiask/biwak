"""allauth's sign-in forms (``ACCOUNT_FORMS``), refusing codes to people
whose organization requires single sign-on (specs/sso.md): the views send
them to their identity provider instead (``signin.login`` and
``signin.request_login_code``). And its forms signing in with the
authenticator app or a passkey (``MFA_FORMS``), refusing one a sign-in
reset removed meanwhile (specs/two-factor.md)."""

from allauth.account.forms import LoginForm, RequestLoginCodeForm
from allauth.mfa.adapter import get_adapter as get_mfa_adapter
from allauth.mfa.base import forms as mfa_forms
from allauth.mfa.models import Authenticator
from allauth.mfa.webauthn import forms as webauthn_forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from biwak.accounts import sso
from biwak.accounts.models import User


def _check_sso(form, email, request):
    """``ValidationError`` naming the provider for people whose organization
    requires it, remembering where to send them (``form.sso_url``)"""
    form.sso_url = None
    if not email:
        return
    user = User.objects.filter(email__iexact=email.strip(), is_active=True).first()
    if user is not None and (org := sso.required_organization(user)):
        next_url = ""
        if request is not None:
            next_url = request.POST.get("next") or request.GET.get("next") or ""
        form.sso_url = sso.idp_login_url(user, next_url=next_url)
        raise ValidationError(sso.uses_sso_message(org))


class SSOLoginForm(LoginForm):
    """The login page's address, which asks for a code"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Sentence case like the rest (allauth's "Remember Me")
        if "remember" in self.fields:
            self.fields["remember"].label = _("Remember me")

    def clean_login(self):
        login = super().clean_login()
        _check_sso(self, login, self.request)
        return login


class SSORequestLoginCodeForm(RequestLoginCodeForm):
    def __init__(self, *args, **kwargs):
        from allauth.core import context

        super().__init__(*args, **kwargs)
        self.request = context.request

    def clean_email(self):
        _check_sso(self, self.cleaned_data.get("email"), self.request)
        return super().clean_email()


def _check_still_there(authenticator):
    """The authenticator app or passkey a sign-in step checked, locked
    before its use is recorded: a sign-in reset that removed it meanwhile
    is waited for and refused as a wrong code, allauth's usual refusal
    (decided 2026-12-10 by the user, the risks of verification round 23;
    recording the use of a removed one updated no row, a 500). With the
    rest of the person's sign-in, before their row (``last_login``) and
    their expired sessions, the reset's order (``locks.lock_sign_in()``;
    the authenticator alone first, then the person's API tokens in
    ``AccountAdapter.pre_login``, would wait for a reset waiting for it,
    found 2026-12-10, verification round 24)."""
    from biwak.projects import locks

    locks.lock_sign_in([authenticator.user_id])
    if not Authenticator.objects.filter(pk=authenticator.pk).exists():
        raise get_mfa_adapter().validation_error("incorrect_code")


class AuthenticateForm(mfa_forms.AuthenticateForm):
    """The second step's code of the authenticator app (``MFA_FORMS``)"""

    def clean_code(self):
        code = super().clean_code()
        _check_still_there(self.authenticator)
        return code


class LoginWebAuthnForm(webauthn_forms.LoginWebAuthnForm):
    """Signing in with a passkey (``MFA_FORMS``)"""

    def clean_credential(self):
        authenticator = super().clean_credential()
        _check_still_there(authenticator)
        return authenticator
