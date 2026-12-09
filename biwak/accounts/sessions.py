"""Sessions in the database, as Django's, except that a session ended while
its request ran isn't saved again (``SESSION_SAVE_EVERY_REQUEST``)"""

from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.backends.db import SessionStore as DatabaseStore


class SessionStore(DatabaseStore):
    def save(self, must_create=False):  # noqa: FBT002 (Django's signature)
        """Not again when the session ended meanwhile (signing out
        elsewhere, a deactivation, a sign-in reset): the request's answer
        stands, the next request is signed out. Django answered such a
        request 400 (``SessionInterrupted``), also when its change was
        committed or it was refused with the 403 page (found 2026-12-09,
        verification round 23; decided by the user)."""
        try:
            super().save(must_create=must_create)
        except UpdateError:
            pass
