"""Reading by following a mail's or a push's link (specs/lantern.md,
"Reading"; decided 2026-12-11 by the user): the links to items in
notification mails and a push's ``url`` carry ``?read=<token>``, signed,
naming the notification and its person. A GET of any page with it, by
the person signed in, reads that notification's item for them (as
``views.lantern_open_item``; a batch's own link its lantern entry, as
``views.lantern_open``), then redirects to the page without it."""

from urllib.parse import urlsplit, urlunsplit

from django.core import signing
from django.http import HttpResponseRedirect
from django.utils.encoding import escape_uri_path
from django.utils.http import escape_leading_slashes, urlencode


PARAMETER = "read"
_SALT = "biwak.activity.read"


ENTRY = "entry"


def token(notification, *, entry=False):
    """No expiry: all it can do is mark read what the person signed in
    was told about, and only for them. ``entry``: the link of a batch
    (the folder, the list, the to-dos page) reads the lantern's entry"""
    value = [notification.pk, notification.user_id]
    if entry:
        value.append(ENTRY)
    return signing.Signer(salt=_SALT).sign_object(value)


def read_token(value):
    """``(notification ID, person ID, entry)``, or None for a token we
    didn't sign"""
    try:
        notification_pk, user_pk, *rest = signing.Signer(salt=_SALT).unsign_object(
            value
        )
    except signing.BadSignature, ValueError, TypeError:
        return None
    if not isinstance(notification_pk, int) or not isinstance(user_pk, int):
        return None
    return notification_pk, user_pk, rest == [ENTRY]


def read_url(url, notification, *, entry=False):
    """``url`` with the token, before the fragment (``#comment-…``)"""
    parts = urlsplit(url)
    query = urlencode({PARAMETER: token(notification, entry=entry)})
    query = f"{parts.query}&{query}" if parts.query else query
    return urlunsplit(parts._replace(query=query))


def read(user, value):
    """Reads the item of the token's notification when it names ``user``
    and the notification is theirs and visible to them: only that item
    (``lantern_open_item``), or for a batch's link the lantern's entry
    (``lantern_open``, decided 2026-12-11 by the user)"""
    from biwak.activity import lantern

    found = read_token(value)
    if found is None or found[1] != user.pk:
        return
    notification = lantern.notifications_for(user).filter(pk=found[0]).first()
    if notification is None:
        return
    lantern.read(
        user,
        items=lantern.entry_items(user, notification)
        if found[2]
        else [notification.event.item],
    )


def middleware(get_response):
    """Acts only on a GET of a page (not the API) with the parameter.
    Signed out (a mail scanner, another browser) nothing is read and the
    page asks to sign in as usual, ``next`` keeping the parameter, so
    signing in reads then"""

    def middleware(request):
        if (
            request.method != "GET"
            or PARAMETER not in request.GET
            or request.path_info.startswith("/api/")
        ):
            return get_response(request)
        if not request.user.is_authenticated:
            return get_response(request)
        read(request.user, request.GET[PARAMETER])
        query = request.GET.copy()
        del query[PARAMETER]
        # The path as requested (``%3F`` stays in it), never starting with
        # ``//`` (another host; found 2026-12-11, verification round 26)
        url = escape_leading_slashes(escape_uri_path(request.path))
        if query:
            url = f"{url}?{query.urlencode()}"
        return HttpResponseRedirect(url)

    return middleware
