"""The session engine (``biwak.accounts.sessions``): a session ended while
its request ran isn't saved again, other failures still raise"""

from unittest.mock import patch

from django.conf import settings
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.models import Session
from django.db import OperationalError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.utils.module_loading import import_string

from biwak.accounts.sessions import SessionStore


class SessionStoreTest(TestCase):
    def stored(self):
        store = SessionStore()
        store["seen"] = 1
        store.save()
        store["seen"] = 2
        return store

    def test_ended_meanwhile(self):
        """Signed out elsewhere, deactivated, reset: not saved again, the
        request's answer stands (verification round 23)"""
        store = self.stored()
        Session.objects.filter(session_key=store.session_key).delete()
        store.save()
        self.assertFalse(Session.objects.filter(session_key=store.session_key).exists())

    def test_failing_otherwise(self):
        """A session still there failing to save (a lock timeout, a lost
        connection) isn't swallowed: Django turns any database error into
        ``UpdateError``, and the next request would have been signed out
        silently (found 2026-12-10, the risks of verification round 24)"""
        store = self.stored()
        with (
            patch.object(Session, "save", side_effect=OperationalError("timeout")),
            self.assertRaises(UpdateError),
        ):
            store.save()


class CycledMeanwhileTest(TestCase):
    """A request still running with a session whose key a sign-in in
    another tab cycled (Django's ``login()``): its save finds the row gone
    and is swallowed, then Django's middleware set the old key's cookie
    again, over the new session's: signed out right after signing in
    (found 2026-12-11, verification round 25). Answered without setting
    the cookie, neither the old key nor deleting the new one."""

    def middleware(self, get_response):
        path = next(m for m in settings.MIDDLEWARE if m.endswith("SessionMiddleware"))
        return import_string(path)(get_response)

    def request(self, key):
        request = RequestFactory().get("/")
        request.COOKIES[settings.SESSION_COOKIE_NAME] = key
        return request

    def test_signed_in_in_another_tab(self):
        store = SessionStore()
        store["seen"] = 1
        store.save()
        old = store.session_key

        def signing_in_elsewhere(request):
            request.session["seen"] = 2
            other = SessionStore(old)
            other.load()
            other.cycle_key()
            other.save()
            return HttpResponse()

        response = self.middleware(signing_in_elsewhere)(self.request(old))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertFalse(Session.objects.filter(session_key=old).exists())

    def test_saved_otherwise(self):
        store = SessionStore()
        store["seen"] = 1
        store.save()

        def seen(request):
            request.session["seen"] = 2
            return HttpResponse()

        response = self.middleware(seen)(self.request(store.session_key))
        self.assertEqual(
            response.cookies[settings.SESSION_COOKIE_NAME].value, store.session_key
        )
