"""Reading by following a mail's or a push's link (specs/lantern.md,
"Reading"; decided 2026-12-11 by the user): the links to items in
notification mails and a push's ``url`` carry ``?read=<token>``, signed,
naming the notification and its person. A GET of any page with it, by
the person signed in, reads that notification's item for them (as
``views.lantern_open_item``), then redirects to the page without it."""

from urllib.parse import urlsplit, urlunsplit

from django.core import signing
from django.http import HttpResponseRedirect
from django.utils.http import urlencode


PARAMETER = "read"
_SALT = "biwak.activity.read"


def token(notification):
    """No expiry: all it can do is mark read what the person signed in
    was told about, and only for them"""
    return signing.Signer(salt=_SALT).sign_object([
        notification.pk,
        notification.user_id,
    ])


def read_token(value):
    """``(notification ID, person ID)``, or None for a token we didn't sign"""
    try:
        notification_pk, user_pk = signing.Signer(salt=_SALT).unsign_object(value)
    except signing.BadSignature, ValueError, TypeError:
        return None
    if not isinstance(notification_pk, int) or not isinstance(user_pk, int):
        return None
    return notification_pk, user_pk


def read_url(url, notification):
    """``url`` with the token, before the fragment (``#comment-…``)"""
    parts = urlsplit(url)
    query = urlencode({PARAMETER: token(notification)})
    query = f"{parts.query}&{query}" if parts.query else query
    return urlunsplit(parts._replace(query=query))


def read(user, value):
    """Reads the item of the token's notification when it names ``user``
    and the notification is theirs and visible to them; only that item,
    never the rest of a batch"""
    from biwak.activity import lantern

    found = read_token(value)
    if found is None or found[1] != user.pk:
        return
    notification = lantern.notifications_for(user).filter(pk=found[0]).first()
    if notification is not None:
        lantern.read(user, items=[notification.event.item])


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
        url = request.path
        if query:
            url = f"{url}?{query.urlencode()}"
        return HttpResponseRedirect(url)

    return middleware
