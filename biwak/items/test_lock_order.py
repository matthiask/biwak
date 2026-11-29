"""One lock order for lists and to-dos (found 2026-11-29, verification):
the lists' items, then their ``TodoList`` rows, then ``Todo`` rows; moves
lock the root they leave too (specs/todos.md, specs/access.md)"""

import datetime as dt
import pkgutil
import threading
import time
from contextlib import ExitStack
from unittest.mock import patch

from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase

from biwak.items import operations as ops, visibility
from biwak.items.models import Item
from biwak.test_utils import person, project


class Race:
    """``first()`` runs in a transaction up to where it's paused (the end,
    or the first call of ``pause``, a dotted name patched), then
    ``second()`` starts in another one and gets blocked, then the first
    goes on (with ``then()``); the exceptions in ``errors``"""

    def __init__(self, first, second, *, then=None, pause=None):
        self.errors = {}
        locked, go = threading.Event(), threading.Event()

        def wait():
            locked.set()
            go.wait(10)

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
                with transaction.atomic():
                    second()
            except Exception as exc:  # noqa: BLE001
                self.errors["second"] = exc
            finally:
                close_old_connections()
                connection.close()

        with ExitStack() as stack:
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
            time.sleep(0.3)  # the second one blocked
            go.set()
            a.join(20)
            b.join(20)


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
