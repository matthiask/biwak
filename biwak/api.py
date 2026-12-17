"""The API under /api/v1/ (specs/api-cli.md): everything the web interface
does. Conventions in biwak/api_conventions.py."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest, PermissionDenied, ValidationError
from django.core.validators import ProhibitNullCharactersValidator
from django.db import DataError, OperationalError, connection, transaction
from django.utils.translation import gettext_lazy
from ninja import NinjaAPI

from biwak.accounts.api import router as accounts_router
from biwak.accounts.api_auth import user_auth
from biwak.activity.api import (
    notifications_router,
    router as activity_router,
)
from biwak.api_conventions import Refused
from biwak.bookmarks.api import router as bookmarks_router
from biwak.checkins.api import router as checkins_router
from biwak.files.api import router as files_router
from biwak.forwarding.api import router as forwarding_router
from biwak.integrations.api import router as integrations_router
from biwak.items.api import router as items_router
from biwak.items.operations import Gone
from biwak.organizations.api import router as organizations_router
from biwak.projects.api import router as projects_router
from biwak.projects.locks import Busy, SignedOut, is_busy
from biwak.public_links.api import router as public_links_router
from biwak.reactions.api import router as reactions_router
from biwak.search.api import router as search_router
from biwak.teams.api import router as teams_router


class API(NinjaAPI):
    def on_exception(self, request, exc):
        """A refused request changes nothing: the errors are answered
        inside the view, so ``ATOMIC_REQUESTS`` alone committed what was
        done before the refusal (found 2026-11-28, verification round 2: a
        doc's read-only option lifted by a save answered with 409)"""
        if connection.in_atomic_block:
            transaction.set_rollback(True)
        return super().on_exception(request, exc)


api = API(
    title="Biwak",
    version="1",
    auth=user_auth(),
    docs_decorator=login_required,
    urls_namespace="api",
)


@api.exception_handler(ValidationError)
def validation_error(request, exc):
    """What the models refuse (``full_clean()``) is the request's mistake"""
    return api.create_response(request, {"detail": " ".join(exc.messages)}, status=400)


@api.exception_handler(DataError)
def data_error(request, exc):
    """A NUL character in a text, which the pages' forms refuse"""
    if "NUL" not in str(exc):
        raise exc
    return api.create_response(
        request, {"detail": str(ProhibitNullCharactersValidator.message)}, status=400
    )


def _shared_check(status, default=""):
    """Checks shared with the pages (``changeable_list()``,
    ``todos_to_move()``) answer with their message, or ``default`` without
    one (decided 2026-11-28 by the user, verification round 2: a bare
    ``PermissionDenied`` answered ``{"detail": ""}``)"""

    def handler(request, exc):
        detail = str(exc) or str(default)
        return api.create_response(request, {"detail": detail}, status=status)

    return handler


api.add_exception_handler(
    PermissionDenied, _shared_check(403, gettext_lazy("You may not do this."))
)
api.add_exception_handler(BadRequest, _shared_check(400))


@api.exception_handler(Gone)
def gone(request, exc):
    """Something gone meanwhile (``refusal()``) where no endpoint answers
    it: 410 with its message (decided 2026-11-29, verification round 8)"""
    return api.create_response(request, {"detail": str(exc)}, status=410)


def busy(request, exc):
    """A lock waited for longer than a request waits, or something busy
    (``locks.Busy``): 503, try again (decided 2026-11-29 by the user,
    verification round 10)"""
    if not is_busy(exc):
        raise exc
    message = exc if isinstance(exc, Busy) else Busy()
    return api.create_response(request, {"detail": str(message)}, status=503)


api.add_exception_handler(Busy, busy)
api.add_exception_handler(OperationalError, busy)


@api.exception_handler(SignedOut)
def signed_out(request, exc):
    """Deactivated, or the token deleted, while the request waited for its
    first project lock or its first lock of a person's or an
    organization's row (``locks.check_actor()``): 401 like a token that's
    gone (decided 2026-12-08 by the user, verification rounds 20 and 21;
    the rows 2026-12-09, round 22)"""
    return api.create_response(request, {"detail": "Unauthorized"}, status=401)


@api.exception_handler(Refused)
def refused(request, exc):
    """What to send to go ahead, apart too (``Refused``)"""
    return api.create_response(
        request, {"detail": exc.message, "send": exc.send}, status=exc.status_code
    )


api.add_router("/", accounts_router)
api.add_router("/", projects_router)
api.add_router("/", organizations_router)
api.add_router("/", teams_router)
api.add_router("/", integrations_router)
api.add_router("/", items_router)
api.add_router("/", files_router)
api.add_router("/", activity_router)
api.add_router("/", notifications_router)
api.add_router("/", bookmarks_router)
api.add_router("/", public_links_router)
api.add_router("/", forwarding_router)
api.add_router("/", reactions_router)
api.add_router("/", checkins_router)
api.add_router("/", search_router)
