"""``biwak comments``: listing an item's, editing and deleting one's own
(GitHub issue #12); the CLI test case is the one of test_cli.py"""

import json
import tempfile
from pathlib import Path

from biwak import test_cli
from biwak.files.models import Attachment
from biwak.items import operations as ops
from biwak.items.models import Comment
from biwak.test_utils import person


class CommentsCLITest(test_cli.CLITest):
    def make(self):
        self.bob = person("Bob")
        self.todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.bob
        )
        self.mine = ops.add_comment(self.todo, author=self.ada, content="Giraffe")
        self.bobs = ops.add_comment(self.todo, author=self.bob, content="Zebra")

    def test_listing(self):
        self.make()
        ops.edit_comment(self.mine, actor=self.ada, content="Elephant")
        ops.delete_comment(self.bobs, actor=self.bob)
        output = self.biwak("comments", "--item", self.todo.pk).output
        self.assertIn("[clients]", output)
        self.assertIn(f", edited (comment {self.mine.pk}):\nElephant", output)
        self.assertIn(f"(comment {self.bobs.pk}):\n(deleted)", output)
        data = json.loads(
            self.biwak("comments", "--item", self.todo.pk, "--json").stdout
        )
        self.assertEqual([c["deleted"] for c in data], [False, True])
        # And in the to-do's
        output = self.biwak("todos", "show", self.todo.pk, "--comments").output
        self.assertIn(f"(comment {self.bobs.pk}):\n(deleted)", output)
        result = self.biwak("comments")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("--item", result.output)

    def test_update_and_delete(self):
        self.make()
        output = self.biwak("comments", "update", self.mine.pk, "Elephant").output
        self.assertIn(f"Edited comment {self.mine.pk}.", output)
        comment = Comment.objects.get(pk=self.mine.pk)
        self.assertEqual(comment.content, "Elephant")
        self.assertIsNotNone(comment.edited_at)
        # From standard input, as JSON
        data = json.loads(
            self.biwak(
                "comments", "update", self.mine.pk, "--json", input="Lion\n"
            ).stdout
        )
        self.assertEqual(data["content"].strip(), "Lion")
        output = self.biwak("comments", "delete", self.mine.pk).output
        self.assertIn(f"Deleted comment {self.mine.pk}.", output)
        self.assertIsNotNone(Comment.objects.get(pk=self.mine.pk).deleted_at)

    def test_a_tick_meanwhile_isnt_undone(self):
        """``--version``, the comment's version as read (``--json``): ticked
        since, the edit is refused (decided 2026-12-21, verification round
        38)"""
        self.make()
        comment = ops.add_comment(self.todo, author=self.ada, content="- [ ] Pegs")
        data = json.loads(
            self.biwak("comments", "--item", self.todo.pk, "--json").stdout
        )
        version = next(c for c in data if c["id"] == comment.pk)["version"]
        ops.tick(self.todo, actor=self.bob, index=0, version=version, comment=comment)
        result = self.biwak(
            "comments", "update", comment.pk, "--version", version,
            input="- [ ] Pegs, all",
        )  # fmt: skip
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Changed by someone", result.output)
        self.assertEqual(Comment.objects.get(pk=comment.pk).content, "- [x] Pegs")
        # What the API answered
        data = json.loads(
            self.biwak(
                "comments", "update", comment.pk, "--json", input="- [x] Pegs"
            ).stdout
        )
        result = self.biwak(
            "comments", "update", comment.pk, "--version", data["version"],
            input="- [x] Pegs, all",
        )  # fmt: skip
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(Comment.objects.get(pk=comment.pk).content, "- [x] Pegs, all")

    def test_only_ones_own(self):
        self.make()
        for args in [("update", self.bobs.pk, "x"), ("delete", self.bobs.pk)]:
            result = self.biwak("comments", *args)
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn("your own comments", result.output)
        self.assertEqual(Comment.objects.get(pk=self.bobs.pk).content, "Zebra")

    def test_create_on_any_item(self):
        """``comments create --item`` on what can have comments, not only
        to-dos (decided 2026-12-21 by the user, verification round 38)"""
        message = ops.create_message(
            project=self.project, title="News", creator=self.ada, visible=True
        )
        result = self.biwak("comments", "create", "--item", message.pk, "Giraffe")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(f"Commented on #{message.pk}.", result.output)
        self.assertIn("Clients can see this comment.", result.stderr)
        self.assertEqual(Comment.objects.get(item=message).content, "Giraffe")
        # From standard input, with a file, as JSON
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        plan = Path(directory.name) / "plan.pdf"
        plan.write_bytes(b"%PDF-1.7")
        data = json.loads(
            self.biwak(
                "comments",
                "create",
                "--item",
                message.pk,
                "--attach",
                plan,
                "--json",
                input="Zebra\n",
            ).stdout
        )
        self.assertTrue(data["content"].startswith("Zebra\n\n[plan.pdf](attachment:"))
        self.assertEqual(Attachment.objects.get().item_id, message.pk)
        # What can't have comments, and what a client doesn't see
        result = self.biwak("comments", "create", "--item", self.list.pk, "Hi")
        self.assertIn("Lists and folders have no comments.", result.output)
        internal = ops.create_message(
            project=self.project, title="Ours", creator=self.ada
        )
        cleo = person("Cleo", client=True)
        self.project.memberships.create(user=cleo)
        result = self.biwak(
            "comments", "create", "--item", internal.pk, "Hi", user=cleo
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("404", result.output)
        self.assertFalse(Comment.objects.filter(item=internal).exists())
        result = self.biwak("comments", "create", "Hi")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("--item", result.output)
