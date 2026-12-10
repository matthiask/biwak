"""Signing in while somebody resets the person's sign-in (the risks of
verification round 23, specs/two-factor.md): the reset ends the sessions
now and again after its commit, but a sign-in waiting for the reset at
the person's row commits its session after that second run. What
happens per sign-in method: such a session stays (decided 2026-12-10 by
the user), a code asked for before the reset doesn't sign in."""

import re

from allauth.mfa.models import Authenticator
from allauth.usersessions.models import UserSession
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.db import DatabaseError
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from biwak.accounts.models import APIToken, User
from biwak.accounts.test_sso_social import SocialTestCase, google_claims
from biwak.accounts.test_two_factor import TWO_FACTOR, SignInMixin, app, code_for
from biwak.items.test_lock_order import Race
from biwak.organizations import activation
from biwak.organizations.models import Organization
from biwak.test_utils import SSO_PROVIDERS, person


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
        removes the app: recording its use updates no row, a 500
        (Django's ``DatabaseError``), not signed in"""
        secret = app(self.ada)
        client, code = self.asked_for_code()
        client.post("/accounts/login/code/confirm/", {"code": code})
        race = Race(
            self.reset,
            lambda: client.post(TWO_FACTOR, {"code": code_for(secret)}),
        )
        self.assertIsInstance(race.errors["second"], DatabaseError)
        self.assertIn("did not affect any rows", str(race.errors["second"]))
        self.assertFalse(Authenticator.objects.exists())
        self.assertFalse(UserSession.objects.filter(user=self.ada).exists())
        self.assertNotEqual(client.get(reverse("settings")).status_code, 200)

    def test_by_a_passkey_removed(self):
        """The browser's assertion checked against the passkey before the
        reset removed it: recording its use updates no row, a 500, not
        signed in"""
        key = Authenticator.objects.create(
            user=self.ada, type=Authenticator.Type.WEBAUTHN, data={"name": "Laptop"}
        )
        race = Race(self.reset, lambda: self.login_by_passkey(fresh(self.ada), key))
        self.assertIsInstance(race.errors["second"], DatabaseError)
        self.assertFalse(Authenticator.objects.exists())
        self.assertFalse(UserSession.objects.filter(user=self.ada).exists())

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
