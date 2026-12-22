"""``shown_title``, an item's title as the reader reads it, in the API's
answers and what the CLI prints (decided 2026-12-22 by the user,
verification round 39)"""

import json

import biwak_cli.core
from django.db import connection
from django.test.utils import CaptureQueriesContext

from biwak import test_cli
from biwak.accounts.models import APIToken
from biwak.bookmarks.operations import add_bookmark
from biwak.checkins import operations as checkin_ops
from biwak.checkins.support import MONDAY_9
from biwak.files import operations as file_ops
from biwak.items import operations as ops
from biwak.projects.operations import add_member
from biwak.test_utils import person


class ShownTitlesTest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        add_member(self.project, self.cleo, actor=self.ada)
        self.stored = f"Ask [@Bob](person:{self.bob.pk})"
        self.todo = ops.create_todo(
            todolist=self.list, title=self.stored, creator=self.ada
        )
        self.bob.full_name = "Robert Example"
        self.bob.save()

    def get(self, path, user=None):
        _token, key = APIToken.create_for(
            user=user or self.ada, title="T", access="read"
        )
        response = self.api_client.get(
            f"/api/v1/{path}", headers={"Authorization": f"Bearer {key}"}
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_as_the_reader_reads_it(self):
        path = f"items/{self.todo.pk}/"
        data = self.get(path)
        self.assertEqual(data["title"], self.stored)
        self.assertEqual(data["shown_title"], "Ask @Robert")
        # A client reads the label of somebody who isn't a member
        self.assertEqual(self.get(path, self.cleo)["shown_title"], "Ask @Bob")

    def test_a_doc_without_a_title(self):
        doc = ops.create_doc(project=self.project, title="", creator=self.ada)
        data = self.get(f"docs/{doc.pk}/")
        self.assertEqual((data["title"], data["shown_title"]), ("", "Untitled"))

    def queries(self, path, user):
        with CaptureQueriesContext(connection) as context:
            self.get(path, user)
        return len(context)

    def test_no_queries_for_each_item(self):
        for item in [self.todo]:
            for user in [self.ada, self.cleo]:
                add_bookmark(user, item=item)
        paths = ["todos/", f"lists/{self.list.pk}/todos/", "bookmarks/", "feed/"]
        before = {
            (path, user): self.queries(path, user)
            for path in paths
            for user in [self.ada, self.cleo]
        }
        for _n in range(4):
            todo = ops.create_todo(
                todolist=self.list, title=self.stored, creator=self.ada
            )
            for user in [self.ada, self.cleo]:
                add_bookmark(user, item=todo)
        for (path, user), count in before.items():
            with self.subTest(path=path, user=str(user)):
                self.assertEqual(self.queries(path, user), count)

    def test_the_cli_prints_it(self):
        todo, bob = self.todo.pk, self.stored
        titled = ops.create_list(project=self.project, title=bob, creator=self.ada)
        ops.create_todo(todolist=titled, title="Pack", creator=self.ada)
        folder = ops.create_folder(project=self.project, title=bob, creator=self.ada)
        doc = ops.create_doc(
            project=self.project, title=bob, creator=self.ada, content="One"
        )
        file_ops.update_doc(doc, actor=self.ada, content=f"# {bob}\n\nTwo")
        message = ops.create_message(project=self.project, title=bob, creator=self.ada)
        question = checkin_ops.create_question(
            project=self.project,
            title=bob,
            creator=self.ada,
            people=[self.ada],
            **MONDAY_9,
        )
        add_bookmark(self.ada, item=self.todo)
        trashed = ops.create_todo(todolist=self.list, title=bob, creator=self.ada)
        ops.trash(trashed, actor=self.ada)
        project = self.project.pk
        for args in [
            ("todos",),
            ("todos", "--list", self.list.pk),
            ("todos", "show", todo),
            ("todos", "complete", todo),
            ("todos", "reopen", todo),
            ("lists", "--project", project),
            ("bookmarks",),
            ("feed",),
            ("search", "ask"),
            ("trash", "--project", project),
            ("files", "--project", project),
            ("files", "--project", project, "--folder", folder.pk),
            ("docs", "show", doc.pk),
            ("docs", "versions", doc.pk),
            ("docs", "show", doc.pk, "--version", doc.doc.versions.last().pk),
            ("messages", "--project", project),
            ("messages", "show", message.pk),
            ("checkins", "--project", project),
            ("checkins", "show", question.pk),
        ]:
            with self.subTest(args=args):
                result = self.biwak(*args)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertIn("@Robert", result.output)
                if args[:2] != ("docs", "show"):  # Its text is Markdown
                    self.assertNotIn("person:", result.output)
        data = json.loads(self.biwak("bookmarks", "--json").stdout)
        self.assertEqual(data[0]["item"]["title"], self.stored)

    def test_the_cli_with_older_servers(self):
        title_of = biwak_cli.core.title_of
        self.assertEqual(title_of({"title": "Tent"}), "Tent")
        self.assertEqual(title_of({"title": "a", "shown_title": "b"}), "b")
        self.assertEqual(title_of({"title": "a", "list_title": "c"}, "list_"), "c")
        self.assertEqual(title_of({}), "")
