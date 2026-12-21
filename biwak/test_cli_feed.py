"""The commands of feed.md; the CLI test case is the one of test_cli.py"""

import datetime as dt
import json

from biwak import test_cli
from biwak.accounts.middleware import set_user_name
from biwak.activity.models import Action, Event
from biwak.activity.operations import record
from biwak.audit.models import LoggedAction
from biwak.items import operations as ops
from biwak.test_utils import person


class FeedCLITest(test_cli.CLITest):
    def test_feed(self):
        todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        record(actor=self.ada, action=Action.COMPLETED, project=self.project, item=todo)
        output = self.biwak("feed").output
        self.assertIn("Order the tent", output)
        self.assertIn("completed", output)
        self.assertIn("[clients]", output)
        data = json.loads(self.biwak("feed", "--json", "--action", "completed").stdout)
        self.assertEqual([e["action"] for e in data], ["completed"])
        data = json.loads(self.biwak("feed", "--json", "--limit", 1).stdout)
        self.assertEqual(len(data), 1)
        data = json.loads(
            self.biwak(
                "feed", "--project", self.project.pk, "--since", "2999-01-01", "--json"
            ).stdout
        )
        self.assertEqual(data, [])

    def test_feed_follows_the_cursor(self):
        Event.objects.bulk_create(
            Event(project=self.project, actor=self.ada, action=Action.EDITED_PROJECT)
            for _n in range(205)
        )
        data = json.loads(self.biwak("feed", "--limit", 300, "--json").stdout)
        self.assertEqual(len({e["id"] for e in data}), Event.objects.count())
        self.assertGreater(len(data), 205)

    def test_an_items_history(self):
        """``items history`` (decided 2026-11-28 by the user, verification
        round 3), times in the installation's zone"""
        todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        LoggedAction.objects.all().delete()
        set_user_name(self.ada)
        ops.update_todo(todo, actor=self.ada, title="Order the tents")
        ops.update_todo(todo, actor=self.ada, notes="One\nTwo")
        ops.assign(todo, [self.ada], actor=self.ada)
        LoggedAction.objects.update(
            created_at=dt.datetime(2026, 11, 27, 23, 30, tzinfo=dt.UTC)
        )
        result = self.biwak("items", "history", todo.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("2026-11-28 00:30 · Ada", result.output)
        self.assertIn("  Title: Order the tent → Order the tents", result.output)
        self.assertIn("  Notes:\n    + One\n    + Two", result.output)
        self.assertIn("  Assigned: Ada Example", result.output)
        # A blank line between the changes, none above the first
        self.assertTrue(result.output.startswith("2026-11-28 00:30 · Ada\n"))
        self.assertIn("Ada Example\n\n2026-11-28 00:30 · Ada\n", result.output)
        data = json.loads(self.biwak("items", "history", todo.pk, "--json").stdout)
        self.assertEqual([c["label"] for c in data], ["Assigned", "Notes", "Title"])
        self.assertEqual(data[0]["person"]["id"], self.ada.pk)
        # Staff only, like the page
        cleo = person("Cleo", client=True)
        self.project.memberships.create(user=cleo)
        result = self.biwak("items", "history", todo.pk, user=cleo)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("The history is for staff only.", result.output)

    def test_bookmarks(self):
        todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        self.biwak("bookmarks", "create", todo.pk)
        self.biwak("bookmarks", "create", "--project", self.project.pk)
        output = self.biwak("bookmarks").output
        self.assertIn("Order the tent", output)
        self.assertIn("todo", output)
        self.assertIn("Website", output)
        self.assertIn("[clients]", output)
        data = json.loads(self.biwak("bookmarks", "--json").stdout)
        self.assertEqual([b["project"] is None for b in data], [False, True])
        self.biwak("bookmarks", "delete", todo.pk)
        self.biwak("bookmarks", "delete", "--project", self.project.pk)
        self.assertNotIn("Order the tent", self.biwak("bookmarks").output)
        self.assertEqual(self.biwak("bookmarks", "create", 999999).exit_code, 1)

    def test_links(self):
        result = self.biwak(
            "links",
            "create",
            self.project.pk,
            "https://figma.com/file/1",
            "--title",
            "Design",
            "--json",
        )
        link = json.loads(result.stdout)
        self.assertEqual(link["kind"], "figma")
        # "--clients" where there are clients (specs/access.md)
        self.project.memberships.create(user=person("Cleo", client=True))
        self.biwak(
            "links",
            "create",
            self.project.pk,
            "https://github.com/example/repo",
            "--clients",
        )
        output = self.biwak("links", "--project", self.project.pk).output
        self.assertIn("Design", output)
        self.assertIn("figma", output)
        self.assertIn("github", output)
        self.assertEqual(
            len(
                json.loads(
                    self.biwak("links", "--project", self.project.pk, "--json").stdout
                )
            ),
            2,
        )
        self.assertIn("Deleted", self.biwak("links", "delete", link["id"]).output)
        self.assertNotIn(
            "Design", self.biwak("links", "--project", self.project.pk).output
        )
        result = self.biwak("links", "create", self.project.pk, "javascript:alert(1)")
        self.assertEqual(result.exit_code, 1)
        result = self.biwak(
            "links", "create", self.project.pk, "https://example.org/", access="read"
        )
        self.assertEqual(result.exit_code, 1)
