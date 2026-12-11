"""Sessions in the database, as Django's, except that a session ended while
its request ran isn't saved again (``SESSION_SAVE_EVERY_REQUEST``), nor its
cookie set again"""

from django.conf import settings
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.backends.db import SessionStore as DatabaseStore
from django.contrib.sessions.middleware import (
    SessionMiddleware as DjangoSessionMiddleware,
)


class SessionStore(DatabaseStore):
    # The session ended while its request ran (``save()``)
    ended = False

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
            self.ended = True


class SessionMiddleware(DjangoSessionMiddleware):
    """Django's, answering a request whose session ended meanwhile without
    its cookie: Django set the ended key's cookie again after the save,
    over the new session a sign-in in another tab had made by cycling the
    key, signed out right after signing in (found 2026-12-11, verification
    round 25). The browser keeps whatever cookie it has: a new session's,
    or the ended one's, which signs nobody in."""

    def process_response(self, request, response):
        response = super().process_response(request, response)
        if getattr(getattr(request, "session", None), "ended", False):
            response.cookies.pop(settings.SESSION_COOKIE_NAME, None)
        return response
