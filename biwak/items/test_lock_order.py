"""One lock order for lists and to-dos (found 2026-11-29, verification):
the lists' items, then their ``TodoList`` rows, then ``Todo`` rows; moves
lock the root they leave too (specs/todos.md, specs/access.md)"""

import datetime as dt
import pkgutil
import threading
import time
from contextlib import ExitStack
from unittest.mock import patch

from django.db import OperationalError, close_old_connections, connection, transaction
from django.test import TransactionTestCase

from biwak.items import operations as ops, visibility
from biwak.items.models import Item
from biwak.projects import locks
from biwak.projects.locks import LOCK_NOT_AVAILABLE, is_busy
from biwak.test_utils import person, project


class Race:
    """``first()`` runs in a transaction up to where it's paused (the end,
    or the first call of ``pause``, a dotted name patched), then
    ``second()`` starts in another one and gets blocked, then the first
    goes on (with ``then()``); the exceptions in ``errors``.

    The first goes on once the second's connection waits for a lock
    (``pg_blocking_pids()``) or the second has finished, not after a fixed
    pause: under load the second sometimes started only after the first
    had committed (the risks of verification round 23).

    ``waited``: the second waited for a lock the first held; ``refused``:
    it was refused one (``NOWAIT``, ``lock_timeout``, a try-lock held,
    ``Busy``). Unless ``waits`` is false (a race meant to show that the
    second doesn't wait, or one whose second skips what's held), a race
    in which the second did neither fails: it simply finished first, and
    showed nothing about the lock (found 2026-12-10, verification round
    24: tests asserting only no errors passed that way)."""

    def __init__(self, first, second, *, then=None, pause=None, waits=True):
        self.errors = {}
        self.waited = False
        self.refused = False
        locked, go = threading.Event(), threading.Event()
        pids = []

        def wait():
            locked.set()
            go.wait(30)

        def one():
            try:
                with transaction.atomic():
                    first()
                    wait()
                    if then:
                        then()
            except Exception as exc:  # noqa: BLE001
                self.errors["first"] = exc
            finally:
                locked.set()
                close_old_connections()
                connection.close()

        def two():
            try:
                locked.wait(10)
                with connection.execute_wrapper(self._refusing), transaction.atomic():
                    pids.append(_backend_pid())
                    second()
            except Exception as exc:  # noqa: BLE001
                self.errors["second"] = exc
                if is_busy(exc):
                    self.refused = True
            finally:
                close_old_connections()
                connection.close()

        with ExitStack() as stack:
            trying = locks._try

            def tried(*args, **kwargs):
                got = trying(*args, **kwargs)
                if threading.current_thread() is b and not got:
                    self.refused = True
                return got

            stack.enter_context(patch.object(locks, "_try", tried))
            if pause:
                original = pkgutil.resolve_name(pause)

                def paused(*args, **kwargs):
                    if threading.current_thread() is a and not locked.is_set():
                        wait()
                    return original(*args, **kwargs)

                stack.enter_context(patch(pause, paused))
            a, b = threading.Thread(target=one), threading.Thread(target=two)
            a.start()
            b.start()
            locked.wait(10)
            self.waited = _blocked_or_done(b, pids)
            go.set()
            a.join(20)
            b.join(20)
        if waits:
            self._check()

    def _refusing(self, execute, sql, params, many, context):
        """Notes a lock refused to the second (``NOWAIT``, ``lock_timeout``),
        also when the operation catches it"""
        try:
            return execute(sql, params, many, context)
        except OperationalError as exc:
            if getattr(exc.__cause__, "sqlstate", None) == LOCK_NOT_AVAILABLE:
                self.refused = True
            raise

    def _check(self):
        if not (self.waited or self.refused):
            raise AssertionError(
                "The second neither waited for a lock nor was refused one:"
                f" it finished first (errors: {self.errors!r})"
            )


def _backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def _blocked_or_done(thread, pids, timeout=10):
    """Until ``thread`` has finished or its connection (its pid in
    ``pids`` once connected) waits for a lock; returns whether it waited"""
    deadline = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < deadline:
        if pids:
            with connection.cursor() as cursor:
                cursor.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", pids)
                if cursor.fetchone()[0]:
                    return True
        time.sleep(0.01)
    return False


# Completing pauses after its locks, recording the event
COMPLETED = "biwak.items.operations.record"


class LockOrderTest(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Chores", creator=self.ada
        )
        self.column = ops.create_group(todolist=self.list.todolist, title="Doing")

    def todo(self, title="Water", **kwargs):
        return ops.create_todo(
            todolist=self.list, title=title, creator=self.ada, **kwargs
        )

    def fresh(self, item):
        return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})

    def test_completing_a_repeating_one_while_dragging_it_to_a_column(self):
        item = self.todo(due_on=dt.date(2026, 11, 20), recurrence="FREQ=DAILY")
        race = Race(
            lambda: ops.complete(self.fresh(item), actor=self.ada),
            lambda: ops.move_todos(
                [self.fresh(item)],
                todolist=self.fresh(self.list),
                group=self.column,
                actor=self.ada,
            ),
            pause=COMPLETED,
        )
        self.assertNoErrors(race)

    def test_completing_a_repeating_one_while_its_group_is_deleted(self):
        item = self.todo(
            due_on=dt.date(2026, 11, 20), recurrence="FREQ=DAILY", group=self.column
        )
        race = Race(
            lambda: ops.complete(self.fresh(item), actor=self.ada),
            lambda: ops.delete_group(self.column),
            pause=COMPLETED,
        )
        self.assertNoErrors(race)

    def test_adding_from_text_while_a_to_do_is_created(self):
        race = Race(
            lambda: visibility.locked_root(self.list),
            lambda: self.todo("Two"),
            then=lambda: ops.add_from_text(
                self.fresh(self.list), "- One\n", actor=self.ada
            ),
        )
        self.assertNoErrors(race)

    def test_a_switch_of_the_list_a_to_do_just_left(self):
        """Moved from an internal list into another internal one while the
        first is made visible: it stays internal"""
        item = self.todo()
        other = ops.create_list(project=self.project, title="Other", creator=self.ada)
        race = Race(
            lambda: ops.move_todos(
                [self.fresh(item)], todolist=self.fresh(other), actor=self.ada
            ),
            lambda: ops.set_visibility(
                self.fresh(self.list), visible=True, actor=self.ada
            ),
        )
        self.assertNoErrors(race)
        item.refresh_from_db()
        self.assertEqual(item.parent_id, other.pk)
        self.assertFalse(item.is_client_visible)

    def test_a_switch_of_the_folder_a_doc_just_left(self):
        first = ops.create_folder(project=self.project, title="A", creator=self.ada)
        second = ops.create_folder(project=self.project, title="B", creator=self.ada)
        doc = ops.create_doc(
            project=self.project, title="Notes", creator=self.ada, parent=first
        )
        race = Race(
            lambda: ops.move_item(
                Item.objects.get(pk=doc.pk),
                parent=Item.objects.get(pk=second.pk),
                actor=self.ada,
            ),
            lambda: ops.set_visibility(
                Item.objects.get(pk=first.pk), visible=True, actor=self.ada
            ),
        )
        self.assertNoErrors(race)
        doc.refresh_from_db()
        self.assertEqual(doc.parent_id, second.pk)
        self.assertFalse(doc.is_client_visible)

    def test_a_switch_of_the_folder_a_doc_just_left_for_the_top_level(self):
        first = ops.create_folder(project=self.project, title="A", creator=self.ada)
        doc = ops.create_doc(
            project=self.project, title="Notes", creator=self.ada, parent=first
        )
        race = Race(
            lambda: ops.move_item(
                Item.objects.get(pk=doc.pk), parent=None, actor=self.ada
            ),
            lambda: ops.set_visibility(
                Item.objects.get(pk=first.pk), visible=True, actor=self.ada
            ),
        )
        self.assertNoErrors(race)
        doc.refresh_from_db()
        self.assertIsNone(doc.parent_id)
        self.assertFalse(doc.is_client_visible)


# A doc's save pauses with its ``Doc`` row locked, before its item's
SAVING = "biwak.files.operations._store"


class DocLockOrderTest(TransactionTestCase):
    """Docs: the ``Doc`` row, then the items' (found 2026-11-29,
    verification round 6: moves locked the roots' items first, then saved
    the typing, deadlocking with a doc's save)"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.folder = ops.create_folder(
            project=self.project, title="Plans", creator=self.ada
        )

    def typed(self, doc, text="Typed"):
        from biwak.collab import live, ytext

        live.prepare(doc.pk)
        live.append(doc.pk, ytext.edit(live.load(doc.pk), text), self.ada)

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})

    def test_moving_a_top_level_doc_while_its_typing_is_saved(self):
        from biwak.files import operations as files_ops

        doc = ops.create_doc(project=self.project, title="Notes", creator=self.ada)
        self.typed(doc)
        race = Race(
            lambda: files_ops.save_live(doc.pk),
            lambda: ops.move_item(
                Item.objects.get(pk=doc.pk),
                parent=Item.objects.get(pk=self.folder.pk),
                actor=self.ada,
            ),
            pause=SAVING,
        )
        self.assertNoErrors(race)
        doc.refresh_from_db()
        self.assertEqual(doc.parent_id, self.folder.pk)
        self.assertIn("Typed", doc.doc.content)

    def test_switching_a_folder_while_it_moves_with_typing_inside(self):
        other = ops.create_folder(project=self.project, title="Old", creator=self.ada)
        doc = ops.create_doc(
            project=self.project, title="Notes", creator=self.ada, parent=self.folder
        )
        self.typed(doc)
        race = Race(
            lambda: ops.set_visibility(
                Item.objects.get(pk=self.folder.pk), visible=True, actor=self.ada
            ),
            lambda: ops.move_item(
                Item.objects.get(pk=self.folder.pk),
                parent=Item.objects.get(pk=other.pk),
                actor=self.ada,
            ),
            pause=SAVING,
        )
        self.assertNoErrors(race)
        doc.refresh_from_db()
        self.assertFalse(doc.is_client_visible)

    def test_deleting_a_draft_while_its_typing_is_saved(self):
        from biwak.files import operations as files_ops

        draft = ops.create_draft(project=self.project, creator=self.ada)
        Item.objects.filter(pk=draft.pk).update(
            created_at=dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
        )
        self.typed(draft, "# Notes")
        race = Race(
            lambda: files_ops.save_live(draft.pk),
            ops.delete_drafts,
            pause=SAVING,
        )
        self.assertNoErrors(race)
        # Published by the save, it stays
        self.assertTrue(Item.objects.filter(pk=draft.pk, is_draft=False).exists())


class RaceTest(TransactionTestCase):
    """The helper waits until the second transaction really waits for a
    lock (or has finished), not a fixed time: slow to start under load,
    the second one came after the first had committed
    (``ResettingEachOtherTest`` gave ``[200, 401]`` once, the risks of
    verification round 23)"""

    def setUp(self):
        self.ada = person("Ada")

    def slow_second(self, take):
        def second():
            time.sleep(0.5)  # a machine under load
            self.order.append("asking")
            take()

        return second

    def test_waits_for_the_second_to_block(self):
        self.order = []
        race = Race(
            lambda: type(self.ada).objects.select_for_update().get(pk=self.ada.pk),
            self.slow_second(
                lambda: type(self.ada).objects.select_for_update().get(pk=self.ada.pk)
            ),
            then=lambda: self.order.append("going on"),
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(self.order, ["asking", "going on"])

    def test_waits_for_the_second_not_waiting(self):
        """``NOWAIT`` (busy): finished, the first goes on"""
        self.order = []
        race = Race(
            lambda: type(self.ada).objects.select_for_update().get(pk=self.ada.pk),
            self.slow_second(
                lambda: (
                    type(self.ada)
                    .objects.select_for_update(nowait=True)
                    .get(pk=self.ada.pk)
                )
            ),
            then=lambda: self.order.append("going on"),
        )
        self.assertIn("could not obtain lock", str(race.errors["second"]))
        self.assertEqual(self.order, ["asking", "going on"])

    def test_a_second_not_waiting_fails(self):
        """It finished first: the race shows nothing about the lock (found
        2026-12-10, verification round 24)"""
        user = type(self.ada)
        with self.assertRaisesRegex(AssertionError, "neither waited"):
            Race(
                lambda: user.objects.select_for_update().get(pk=self.ada.pk),
                lambda: user.objects.get(pk=self.ada.pk),
            )
        race = Race(
            lambda: user.objects.select_for_update().get(pk=self.ada.pk),
            lambda: user.objects.get(pk=self.ada.pk),
            waits=False,
        )
        self.assertEqual((race.waited, race.refused), (False, False))

    def test_waited_and_refused(self):
        user = type(self.ada)
        race = Race(
            lambda: user.objects.select_for_update().get(pk=self.ada.pk),
            lambda: user.objects.select_for_update().get(pk=self.ada.pk),
        )
        self.assertEqual((race.waited, race.refused), (True, False))
        race = Race(
            lambda: user.objects.select_for_update().get(pk=self.ada.pk),
            lambda: user.objects.select_for_update(nowait=True).get(pk=self.ada.pk),
        )
        self.assertEqual((race.waited, race.refused), (False, True))

    def test_a_try_lock_held_is_refused(self):
        """``pg_try_advisory_xact_lock()`` false, without an error (the
        jobs skipping what's held)"""
        project_ = project(members=[self.ada])
        race = Race(
            lambda: locks.lock_projects(project_.pk),
            lambda: locks.try_lock_projects(project_.pk),
        )
        self.assertEqual((race.waited, race.refused), (False, True))
        self.assertEqual(race.errors, {})
