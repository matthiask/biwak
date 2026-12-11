"""Reading by following a mail's or a push's link (specs/lantern.md,
"Reading"; decided 2026-12-11 by the user): the links to items in
notification mails and a push's ``url`` carry ``?read=<token>``, signed,
naming the notification and its person. A GET of any page with it, by
the person signed in, reads that notification's item for them (as
``views.lantern_open_item``; a batch's own link what its mail or push
told about), then redirects to the page without it."""

from urllib.parse import urlsplit, urlunsplit

from django.core import signing
from django.http import HttpResponseRedirect
from django.utils.encoding import escape_uri_path
from django.utils.http import escape_leading_slashes, urlencode


PARAMETER = "read"
_SALT = "biwak.activity.read"


ENTRY = "entry"


def token(notification=None, *, batch=None):
    """No expiry: all it can do is mark read what the person signed in
    was told about, and only for them. ``batch``: the notifications a
    batch's mail or push told about, for its own link (the folder, the
    list, the to-dos page): the newest's ID with the batches' IDs (decided
    2026-12-11 by the user, verification round 26: what the mail told
    about, not the lantern's entry as it is when followed)"""
    if batch:
        notification = max(batch, key=lambda n: n.pk)
        batches = sorted({n.event.data["batch"] for n in batch})
        value = [notification.pk, notification.user_id, ENTRY, batches]
    else:
        value = [notification.pk, notification.user_id]
    return signing.Signer(salt=_SALT).sign_object(value)


def read_token(value):
    """``(notification ID, person ID, batch IDs)``, the batch IDs None but
    for a batch's link, or None for a token we didn't sign"""
    try:
        notification_pk, user_pk, *rest = signing.Signer(salt=_SALT).unsign_object(
            value
        )
    except signing.BadSignature, ValueError, TypeError:
        return None
    if not isinstance(notification_pk, int) or not isinstance(user_pk, int):
        return None
    batches = None
    if rest:
        if len(rest) != 2 or rest[0] != ENTRY or not isinstance(rest[1], list):
            return None
        batches = rest[1]
    return notification_pk, user_pk, batches


def read_url(url, notification=None, *, batch=None):
    """``url`` with the token, before the fragment (``#comment-…``)"""
    parts = urlsplit(url)
    query = urlencode({PARAMETER: token(notification, batch=batch)})
    query = f"{parts.query}&{query}" if parts.query else query
    return urlunsplit(parts._replace(query=query))


def read(user, value):
    """Reads the item of the token's notification when it names ``user``
    and the notification is theirs and visible to them: only that item
    (``lantern_open_item``). A batch's link reads the items of what its
    mail or push told about that the person still sees, also when its
    newest was read alone meanwhile, nothing chained into the lantern's
    entry since (the batches' notifications up to the newest told), and
    no bookmarked item (an entry of its own, as ``entry_items()``; decided
    2026-12-11 by the user, verification round 26)"""
    from biwak.activity import lantern

    found = read_token(value)
    if found is None or found[1] != user.pk:
        return
    notification_pk, _user_pk, batches = found
    if batches is None:
        notification = lantern.notifications_for(user).filter(pk=notification_pk)
        items = [n.event.item for n in notification.select_related("event__item")]
    else:
        told = lantern.notifications_for(user).filter(
            event__data__batch__in=batches, pk__lte=notification_pk
        )
        items = set(told.values_list("event__item", flat=True)) - set(
            lantern.bookmarked_items(user)
        )
    if items:
        lantern.read(user, items=items)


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
