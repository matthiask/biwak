"""One lock per project (specs/access.md, "One lock per project"):
transaction-scoped advisory locks, and the order check of the tests"""

import threading
from unittest import mock

from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects import locks
from biwak.test_utils import person, project


def free_elsewhere(pk):
    """Whether another connection gets the project's lock now (without
    waiting)"""
    result = {}

    def run():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_xact_lock(%s, %s)", [locks.NAMESPACE, pk]
                )
                result["free"] = cursor.fetchone()[0]
        finally:
            close_old_connections()
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)
    return result["free"]


class TransactionScopedTest(TransactionTestCase):
    """Held until the commit or rollback, released by PostgreSQL: nothing
    session-scoped, so it works behind PgBouncer in transaction mode"""

    def test_held_until_the_commit(self):
        with transaction.atomic():
            locks.lock_projects(41)
            self.assertFalse(free_elsewhere(41))
            self.assertTrue(free_elsewhere(42))
            self.assertEqual(locks.held(), {41})
        self.assertTrue(free_elsewhere(41))
        with transaction.atomic():
            self.assertEqual(locks.held(), set())

    def test_released_on_the_rollback(self):
        with self.assertRaises(ZeroDivisionError), transaction.atomic():
            locks.lock_projects(41)
            1 / 0  # noqa: B018
        self.assertTrue(free_elsewhere(41))

    def test_released_with_a_savepoint_rolled_back(self):
        """As PostgreSQL does: taken again afterwards"""
        with transaction.atomic():
            locks.lock_projects(40)
            with self.assertRaises(ZeroDivisionError), transaction.atomic():
                locks.lock_projects(41)
                1 / 0  # noqa: B018
            self.assertTrue(free_elsewhere(41))
            self.assertFalse(free_elsewhere(40))
            self.assertEqual(locks.held(), {40})
            locks.lock_projects(41)
            self.assertFalse(free_elsewhere(41))

    def test_a_second_transaction_waits(self):
        order = []
        locked = threading.Event()

        def second():
            try:
                locked.wait(10)
                with transaction.atomic():
                    locks.lock_projects(41)
                    order.append("second")
            finally:
                close_old_connections()
                connection.close()

        thread = threading.Thread(target=second)
        thread.start()
        with transaction.atomic():
            locks.lock_projects(41)
            locked.set()
            thread.join(0.5)
            order.append("first")
        thread.join(10)
        self.assertEqual(order, ["first", "second"])

    def test_trying_doesnt_wait(self):
        """Jobs skip what another transaction holds"""
        got = {}
        locked, done = threading.Event(), threading.Event()

        def other():
            try:
                with transaction.atomic():
                    locks.lock_projects(41)
                    locked.set()
                    done.wait(10)
            finally:
                close_old_connections()
                connection.close()

        thread = threading.Thread(target=other)
        thread.start()
        locked.wait(10)
        with transaction.atomic():
            got["held"] = locks.try_lock_projects(41)
        with transaction.atomic():
            got["free"] = locks.try_lock_projects(42)
            got["again"] = locks.try_lock_projects(42)
        done.set()
        thread.join(10)
        with transaction.atomic():
            got["after"] = locks.try_lock_projects(41)
        self.assertEqual(
            got, {"held": False, "free": True, "again": True, "after": True}
        )

    def test_outside_a_transaction_nothing(self):
        locks.lock_projects(41)
        self.assertTrue(free_elsewhere(41))


class TakenOnceTest(TestCase):
    def test_held_already_no_query(self):
        with transaction.atomic():
            with self.assertNumQueries(1):
                locks.lock_projects(3, 1, 2)
            with self.assertNumQueries(0):
                locks.lock_projects(2)
                locks.lock_projects(1, 3)


@override_settings(CHECK_LOCK_ORDER=True)
class OrderCheckTest(TestCase):
    """A project lock after a row lock or a write, or after a higher
    project's lock, is a programming error: deadlocks waiting to happen"""

    def setUp(self):
        self.ada = person("Ada")
        self.first = project(members=[self.ada])
        self.second = project(members=[self.ada])

    def test_in_id_order(self):
        with transaction.atomic():
            locks.lock_projects(self.first)
            locks.lock_projects(self.second)
            locks.lock_projects(self.first)  # held already

    def test_out_of_order(self):
        with (
            self.assertRaisesRegex(locks.LockOrderError, "in id order"),
            transaction.atomic(),
        ):
            locks.lock_projects(self.second)
            locks.lock_projects(self.first)

    def test_after_a_row_lock(self):
        with (
            self.assertRaisesRegex(locks.LockOrderError, "after a row lock"),
            transaction.atomic(),
        ):
            list(Item.objects.select_for_update().filter(project=self.first))
            locks.lock_projects(self.first)

    def test_after_a_write(self):
        with (
            self.assertRaisesRegex(locks.LockOrderError, "after a row lock"),
            transaction.atomic(),
        ):
            self.first.description = "Moved"
            self.first.save(update_fields=["description"])
            locks.lock_projects(self.first)

    def test_an_operation_writing_before_its_lock(self):
        """``record()`` takes the lock when the operation didn't"""
        todolist = ops.create_list(project=self.first, title="Chores", creator=self.ada)
        with (
            self.assertRaisesRegex(locks.LockOrderError, "after a row lock"),
            transaction.atomic(),
        ):
            Item.objects.filter(pk=todolist.pk).update(title="Renamed")
            ops.record(
                actor=self.ada, action="edited", project=self.first, item=todolist
            )

    def test_each_operation_on_its_own(self):
        """In a test the operations are savepoints of one transaction: the
        check looks at each one"""
        with transaction.atomic():
            locks.lock_projects(self.second)
        with transaction.atomic():
            locks.lock_projects(self.first)

    def test_moved_meanwhile(self):
        """An item the request read in another project than it's in under
        the lock is refused, instead of a second project locked out of
        order (decided 2026-11-29 by the user, verification round 10)"""
        todolist = ops.create_list(
            project=self.second, title="Chores", creator=self.ada
        )
        stale = Item.objects.get(pk=todolist.pk)
        Item.objects.filter(pk=todolist.pk).update(project=self.first)
        with self.assertRaises(ops.MovedAway), transaction.atomic():
            locks.lock_projects_of(stale)

    def test_an_id_moved_meanwhile_to_a_higher_project(self):
        """By id: the project read, locked and read again; the new one
        locked too, in order"""
        todolist = ops.create_list(project=self.first, title="Chores", creator=self.ada)
        real = locks._read_projects
        calls = []

        def moving(pks):
            if not calls:
                calls.append(1)
                found = real(pks)
                # Another request moves it before the lock
                with locks.meanwhile():
                    Item.objects.filter(pk=todolist.pk).update(project=self.second)
                return found
            return real(pks)

        with mock.patch.object(locks, "_read_projects", moving), transaction.atomic():
            found = locks.lock_projects_of(todolist.pk)
            self.assertEqual(found, {todolist.pk: self.second.pk})
            self.assertEqual(locks.taken(), {self.first.pk, self.second.pk})

    def test_an_id_after_a_higher_lock_is_checked(self):
        """Ids are checked like any other lock (round 10: an id's project
        locked after a higher one wasn't)"""
        todolist = ops.create_list(project=self.first, title="Chores", creator=self.ada)
        with (
            self.assertRaisesRegex(locks.LockOrderError, "in id order"),
            transaction.atomic(),
        ):
            locks.lock_projects(self.second)
            locks.lock_projects_of(todolist.pk)

    def test_a_new_project(self):
        """Its lock after writing it: nobody knows it yet"""
        with transaction.atomic():
            locks.lock_projects(self.first)
            created = project(members=[self.ada])
            locks.lock_created(created)
            ops.create_list(project=created, title="Chores", creator=self.ada)


# A namespace of these tests' own for ``lock_values()``
VALUES = int.from_bytes(b"bwkx")
OTHER_VALUES = int.from_bytes(b"bwky")


class ValuesWaitingTest(TransactionTestCase):
    def test_a_request_waits_at_most_its_lock_timeout(self):
        """A value's lock is the transaction's first: no ``lock_timeout``
        was set, a request waited as long as the holder ran (found
        2026-12-04, verification round 17). Now ``Busy``, a 503."""
        held, release = threading.Event(), threading.Event()

        def holder():
            try:
                with transaction.atomic():
                    locks.lock_values(VALUES, ["Acme"])
                    held.set()
                    release.wait(10)
            finally:
                close_old_connections()
                connection.close()

        thread = threading.Thread(target=holder)
        thread.start()
        held.wait(10)
        try:
            with (
                self.assertRaises(locks.Busy),
                locks.waiting_at_most(0.3),
                transaction.atomic(),
            ):
                locks.lock_values(VALUES, ["ACME"])
        finally:
            release.set()
            thread.join(10)
        with transaction.atomic():
            # Free again, and jobs wait as long as it takes
            locks.lock_values(VALUES, ["acme"])


@override_settings(CHECK_LOCK_ORDER=True)
class ValuesOrderCheckTest(TestCase):
    """Values' locks are taken first in the operation, before any project
    lock, row lock or write, and across namespaces in their order"""

    def setUp(self):
        self.ada = person("Ada")
        self.first = project(members=[self.ada])

    def test_first(self):
        with transaction.atomic():
            locks.lock_values(VALUES, ["Acme"])
            locks.lock_values(OTHER_VALUES, ["Acme"])
            locks.lock_projects(self.first)
            # Held already: nothing taken, nothing checked
            locks.lock_values(VALUES, ["acme"])

    def test_after_a_project_lock(self):
        with (
            self.assertRaisesRegex(locks.LockOrderError, "after a project lock"),
            transaction.atomic(),
        ):
            locks.lock_projects(self.first)
            locks.lock_values(VALUES, ["Acme"])

    def test_after_a_write(self):
        with (
            self.assertRaisesRegex(locks.LockOrderError, "after a row lock"),
            transaction.atomic(),
        ):
            self.first.description = "Moved"
            self.first.save(update_fields=["description"])
            locks.lock_values(VALUES, ["Acme"])

    def test_namespaces_out_of_order(self):
        with (
            self.assertRaisesRegex(locks.LockOrderError, "in key order"),
            transaction.atomic(),
        ):
            locks.lock_values(OTHER_VALUES, ["Acme"])
            locks.lock_values(VALUES, ["Acme"])
