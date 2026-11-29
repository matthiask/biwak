import unicodedata
from contextlib import contextmanager

from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.db import connections
from django.utils.translation import activate, deactivate


def set_user_name(user):
    """Who the audit log (biwak/audit/) records for changes, a person, a
    name like ``Fairy tasks`` or several people (a list, ``users-5,7``:
    their IDs, which the history reads, ``audit_user_ids()``; decided
    2026-11-29 by the user, verification round 4: their short names could
    read as somebody else, or vanish)"""
    one = not isinstance(user, (list, tuple, str))
    if isinstance(user, (list, tuple)):
        user = _several(user)
    elif one:
        user = f"user-{user.pk}-{user.get_short_name()}"
    # PostgreSQL keeps only ASCII in application_name (others become
    # escapes like \xc3\xbc) and 63 bytes: "Jürg" is written "Jurg"
    user = unicodedata.normalize("NFKD", user).encode("ascii", "ignore").decode()
    if one:
        # Without commas: a name with ", " is text (``audit_user_id()``);
        # after normalizing, which makes "，" (fullwidth) a comma (found
        # 2026-11-29, verification round 8)
        user = user.replace(",", "")
    connections["default"].cursor().execute(
        "SET SESSION application_name TO %s", [user]
    )


# PostgreSQL's limit of application_name
NAME_BYTES = 63


def _several(users):
    """``users-5,7``: as many IDs as fit, the first ones"""
    name = "users-"
    for i, user in enumerate(users):
        part = f"{',' if i else ''}{user.pk}"
        if len(name) + len(part) > NAME_BYTES:
            break
        name += part
    return name


@contextmanager
def user_name_kept():
    """Whatever ``set_user_name()`` sets inside goes again afterwards, for
    a job saving on behalf of others (``files.operations.save_live()``).
    Not in a transaction a database error aborted: resetting would
    replace the error with "current transaction is aborted" (found
    2026-11-28, verification), and rolling it back takes the name back
    anyway."""
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT current_setting('application_name')")
        (before,) = cursor.fetchone()
    try:
        yield
    except BaseException:
        if not _aborted():
            set_user_name(before)
        raise
    set_user_name(before)


def _aborted():
    """Whether the connection's transaction failed and awaits its rollback"""
    from psycopg.pq import TransactionStatus

    connection = connections["default"].connection
    return (
        connection is not None
        and connection.info.transaction_status == TransactionStatus.INERROR
    )


def language_middleware(get_response):
    """Outside of ``LocaleMiddleware``: back to the default language once
    the response is done, so that what runs next in the thread (a test,
    the next task) doesn't go on in the request's"""

    def middleware(request):
        try:
            return get_response(request)
        finally:
            deactivate()

    return middleware


def user_middleware(get_response):
    """The person's language, if they chose one, their name for the audit
    log, and who reads the mentions' names (``biwak.activity.mentions``;
    late, the API's token authentication sets ``request.user`` itself)"""
    from biwak.activity.mentions import reading_as

    def middleware(request):
        if request.user.is_authenticated:
            set_user_name(request.user)
            if request.user.language:
                activate(request.user.language)
        else:
            set_user_name("user-0-anonymous")
        with reading_as(lambda: request.user):
            return get_response(request)

    return middleware


class LoginRequired(LoginRequiredMiddleware):
    """Django's, but the API authenticates on its own (tokens, sessions;
    biwak/accounts/api_auth.py) and answers 401 instead of redirecting"""

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.path_info.startswith("/api/"):
            return None
        return super().process_view(request, view_func, view_args, view_kwargs)
