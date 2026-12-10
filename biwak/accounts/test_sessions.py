"""The session engine (``biwak.accounts.sessions``): a session ended while
its request ran isn't saved again, other failures still raise"""

from unittest.mock import patch

from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.models import Session
from django.db import OperationalError
from django.test import TestCase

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
