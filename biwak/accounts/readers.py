"""Who reads what is rendered now: the person of the request (the
middleware, also for API tokens) or of the mail (``reading_as()``). Names
and mentions are shown as that person may see them (biwak.activity.mentions,
``User.name_for()``); nobody set reads like a client."""

from contextlib import contextmanager
from contextvars import ContextVar


# A function returning who reads the texts rendered now (see reader())
_reader = ContextVar("mention_reader", default=None)


@contextmanager
def reading_as(person):
    """Renders texts for ``person``, or for whoever a function returns
    (the request's user, set late by the API's token authentication)"""
    token = _reader.set(person if callable(person) else lambda: person)
    try:
        yield
    finally:
        _reader.reset(token)


def reader():
    """Who reads the texts rendered now, or None"""
    get = _reader.get()
    return get() if get else None
