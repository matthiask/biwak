"""Operations given an instance read before somebody else's change (found
2026-11-28, verification): they change only what they change and take the
rest from the database"""

from django.test import TestCase

from biwak.activity.models import Action, Event
from biwak.files import operations as files_ops
from biwak.items import operations as ops
from biwak.items.models import Item, Status
from biwak.test_utils import person, project


class StaleMoveTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.a = ops.create_folder(project=self.project, title="A", creator=self.ada)
        self.b = ops.create_folder(project=self.project, title="B", creator=self.ada)

    def test_moving_keeps_a_trashing(self):
        """Refused since verification round 7 (2026-11-29): moved out of
        a folder trashed with it, it didn't come back with the folder"""
        stale = Item.objects.get(pk=self.a.pk)
        ops.trash(Item.objects.get(pk=self.a.pk), actor=self.ada)
        with self.assertRaises(ops.Gone):
            ops.move_item(stale, parent=self.b, actor=self.ada)
        self.a.refresh_from_db()
        self.assertEqual(self.a.status, Status.TRASHED)
        self.assertIsNone(self.a.parent_id)

    def test_moving_keeps_a_title(self):
        stale = Item.objects.get(pk=self.a.pk)
        files_ops.update_folder(
            Item.objects.get(pk=self.a.pk), title="Plans", actor=self.ada
        )
        ops.move_item(stale, parent=self.b, actor=self.ada)
        self.a.refresh_from_db()
        self.assertEqual(self.a.title, "Plans")


class StaleProjectTest(TestCase):
    def test_an_edit_after_a_move_to_another_project(self):
        ada = person("Ada")
        first = project("First", members=[ada])
        second = project("Second", members=[ada])
        here = ops.create_list(project=first, title="Here", creator=ada)
        there = ops.create_list(project=second, title="There", creator=ada)
        todo = ops.create_todo(todolist=here, title="Tent", creator=ada)
        stale = Item.objects.get(pk=todo.pk)
        ops.move_todos_to([Item.objects.get(pk=todo.pk)], todolist=there, actor=ada)
        # Refused (decided 2026-11-29 by the user, verification round 10:
        # edited where it is before)
        with self.assertRaises(ops.MovedAway):
            ops.update_todo(stale, actor=ada, title="Tarp")
        self.assertFalse(Event.objects.filter(item=todo, action=Action.EDITED))


class StaleListTest(TestCase):
    """A list trashed while a request adds to it (found 2026-11-29,
    verification): checked on the locked row, nothing is added"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.other = ops.create_list(
            project=self.project, title="Other", creator=self.ada
        )
        self.stale = Item.objects.get(pk=self.list.pk)
        ops.trash(Item.objects.get(pk=self.list.pk), actor=self.ada)

    def test_creating_a_to_do(self):
        with self.assertRaises(ValueError):
            ops.create_todo(todolist=self.stale, title="Pegs", creator=self.ada)
        self.assertFalse(Item.objects.filter(parent=self.list).exists())

    def test_adding_from_text(self):
        # Gone, a 410 in the API (decided 2026-11-29, verification round 9)
        with self.assertRaises(ops.Gone):
            ops.add_from_text(self.stale, "- [ ] Pegs\n- [ ] Poles", actor=self.ada)
        self.assertFalse(Item.objects.filter(parent=self.list).exists())

    def test_moving_a_to_do_into_it(self):
        todo = ops.create_todo(todolist=self.other, title="Pegs", creator=self.ada)
        with self.assertRaises(ValueError):
            ops.move_todos(
                [Item.objects.select_related("todo").get(pk=todo.pk)],
                todolist=self.stale,
                actor=self.ada,
            )
        todo.refresh_from_db()
        self.assertEqual(todo.parent_id, self.other.pk)
