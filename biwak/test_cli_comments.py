"""``biwak comments``: listing an item's, editing and deleting one's own
(GitHub issue #12); the CLI test case is the one of test_cli.py"""

import json

from biwak import test_cli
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

    def test_only_ones_own(self):
        self.make()
        for args in [("update", self.bobs.pk, "x"), ("delete", self.bobs.pk)]:
            result = self.biwak("comments", *args)
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn("your own comments", result.output)
        self.assertEqual(Comment.objects.get(pk=self.bobs.pk).content, "Zebra")
