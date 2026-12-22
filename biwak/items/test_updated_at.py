"""``Item.updated_at``, what search sorts by and public pages show: the
last edit of the item's own title or text (decided 2026-12-22 by the user,
verification round 39)"""

import datetime as dt

from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from biwak.files import operations as file_ops
from biwak.items import operations as ops
from biwak.items.models import Item, MessageCategory
from biwak.richtext import checklists
from biwak.test_utils import person, project


class UpdatedAtTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.list, title="Tent", creator=self.ada, notes="- [ ] rope"
        )
        self.message = ops.create_message(
            project=self.project, title="Hello", creator=self.ada, content="Camp"
        )
        self.file = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="map.png"),
            creator=self.ada,
        )
        self.before = timezone.now() - dt.timedelta(days=3)
        Item.objects.update(updated_at=self.before)

    def moves(self, item, change):
        """Whether ``change(item)`` moves its ``updated_at``"""
        Item.objects.filter(pk=item.pk).update(updated_at=self.before)
        item = Item.objects.get(pk=item.pk)
        change(item)
        stored = Item.objects.get(pk=item.pk).updated_at
        self.assertEqual(item.updated_at, stored)
        return stored != self.before

    def test_the_text(self):
        for item, change in [
            (self.todo, lambda i: ops.update_todo(i, actor=self.ada, notes="New")),
            (
                self.message,
                lambda i: file_ops.update_message(i, actor=self.ada, content="New"),
            ),
            (
                self.file,
                lambda i: file_ops.update_upload(i, actor=self.ada, description="New"),
            ),
            (
                self.list,
                lambda i: ops.update_list(i, actor=self.ada, description="New"),
            ),
        ]:
            with self.subTest(kind=item.kind):
                self.assertTrue(self.moves(item, change))
                # The same text again changes nothing
                self.assertFalse(self.moves(item, change))

    def test_ticking_a_box(self):
        ops.tick(
            self.todo,
            actor=self.ada,
            index=0,
            version=checklists.text_hash("- [ ] rope"),
        )
        self.assertGreater(
            Item.objects.get(pk=self.todo.pk).updated_at,
            self.before,
        )

    def test_nothing_else(self):
        category = MessageCategory.objects.create(name="News", emoji="📣")
        today = timezone.localdate()
        for item, change in [
            (self.todo, lambda i: ops.add_comment(i, author=self.ada, content="Hi")),
            (self.todo, lambda i: ops.update_todo(i, actor=self.ada, due_on=today)),
            (
                self.todo,
                lambda i: ops.update_todo(i, actor=self.ada, assignees=[self.ada]),
            ),
            (self.todo, lambda i: ops.complete(i, actor=self.ada)),
            (
                self.message,
                lambda i: file_ops.update_message(i, actor=self.ada, category=category),
            ),
            (self.list, lambda i: ops.update_list(i, actor=self.ada, view="board")),
        ]:
            self.assertFalse(self.moves(item, change))
