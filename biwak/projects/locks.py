"""One lock per project (decided 2026-11-29 by the user, specs/access.md,
"One lock per project").

Requests run at the same time, and many operations read, decide, then
write (who sees what, archived, where a folder is): interleaved, they
stored wrong results, worst of all leaks. Row locks guarded that, but
they need one global order, and every new operation was a new chance to
get it wrong (every verification round found another deadlock). So every
operation that writes in a project takes its project's lock first,
before any row lock or write; operations spanning projects take all
their projects' locks at the start, in id order; access changes of people
(which touch every project they're in) take the global lock, exclusively,
which every project lock takes shared first.

The locks are PostgreSQL's transaction-level advisory locks
(``pg_advisory_xact_lock(NAMESPACE, project_id)``): held until the
commit or rollback (a rollback to a savepoint releases what was taken
after it), released by PostgreSQL itself, and they work behind PgBouncer
in transaction mode (nothing session-scoped).

Which locks the transaction holds is kept with its ``on_commit`` hooks
(a mark per call, never run): Django drops them on the commit, the
rollback and the rollback to a savepoint, exactly when PostgreSQL
releases the locks. A lock held already takes no query.

Under ``settings.CHECK_LOCK_ORDER`` (tests) taking a project's lock after
a row lock or a write in the same transaction, or a project's lock after
a higher one's, is an error (``LockOrderError``): that's how deadlocks
came back. In a ``TestCase`` "the same transaction" is the outermost
atomic block outside the test case's own, as it would be in production.
"""

import re
import traceback
from contextlib import contextmanager

from django.conf import settings
from django.db import connection, connections
from django.db.backends.signals import connection_created


# "bwkp": the two-int form's first key, for "project"
NAMESPACE = int.from_bytes(b"bwkp")
# The second key of the global lock: no project has the id 0
GLOBAL = 0


class LockOrderError(AssertionError):
    """A project lock taken after a row lock or a write, or after a higher
    project's lock, in the same transaction: deadlocks waiting to
    happen. Checked in tests only (``settings.CHECK_LOCK_ORDER``)."""


class _Mark:
    """An ``on_commit`` hook doing nothing: kept while the transaction
    (or the savepoint it was added in) is, like the locks. The project
    ids of locks taken (``everything``: the global lock exclusively), or
    the first row lock or write (``sql``, for the order check)."""

    def __init__(self, pks=(), *, everything=False, sql=None):
        self.pks = frozenset(pks)
        self.everything = everything
        self.sql = sql

    def __call__(self):
        pass


# The scope of the database's whole transaction
WHOLE = "whole"


def _scope():
    """The operation's transaction: ``WHOLE`` for the database's whole
    transaction (production, ``TransactionTestCase``), the savepoint id of
    the outermost atomic block outside a ``TestCase``'s own, or ``None``
    when unknown (no such block, or one without a savepoint)"""
    blocks = connection.atomic_blocks
    for index, block in enumerate(blocks):
        if not block._from_testcase:
            return WHOLE if index == 0 else connection.savepoint_ids[index - 1]
    return None


def _marks(scope):
    """The marks of this connection's transaction (``WHOLE``) or of
    the operation's in it"""
    for sids, func, _robust in connection.run_on_commit:
        if isinstance(func, _Mark) and (scope is WHOLE or scope in sids):
            yield func


def held():
    """The project ids whose locks the transaction holds (``GLOBAL`` for
    the global lock, shared or not)"""
    return {pk for mark in _marks(WHOLE) for pk in mark.pks}


def taken():
    """The project ids whose locks the operation took: all the
    transaction holds in production, in a ``TestCase`` those of the
    outermost atomic block outside its own"""
    return {pk for mark in _marks(_scope() or WHOLE) for pk in mark.pks}


def _check(wanted, *, moved):
    """``LockOrderError`` for ``wanted`` after a row lock or a write, or
    (unless ``moved``) after a higher project's lock, in the operation"""
    scope = _scope()
    if not settings.CHECK_LOCK_ORDER or scope is None:
        return
    marks = list(_marks(scope))
    if wrote := next((mark.sql for mark in marks if mark.sql), None):
        raise LockOrderError(
            f"Project lock {sorted(wanted)} taken after a row lock or a write in"
            f" the same transaction: {wrote}"
        )
    taken = {pk for mark in marks for pk in mark.pks}
    if not moved and taken and min(wanted) < max(taken):
        raise LockOrderError(
            f"Project lock {sorted(wanted)} taken after {sorted(taken)}: in id"
            " order, all at the start"
        )


def _execute(calls, params):
    with connection.cursor() as cursor:
        # One statement: PostgreSQL takes them left to right
        cursor.execute(f"SELECT {', '.join(calls)}", params)


def _take(pks, *, moved=False):
    if not connection.in_atomic_block:
        # Autocommit: released at once, nothing to hold (every operation
        # is atomic)
        return
    marks = list(_marks(_scope() or WHOLE))
    if any(mark.everything for mark in marks):
        # Nobody else holds a project's lock
        return
    taken = {pk for mark in marks for pk in mark.pks}
    wanted = sorted(set(pks) - taken)
    if not wanted:
        return
    if GLOBAL not in taken:
        wanted = sorted({GLOBAL, *wanted})
    _check(wanted, moved=moved)
    have = held()
    calls, params = [], []
    for pk in wanted:
        if pk not in have:
            shared = "_shared" if pk == GLOBAL else ""
            calls.append(f"pg_advisory_xact_lock{shared}(%s, %s)")
            params += [NAMESPACE, pk]
    if calls:
        _execute(calls, params)
    connection.on_commit(_Mark(wanted))


def lock_projects(*projects, moved=False):
    """Takes the locks of ``projects`` (instances or ids, ``None``
    ignored) in id order, after the global lock shared (without projects
    only that, before creating one: ``lock_created()``); held until the
    transaction ends. ``moved``: what the operation changes was moved to
    another project while it waited for the first one's lock (read again
    under it), the one exception to the order: it can wait for an
    operation holding that project and wanting this one, which needs two
    moves between the same two projects at that moment (PostgreSQL then
    aborts one)."""
    pks = {getattr(project, "pk", project) for project in projects}
    pks.discard(None)
    _take(pks or {GLOBAL}, moved=moved)


def try_lock_projects(*projects):
    """``lock_projects()`` without waiting (``pg_try_advisory_xact_lock``):
    False when another transaction holds one of them, and the caller ends
    its transaction at once (what it got is held until then); for jobs
    which skip what somebody else is changing and get it at their next
    run"""
    pks = {getattr(project, "pk", project) for project in projects}
    pks.discard(None)
    if not connection.in_atomic_block:
        return True
    marks = list(_marks(_scope() or WHOLE))
    if any(mark.everything for mark in marks):
        return True
    taken = {pk for mark in marks for pk in mark.pks}
    wanted = sorted(pks - taken)
    if not wanted:
        return True
    if GLOBAL not in taken:
        wanted = sorted({GLOBAL, *wanted})
    _check(wanted, moved=False)
    have = held()
    calls, params = [], []
    for pk in wanted:
        if pk not in have:
            shared = "_shared" if pk == GLOBAL else ""
            calls.append(f"pg_try_advisory_xact_lock{shared}(%s, %s)")
            params += [NAMESPACE, pk]
    if calls:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT {', '.join(calls)}", params)
            got = cursor.fetchone()
        if not all(got):
            # Those it got stay until the transaction ends (they can't be
            # released before): the caller ends it at once
            return False
    connection.on_commit(_Mark(wanted))
    return True


def lock_projects_of(*items):
    """The locks of the projects ``items`` (instances or ids) are in now:
    the instances' projects locked, then read again under the locks, and
    the project one was moved to meanwhile locked too (``moved``), until
    none moved. Returns their project ids by item id (what's gone left
    out)."""
    from biwak.items.models import Item

    pks = {getattr(item, "pk", item) for item in items}
    pks.discard(None)
    if not pks:
        return {}
    lock_projects(*(getattr(item, "project_id", None) for item in items))
    while True:
        found = dict(Item.objects.filter(pk__in=pks).values_list("pk", "project_id"))
        marks = list(_marks(_scope() or WHOLE))
        if not connection.in_atomic_block or any(mark.everything for mark in marks):
            return found
        taken = {pk for mark in marks for pk in mark.pks}
        if not (missing := set(found.values()) - taken):
            return found
        lock_projects(*missing, moved=bool(taken - {GLOBAL}))


def without_marks(callbacks):
    """For tests counting ``on_commit`` callbacks: those which aren't the
    locks' marks"""
    return [callback for callback in callbacks if not isinstance(callback, _Mark)]


@contextmanager
def meanwhile():
    """For tests: what runs inside stands for another transaction
    committing meanwhile (a ``TestCase`` runs it in the same one), so the
    order check leaves out its locks and writes afterwards"""
    before = len(connection.run_on_commit)
    try:
        yield
    finally:
        connection.run_on_commit[before:] = [
            entry
            for entry in connection.run_on_commit[before:]
            if not isinstance(entry[1], _Mark)
        ]


def lock_everything():
    """The global lock, exclusively, before anything else: nobody else
    holds a project's lock until the transaction ends (every project lock
    takes the global one shared first), and the operation takes none.
    For people's access changes touching every project they're in
    (another organization, merging organizations, marking the own one,
    deactivating, made a client)."""
    if not connection.in_atomic_block:
        return
    marks = list(_marks(_scope() or WHOLE))
    if any(mark.everything for mark in marks):
        return
    if settings.CHECK_LOCK_ORDER and _scope() is not None:
        if any(mark.pks for mark in marks):
            raise LockOrderError("The global lock is taken before any project's.")
        _check([GLOBAL], moved=False)
    _execute(["pg_advisory_xact_lock(%s, %s)"], [NAMESPACE, GLOBAL])
    connection.on_commit(_Mark([GLOBAL], everything=True))


def lock_created(project):
    """The lock of a project created in this transaction, taken after
    writing it: nobody else knows it yet, so the order doesn't matter (the
    global lock shared was taken before writing it,
    ``lock_projects()`` without projects)"""
    if not connection.in_atomic_block:
        return
    if any(mark.everything for mark in _marks(_scope() or WHOLE)):
        return
    _execute(["pg_advisory_xact_lock(%s, %s)"], [NAMESPACE, project.pk])
    connection.on_commit(_Mark([project.pk]))


# The order check: row locks and writes noted in the transaction
_ROW_LOCK = re.compile(
    r"^\s*(INSERT|UPDATE|DELETE)\b|\bFOR\s+(NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b",
    re.IGNORECASE,
)
# Written or locked before anything else, outside any project: by every
# request of an API token (``last_used_at``), every mail received (its
# record, and the reply token's row, locked alone, ``of`` itself: two
# deliveries of one reply wait for each other before its attachments are
# stored, outside the project's lock; biwak/inbound/receive.py), an
# organization created with the invitations or the move it's for (a new
# row, nobody else sees it yet). Nobody waits for them holding a project
# lock.
OUTSIDE_PROJECTS = re.compile(
    r'^\s*(UPDATE "accounts_apitoken"|INSERT INTO "inbound_inboundmessage"'
    r'|INSERT INTO "organizations_organization")'
    r'|^\s*SELECT .* FROM "inbound_replytoken" .*'
    r'FOR UPDATE OF "inbound_replytoken"\s*$',
    re.DOTALL,
)


def _where():
    """Where in our code the row lock or write was, for the error"""
    frames = [
        f"{frame.filename.rsplit('/biwak/', 1)[-1]}:{frame.lineno} {frame.name}"
        for frame in traceback.extract_stack()
        if "/biwak/" in frame.filename and not frame.filename.endswith("locks.py")
    ]
    return " < ".join(reversed(frames[-4:]))


def _note_row_locks(execute, sql, params, many, context):
    if (
        connection.in_atomic_block
        and _ROW_LOCK.search(sql)
        and not OUTSIDE_PROJECTS.search(sql)
        and (scope := _scope()) is not None
        and not any(mark.sql for mark in _marks(scope))
    ):
        connection.on_commit(_Mark(sql=f"{sql[:200]} (at {_where()})"))
    return execute(sql, params, many, context)


def _install(sender, connection, **kwargs):
    if _note_row_locks not in connection.execute_wrappers:
        connection.execute_wrappers.append(_note_row_locks)


def install_order_check():
    """Notes row locks and writes for the order check, on every connection
    (``settings.CHECK_LOCK_ORDER``)"""
    connection_created.connect(_install, dispatch_uid="biwak-lock-order")
    for each in connections.all(initialized_only=True):
        _install(None, each)
