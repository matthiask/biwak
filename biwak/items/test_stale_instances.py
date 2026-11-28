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
        stale = Item.objects.get(pk=self.a.pk)
        ops.trash(Item.objects.get(pk=self.a.pk), actor=self.ada)
        ops.move_item(stale, parent=self.b, actor=self.ada)
        self.a.refresh_from_db()
        self.assertEqual(self.a.status, Status.TRASHED)
        self.assertEqual(self.a.parent_id, self.b.pk)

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
        ops.update_todo(stale, actor=ada, title="Tarp")
        event = Event.objects.get(item=todo, action=Action.EDITED)
        self.assertEqual(event.project_id, second.pk)
