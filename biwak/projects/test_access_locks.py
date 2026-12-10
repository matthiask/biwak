"""People's access changes lock the projects they change, no global lock;
web requests wait at most ``LOCK_TIMEOUT`` (specs/access.md, "One lock per
project", decided 2026-11-29 by the user, verification round 10)"""

import datetime
import threading
import time
from unittest import mock

from django.core.cache import cache
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from biwak.accounts.middleware import set_user_name
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.organizations import activation
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership
from biwak.test_utils import person, project


class Holder:
    """Another transaction holding a project's lock (a long operation)
    until the block ends"""

    def __init__(self, pk, *, name="Fairy tasks"):
        self.pk, self.name = pk, name
        self.taken, self.release = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self.run)

    def run(self):
        try:
            with transaction.atomic():
                set_user_name(self.name)
                locks.lock_projects(self.pk)
                self.taken.set()
                self.release.wait(30)
        finally:
            close_old_connections()
            connection.close()

    def __enter__(self):
        self.thread.start()
        self.taken.wait(10)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.thread.join(30)


def in_thread(body):
    """Runs ``body`` in a transaction of another connection, now"""
    thread = threading.Thread(target=_run, args=(body,))
    thread.start()
    return thread


def _run(body):
    try:
        with transaction.atomic():
            body()
    finally:
        close_old_connections()
        connection.close()


class NoGlobalQueueTest(TransactionTestCase):
    """One project's lock held long (an import, a big merge), an access
    change waiting for it: other projects go on (verification round 10:
    every project lock took the global one shared, which queued behind
    the access change's exclusive one, stopping everything)"""

    def test_another_project_doesnt_wait(self):
        ada = person("Ada", is_admin=True)
        pia = person("Pia", organization="Example External Agency")
        one = project("One", members=[ada, pia])
        two = project("Two", members=[ada])
        with Holder(one.pk):
            change = in_thread(lambda: activation.deactivate([pia], actor=ada))
            time.sleep(0.5)
            start = time.monotonic()
            with transaction.atomic():
                locks.lock_projects(two)
            took = time.monotonic() - start
        change.join(30)
        self.assertLess(took, 1.0)
        pia.refresh_from_db()
        self.assertFalse(pia.is_active)


class LockAccessTest(TestCase):
    def test_their_projects(self):
        """Externals and clients: their memberships' projects, and the
        docs they typed in"""
        ada = person("Ada")
        pia = person("Pia", organization="Example External Agency")
        theirs = project("Theirs", members=[pia])
        project("Others", members=[ada])
        typed = project("Typed", members=[ada])
        doc = ops.create_doc(project=typed, title="Notes", creator=ada)
        from biwak.collab.models import LiveUpdate

        LiveUpdate.objects.create(doc_id=doc.pk, data=b"", user=pia)
        with transaction.atomic():
            self.assertEqual(locks.lock_access([pia]), [pia])
            self.assertEqual(locks.taken(), {theirs.pk, typed.pk})

    def test_own_staff_all_access_projects(self):
        ada = person("Ada")
        open_ = project("Open")
        limited = project("Limited", all_access=False)
        mine = project("Mine", members=[ada], all_access=False)
        with transaction.atomic():
            locks.lock_access([ada])
            self.assertEqual(locks.taken(), {open_.pk, mine.pk})
        self.assertNotIn(limited.pk, {open_.pk, mine.pk})

    def test_becoming_own_staff(self):
        pia = person("Pia", organization="Example External Agency")
        open_ = project("Open")
        with transaction.atomic():
            locks.lock_access([pia], staff=True)
            self.assertEqual(locks.taken(), {open_.pk})

    @override_settings(CHECK_LOCK_ORDER=True)
    def test_projects_first_then_rows(self):
        """The rows after the locks; nothing out of order"""
        pia = person("Pia", organization="Example External Agency")
        project("Theirs", members=[pia])
        with transaction.atomic():
            locks.lock_access([pia])


class LockAccessGrowsTest(TransactionTestCase):
    def test_a_membership_added_meanwhile(self):
        """Added in a lower project before the locks were held: all of
        them rolled back and taken again with it, in order"""
        pia = person("Pia", organization="Example External Agency")
        lower = project("Lower")
        higher = project("Higher", members=[pia])
        real = locks.lock_projects
        calls = []

        def lock_projects(*projects):
            calls.append(set(projects))
            if len(calls) == 1:
                in_thread(
                    lambda: Membership.objects.create(project=lower, user=pia)
                ).join(10)
            return real(*projects)

        with (
            mock.patch.object(locks, "lock_projects", lock_projects),
            transaction.atomic(),
        ):
            locks.lock_access([pia])
            taken = locks.taken()
        self.assertEqual(calls, [{higher.pk}, {lower.pk, higher.pk}])
        self.assertEqual(taken, {lower.pk, higher.pk})

    def test_a_membership_being_added_waits(self):
        """Being added (its transaction not committed) when the people's
        rows are locked: the change waits for it, then sees it"""
        ada = person("Ada")
        pia = person("Pia", organization="Example External Agency")
        lower = project("Lower", members=[ada])
        higher = project("Higher", members=[pia])
        race = Race(
            lambda: project_ops.add_member(lower, pia, actor=ada),
            lambda: self.assertIn(lower.pk, _locked_access(pia)),
            then=lambda: time.sleep(0.3),
        )
        self.assertEqual(race.errors, {})
        self.assertTrue(higher.pk)


def _locked_access(user):
    locks.lock_access([user])
    return locks.taken()


class MovedMeanwhileDeadlockTest(TransactionTestCase):
    """The exception to the order (a project moved to meanwhile, locked
    after the old one) deadlocked with a copy: a list moved Two -> One
    after the request read it, moved to Three on the old instance, while
    a list of One is copied into Three (verification round 10). Refused
    now, the copy goes ahead."""

    def test_move_on_a_stale_instance_while_copying(self):
        from biwak.projects.models import Project

        ada = person("Ada")
        one = project("One", members=[ada])
        two = project("Two", members=[ada])
        three = project("Three", members=[ada])
        tent = ops.create_list(project=two, title="Tent", creator=ada)
        pegs = ops.create_list(project=one, title="Pegs", creator=ada)
        stale = Item.objects.get(pk=tent.pk)
        ops.move_to_project(Item.objects.get(pk=tent.pk), project=one, actor=ada)
        race = Race(
            lambda: ops.move_to_project(
                stale, project=Project.objects.get(pk=three.pk), actor=ada
            ),
            lambda: ops.copy_list(
                Item.objects.get(pk=pegs.pk),
                project=Project.objects.get(pk=three.pk),
                title="Pegs",
                actor=ada,
            ),
            pause="biwak.items.operations.lock_lists",
            # Refused before its pause, holding nothing: the copy goes on
            waits=False,
        )
        self.assertEqual(set(race.errors), {"first"}, race.errors)
        self.assertIsInstance(race.errors["first"], ops.MovedAway)
        self.assertEqual(Item.objects.get(pk=tent.pk).project_id, one.pk)
        self.assertTrue(Item.objects.filter(project=three, title="Pegs").exists())


@override_settings(LOCK_TIMEOUT=0.5)
class TimeoutTest(TransactionTestCase):
    """A web request waits at most ``LOCK_TIMEOUT`` for a lock, then it's
    "busy, try again" (503)"""

    def setUp(self):
        self.ada = person("Ada")
        self.p = project(members=[self.ada])
        todolist = ops.create_list(project=self.p, title="Chores", creator=self.ada)
        self.todo = ops.create_todo(todolist=todolist, title="Water", creator=self.ada)
        self.client.force_login(self.ada)

    def test_api(self):
        with Holder(self.p.pk):
            start = time.monotonic()
            response = self.client.put(
                f"/api/v1/items/{self.todo.pk}/subscription/",
                content_type="application/json",
            )
            took = time.monotonic() - start
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {
                "detail": "Somebody else is changing this right now. Please try"
                " again in a moment."
            },
        )
        self.assertLess(took, 5)

    def test_page(self):
        with Holder(self.p.pk):
            response = self.client.post(
                f"/items/{self.todo.pk}/subscription/", {"subscribe": "1"}
            )
        self.assertContains(
            response, "Somebody else is changing this right now.", status_code=503
        )

    def test_jobs_wait(self):
        """Outside requests: as long as it takes"""
        holder = Holder(self.p.pk)
        with holder:
            threading.Timer(1, holder.release.set).start()
            with transaction.atomic():
                locks.lock_projects(self.p)


LOGGER = "biwak.projects.locks"


class LockLogTest(TransactionTestCase):
    """What waited long, timed out, deadlocked or skipped goes to Sentry
    (error level) with who held the lock (decided 2026-11-29 by the user,
    specs/auditing.md "Errors and log lines")"""

    def setUp(self):
        self.ada = person("Ada")
        self.p = project(members=[self.ada])
        cache.clear()

    @override_settings(LOCK_TIMEOUT=0.5)
    def test_a_timeout(self):
        todolist = ops.create_list(project=self.p, title="Chores", creator=self.ada)
        self.client.force_login(self.ada)
        with Holder(self.p.pk), self.assertLogs(LOGGER, "ERROR") as logs:
            response = self.client.put(
                f"/api/v1/items/{todolist.pk}/subscription/",
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 503)
        (line,) = logs.output
        self.assertIn("Lock timeout", line)
        self.assertIn(f"PUT /api/v1/items/{todolist.pk}/subscription/", line)
        self.assertIn(f"wanting [{self.p.pk}]", line)
        self.assertIn(f"project {self.p.pk}: Fairy tasks, transaction running", line)
        self.assertIn("waited 0.", line)

    def test_a_deadlock(self):
        other = project("Other")
        low, high = sorted([self.p.pk, other.pk])
        both = threading.Barrier(2)
        errors = []

        def raw():
            # Out of order on purpose, around the helper
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(%s, %s)", [locks.NAMESPACE, high]
                    )
                    both.wait(5)
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(%s, %s)", [locks.NAMESPACE, low]
                    )
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                close_old_connections()
                connection.close()

        with self.assertLogs(LOGGER, "ERROR") as logs:
            thread = threading.Thread(target=raw)
            thread.start()
            try:
                with transaction.atomic():
                    locks.lock_projects(low)
                    both.wait(5)
                    locks.lock_projects(high)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            thread.join(10)
        self.assertEqual(len(errors), 1)
        self.assertIn("deadlock detected", str(errors[0]))
        self.assertTrue(any("Deadlock" in line for line in logs.output), logs.output)

    def test_a_slow_wait(self):
        holder = Holder(self.p.pk, name="user-1-Ada")
        with (
            mock.patch.multiple(locks, SLOW=0.2, SLOWER=10),
            holder,
            self.assertLogs(LOGGER, "WARNING") as logs,
        ):
            threading.Timer(0.5, holder.release.set).start()
            with transaction.atomic():
                locks.lock_projects(self.p)
        (line,) = logs.output
        self.assertTrue(line.startswith("WARNING:"), line)
        self.assertIn("Slow project lock", line)
        self.assertIn("user-1-Ada", line)

    def test_a_slower_wait_is_an_error(self):
        holder = Holder(self.p.pk)
        with (
            mock.patch.multiple(locks, SLOW=0.1, SLOWER=0.2),
            holder,
            self.assertLogs(LOGGER, "ERROR"),
        ):
            threading.Timer(0.5, holder.release.set).start()
            with transaction.atomic():
                locks.lock_projects(self.p)

    def test_no_log_when_free(self):
        with self.assertNoLogs(LOGGER), transaction.atomic():
            locks.lock_projects(self.p)

    def test_a_job_skipping_too_long(self):
        with Holder(self.p.pk):
            now = time.time()
            for later in (0, 300):
                with (
                    mock.patch.object(locks, "_now", return_value=now + later),
                    self.assertNoLogs(LOGGER),
                    transaction.atomic(),
                ):
                    self.assertFalse(locks.try_lock_projects(self.p, job="ask_due"))
            with (
                mock.patch.object(locks, "_now", return_value=now + 601),
                self.assertLogs(LOGGER, "ERROR") as logs,
                transaction.atomic(),
            ):
                self.assertFalse(locks.try_lock_projects(self.p, job="ask_due"))
            (line,) = logs.output
            self.assertIn(f"ask_due skipped project {self.p.pk} for 10 minutes", line)
            self.assertIn("Fairy tasks", line)
        with transaction.atomic():
            self.assertTrue(locks.try_lock_projects(self.p, job="ask_due"))
        self.assertIsNone(cache.get(f"biwak:lock-skipped:ask_due:{self.p.pk}"))

    def test_a_skip_long_after_the_last_one(self):
        """A stretch ends when the job didn't skip the project for
        ``SKIPPING_TOO_LONG``: a skip a day later isn't counted from the
        old start (found 2026-11-29, verification round 11)"""
        now = time.time()
        with Holder(self.p.pk):
            for later in (0, 86400):
                with (
                    mock.patch.object(locks, "_now", return_value=now + later),
                    self.assertNoLogs(LOGGER),
                    transaction.atomic(),
                ):
                    self.assertFalse(locks.try_lock_projects(self.p, job="ask_due"))


class CacheDownTest(TestCase):
    """Counting skips is only a log: the cache down, a job (or a live
    save) still gets or skips its lock (found 2026-11-29, verification
    round 11: ``try_lock_projects(job=)`` raised)"""

    def test_a_job_with_the_cache_down(self):
        ada = person("Ada")
        p = project("One", members=[ada])
        down = ConnectionError("down")
        with (
            mock.patch.object(cache, "get", side_effect=down),
            mock.patch.object(cache, "set", side_effect=down),
            mock.patch.object(cache, "delete", side_effect=down),
            self.assertLogs(LOGGER, "WARNING") as logs,
        ):
            with transaction.atomic():
                self.assertTrue(locks.try_lock_projects(p, job="ask_due"))
            with (
                transaction.atomic(),
                # Held by another transaction
                mock.patch.object(locks, "_take", return_value=False),
            ):
                self.assertFalse(locks.try_lock_projects(p, job="ask_due"))
        self.assertTrue(all(line.startswith("WARNING:") for line in logs.output))


class InviteWaitingTest(TestCase):
    """Inviting somebody waiting to be activated (an imported project's
    inactive member) activates them: their projects are locked with the
    invitation's, in id order, at the start (found 2026-11-29,
    verification round 11)"""

    def test_their_projects_first(self):
        ada = person("Ada")
        imported = project("Imported", all_access=False)
        other = project("Other", all_access=False)
        cleo = person("Cleo", client=True, is_active=False)
        Membership.objects.create(project=imported, user=cleo)
        self.assertLess(imported.pk, other.pk)
        project_ops.invite_people([other], [{"email": "Cleo@example.org"}], actor=ada)
        cleo.refresh_from_db()
        self.assertTrue(cleo.is_active)
        self.assertTrue(other.is_member(cleo))

    def test_started_waiting_meanwhile(self):
        """Somebody who started waiting to be activated after the locks
        were chosen (an import clearing their ``left_at``) is refused on
        their row, not activated without their projects' locks (found
        2026-12-03, the risks of verification round 14: a
        ``LockOrderError``)"""
        ada = person("Ada")
        imported = project("Imported", all_access=False)
        other = project("Other", all_access=False)
        cleo = person(
            "Cleo",
            client=True,
            is_active=False,
            left_at=datetime.date(2026, 11, 1),
            left_in_basecamp=True,
        )
        Membership.objects.create(project=imported, user=cleo)
        original = project_ops._invitee

        def invitee(*args, **kwargs):
            with locks.meanwhile():
                activation.clear_left([cleo])
            return original(*args, **kwargs)

        with (
            mock.patch.object(project_ops, "_invitee", invitee),
            self.assertRaises(project_ops.InvitationErrors) as refused,
        ):
            project_ops.invite_people(
                [other], [{"email": "cleo@example.org"}], actor=ada
            )
        self.assertEqual(
            refused.exception.errors,
            {0: str(locks.Busy())},
        )
        cleo.refresh_from_db()
        self.assertFalse(cleo.is_active)
        self.assertFalse(other.is_member(cleo))


@override_settings(CHECK_LOCK_ORDER=False)
class InviteWaitingDeadlockTest(TransactionTestCase):
    def test_with_a_move(self):
        """Activating paused, a move from their project into the
        invitation's waits for it, not for each other"""
        ada = person("Ada")
        imported = project("Imported", all_access=False, members=[ada])
        other = project("Other", all_access=False, members=[ada])
        cleo = person("Cleo", client=True, is_active=False)
        Membership.objects.create(project=imported, user=cleo)
        chores = ops.create_list(project=imported, title="Chores", creator=ada)
        race = Race(
            lambda: project_ops.invite_people(
                [other], [{"email": "cleo@example.org"}], actor=ada
            ),
            lambda: ops.move_to_project(chores, project=other, actor=ada),
            pause="biwak.organizations.activation.activate",
        )
        self.assertEqual(race.errors, {})
        self.assertTrue(other.is_member(cleo))
        self.assertEqual(Item.objects.get(pk=chores.pk).project, other)


class WithdrawDeadlockTest(TransactionTestCase):
    """Withdrawing an invitation takes the active admins' rows with the
    invitee's, in one statement, before deactivating them: else it
    deadlocks with a deactivation of the invitee (found 2026-12-03, the
    risks of verification round 14)"""

    def test_withdraw_while_deactivating(self):
        ada = person("Ada", is_admin=True)
        bob = person("Bob")
        cleo = person(
            "Cleo",
            client=True,
            created_by_invitation=True,
            invited_at=timezone.now(),
            invited_by=ada,
        )
        with mock.patch("biwak.projects.operations._referred_to", return_value=True):
            race = Race(
                lambda: project_ops.withdraw_invitation(cleo, actor=ada),
                lambda: activation.deactivate([cleo], actor=bob),
                pause="biwak.organizations.activation.deactivate",
            )
        self.assertEqual(race.errors, {})
        cleo.refresh_from_db()
        self.assertFalse(cleo.is_active)
