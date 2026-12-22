"""What every API endpoint shares (specs/api-cli.md):

- Visibility: everything goes through ``Item.objects.visible_to()``, like the
  web interface; a client's token sees what the client sees. Every item
  carries ``visible_to_clients``.
- Texts are accepted as Markdown and returned as Markdown and HTML
  (``notes`` and ``notes_html``). Task lists (``- [ ] a``) render as
  disabled checkboxes; to-dos, messages, docs and files return the count
  of their text as ``checklist_done`` and ``checklist_total``.
- Lists which grow (completed to-dos, comments, events) use cursor
  pagination (``?cursor=``, ``next`` and ``previous`` in the response,
  ``paginated()``: the position in the whole ordering);
  short ones (projects, a list's open to-dos) are returned complete.
- URLs are absolute, pointing at the web interface.
- Errors are ``{"detail": "..."}``, validation errors ninja's list (422);
  the model's ``ValidationError`` is a 400 (``biwak/api.py``). A refusal
  saying what to send to go ahead (``Refused``) adds ``send``.
- Refusals of something gone meanwhile (trashed, deleted, moved where
  the person can't see it after the request read it: ``ops.Gone``) are
  410 Gone with their message (decided 2026-11-29 by the user,
  verification round 8: not a bad request, one we don't honor);
  ``refusal()``. What was never visible stays 404.
- People the reader may not know are ``{"id": null, "name": "Someone"}``
  where a person names who did something to others (``SomeoneOut``).
  Elsewhere they're named, but without their away note (``person_out()``).
"""

import base64
import binascii
import datetime as dt
import json
import re
from typing import Annotated
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DataError
from django.db.models import Q
from django.utils.translation import gettext
from ninja import Field, Schema
from ninja.errors import HttpError
from pydantic import BeforeValidator, StringConstraints, WithJsonSchema
from pydantic_core import PydanticCustomError

from biwak.templatetags.biwak import render_markdown


# The title of an item: stripped, not empty, as long as ``Item.title`` allows
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


# A text (a comment, an answer, notes, a description): stripped as the
# pages' forms strip it, so only whitespace is empty and the CLI's text from
# standard input, which ends with a newline, isn't a change (verification
# round 12, 2026-12-02)
Text = Annotated[str, StringConstraints(strip_whitespace=True)]


def _date_string(value):
    """Only "2026-12-02": not a number, nor a time or an offset, which
    pydantic's lax mode takes (``0`` as 1970-01-01, an offset dropped;
    decided 2026-12-02, verification round 12); a ``date`` as the API's
    own answers have it"""
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return value
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise PydanticCustomError(
            "date_type", "Input should be a valid date in the format YYYY-MM-DD"
        )
    return value


DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Every date the API takes, in bodies and queries (specs/api-cli.md); a
# wrong one is ninja's 422 like every other wrong type
Date = Annotated[dt.date, BeforeValidator(_date_string)]


def _time_string(value):
    """Only "09:00" or "09:00:30": not an offset, which pydantic took and
    dropped ("09:00+05:00" stored as 09:00 in the installation's time zone),
    nor a number (decided 2026-12-20 by the user, verification round 37);
    a ``time`` without a time zone as the API's own answers have it"""
    if isinstance(value, dt.time) and value.tzinfo is None:
        return value
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise PydanticCustomError(
            "time_type", "Input should be a valid time in the format HH:MM[:SS]"
        )
    return value


TIME = re.compile(r"\d{2}:\d{2}(:\d{2})?")
# Every time of day the API takes (a check-in's, the working times;
# specs/api-cli.md), in the installation's time zone; a wrong one is
# ninja's 422 like every other wrong type. Documented with a pattern, not
# ``format: time``, which RFC 3339 reads with an offset (found 2026-12-21,
# verification round 38)
Time = Annotated[
    dt.time,
    BeforeValidator(_time_string),
    WithJsonSchema({
        "type": "string",
        "pattern": r"^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$",
    }),
]


class Refused(HttpError):
    """A 400 saying what to send to go ahead: the ``asks`` (``ask()``) are
    answered as ``detail``, each reason followed by its instruction, and
    as ``send``, the fields, their values and the reasons, so that the CLI
    names its own options instead (decided 2026-11-28 by the user,
    verification round 2)"""

    def __init__(self, *asks):
        self.send = [
            {"field": a["field"], "value": a["value"], "reason": a["reason"]}
            for a in asks
        ]
        super().__init__(
            400, " ".join(f"{a['reason']} {a['instruction']}" for a in asks)
        )


def refusal(exc, status=400):
    """The ``HttpError`` answering an operation's refusal ``exc`` with its
    message: 410 for something gone meanwhile (``ops.Gone``), ``status``
    for the others"""
    from biwak.items.operations import Gone

    return HttpError(410 if isinstance(exc, Gone) else status, str(exc))


def ask(field, reason, instruction, *, value=True):
    """What ``Refused`` asks for: ``field`` with ``value``, ``reason`` and
    ``instruction`` sentences"""
    return {
        "field": field,
        "value": value,
        "reason": str(reason),
        "instruction": str(instruction),
    }


def refuse_client_switch(project, visible):
    """No clients, no switch (decided 2026-11-23 for the pages, 2026-11-28
    for the API, specs/access.md): creating something visible to clients
    is a 400 in projects without clients
    (``Project.offers_client_switch()``); the visibility switch
    (``items/{id}/visibility/``) stays, like "Show to clients…"."""
    if visible and not project.offers_client_switch():
        raise Refused(
            ask(
                "visible_to_clients",
                gettext(
                    "This project has no clients: what's created in it is internal."
                ),
                gettext(
                    "Leave out “visible_to_clients”, or show it to clients later"
                    " (“items/{id}/visibility/”)."
                ),
                value=False,
            )
        )


def mention_title(item, title, *, author, previous="", markdown=False):
    """A title with its mentions resolved (``@Ada``, ``@ada@example.org``)
    and its labels made safe (``mentions.resolve()``), as plain text
    unless ``markdown`` (a doc's, its heading); a 400 when that makes it
    longer than the field: mentions count as written out (decided
    2026-12-09 by the user, verification round 23, for to-dos'; 2026-12-10
    for every title that's a mention text, verification round 24). A new
    item's ``item``: ``mentions.new_item()``."""
    from biwak.activity.mentions import resolve

    return _within_title_length(
        resolve(item, title, author=author, previous=previous, markdown=markdown)
    )


def _within_title_length(title):
    from biwak.forms import too_long
    from biwak.items.models import Item

    limit = Item._meta.get_field("title").max_length
    if len(title) > limit:
        raise HttpError(400, too_long(limit))
    return title


def absolute(url):
    return settings.BASE_URL + url


def html(text, item=None):
    """Mentions with current names when the item is given, attachment URLs
    with BASE_URL"""
    return str(render_markdown(text, item, absolute=True))


class PersonOut(Schema):
    id: int
    name: str
    short_name: str
    is_client: bool
    is_integration: bool = Field(
        default=False,
        description="An integration, the account of a tool (specs/integrations.md):"
        " it acts like staff in its projects but is no person.",
    )
    is_active: bool = Field(
        description="False for people who left (deactivated); they stay"
        " assigned and show as inactive (specs/handover.md)."
    )
    organization: str
    organization_id: int | None
    image_url: str | None = Field(
        description="The profile image (WebP, 256 pixels), served only to"
        " those who may know the person (as for names); null without one."
    )
    mark: str = Field(
        description="The drawn mark shown without a profile image (the name"
        " of a drawing, e.g. ibex; specs/people.md), in white on a color"
        " chosen from the id; integration for integrations, a plug on slate."
    )
    away_until: Date | None = Field(
        None,
        description="Away up to and including this day (out of office,"
        " specs/quiet-hours.md); null when not away, or when you may not"
        " know the person.",
    )
    away_note: str = Field(
        "",
        description="The note of the person away, one line; empty otherwise"
        " (also when you may not know the person).",
    )


class SomeoneOut(Schema):
    """Somebody the reader may not know (``Project.known_ids()``,
    specs/access.md): no ID, "Someone" in the reader's language"""

    id: None = None
    name: str


def someone_out():
    return {"id": None, "name": gettext("Someone")}


def _may_know(user):
    """Whether the request's reader may know ``user`` (``known_ids()``,
    looked up once per request as ``{% avatar %}`` does); not outside a
    request"""
    from biwak.organizations.people import known_ids_of
    from biwak.projects.locks import current_request

    if (request := current_request()) is None:
        return False
    known = known_ids_of(request)
    return known is None or user.pk in known


def person_out(user):
    """A person; the away time and note only for readers who may know them,
    as on the pages (decided 2026-12-14 by the user, verification round 31:
    clients read the notes of staff in comments, the feed, reactions), and
    not for people who left (deactivating keeps them; verification round
    32)"""
    if user is None:
        return None
    away = user.is_active and user.is_away and _may_know(user)
    return {
        "id": user.pk,
        "name": str(user),
        "short_name": user.get_short_name(),
        "is_client": user.is_client,
        "is_integration": user.is_integration,
        "is_active": user.is_active,
        "organization": user.organization_name,
        "organization_id": user.organization_id,
        "image_url": absolute(user.image_url) if user.image else None,
        "mark": user.mark,
        "away_until": user.away_until if away else None,
        "away_note": user.away_note if away else "",
    }


class ItemOut(Schema):
    id: int
    kind: str
    title: str
    shown_title: str = Field(
        description="The title as you read it: plain text, its mentions as @"
        " and the current name of people you may know, “Untitled” for a doc"
        " without one. title is stored, with their syntax."
    )
    url: str
    project_id: int
    parent_id: int | None
    status: str
    visible_to_clients: bool
    creator: PersonOut
    created_at: dt.datetime
    updated_at: dt.datetime


def shown_title(item, title=None):
    """``Item.shown_title`` for the API's answers (or a ``title`` read with
    the item's people), without queries for each item of a list
    (``mentions.plain()``, ``keep``)"""
    from biwak.activity import mentions

    return mentions.title(item.title if title is None else title, item, keep=True)


def item_out(item):
    return {
        "id": item.pk,
        "kind": item.kind,
        "title": item.title,
        "shown_title": shown_title(item),
        "url": absolute(item.get_absolute_url()),
        "project_id": item.project_id,
        "parent_id": item.parent_id,
        "status": item.status,
        # The effective visibility, not only the switch
        "visible_to_clients": item.is_client_visible,
        "creator": person_out(item.creator),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


# Pages of lists: the size without ``page_size`` and the largest one
PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def paginated(
    request,
    queryset,
    out,
    *,
    ordering,
    cursor=None,
    page_size=None,
    prepare=None,
    params=None,
):
    """Cursor pagination, the results mapped through ``out``. The cursor is
    the position of a row in the whole ``ordering`` (fields, annotations or
    lookups like ``parent__position``, never null, the last one unique, e.g.
    ``pk``),
    so rows leaving or joining earlier pages neither skip nor repeat
    others (fixed 2026-11-28; ninja's ``CursorPagination`` positions by the
    first field and an offset). ``prepare(objects)`` sees the page's
    objects before they are mapped, to load what they need with one
    query. ``params`` go into the links besides the request's (what the
    page was read with when it wasn't asked for, e.g. the board's order)."""
    size = PAGE_SIZE if page_size is None else min(MAX_PAGE_SIZE, max(1, page_size))
    position, reverse, inclusive = _decode_cursor(cursor, len(ordering))
    order = _reversed(ordering) if reverse else ordering
    queryset = queryset.order_by(*order)
    if position is not None:
        try:
            queryset = queryset.filter(_after(order, position, inclusive=inclusive))
        except (DjangoValidationError, TypeError, ValueError) as error:
            raise HttpError(400, gettext("Invalid cursor.")) from error
    try:
        rows = list(queryset[: size + 1])
    except DataError as error:
        raise HttpError(400, gettext("Invalid cursor.")) from error
    more = len(rows) > size
    objects = rows[:size]
    if reverse:
        objects.reverse()

    def link(position, *, reverse, inclusive=False):
        value = {"p": position, "r": reverse} | ({"i": True} if inclusive else {})
        return _with_cursor(request, _encode_cursor(value), params)

    if objects:
        first, last = _position(objects[0], ordering), _position(objects[-1], ordering)
        next_ = link(last, reverse=False) if more or reverse else None
        previous = (
            link(first, reverse=True)
            if (more if reverse else position is not None)
            else None
        )
    else:
        # Beyond either end: back (or on) from where the cursor pointed
        next_ = link(position, reverse=False, inclusive=True) if reverse else None
        previous = (
            link(position, reverse=True, inclusive=True)
            if not reverse and position is not None
            else None
        )
    if prepare is not None:
        prepare(objects)
    return {
        "next": next_,
        "previous": previous,
        "results": [out(obj) for obj in objects],
    }


def _reversed(ordering):
    return tuple(f[1:] if f.startswith("-") else f"-{f}" for f in ordering)


def _position(obj, ordering):
    """The values of ``ordering`` of a row, JSON-ready"""
    values = []
    for field in ordering:
        value = obj
        for name in field.removeprefix("-").split("__"):
            value = getattr(value, name)
        if value is None:
            raise ValueError(f"{field} is null: coalesce it for the cursor")
        if isinstance(value, dt.date):  # Datetimes too
            value = value.isoformat()
        values.append(value)
    return values


def _after(ordering, position, *, inclusive):
    """Rows after ``position`` in ``ordering``. The first field bounded by
    its value only repeats what the rest says, but it's where an index scan
    starts (``cursors.older()``; verification round 21: without it the
    database read every row above the cursor)"""
    condition = Q(pk__in=[])
    equal = Q()
    for field, value in zip(ordering, position, strict=True):
        name = field.removeprefix("-")
        lookup = "lt" if field.startswith("-") else "gt"
        condition |= equal & Q(**{f"{name}__{lookup}": value})
        equal &= Q(**{name: value})
    first = ordering[0]
    bound = Q(**{
        f"{first.removeprefix('-')}__{'lte' if first.startswith('-') else 'gte'}": (
            position[0]
        )
    })
    return bound & (condition | equal if inclusive else condition)


def _encode_cursor(value):
    data = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _decode_cursor(cursor, length):
    """``(position, reverse, inclusive)``; cursors of ninja's paginator (used
    before 2026-11-28) are invalid"""
    if not cursor:
        return None, False, False
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        position, reverse = value["p"], value["r"]
        inclusive = value.get("i", False)
        if not (
            isinstance(position, list)
            and len(position) == length
            and isinstance(reverse, bool)
            and isinstance(inclusive, bool)
            and all(
                isinstance(v, int | str) and not isinstance(v, bool) for v in position
            )
        ):
            raise ValueError(cursor)
    except (ValueError, TypeError, KeyError, binascii.Error) as error:
        raise HttpError(400, gettext("Invalid cursor.")) from error
    return position, reverse, inclusive


def _with_cursor(request, cursor, extra=None):
    """The request's URL with ``cursor`` and ``extra``, its other parameters
    kept"""
    scheme, netloc, path, query, fragment = urlsplit(request.build_absolute_uri())
    params = (
        parse_qs(query, keep_blank_values=True)
        | {key: [value] for key, value in (extra or {}).items()}
        | {"cursor": [cursor]}
    )
    return urlunsplit((
        scheme,
        netloc,
        path,
        urlencode(sorted(params.items()), doseq=True),
        fragment,
    ))


def page_of(schema):
    """The response schema of a paginated endpoint"""
    return type(
        f"{schema.__name__}Page",
        (Schema,),
        {
            "__annotations__": {
                "next": str | None,
                "previous": str | None,
                "results": list[schema],
            }
        },
    )
