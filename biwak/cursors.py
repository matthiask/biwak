"""Cursors of pages sorted by time, newest first (the feed, completed
to-dos): ``<microseconds since the epoch>,<id>`` of the last row shown.
The ID breaks ties between rows of the same time. The API has its own
cursors (``biwak/api_conventions.py``)."""

import datetime as dt

from django.db.models import Q


EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


def encode(at, pk):
    delta = at - EPOCH
    micros = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    return f"{micros},{pk}"


def decode(value):
    """The time and ID of a cursor; ``ValueError`` if it isn't one"""
    micros, pk = value.split(",")
    try:
        return EPOCH + dt.timedelta(microseconds=int(micros)), int(pk)
    except OverflowError as error:
        raise ValueError(value) from error


def older(field, at, pk):
    """Rows after the cursor ``at``, ``pk`` in a page sorted by ``field``
    and the ID, newest first. The first condition only repeats what the
    others say, but it's where an index scan on ``field`` starts: without
    it the database reads every row above the cursor (measured on the
    feed, decided 2026-12-08: 85–210 ms 20,000 events deep, 8–15 ms with it)"""
    return Q(**{f"{field}__lte": at}) & (
        Q(**{f"{field}__lt": at}) | Q(**{field: at, "pk__lt": pk})
    )
