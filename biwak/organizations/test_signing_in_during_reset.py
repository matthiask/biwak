"""Signing in while somebody resets the person's sign-in (the risks of
verification round 23, specs/two-factor.md): the reset ends the sessions
now and again after its commit, but a sign-in waiting for the reset at
the person's row commits its session after that second run. What
happens per sign-in method: such a session stays (decided 2026-12-10 by
the user), a code asked for before the reset doesn't sign in."""

import re
from types import SimpleNamespace
from unittest.mock import patch

from allauth.mfa.models import Authenticator
from allauth.socialaccount.models import SocialAccount
from allauth.usersessions.models import UserSession
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from biwak.accounts.models import APIToken, User
from biwak.accounts.test_sso_social import SocialTestCase, google_claims
from biwak.accounts.test_two_factor import TWO_FACTOR, SignInMixin, app, code_for
from biwak.items.test_lock_order import Race
from biwak.organizations import activation
from biwak.organizations.models import Organization
from biwak.test_utils import SSO_PROVIDERS, person, project


PASSKEY_LOGIN = "/accounts/2fa/webauthn/login/"


def fresh(user):
    return User.objects.get(pk=user.pk)


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class SigningInDuringResetTest(SignInMixin, TransactionTestCase):
    def setUp(self):
        cache.clear()  # the rate limits, the codes used
        self.bea = person("Bea", is_admin=True)
        self.ada = person("Ada")
        # Something to reset
        APIToken.create_for(user=self.ada, title="CLI", access="write")

    def reset(self):
        activation.reset_sign_in(fresh(self.ada), actor=fresh(self.bea))

    def asked_for_code(self):
        client = Client()
        mail.outbox.clear()
        client.post("/accounts/login/code/", {"email": self.ada.email})
        code = re.search(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b", mail.outbox[-1].body)
        return client, code.group(1)

    def assertKeptSession(self):
        """The reset done, the session made meanwhile still there"""
        self.assertFalse(APIToken.objects.filter(user=self.ada).exists())
        (user_session,) = UserSession.objects.filter(user=self.ada)
        self.assertTrue(
            Session.objects.filter(session_key=user_session.session_key).exists()
        )

    def assertNotSignedIn(self, client):
        self.assertFalse(UserSession.objects.filter(user=self.ada).exists())
        self.assertNotEqual(client.get(reverse("settings")).status_code, 200)

    def test_by_code(self):
        """A code asked for before the reset, entered while it runs: waits
        for it at their row, then refused like an expired code, back to
        asking for one (decided 2026-12-10 by the user: a reset ends the
        codes asked for before it)"""
        client, code = self.asked_for_code()
        responses = []
        race = Race(
            self.reset,
            lambda: responses.append(
                client.post("/accounts/login/code/confirm/", {"code": code})
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertRedirects(
            responses[0], "/accounts/login/code/", fetch_redirect_response=False
        )
        self.assertFalse(APIToken.objects.filter(user=self.ada).exists())
        self.assertNotSignedIn(client)

    def test_by_code_after_the_reset(self):
        """A code asked for before the reset doesn't sign in after it, it
        ends with the reset (decided 2026-12-10 by the user); before, it
        worked for its 10 minutes"""
        client, code = self.asked_for_code()
        self.reset()
        response = client.post("/accounts/login/code/confirm/", {"code": code})
        self.assertRedirects(
            response, "/accounts/login/code/", fetch_redirect_response=False
        )
        self.assertNotSignedIn(client)

    def test_by_code_asked_for_after_the_reset(self):
        """The intended way back: a code asked for after the reset"""
        self.reset()
        client, code = self.asked_for_code()
        client.post("/accounts/login/code/confirm/", {"code": code})
        self.assertEqual(client.get(reverse("settings")).status_code, 200)

    def test_by_code_with_the_app_removed(self):
        """The code entered, the app's code waiting for the reset that
        removes the app: refused as a wrong code, the step's page again
        (decided 2026-12-10 by the user; before, recording its use updated
        no row, a 500), not signed in"""
        secret = app(self.ada)
        client, code = self.asked_for_code()
        client.post("/accounts/login/code/confirm/", {"code": code})
        responses = []
        race = Race(
            self.reset,
            lambda: responses.append(
                client.post(TWO_FACTOR, {"code": code_for(secret)})
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 200)
        self.assertContains(responses[0], "Incorrect code.")
        self.assertFalse(Authenticator.objects.exists())
        self.assertNotSignedIn(client)
        # Its next request drops the pending sign-in, back to asking for a
        # code (decided 2026-12-10 by the user, verification round 24)
        self.assertRedirects(
            client.get(TWO_FACTOR),
            "/accounts/login/code/",
            fetch_redirect_response=False,
        )
        self.assertEqual(client.get("/accounts/login/").status_code, 200)

    def test_by_a_passkey_removed(self):
        """The browser's assertion checked against the passkey before the
        reset removed it: refused as allauth refuses an unknown passkey,
        back to the sign-in page with its message (decided 2026-12-10 by
        the user; before, recording its use updated no row, a 500), not
        signed in"""
        key = Authenticator.objects.create(
            user=self.ada, type=Authenticator.Type.WEBAUTHN, data={"name": "Laptop"}
        )
        client = Client()
        responses = []
        verified = SimpleNamespace(
            response=SimpleNamespace(
                authenticator_data=SimpleNamespace(is_user_verified=lambda: True)
            )
        )
        auth = "allauth.mfa.webauthn.forms.auth"
        with (
            patch(f"{auth}.parse_authentication_response", return_value=verified),
            patch(f"{auth}.extract_user_from_response", return_value=fresh(self.ada)),
            patch(f"{auth}.complete_authentication", return_value=key),
        ):
            race = Race(
                self.reset,
                lambda: responses.append(
                    client.post(PASSKEY_LOGIN, {"credential": '{"id": "laptop"}'})
                ),
            )
        self.assertEqual(race.errors, {})
        self.assertRedirects(
            responses[0], reverse("account_login"), fetch_redirect_response=False
        )
        self.assertFalse(Authenticator.objects.exists())
        self.assertNotSignedIn(client)

    def test_by_google(self):
        """Connected accounts stay after a reset (decided 2026-12-09 by the
        user): waiting at their row, the session stays, as signing in with
        Google right after the reset would"""
        own = Organization.objects.own()
        own.domains = ["example.org"]
        own.save()
        # The callback after the code exchange, as ``SocialTestCase`` does it
        race = Race(
            self.reset,
            lambda: SocialTestCase.sign_in(
                self, "google", google_claims(self.ada.email, hd="example.org")
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertKeptSession()


# A sign-in deletes the person's stale ``UserSession`` rows after writing
# their row (``last_login``)
PURGE = "allauth.usersessions.models.UserSessionManager.purge_and_list"


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class SignInLockOrderTest(SignInMixin, TransactionTestCase):
    """A sign-in against a reset or a deactivation of the same person with
    an expired session: the sign-in wrote their row, then deleted the
    stale session the other had locked first, waiting for their row; a
    deadlock, the reset or deactivation a 500 (found 2026-12-10,
    verification round 24). The sign-in locks the person's sign-in first,
    as they do (``locks.lock_sign_in()``)."""

    def setUp(self):
        cache.clear()
        self.bea = person("Bea", is_admin=True)
        self.ada = person("Ada")
        APIToken.create_for(user=self.ada, title="CLI", access="write")
        # Expired: its session is gone
        UserSession.objects.create(
            user=self.ada, session_key="x" * 32, ip="127.0.0.1", user_agent=""
        )

    def reset(self):
        activation.reset_sign_in(fresh(self.ada), actor=fresh(self.bea))

    def deactivate(self):
        activation.deactivate([fresh(self.ada)], actor=fresh(self.bea))

    def by_code(self):
        client, code = SigningInDuringResetTest.asked_for_code(self)
        return lambda: client.post("/accounts/login/code/confirm/", {"code": code})

    def by_google(self):
        own = Organization.objects.own()
        own.domains = ["example.org"]
        own.save()
        return lambda: SocialTestCase.sign_in(
            self, "google", google_claims(self.ada.email, hd="example.org")
        )

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})

    def test_by_code_and_a_reset(self):
        race = Race(self.by_code(), self.reset, pause=PURGE)
        self.assertNoErrors(race)
        self.assertFalse(APIToken.objects.filter(user=self.ada).exists())

    def test_by_code_and_deactivating(self):
        race = Race(self.by_code(), self.deactivate, pause=PURGE)
        self.assertNoErrors(race)
        self.assertFalse(fresh(self.ada).is_active)

    def test_by_google_and_a_reset(self):
        race = Race(self.by_google(), self.reset, pause=PURGE)
        self.assertNoErrors(race)
        self.assertFalse(APIToken.objects.filter(user=self.ada).exists())

    def test_by_google_and_deactivating(self):
        race = Race(self.by_google(), self.deactivate, pause=PURGE)
        self.assertNoErrors(race)
        self.assertFalse(fresh(self.ada).is_active)

    def test_by_google_again_and_a_reset(self):
        """Connected already: allauth updates the connected account first"""
        google = self.by_google()
        google()
        self.assertTrue(SocialAccount.objects.filter(user=self.ada).exists())
        race = Race(google, self.reset, pause=PURGE)
        self.assertNoErrors(race)
        self.assertFalse(APIToken.objects.filter(user=self.ada).exists())

    def test_by_a_passkey_and_a_reset(self):
        """Its use recorded, the person's sign-in rows locked already: the
        reset waits for it, no deadlock"""
        key = Authenticator.objects.create(
            user=self.ada, type=Authenticator.Type.WEBAUTHN, data={"name": "Laptop"}
        )
        client = Client()
        verified = SimpleNamespace(
            response=SimpleNamespace(
                authenticator_data=SimpleNamespace(is_user_verified=lambda: True)
            )
        )
        auth = "allauth.mfa.webauthn.forms.auth"
        with (
            patch(f"{auth}.parse_authentication_response", return_value=verified),
            patch(f"{auth}.extract_user_from_response", return_value=fresh(self.ada)),
            patch(f"{auth}.complete_authentication", return_value=key),
        ):
            race = Race(
                lambda: client.post(PASSKEY_LOGIN, {"credential": '{"id": "laptop"}'}),
                self.reset,
                pause=PURGE,
            )
        self.assertNoErrors(race)
        self.assertFalse(Authenticator.objects.exists())


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class SigningInDuringDeactivationTest(SignInMixin, TransactionTestCase):
    """A sign-in waiting for a deactivation of the same person at their
    sign-in rows went on with the person read before (``is_active`` still
    true): signed in after the deactivation's after-commit run, and signed
    in again in the same browser once activated (found 2026-12-11,
    verification round 25). Read again under the lock, refused as allauth
    refuses an inactive account."""

    def setUp(self):
        cache.clear()
        self.bea = person("Bea", is_admin=True)
        self.ada = person("Ada")
        # Sign-in rows the deactivation locks
        APIToken.create_for(user=self.ada, title="CLI", access="write")

    def deactivate(self):
        activation.deactivate([fresh(self.ada)], actor=fresh(self.bea))

    def activate(self):
        activation.activate([fresh(self.ada)], actor=fresh(self.bea))

    def race(self, sign_in):
        responses = []
        race = Race(self.deactivate, lambda: responses.append(sign_in()))
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})
        self.assertFalse(fresh(self.ada).is_active)
        self.assertFalse(UserSession.objects.filter(user=self.ada).exists())
        return responses[0]

    def assertInactive(self, response):
        self.assertRedirects(
            response, reverse("account_inactive"), fetch_redirect_response=False
        )

    def test_by_code(self):
        client, code = SigningInDuringResetTest.asked_for_code(self)
        response = self.race(
            lambda: client.post("/accounts/login/code/confirm/", {"code": code})
        )
        self.assertInactive(response)
        self.activate()
        self.assertNotEqual(client.get(reverse("settings")).status_code, 200)

    def test_by_google(self):
        """Refused as an inactive person signing in with Google is: no
        active account for the address. Before, the first sign-in by
        address saved the person read before the deactivation: active
        again."""
        own = Organization.objects.own()
        own.domains = ["example.org"]
        own.save()
        request, response = self.race(
            lambda: SocialTestCase.sign_in(
                self, "google", google_claims(self.ada.email, hd="example.org")
            )
        )
        SocialTestCase.assert_refused(self, request, response, "no active account")
        self.activate()
        self.assertFalse(
            Session.objects.filter(session_key=request.session.session_key).exists()
        )

    def test_by_google_again(self):
        """Connected already: allauth's refusal of an inactive account"""
        own = Organization.objects.own()
        own.domains = ["example.org"]
        own.save()
        claims = google_claims(self.ada.email, hd="example.org")
        SocialTestCase.sign_in(self, "google", claims)
        Session.objects.all().delete()
        UserSession.objects.all().delete()
        request, response = self.race(
            lambda: SocialTestCase.sign_in(self, "google", claims)
        )
        SocialTestCase.assert_refused(self, request, response, "no active account")
        self.activate()
        self.assertFalse(
            Session.objects.filter(session_key=request.session.session_key).exists()
        )

    def test_by_a_passkey(self):
        """Deactivating keeps the passkey (deletes no authenticators): its
        sign-in waits at the person's sign-in rows"""
        key = Authenticator.objects.create(
            user=self.ada, type=Authenticator.Type.WEBAUTHN, data={"name": "Laptop"}
        )
        client = Client()
        verified = SimpleNamespace(
            response=SimpleNamespace(
                authenticator_data=SimpleNamespace(is_user_verified=lambda: True)
            )
        )
        auth = "allauth.mfa.webauthn.forms.auth"
        with (
            patch(f"{auth}.parse_authentication_response", return_value=verified),
            patch(f"{auth}.extract_user_from_response", return_value=fresh(self.ada)),
            patch(f"{auth}.complete_authentication", return_value=key),
        ):
            response = self.race(
                lambda: client.post(PASSKEY_LOGIN, {"credential": '{"id": "laptop"}'})
            )
        self.assertInactive(response)
        self.activate()
        self.assertNotEqual(client.get(reverse("settings")).status_code, 200)


class SigningInDuringWithdrawalTest(SignInMixin, TransactionTestCase):
    """An invitee entering the code while their invitation is withdrawn,
    the account deleted: the code's page read the person before, waited
    for the withdrawal at their row and went on, a 500 writing
    ``last_login`` (found 2026-12-11, verification round 25). As an
    address without an account: back to asking for a code."""

    def test_by_code(self):
        from biwak.projects import operations as project_ops

        cache.clear()
        ada = person("Ada")
        site = project("Site", members=[ada])
        project_ops.invite_people(
            [site],
            [{"email": "dora@example.net", "full_name": "Dora Example"}],
            actor=ada,
        )
        dora = User.objects.get(email="dora@example.net")
        client = Client()
        mail.outbox.clear()
        client.post("/accounts/login/code/", {"email": dora.email})
        code = re.search(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b", mail.outbox[-1].body)
        responses = []
        race = Race(
            lambda: project_ops.withdraw_invitation(fresh(dora), actor=fresh(ada)),
            lambda: responses.append(
                client.post("/accounts/login/code/confirm/", {"code": code.group(1)})
            ),
        )
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})
        self.assertFalse(User.objects.filter(pk=dora.pk).exists())
        self.assertRedirects(
            responses[0], "/accounts/login/code/", fetch_redirect_response=False
        )
        self.assertNotEqual(client.get(reverse("settings")).status_code, 200)
