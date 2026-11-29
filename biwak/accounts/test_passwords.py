"""Passwords are never checked (decided 2026-11-29 by the user, verification
round 6): people sign in by code, passkey or their organization's provider
(specs/access.md), the admin too"""

from django.conf import settings
from django.contrib.auth import authenticate
from django.shortcuts import resolve_url
from django.test import TestCase

from biwak.test_utils import person


PASSWORD = "Made-up passphrase 1"


class PasswordTest(TestCase):
    def setUp(self):
        # A password set anyway (``changepassword``, the shell)
        self.ada = person("Ada", is_admin=True)
        self.ada.set_password(PASSWORD)
        self.ada.save()

    def test_never_checked(self):
        self.assertFalse(self.ada.check_password(PASSWORD))
        self.assertFalse(self.ada.has_usable_password())
        for credentials in [
            {"username": self.ada.email},
            {"email": self.ada.email},
        ]:
            with self.subTest(credentials=credentials):
                self.assertIsNone(authenticate(password=PASSWORD, **credentials))

    def test_the_admin_login_is_the_normal_sign_in(self):
        login = resolve_url(settings.LOGIN_URL)
        response = self.client.get("/admin/login/?next=/admin/")
        self.assertRedirects(
            response, f"{login}?next=/admin/", fetch_redirect_response=False
        )
        response = self.client.get("/admin/")
        self.assertRedirects(
            response, "/admin/login/?next=/admin/", fetch_redirect_response=False
        )
        response = self.client.post(
            "/admin/login/?next=/admin/",
            {"username": self.ada.email, "password": PASSWORD},
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertRedirects(
            response, f"{login}?next=/admin/", fetch_redirect_response=False
        )

    def test_signed_in(self):
        """Admins go on where they wanted to; others may not (no loop
        through the sign-in, which sends the signed in back)"""
        self.client.force_login(self.ada)
        response = self.client.get("/admin/login/?next=/admin/")
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)
        response = self.client.get("/admin/login/?next=https://example.org/")
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)
        self.client.force_login(person("Bob"))
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.assertEqual(self.client.get("/admin/login/?next=/admin/").status_code, 403)
