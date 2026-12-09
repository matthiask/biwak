"""Mention labels new in a save lose their backticks and backslashes,
through every entry point (decided 2026-12-08 by the user, verification
round 20: hand-typed labels were stored as written, a backtick made code of
the rest of the paragraph); a label ending in a backslash is text, as the
pages render it"""

from django.test import TestCase
from django.urls import reverse

from biwak.accounts.models import APIToken
from biwak.activity import mentions
from biwak.activity.models import Mention
from biwak.items import operations as ops
from biwak.items.models import Comment, Item, Kind
from biwak.templatetags.biwak import render_markdown
from biwak.test_cli import CLITest
from biwak.test_utils import person, project


class SafeLabelsTest(TestCase):
    def setUp(self):
        self.bob = person("Bob")

    def test_stripped(self):
        pk = self.bob.pk
        self.assertEqual(
            mentions.safe_labels(f"Ask [@Bo`b\\\\](person:{pk}) and `x`"),
            f"Ask [@Bob](person:{pk}) and `x`",
        )

    def test_escaped_brackets_stay(self):
        # The editor's serializer escapes brackets in labels
        text = f"Ask [@Cleo \\[x\\]](person:{self.bob.pk})"
        self.assertEqual(mentions.safe_labels(text), text)

    def test_kept_from_before(self):
        text = f"Ask [@Bo`b](person:{self.bob.pk})"
        self.assertEqual(mentions.safe_labels(text, text), text)
        self.assertEqual(mentions.safe_labels(f"{text} again", text), f"{text} again")

    def test_a_label_ending_in_a_backslash_is_text(self):
        text = f"Ask [@Bob\\](person:{self.bob.pk})"
        self.assertEqual(mentions.mentioned_ids(text), set())
        self.assertEqual(mentions.safe_labels(text), text)
        self.assertNotIn("href", str(render_markdown(text)))

    def test_an_escaped_start_is_text(self):
        # Verification round 21: the match ran from "\\[@" (or a label
        # ending in a backslash) to the next mention on the line, its
        # backticks stripped
        pk = self.bob.pk
        for text in [
            f"\\[@all\\] run `make test`, then ask [@Bob](person:{pk})",
            f"[@Bob\\](person:{pk}) run `make` and [@Bob](person:{pk})",
        ]:
            with self.subTest(text):
                self.assertEqual(mentions.safe_labels(text), text)
                self.assertEqual(
                    [m[0] for m in mentions.MENTION.finditer(text)],
                    [f"[@Bob](person:{pk})"],
                )
        # An escaped backslash before it doesn't escape the bracket
        text = f"\\\\[@Bo`b](person:{pk})"
        self.assertEqual(mentions.safe_labels(text), f"\\\\[@Bob](person:{pk})")

    def test_any_number_of_backslashes(self):
        # Verification round 22: the check was four deep, 5, 7, 9 and 11
        # backslashes still started a mention; an odd count escapes the
        # bracket, as the pages read it
        pk = self.bob.pk
        for count in range(13):
            text = "\\" * count + f"[@Bob](person:{pk})"
            with self.subTest(count):
                expected = set() if count % 2 else {pk}
                self.assertEqual(mentions.mentioned_ids(text), expected)
                # Text on the page, not a mention
                self.assertEqual(
                    "[@Bob]" in str(render_markdown(text)), bool(count % 2)
                )

    def test_plain_keeps_the_sentence(self):
        ada = person("Ada")
        site = project(members=[ada, self.bob])
        todolist = ops.create_list(project=site, title="Launch", creator=ada)
        pk = self.bob.pk
        self.assertEqual(
            mentions.plain(
                f"\\[@here\\] run the tests, then ask [@Bob](person:{pk})",
                todolist,
            ),
            "\\[@here\\] run the tests, then ask @Bob",
        )


class NotInCodeTest(TestCase):
    """Mentions in code spans and blocks, URLs and an image's description
    aren't mentions, as the pages and the editors read them: not counted,
    told, rewritten or resolved (decided 2026-12-09 by the user,
    verification round 22), as references to files in code"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada, self.bob])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )

    def texts(self):
        mention = f"[@Bo`b](person:{self.bob.pk})"
        return [
            f"Run `{mention}`",
            f"```\n{mention}\n```",
            f"Code:\n\n    {mention}",
            f"See https://example.org/{mention}",
            f"![photo of {mention}](https://example.org/a.png)",
        ]

    def test_not_mentions(self):
        for text in self.texts():
            with self.subTest(text):
                self.assertEqual(mentions.mentioned_ids(text), set())
                self.assertEqual(mentions.safe_labels(text), text)
                self.assertEqual(mentions.plain(text, self.todo), text)

    def test_not_told(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        for text in self.texts():
            with self.subTest(text):
                response = self.client.post(
                    f"/api/v1/items/{self.todo.pk}/comments/",
                    {"content": text},
                    content_type="application/json",
                    headers={"authorization": f"Bearer {secret}"},
                )
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(Comment.objects.latest("pk").content, text)
        self.assertFalse(Mention.objects.filter(user=self.bob).exists())

    def test_code_made_by_a_label_counts_not(self):
        # A label's backticks are left out when it's saved: the code they
        # made doesn't count
        text = f"[@A`a](person:{self.ada.pk}) [@B`b](person:{self.bob.pk})"
        self.assertEqual(mentions.mentioned_ids(text), {self.ada.pk, self.bob.pk})
        self.assertEqual(
            mentions.safe_labels(text),
            f"[@Aa](person:{self.ada.pk}) [@Bb](person:{self.bob.pk})",
        )


class EntryPointsTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada, self.bob])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        self.typed = f"Ask [@Bo`b](person:{self.bob.pk}) about `x`"
        self.stored = f"Ask [@Bob](person:{self.bob.pk}) about `x`"

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            f"/api/v1/items/{self.todo.pk}/comments/",
            {"content": self.typed},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Comment.objects.get().content, self.stored)
        self.assertTrue(Mention.objects.filter(user=self.bob).exists())

    def test_a_page_form(self):
        self.client.force_login(self.ada)
        self.client.post(
            f"/todos/{self.todo.pk}/", {"form": "comment", "content": self.typed}
        )
        self.assertEqual(Comment.objects.get().content, self.stored)

    def test_a_page_forms_title(self):
        # Verification round 22: titles (one line, not a textarea) were
        # stored as typed
        from biwak.organizations.names import mention_label

        zed = person("Zed")
        zed.full_name = ""
        zed.save()
        self.project.memberships.create(user=zed)
        neutral = mention_label(zed, "zed@example.org")
        self.client.force_login(self.ada)
        for typed, stored in [
            (self.typed, self.stored),
            (
                f"Ask [@zed@example.org](person:{zed.pk})",
                f"Ask [@{neutral}](person:{zed.pk})",
            ),
        ]:
            with self.subTest(typed):
                self.client.post(
                    reverse("todo_edit", args=[self.todo.pk]),
                    {"form": "todo", "title": typed, "notes": ""},
                )
                self.todo.refresh_from_db()
                self.assertEqual(self.todo.title, stored)

    def test_added_from_text(self):
        ops.add_from_text(
            self.list,
            f"- Call [@Bo\\`b](person:{self.bob.pk})\n  {self.typed}\n",
            actor=self.ada,
        )
        todo = Item.objects.get(
            parent=self.list, kind=Kind.TODO, title__startswith="Call"
        )
        self.assertEqual(todo.title, f"Call [@Bob](person:{self.bob.pk})")
        self.assertEqual(todo.todo.notes, self.stored)


class CommandLineTest(CLITest):
    def test_a_comment(self):
        bob = person("Bob")
        self.project.memberships.create(user=bob)
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        self.biwak("todos", "comment", todo.pk, f"Ask [@Bo`b](person:{bob.pk})")
        self.assertEqual(Comment.objects.get().content, f"Ask [@Bob](person:{bob.pk})")


class StoredLabelsTest(TestCase):
    """Labels stored before lose them in a migration, nothing else"""

    def setUp(self):
        from importlib import import_module

        self.migration = import_module(
            "biwak.items.migrations.0033_mention_labels_cleaned"
        )

    def test_cleaned(self):
        cleaned = self.migration.cleaned
        for text, expected in [
            ("[@Bo`b](person:1) and `x`", "[@Bob](person:1) and `x`"),
            ("[@Dan\\\\](person:1) \\* `\\`", "[@Dan](person:1) \\* `\\`"),
            # The second starts in code made by the first's backtick
            ("[@A`a](person:1) [@B`b](person:2)", "[@Aa](person:1) [@Bb](person:2)"),
            ("[@Cleo \\[x\\]](person:1)", "[@Cleo \\[x\\]](person:1)"),
            ("[@Bob\\](person:1)", "[@Bob\\](person:1)"),
            (
                "[@Bob\\](person:1) run `make` and [@Ann](person:2)",
                "[@Bob\\](person:1) run `make` and [@Ann](person:2)",
            ),
            (
                "\\[@all\\] run `make`, then [@Ann](person:2)",
                "\\[@all\\] run `make`, then [@Ann](person:2)",
            ),
            ("```\n[@Bo`b](person:1)\n```", "```\n[@Bo`b](person:1)\n```"),
            ("`[@Bo\\`b](person:1)", "`[@Bo\\`b](person:1)"),
        ]:
            with self.subTest(text):
                self.assertEqual(cleaned(text), expected)

    def test_stored(self):
        from django.apps import apps

        from biwak.items.models import Todo

        ada, bob = person("Ada"), person("Bob")
        site = project(members=[ada, bob])
        todolist = ops.create_list(project=site, title="Launch", creator=ada)
        todo = ops.create_todo(todolist=todolist, title="Tent", creator=ada)
        old = f"Ask [@Bo`b](person:{bob.pk}) about `x`"
        Item.objects.filter(pk=todo.pk).update(title=old)
        Todo.objects.filter(item=todo).update(notes=f"{old}\n")
        comment = ops.add_comment(todo, author=ada, content="Thanks")
        Comment.objects.filter(pk=comment.pk).update(content=old)
        updated_at = Item.objects.get(pk=todo.pk).updated_at
        self.migration.clean_labels(apps, None)
        new = f"Ask [@Bob](person:{bob.pk}) about `x`"
        todo = Item.objects.get(pk=todo.pk)
        self.assertEqual(todo.title, new)
        self.assertEqual(todo.todo.notes, f"{new}\n")
        self.assertEqual(Comment.objects.get(pk=comment.pk).content, new)
        self.assertEqual(todo.updated_at, updated_at)
