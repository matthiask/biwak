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
        verification round 23; decided by the user).

        Only then: Django turns any database error saving it (a lock
        timeout, a lost connection) into ``UpdateError``, which raises as
        before while the session is still there (found 2026-12-10, the
        risks of verification round 24: swallowed, the next request was
        signed out silently)."""
        try:
            super().save(must_create=must_create)
        except UpdateError:
            if self.exists(self.session_key):
                raise
