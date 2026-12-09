"""A mention leaving code (or its escape) by an edit that doesn't type it
isn't new: not told, as references to files in code (decided 2026-12-09
by the user, verification round 23; files.md, ``references.all_keys()``)"""

from django.test import TestCase

from biwak.activity.models import Event, Mention
from biwak.items import operations as ops
from biwak.test_utils import person, project


class OutOfCodeTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo")
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.bob_syntax = f"[@Bob](person:{self.bob.pk})"

    def edits(self):
        mention = self.bob_syntax
        return [
            (f"Ask `{mention}`", f"Ask {mention}"),
            (f"```\nls\n\n{mention}", f"```\nls\n```\n\n{mention}"),
            (f"Ask \\{mention}", f"Ask {mention}"),
        ]

    def test_notes(self):
        for before, after in self.edits():
            with self.subTest(before):
                todo = ops.create_todo(
                    todolist=self.list, title="Tent", notes=before, creator=self.ada
                )
                self.assertFalse(Mention.objects.filter(item=todo).exists())
                ops.update_todo(todo, actor=self.cleo, notes=after)
                self.assertFalse(Mention.objects.filter(item=todo).exists())
                edited = Event.objects.filter(item=todo).latest("pk")
                self.assertNotIn("mentioned", edited.data)

    def test_a_comment(self):
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        for before, after in self.edits():
            with self.subTest(before):
                comment = ops.add_comment(todo, author=self.cleo, content=before)
                ops.edit_comment(comment, actor=self.cleo, content=after)
                self.assertFalse(Mention.objects.filter(user=self.bob).exists())

    def test_typed_anew_is_new(self):
        # Gone from the text, then typed: a mention
        todo = ops.create_todo(
            todolist=self.list,
            title="Tent",
            notes=f"Ask `{self.bob_syntax}`",
            creator=self.ada,
        )
        ops.update_todo(todo, actor=self.cleo, notes="Ask")
        ops.update_todo(todo, actor=self.cleo, notes=f"Ask {self.bob_syntax}")
        self.assertTrue(Mention.objects.filter(item=todo, user=self.bob).exists())

    def test_typed_next_to_one_in_code_is_new(self):
        # The syntax in code already, a mention typed outside it: told
        # (decided 2026-12-09 by the user, verification round 23)
        for before, after in [
            (
                f"Ask `{self.bob_syntax}`",
                f"Ask `{self.bob_syntax}` or {self.bob_syntax}",
            ),
            (f"Ask \\{self.bob_syntax}", f"Ask \\{self.bob_syntax} {self.bob_syntax}"),
        ]:
            with self.subTest(before):
                todo = ops.create_todo(
                    todolist=self.list, title="Tent", notes=before, creator=self.ada
                )
                ops.update_todo(todo, actor=self.cleo, notes=after)
                self.assertTrue(
                    Mention.objects.filter(item=todo, user=self.bob).exists()
                )
                edited = Event.objects.filter(item=todo).latest("pk")
                self.assertEqual(edited.data.get("mentioned"), [self.bob.pk])
