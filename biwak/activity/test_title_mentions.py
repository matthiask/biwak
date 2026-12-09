"""Titles are plain text for mentions: read separately from the notes, not
as Markdown (decided 2026-12-09 by the user, verification round 23: a
title starting with a fence made the notes code, nobody was told; a title
from "Add from text" with backticks or a URL showed the syntax raw)"""

from django.test import TestCase

from biwak.activity import mentions
from biwak.activity.models import Event, Mention
from biwak.items import operations as ops
from biwak.items.models import Item, Kind
from biwak.templatetags.biwak import item_title
from biwak.test_utils import person, project


class TitleMentionsTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo")
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.bob_syntax = f"[@Bob](person:{self.bob.pk})"

    def told(self, item, user):
        return Mention.objects.filter(item=item, user=user).exists()

    def test_a_fence_in_the_title_leaves_the_notes_alone(self):
        for fence in ["```", "~~~"]:
            with self.subTest(fence):
                todo = ops.create_todo(
                    todolist=self.list,
                    title=f"{fence} Fix the build",
                    notes=f"Ask {self.bob_syntax}",
                    creator=self.ada,
                )
                self.assertTrue(self.told(todo, self.bob))

    def test_renaming_tells_nobody_again(self):
        todo = ops.create_todo(
            todolist=self.list,
            title="``` Fix the build",
            notes=f"Ask {self.bob_syntax}",
            creator=self.ada,
        )
        ops.update_todo(todo, actor=self.cleo, title="Fix the build")
        renamed = Event.objects.filter(item=todo).latest("pk")
        self.assertEqual(renamed.actor, self.cleo)
        self.assertNotIn("mentioned", renamed.data)

    def test_a_messages_title(self):
        message = ops.create_message(
            project=self.project,
            title="~~~ Notes",
            content=f"Ask {self.bob_syntax}",
            creator=self.ada,
        )
        self.assertTrue(self.told(message, self.bob))

    def test_markup_in_a_title_is_text(self):
        for title in [
            f"`x {self.bob_syntax} y`",
            f"https://example.org/x{self.bob_syntax}",
            f"![{self.bob_syntax}](https://example.org/a.png)",
        ]:
            with self.subTest(title):
                todo = ops.create_todo(
                    todolist=self.list, title=title, creator=self.ada
                )
                self.assertTrue(self.told(todo, self.bob))
                self.assertNotIn("person:", item_title(todo))
                self.assertIn("@Bob", item_title(todo))

    def test_escaped_stays_text(self):
        title = f"\\{self.bob_syntax}"
        self.assertEqual(mentions.title(title), title)
        todo = ops.create_todo(todolist=self.list, title=title, creator=self.ada)
        self.assertFalse(self.told(todo, self.bob))

    def test_added_from_text(self):
        # Verification round 23: escaped backticks around a mention made a
        # code span in the title, a URL before it a link
        for line in [
            f"\\`x {self.bob_syntax} y\\`",
            f"See https://example.org/x{self.bob_syntax}",
        ]:
            with self.subTest(line):
                Mention.objects.all().delete()
                ops.add_from_text(self.list, f"- {line}\n", actor=self.ada)
                todo = Item.objects.filter(parent=self.list, kind=Kind.TODO).latest(
                    "pk"
                )
                self.assertIn(self.bob_syntax, todo.title)
                self.assertTrue(self.told(todo, self.bob))
                self.assertNotIn("person:", item_title(todo))
