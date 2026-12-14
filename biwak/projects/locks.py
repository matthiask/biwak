"""One lock per project (decided 2026-11-29 by the user, specs/access.md,
"One lock per project").

Requests run at the same time, and many operations read, decide, then
write (who sees what, archived, where a folder is): interleaved, they
stored wrong results, worst of all leaks. Row locks guarded that, but
they need one global order, and every new operation was a new chance to
get it wrong (every verification round found another deadlock). So every
operation that writes in a project takes its project's lock first,
before any row lock or write; operations spanning projects take all
their projects' locks at the start, in id order.

The locks are PostgreSQL's transaction-level advisory locks
(``pg_advisory_xact_lock(NAMESPACE, project_id)``): held until the
commit or rollback (a rollback to a savepoint releases what was taken
after it), released by PostgreSQL itself, and they work behind PgBouncer
in transaction mode (nothing session-scoped).

Why it can't deadlock: a transaction waits for a project's lock only
while it holds lower ones (id order), and for row locks only after all
the project locks it takes. Taking a lock without waiting
(``try_lock_projects()``) never closes a cycle, in any order.

No global lock (decided 2026-11-29 by the user, verification round 10:
one queued behind a long-held project lock stopped every project).
People's access changes (another organization, merging organizations,
marking the own one, (de)activating, the admin's saves, withdrawing an
invitation) lock the projects it changes, ``lock_access()``: their
memberships' projects, the docs they typed in, and every all-access
project when own staff are involved. The set is read before the locks,
so it may grow until they're held; the scheme:

1. Lock the set, in id order (waiting).
2. Lock the people's rows (``FOR UPDATE``): adding a member locks its
   person's row too (``add_member()``, after its project's lock), so
   from now on none can come or be pending unseen.
3. Read the set again. Covered: done. Grown: roll back to the savepoint
   taken before 1. (releasing the project locks and the rows) and start
   again with both sets. Taking the missing ones on top, even only higher
   ones, would wait for a project lock while holding the people's rows,
   which a membership being added in that project waits for: a cycle.

Each retry happens only when a membership or an all-access project
appeared in between, and the set only grows; it ends.

Which locks the transaction holds is kept with its ``on_commit`` hooks
(a mark per call, never run): Django drops them on the commit, the
rollback and the rollback to a savepoint, exactly when PostgreSQL
releases the locks. A lock held already takes no query.

Web requests wait at most ``settings.LOCK_TIMEOUT`` seconds for a lock
(``waiting_at_most()``, set by ``RefusedMiddleware``: ``lock_timeout``
set for the transaction only, in the same statement, so behind
PgBouncer too); then they answer "busy, try again" (``Busy``, a 503).
Jobs and the import wait as long as it takes, or skip with
``try_lock_projects()``; websockets never wait: not for a project's lock,
and for a row lock (typing's foreign keys, the editing marker) at most
``BRIEFLY`` (``briefly()``).

What goes wrong is logged (specs/auditing.md, "Errors and log lines"):
a lock timeout and a deadlock at error level (``_log_lock_errors()``, on
every connection), a lock that took longer than ``SLOW`` seconds to get
as a warning, longer than ``SLOWER`` as an error, a job skipping the same
project for ``SKIPPING_TOO_LONG`` as an error; with what the transaction
held and wanted, who took it (the request or the code) and who held the
lock when the wait began (``holders()``: ``pg_locks`` with
``pg_stat_activity``). Locks free at once cost one statement as before:
they're tried first, in id order up to the first held one (a ``CASE``
stops there), and only that one and the rest are waited for.

Under ``settings.CHECK_LOCK_ORDER`` (tests) taking a project's lock after
a row lock or a write in the same transaction, or a project's lock after
a higher one's, is an error (``LockOrderError``): that's how deadlocks
came back. In a ``TestCase`` "the same transaction" is the outermost
atomic block outside the test case's own, as it would be in production.
"""

import contextvars
import logging
import re
import time
import traceback
from contextlib import contextmanager

from django.conf import settings
from django.db import OperationalError, connection, connections, transaction
from django.db.backends.signals import connection_created
from django.db.models import Exists
from django.utils.translation import gettext


# "bwkp": the two-int form's first key, for "project"
NAMESPACE = int.from_bytes(b"bwkp")


class LockOrderError(AssertionError):
    """A project lock taken after a row lock or a write, or after a higher
    project's lock, in the same transaction: deadlocks waiting to
    happen. Checked in tests only (``settings.CHECK_LOCK_ORDER``)."""


class Busy(Exception):
    """Another change holds what this one needs, longer than a request
    waits (``settings.LOCK_TIMEOUT``), or a live editor's doc is being
    changed: try again (a 503 on pages and in the API)"""

    def __init__(self, message=None):
        super().__init__(
            message
            or gettext(
                "Somebody else is changing this right now. Please try again in a"
                " moment."
            )
        )


class SignedOut(Exception):
    """The person a request acts for was deactivated, or the API token it
    came with deleted or its session ended (a deactivation, a sign-in
    reset), before it got its first project lock or its first lock of a
    person's or an organization's row (``check_actor()``): refused,
    nothing written. ``deactivated`` tells the two apart for the page."""

    def __init__(self, user, *, deactivated=True):
        super().__init__(f"{user} was deactivated or their token deleted meanwhile")
        self.user = user
        self.deactivated = deactivated


def is_busy(exc):
    """Whether ``exc`` is a lock waited for too long (``lock_timeout``,
    PostgreSQL's ``lock_not_available``) or ``Busy``"""
    if isinstance(exc, Busy):
        return True
    return (
        isinstance(exc, OperationalError)
        and getattr(exc.__cause__, "sqlstate", None) == "55P03"
    )


# How long the current request waits for a lock (seconds), None for as long
# as it takes (jobs, the import)
_waiting = contextvars.ContextVar("biwak_lock_timeout", default=None)


@contextmanager
def waiting_at_most(seconds):
    """Locks taken inside wait at most ``seconds`` (``lock_timeout``, for
    the rest of the transaction, row locks too)"""
    token = _waiting.set(seconds)
    try:
        yield
    finally:
        _waiting.reset(token)


# How long the websockets' database calls wait for a row lock (seconds;
# decided 2026-11-29 by the user): below PostgreSQL's
# ``deadlock_timeout`` (a second), so they give up before a deadlock is
# even looked for
BRIEFLY = 0.2


def briefly(function, *args, **kwargs):
    """``function`` in a transaction whose locks wait at most ``BRIEFLY``
    (``lock_timeout``), else ``Busy``: the websockets, which never wait
    (found 2026-11-29, verification round 11: typing waited for the doc's
    row a move held, and deadlocked with an access change to the typist).
    Not logged as an error: the caller tries again later."""
    token = _quiet.set(True)
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('lock_timeout', %s, true)",
                    [f"{int(BRIEFLY * 1000)}ms"],
                )
            return function(*args, **kwargs)
    except OperationalError as exc:
        if getattr(exc.__cause__, "sqlstate", None) in {LOCK_NOT_AVAILABLE, DEADLOCK}:
            raise Busy from exc
        raise
    finally:
        _quiet.reset(token)


class _Mark:
    """An ``on_commit`` hook doing nothing: kept while the transaction
    (or the savepoint it was added in) is, like the locks. The project
    ids of locks taken, the values' locks taken (``values``, pairs of
    namespace and key, ``lock_values()``), the first row lock or write
    (``sql``, for the order check), or the people whose access
    ``lock_access()`` locked (``people``, with every all-access project
    when ``everywhere``), or the people whose sign-in ``lock_sign_in()``
    locked (``sign_in``), or whose API token's row the request wrote
    (``token_of``, ``token_written()``), or that the actor was judged
    again at the first lock of a person's or an organization's row
    (``judged``)."""

    def __init__(
        self,
        pks=(),
        *,
        sql=None,
        values=(),
        people=(),
        everywhere=False,
        sign_in=(),
        token_of=(),
        judged=False,
    ):
        self.pks = frozenset(pks)
        self.sql = sql
        self.values = frozenset(values)
        self.people = frozenset(people)
        self.everywhere = everywhere
        self.sign_in = frozenset(sign_in)
        self.token_of = frozenset(token_of)
        self.judged = judged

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
    """The project ids whose locks the transaction holds"""
    return {pk for mark in _marks(WHOLE) for pk in mark.pks}


def taken():
    """The project ids whose locks the operation took: all the
    transaction holds in production, in a ``TestCase`` those of the
    outermost atomic block outside its own"""
    return {pk for mark in _marks(_scope() or WHOLE) for pk in mark.pks}


def _check(wanted, *, ordered=True):
    """``LockOrderError`` for ``wanted`` after a row lock or a write, or
    (``ordered``) after a higher project's lock, in the operation"""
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
    if ordered and taken and min(wanted) < max(taken):
        raise LockOrderError(
            f"Project lock {sorted(wanted)} taken after {sorted(taken)}: in id"
            " order, all at the start"
        )


def _ids(projects):
    pks = {getattr(project, "pk", project) for project in projects}
    pks.discard(None)
    return pks


def _take(pks, *, wait=True, ordered=True):
    """Takes the locks of ``pks`` the operation doesn't hold yet, in id
    order; without ``wait`` only if nobody holds them (all or none:
    returns whether it got them)"""
    if not connection.in_atomic_block:
        # Autocommit: released at once, nothing to hold (every operation
        # is atomic)
        return True
    first = not (already := taken())
    wanted = sorted(set(pks) - already)
    if not wanted:
        return True
    _check(wanted, ordered=ordered)
    have = held()
    missing = [pk for pk in wanted if pk not in have]
    if missing:
        if wait:
            _wait_for(missing)
        else:
            calls = ["pg_try_advisory_xact_lock(%s, %s)"] * len(missing)
            params = [value for pk in missing for value in (NAMESPACE, pk)]
            if len(missing) == 1:
                if not _try(calls, params):
                    return False
            else:
                # Several: those it got are released again when one is
                # held (a savepoint), not kept until the transaction ends
                try:
                    with transaction.atomic():
                        if not _try(calls, params):
                            raise _NotAll
                except _NotAll:
                    return False
    connection.on_commit(_Mark(wanted))
    if first:
        check_actor()
    return True


def check_actor():
    """``SignedOut`` when the person the web request acts for is inactive
    now, the API token it came with gone, or its session ended (a sign-in
    reset): after the operation's first project lock, so a deactivation or
    a sign-in reset that held it meanwhile is seen (one query). Requests
    write their API token at most once a day
    (``APIToken.objects.extend()``), so most don't wait for a deactivation
    at the token's row anymore, and the operations judge their actor
    before the locks (decided 2026-12-08 by the user, verification round
    21: refused once they get their first project lock; round 20: their
    own request finishes first, one whose token is gone is a 401). Also
    at the operation's first lock of a person's or an organization's row
    (``_judge_at_peoples_rows()``; decided 2026-12-09 by the user,
    verification round 22): what a request of theirs makes while waiting
    for a sign-in reset would survive it (``accounts.models.lock_active()``),
    and resetting or deactivating somebody takes no project lock."""
    from biwak.accounts.models import User

    request = _request.get()
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return
    token = getattr(request, "api_token", None)
    found = User.objects.filter(
        pk=user.pk,
        is_active=True,
        **({"api_tokens": token.pk} if token is not None else {}),
    )
    if token is None and (session := _stored_session(request)) is not None:
        found = found.filter(Exists(session))
    if not found.exists():
        raise SignedOut(
            user,
            deactivated=not User.objects.filter(pk=user.pk, is_active=True).exists(),
        )


# A row of a person or an organization locked or written: what a
# deactivation or a sign-in reset holds besides the project locks
_PEOPLES_ROWS = re.compile(
    r'^\s*(UPDATE|DELETE FROM) "(accounts_user|organizations_organization)"'
    r'|^\s*SELECT .* FROM "(?P<table>accounts_user|organizations_organization)" .*'
    r'\bFOR\s+(NO\s+KEY\s+UPDATE|UPDATE|SHARE)(\s+OF\s+.*"(?P=table)".*)?\s*$',
    re.DOTALL,
)


def _judge_at_peoples_rows(execute, sql, params, many, context):
    """``check_actor()`` after the operation's first lock of a person's or
    an organization's row (``FOR UPDATE``, ``FOR SHARE``, an ``UPDATE``):
    resetting, deactivating or moving somebody, the sign-in setting, the
    person's own settings take no project lock, so a deactivation of the
    actor (or a reset of their sign-in) they waited for there wasn't seen;
    their token was gone and they answered 200 (decided 2026-12-09 by the
    user, verification round 22). Once per operation, in web requests
    only (``RefusedMiddleware``)."""
    result = execute(sql, params, many, context)
    if (
        _request.get() is not None
        and connection.in_atomic_block
        and ('"accounts_user"' in sql or '"organizations_organization"' in sql)
        and _PEOPLES_ROWS.search(sql)
        and not any(mark.judged for mark in _marks(_scope() or WHOLE))
    ):
        connection.on_commit(_Mark(judged=True))
        check_actor()
    return result


def _install_judging(sender, connection, **kwargs):
    if _judge_at_peoples_rows not in connection.execute_wrappers:
        connection.execute_wrappers.append(_judge_at_peoples_rows)


def install_judging():
    """Judges the actor again at the first lock of a person's or an
    organization's row (``_judge_at_peoples_rows()``), on every
    connection"""
    connection_created.connect(_install_judging, dispatch_uid="biwak-lock-judging")
    for each in connections.all(initialized_only=True):
        _install_judging(None, each)


def _stored_session(request):
    """The request's stored session (a queryset), for sessions stored in
    the database (``check_actor()``); None for none"""
    session = getattr(request, "session", None)
    key = getattr(session, "session_key", None)
    if key is None or not hasattr(session, "get_model_class"):
        return None
    return session.get_model_class().objects.filter(session_key=key)


def _wait_for(missing):
    """Takes the locks of ``missing`` (ids, sorted), waiting: first those
    free without waiting, in id order up to the first held one (one
    statement, the common case), then, knowing who holds that one, the
    rest, waiting (logged when it took long, ``SLOW``)"""
    timeout = []
    if (seconds := _waiting.get()) is not None:
        # For the rest of the transaction, row locks too (rolled back with
        # a savepoint like the locks: set again with every lock)
        timeout = [f"{int(seconds * 1000)}ms"]
    cases = " ".join(
        f"WHEN NOT pg_try_advisory_xact_lock(%s, %s) THEN {index}"
        for index in range(len(missing))
    )
    params = [*timeout, *(value for pk in missing for value in (NAMESPACE, pk))]
    with connection.cursor() as cursor:
        # CASE stops at the first held one: what it got is a prefix
        cursor.execute(
            "SELECT "
            + ("set_config('lock_timeout', %s, true), " if timeout else "")
            + f"CASE {cases} ELSE {len(missing)} END",
            params,
        )
        got = cursor.fetchone()[-1]
    if not (rest := missing[got:]):
        return
    start = time.monotonic()
    token = _waiting_for.set({
        "projects": rest,
        "holders": holders(rest),
        "since": start,
    })
    try:
        _execute(
            ["pg_advisory_xact_lock(%s, %s)"] * len(rest),
            [value for pk in rest for value in (NAMESPACE, pk)],
        )
        _waited(time.monotonic() - start)
    finally:
        _waiting_for.reset(token)


class _NotAll(Exception):
    pass


def _try(calls, params):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {', '.join(calls)}", params)
        return all(cursor.fetchone())


def lock_projects(*projects):
    """Takes the locks of ``projects`` (instances or ids, ``None``
    ignored) in id order; held until the transaction ends"""
    _take(_ids(projects))


def try_lock_projects(*projects, job=None):
    """``lock_projects()`` without waiting (``pg_try_advisory_xact_lock``):
    False when another transaction holds one of them (holding none of
    them then); for jobs which skip what somebody else is changing and get
    it at their next run, and the live editors, which save at the next
    pause. In any order: it never waits, so it can't deadlock. ``job``
    names it for the log: skipping the same project for
    ``SKIPPING_TOO_LONG`` is an error."""
    pks = _ids(projects)
    got = _take(pks, wait=False, ordered=False)
    if job is not None:
        _skipped(job, pks, got=got)
    return got


def _read_projects(pks):
    from biwak.items.models import Item

    return dict(Item.objects.filter(pk__in=pks).values_list("pk", "project_id"))


def lock_projects_of(*items):
    """The locks of the projects ``items`` are in now; returns their
    project ids by item id (what's gone left out).

    An instance's project is the one the request read and decided on:
    found in another one under the lock (moved meanwhile), it's refused
    (``items.operations.MovedAway``, a ``Gone``) instead of a second
    project locked out of id order (decided 2026-11-29 by the user,
    verification round 10: it deadlocked with copies). For an id the
    project is read first, locked, and read again: moved meanwhile, the
    new one is locked too, waiting if it's higher than all the operation
    holds (in order), else only if nobody holds it (``Busy`` if somebody
    does: without waiting it can't deadlock)."""
    from biwak.items.operations import MovedAway

    pks = {getattr(item, "pk", item) for item in items}
    pks.discard(None)
    if not pks:
        return {}
    read = {
        item.pk: item.project_id
        for item in items
        if getattr(item, "pk", None) is not None and item.project_id is not None
    }
    instances = set(read)
    if missing := pks - instances:
        read |= _read_projects(missing)
        if not instances and set(read.values()) <= taken():
            # Read under the locks already: where they are
            return read
    lock_projects(*read.values())
    while True:
        found = _read_projects(pks)
        if not connection.in_atomic_block:
            return found
        holding = taken()
        moved = {pk: project for pk, project in found.items() if project not in holding}
        if not moved:
            return found
        if moved.keys() & instances:
            raise MovedAway
        new = set(moved.values())
        if min(new) > max(holding, default=0):
            lock_projects(*new)
        elif not _take(new, wait=False, ordered=False):
            raise Busy


def try_lock_projects_of(*items, job=None):
    """``lock_projects_of()`` for ids, without waiting: their project ids
    by item id, or None when another transaction holds one of them
    (``job``: as ``try_lock_projects()``)"""
    pks = {getattr(item, "pk", item) for item in items}
    pks.discard(None)
    found = _read_projects(pks)
    while True:
        if not try_lock_projects(*found.values(), job=job):
            return None
        again = _read_projects(pks)
        if again == found or not connection.in_atomic_block:
            return again
        found = again


class _Grown(Exception):
    def __init__(self, projects):
        self.projects = projects


def lock_access(
    people, *, staff=False, admins=False, organizations=(), projects=(), rows=()
):
    """The locks of the projects where the access of ``people`` (users or
    ids, or a function returning them, called again under the locks)
    changes, then their rows (``FOR UPDATE``, one statement in id order;
    with ``admins`` every active admin's too, ``FOR NO KEY UPDATE``, which
    a foreign key to them doesn't wait for); returns the people
    read under the locks. The projects: their memberships', the docs'
    they typed in and didn't save, their open to-dos', and with own staff among them or
    ``staff`` (becoming own staff) every all-access project; and
    ``projects``, those the operation changes besides (inviting
    somebody waiting to be activated: the invitation's). Read before
    the locks and again under them, until nothing was added meanwhile
    (the scheme in the module's docstring). Call it first in the
    operation, once.

    ``organizations`` whose people change as a whole (merging, marking
    the own one; or a function returning them, called again after their
    locks: grown, taken again) are locked after the people's rows
    (``FOR UPDATE``, in id order), and the people read again: who moves into one locks it
    ``FOR SHARE`` after their own row (``organizations.operations.
    lock_joined()``), so nobody joins unseen until the commit; somebody
    who joined before is added (rolled back and taken again: their row
    comes before the organizations').

    ``rows``: other people (users or ids, or a function returning them,
    called under the project locks) whose rows the operation locks, in
    the same statement as the people's, without their projects (an
    invitation's people who have an account, the members of a new
    project): all its people's rows in one id order, as a merge takes
    them (found 2026-12-05, verification round 18)."""

    from biwak.accounts.models import User, own_staff
    from biwak.items.models import Item, Kind
    from biwak.projects.models import Membership, Project

    def ids():
        found = people() if callable(people) else people
        return {getattr(user, "pk", user) for user in found}

    also = _ids(projects)

    def everywhere(pks):
        return staff or User.objects.filter(own_staff(), pk__in=pks).exists()

    def affected(pks):
        projects = also | set(
            Membership.objects.filter(user__in=pks).values_list("project", flat=True)
        )
        projects |= set(
            Item.objects.filter(
                kind=Kind.DOC, doc__live_updates__user__in=pks
            ).values_list("project", flat=True)
        )
        # Unassigning from the open to-dos they can't open any more
        # (``items.operations.unassign_unseen()``) locks their projects,
        # members or not (found 2026-12-02, the risks of verification
        # rounds 12 and 13: after the rows, a ``LockOrderError``)
        projects |= set(
            Item.objects.filter(
                kind=Kind.TODO,
                todo__assignees__in=pks,
                todo__completed_at__isnull=True,
            ).values_list("project", flat=True)
        )
        if everywhere(pks):
            projects |= set(
                Project.objects.filter(is_all_access=True).values_list("pk", flat=True)
            )
        return projects

    others = rows

    def rows(pks):
        return _lock_rows(pks, others=others, admins=admins)

    @transaction.atomic
    def attempt(wanted):
        # A savepoint: rolled back (``_Grown``), the locks go with it
        lock_projects(*wanted)
        pks = ids()
        users = rows(pks)
        if organizations:
            if not _lock_organizations(organizations):
                # Another one meanwhile (marked the own one): taken again
                raise _Grown(set())
            if not (joined := ids()) <= pks:
                raise _Grown(affected(joined))
        if not (now := affected(pks)) <= taken():
            raise _Grown(now)
        connection.on_commit(_Mark(people=pks, everywhere=everywhere(pks)))
        return users

    if not connection.in_atomic_block:
        return rows(ids())
    if not organizations and _covered(pks := ids(), everywhere):
        # Taken again in the operation (activating somebody it invites,
        # saving the typing of people it changes): their projects were
        # locked with their rows, which every membership, typing and
        # assignment of theirs waits for, so what's new in their set
        # holds nothing of theirs (an all-access project created
        # meanwhile). Not locked after the rows and writes: out of
        # order (found 2026-12-07, verification round 19, inviting own
        # staff waiting to be activated)
        lock_projects(*also)
        return rows(pks)
    wanted = affected(ids())
    while True:
        try:
            return attempt(wanted)
        except _Grown as grown:
            wanted |= grown.projects


def _lock_rows(pks, *, others, admins):
    """``lock_access()``'s rows: the people's (``pks``) and ``others``
    ``FOR UPDATE`` in id order, with ``admins`` the active admins' first
    (``FOR NO KEY UPDATE``); returns the people's"""
    from django.db.models import Q

    from biwak.accounts.models import User

    also = Q(pk__in=())
    if others:
        found = others() if callable(others) else others
        also |= Q(pk__in={getattr(user, "pk", user) for user in found})
    if admins:
        # The active admins' rows ``FOR NO KEY UPDATE``, which a
        # foreign key's check (``FOR KEY SHARE``) doesn't wait for: an
        # invitation holding a person's row writes rows naming its
        # actor, an admin (the membership, the event), checked at the
        # commit; locked ``FOR UPDATE`` before the person's, a deadlock
        # (found 2026-12-07, verification round 19). One statement in
        # id order with the people's, then the people's ``FOR UPDATE``:
        # nobody else takes those in between (``FOR NO KEY UPDATE``
        # waits for every lock but a foreign key's)
        list(
            User.objects
            .select_for_update(no_key=True)
            .filter(Q(pk__in=pks) | also | Q(is_active=True, is_admin=True))
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    return [
        user
        for user in User.objects
        .select_for_update()
        .filter(Q(pk__in=pks) | also)
        .order_by("pk")
        if user.pk in pks
    ]


def _covered(pks, everywhere):
    """Whether ``lock_access()`` locked the access of all of ``pks`` in
    the operation already, with every all-access project if they need
    them (``everywhere(pks)``)"""
    marks = [mark for mark in _marks(_scope() or WHOLE) if mark.people]
    if not pks or not pks <= {pk for mark in marks for pk in mark.people}:
        return False
    return pks <= {
        pk for mark in marks if mark.everywhere for pk in mark.people
    } or not everywhere(pks)


def _organization_ids(organizations):
    found = organizations() if callable(organizations) else organizations
    return {getattr(org, "pk", org) for org in found} - {None}


def _lock_organizations(organizations):
    """``lock_access(organizations=)``'s rows locked (``FOR UPDATE``, in
    id order); whether they're all those it names now"""
    from biwak.organizations.models import Organization

    if pks := _organization_ids(organizations):
        list(
            Organization.objects
            .select_for_update()
            .filter(pk__in=pks)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    return _organization_ids(organizations) <= pks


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


def lock_created(project):
    """The lock of a project created in this transaction, taken after
    writing it: nobody else knows it yet, so the order doesn't matter"""
    if not connection.in_atomic_block:
        return
    first = not taken()
    _execute(["pg_advisory_xact_lock(%s, %s)"], [NAMESPACE, project.pk])
    connection.on_commit(_Mark([project.pk]))
    if first:
        check_actor()


def lock_values(namespace, values):
    """Transaction-level advisory locks on ``values`` ignoring case
    (``hashtext(lower(value))`` under ``namespace``, in the keys' order,
    all of them in one call): what
    must stay unique, checked and written under them (an organization's
    domains, which no constraint sees; names and addresses, which the
    constraints see only at the insert, a 500). Taken first in the
    operation, before any project lock, row lock or write: nobody waits
    for them holding anything else (found 2026-12-04, the risks of
    verification round 16); several namespaces in one operation in their
    order (``(namespace, key)``), as one call would take them. Values held
    already take no lock and aren't checked again. A request waits for
    them at most as for any lock (``waiting_at_most()``, else ``Busy``;
    found 2026-12-04, verification round 17: no ``lock_timeout`` was set,
    they're the first lock). Under ``settings.CHECK_LOCK_ORDER`` (tests)
    taking them after a project lock, a row lock, a write or a higher
    value's lock is a ``LockOrderError``."""
    values = sorted({str(value) for value in values if value})
    if not values or not connection.in_atomic_block:
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT DISTINCT hashtext(lower(v)) AS k FROM unnest(%s::text[]) v"
            " ORDER BY k",
            [values],
        )
        keys = [(namespace, row[0]) for row in cursor.fetchall()]
    wanted = sorted(set(keys) - _values(_scope() or WHOLE))
    if not wanted:
        return
    _check_values(wanted)
    have = _values(WHOLE)
    if missing := [key for key in wanted if key not in have]:
        timeout = []
        if (seconds := _waiting.get()) is not None:
            # For the rest of the transaction, as ``_wait_for()`` sets it
            timeout = [f"{int(seconds * 1000)}ms"]
        calls = ["pg_advisory_xact_lock(%s, %s)"] * len(missing)
        if timeout:
            calls.insert(0, "set_config('lock_timeout', %s, true)")
        try:
            _execute(calls, [*timeout, *(param for key in missing for param in key)])
        except OperationalError as exc:
            if getattr(exc.__cause__, "sqlstate", None) == LOCK_NOT_AVAILABLE:
                raise Busy from exc
            raise
    connection.on_commit(_Mark(values=wanted))


def _values(scope):
    """The values' locks (namespace and key) the transaction (``WHOLE``)
    or the operation took"""
    return {key for mark in _marks(scope) for key in mark.values}


def _check_values(wanted):
    """``LockOrderError`` for values' locks ``wanted`` after a project
    lock, a row lock or a write, or a higher value's lock, in the
    operation"""
    scope = _scope()
    if not settings.CHECK_LOCK_ORDER or scope is None:
        return
    marks = list(_marks(scope))
    if wrote := next((mark.sql for mark in marks if mark.sql), None):
        raise LockOrderError(
            f"Values' locks {wanted} taken after a row lock or a write in the"
            f" same transaction: {wrote}"
        )
    if projects := {pk for mark in marks for pk in mark.pks}:
        raise LockOrderError(
            f"Values' locks {wanted} taken after a project lock"
            f" {sorted(projects)}: first in the operation"
        )
    taken = {key for mark in marks for key in mark.values}
    if taken and min(wanted) < max(taken):
        raise LockOrderError(
            f"Values' locks {wanted} taken after {sorted(taken)}: in key order"
        )


def _sign_in_models():
    from allauth.mfa.models import Authenticator
    from allauth.usersessions.models import UserSession

    from biwak.accounts.models import APIToken, CalendarToken, PushSubscription

    return [APIToken, Authenticator, CalendarToken, PushSubscription, UserSession]


def lock_sign_in(people):
    """The rows ending the access of ``people`` (users or ids) deletes,
    locked (``FOR UPDATE``, per table in id order) first in the operation,
    before any project lock, row lock or write; values' locks may come
    before (decided 2026-12-08 by the user, verification round 20). Their
    own requests lock them first: the day's first request of an API token
    updates its row (``APIToken.objects.extend()``) and then waits for project
    locks and rows, their own too; deleting the tokens after the
    deactivation's locks closed the cycle (a deadlock, a 500). This way
    their request finishes first, and one waiting for the deactivation
    finds its token gone (401). The rest of their sign-in the same way
    (found 2026-12-08, the risks of verification round 20): a new
    calendar link deletes the old one and names them in the new one, a
    device subscribed by somebody else deletes its subscription and names
    the new person, a sign-in records its authenticator's use and then
    writes their row; sessions for good measure (requests end them
    holding nothing else). Deactivating deletes no authenticators: locked
    anyway, one rule. Taken once
    per transaction: locked already, nothing more.

    Holding sign-in rows already (a request's API token written, the
    day's first use, ``token_written()``; or another person's locked
    before), it doesn't wait: ``Busy`` when somebody else holds one. Two
    admins' first requests of the day resetting each other held their own
    token's row and waited for the other's, a deadlock (found 2026-12-09,
    verification round 22). Their order can't be kept: the token is
    written before the request knows what it changes, and locking all of
    the person's sign-in there instead would make every day's first
    request lock five tables and still hold the person's rows before the
    other's."""
    pks = {getattr(user, "pk", user) for user in people} - {None}
    if not pks or not connection.in_atomic_block:
        return
    if pks <= sign_in_locked():
        return
    _check_sign_in(pks)
    holding = any(mark.sign_in or mark.token_of for mark in _marks(WHOLE))
    token = _quiet.set(holding)
    try:
        _lock_sign_in_rows(pks, nowait=holding)
    except OperationalError as exc:
        if holding and getattr(exc.__cause__, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise Busy from exc
        raise
    finally:
        _quiet.reset(token)
    connection.on_commit(_Mark(sign_in=pks))


def _lock_sign_in_rows(pks, *, nowait):
    for model in _sign_in_models():
        list(
            model.objects
            .select_for_update(of=("self",), nowait=nowait)
            .filter(user__in=pks)
            .order_by("pk")
            .values_list("pk", flat=True)
        )


def token_written(user):
    """The request wrote the API token of ``user`` (a user or an id;
    ``APIToken.objects.extend()``): its row is held until the transaction
    ends, so ``lock_sign_in()`` doesn't wait for anybody's sign-in then"""
    if connection.in_atomic_block:
        connection.on_commit(_Mark(token_of=[getattr(user, "pk", user)]))


def sign_in_locked():
    """The people whose sign-in the operation locked (``lock_sign_in()``):
    the transaction's in production, in a ``TestCase`` the outermost atomic
    block's outside its own"""
    return {pk for mark in _marks(_scope() or WHOLE) for pk in mark.sign_in}


def check_sign_in_locked(people, *, why):
    """``LockOrderError`` (``CHECK_LOCK_ORDER``) when the operation
    changes the sign-in of ``people`` (users or ids) without having locked
    it first (``lock_sign_in()``); ``why`` says what changes it"""
    pks = {getattr(user, "pk", user) for user in people} - {None}
    scope = _scope()
    if not pks or not settings.CHECK_LOCK_ORDER or scope is None:
        return
    if missing := pks - sign_in_locked():
        raise LockOrderError(
            f"{why} changes the sign-in of {sorted(missing)} without"
            " lock_sign_in() first in the operation"
        )


def _check_sign_in(pks):
    """``LockOrderError`` for ``lock_sign_in()`` after a project lock, a
    row lock or a write in the operation"""
    scope = _scope()
    if not settings.CHECK_LOCK_ORDER or scope is None:
        return
    marks = list(_marks(scope))
    if wrote := next((mark.sql for mark in marks if mark.sql), None):
        raise LockOrderError(
            f"The sign-in of {sorted(pks)} locked after a row lock or a write in"
            f" the same transaction: {wrote}"
        )
    if projects := {pk for mark in marks for pk in mark.pks}:
        raise LockOrderError(
            f"The sign-in of {sorted(pks)} locked after a project lock"
            f" {sorted(projects)}: first in the operation"
        )


def _execute(calls, params):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {', '.join(calls)}", params)


# The order check: row locks and writes noted in the transaction
_ROW_LOCK = re.compile(
    r"^\s*(INSERT|UPDATE|DELETE)\b|\bFOR\s+(NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b",
    re.IGNORECASE,
)
# Written or locked before anything else, outside any project: by every
# request of an API token writing it (``last_used_on``, the day's first),
# a person's API tokens and the
# rest of their sign-in ending their access deletes (``lock_sign_in()``,
# of the table alone, ``NOWAIT`` when holding some already), every mail received (its
# record, and the reply token's row, locked alone, ``of`` itself: two
# deliveries of one reply wait for each other before its attachments are
# stored, outside the project's lock; biwak/inbound/receive.py), an
# organization created with the invitations or the move it's for (a new
# row, nobody else sees it yet), a sign-in through Google or Microsoft
# updating the connected account (allauth's lookup, before it knows whom
# it signs in; ``lock_sign_in()`` follows, verification round 24: resets
# and deactivations leave connected accounts alone) and its callback
# saving the browser's session first (allauth's state, the same; only a
# reset or deactivation ending that very session would wait for it: the
# person signing in again in a browser signed in as them already). Nobody waits for
# them holding a project lock.
OUTSIDE_PROJECTS = re.compile(
    r'^\s*(UPDATE "accounts_apitoken"|INSERT INTO "inbound_inboundmessage"'
    r'|UPDATE "socialaccount_socialaccount"|UPDATE "django_session"'
    r'|INSERT INTO "organizations_organization")'
    r'|^\s*SELECT .* FROM "inbound_replytoken" .*'
    r'FOR UPDATE OF "inbound_replytoken"\s*$'
    r'|^\s*SELECT .* FROM "(?P<sign_in>accounts_apitoken|accounts_calendartoken'
    r'|accounts_pushsubscription|mfa_authenticator|usersessions_usersession)" .*'
    r'FOR UPDATE OF "(?P=sign_in)"(\s+NOWAIT)?\s*$',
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


def _install_logging(sender, connection, **kwargs):
    if _log_lock_errors not in connection.execute_wrappers:
        # Outermost: sees the error as raised
        connection.execute_wrappers.insert(0, _log_lock_errors)


def install_logging():
    """Logs lock timeouts and deadlocks (``_log_lock_errors()``), on
    every connection"""
    connection_created.connect(_install_logging, dispatch_uid="biwak-lock-log")
    for each in connections.all(initialized_only=True):
        _install_logging(None, each)


class RefusedMiddleware:
    """Web requests wait at most ``settings.LOCK_TIMEOUT`` seconds for a
    lock (``waiting_at_most()``); a request that waited longer, or found
    something busy, is answered "busy, try again" (``Busy``, 503), one
    refused because what it changes is gone or moved meanwhile with the
    refusal (``items.operations.Gone``, 410): on pages a page saying so,
    in the API ``{"detail": …}`` (its own handlers, ``biwak/api.py``)"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request.set(request)
        try:
            with waiting_at_most(settings.LOCK_TIMEOUT):
                return self.get_response(request)
        finally:
            _request.reset(token)

    def process_exception(self, request, exception):
        from django.shortcuts import render

        from biwak.items.operations import Gone

        if is_busy(exception):
            status = 503
            message = str(exception if isinstance(exception, Busy) else Busy())
        elif isinstance(exception, Gone):
            status, message = 410, str(exception)
        elif isinstance(exception, SignedOut):
            # The page, not Django's 400 for saving the ended session
            # (``accounts.sessions``, verification round 23)
            status = 403
            if exception.deactivated:
                message = gettext("%(name)s has been deactivated.") % {
                    "name": exception.user
                }
            else:
                # Their session ended by a sign-in reset
                message = gettext(
                    "You have been signed out meanwhile. Please sign in again."
                )
        else:
            return None
        return render(request, "refused.html", {"message": message}, status=status)


# What's logged (specs/auditing.md, "Errors and log lines") -----------------

logger = logging.getLogger(__name__)

# A project lock that took longer to get than this is a warning, longer
# than the second an error (seconds; decided 2026-11-29 by the user)
SLOW = 2
SLOWER = 5
# A job skipping the same project this long in a row is an error (seconds)
SKIPPING_TOO_LONG = 600

# The web request being answered (``RefusedMiddleware``), for the log and
# for ``current_request()``
_request = contextvars.ContextVar("biwak_lock_request", default=None)
# The lock being waited for: the projects and who held them then
_waiting_for = contextvars.ContextVar("biwak_lock_waiting_for", default=None)
# Inside ``briefly()``: a lock not got is expected, tried again later
_quiet = contextvars.ContextVar("biwak_lock_quiet", default=False)

DEADLOCK = "40P01"
LOCK_NOT_AVAILABLE = "55P03"

HOLDERS_SQL = """
SELECT l.objid::bigint, a.application_name, now() - a.xact_start, a.query
FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 2
  AND l.classid::bigint = %s AND l.objid::bigint = ANY(%s)
  AND l.pid <> pg_backend_pid()
"""


def holders(pks):
    """Who holds the locks of ``pks``: ``[(project id, application_name,
    how long their transaction ran, their query)]``; one query, best
    effort (in a savepoint: a failure changes nothing)"""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(HOLDERS_SQL, [NAMESPACE, list(pks)])
            return cursor.fetchall()
    except Exception:  # noqa: BLE001, never fails the change
        return None


def _describe_holders(found):
    if found is None:
        return "unknown"
    if not found:
        return "nobody anymore"
    return "; ".join(
        f"project {pk}: {name or '?'}, transaction running"
        f" {running.total_seconds():.1f} s, query: {(query or '')[:200]}"
        for pk, name, running, query in found
    )


def current_request():
    """The web request being answered, None outside one (the API's
    ``person_out()`` asks whom the reader may know)"""
    return _request.get()


def _who():
    """The request (method, path, view) or the code taking the lock"""
    if (request := _request.get()) is not None:
        match = getattr(request, "resolver_match", None)
        view = match.view_name if match else "?"
        return f"{request.method} {request.path} ({view})"
    return _where() or "?"


def _details(exc=None, *, seconds=None):
    waiting = _waiting_for.get() or {}
    parts = [
        f"by {_who()}",
        f"holding projects {sorted(held())}",
    ]
    if wanted := waiting.get("projects"):
        parts.append(f"wanting {sorted(wanted)}")
    if seconds is None and (since := waiting.get("since")) is not None:
        seconds = time.monotonic() - since
    if seconds is not None:
        parts.append(f"waited {seconds:.1f} s")
    if waiting:
        parts.append(f"held by {_describe_holders(waiting.get('holders'))}")
    if exc is not None and (
        detail := getattr(getattr(exc, "diag", None), "message_detail", None)
    ):
        parts.append(detail)
    return ", ".join(parts)


def _log_lock_errors(execute, sql, params, many, context):
    """A lock waited for too long, or a deadlock: logged at error level
    (Sentry) with what was held, wanted and by whom, then raised as
    before"""
    try:
        return execute(sql, params, many, context)
    except OperationalError as exc:
        state = getattr(exc.__cause__, "sqlstate", None)
        if state in {DEADLOCK, LOCK_NOT_AVAILABLE} and not _quiet.get():
            what = "Deadlock" if state == DEADLOCK else "Lock timeout"
            logger.error(
                "%s: %s; statement: %s",
                what,
                _details(exc.__cause__),
                sql[:200],
            )
        raise


def _waited(seconds):
    if seconds > SLOW:
        logger.log(
            logging.ERROR if seconds > SLOWER else logging.WARNING,
            "Slow project lock: %s",
            _details(seconds=seconds),
        )


def _now():
    """The time, for counting a job's skips (tests change it)"""
    return time.time()


def _skipped(job, pks, *, got):
    """Counts a job's skips per project in the cache: the first and the
    last skip's time, cleared when it gets the lock; an error once it
    skipped the same project for ``SKIPPING_TOO_LONG`` (once per
    stretch). A stretch also ends when the job didn't skip the project
    for ``SKIPPING_TOO_LONG`` (it stopped trying, say), and the entry
    expires then (found 2026-11-29, verification round 11: a skip a day
    later counted from the old start). Only a log: with the cache down
    the job goes on, a warning logged (round 11: every job and live save
    failed)."""
    now = _now()
    for pk in pks:
        try:
            _count_skip(job, pk, now, got=got)
        except Exception:
            # Never fails the job
            logger.warning("Counting the skips of %s failed", job, exc_info=True)
            return


def _count_skip(job, pk, now, *, got):
    from django.core.cache import cache

    key = f"biwak:lock-skipped:{job}:{pk}"
    if got:
        cache.delete(key)
        return
    found = cache.get(key)
    first, told = now, False
    if (
        isinstance(found, tuple)
        and len(found) == 3
        and now - found[1] <= SKIPPING_TOO_LONG
    ):
        first, told = found[0], found[2]
    if not told and now - first >= SKIPPING_TOO_LONG:
        logger.error(
            "%s skipped project %s for %d minutes: held by %s",
            job,
            pk,
            (now - first) // 60,
            _describe_holders(holders([pk])),
        )
        told = True
    cache.set(key, (first, now, told), timeout=SKIPPING_TOO_LONG)
