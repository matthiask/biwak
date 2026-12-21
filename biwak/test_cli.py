import datetime as dt
import json
import sys
import tempfile
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import biwak_cli
from click.shell_completion import get_completion_class
from click.testing import CliRunner
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.utils import timezone
from rich.color import ColorSystem

from biwak import api_conventions, cli_version
from biwak.accounts.models import APIToken
from biwak.activity.models import Action, Event, LevelOverride
from biwak.activity.operations import subscribe
from biwak.checkins import operations as checkin_ops
from biwak.checkins.support import MONDAY_9, at, on_the_checkins_day
from biwak.files.models import Attachment
from biwak.items import operations as ops
from biwak.items.models import Comment, Item, Kind, Status as ItemStatus, Todo, TodoList
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership
from biwak.test_utils import person, project


class Response:
    """The parts of a requests response the CLI uses"""

    def __init__(self, response):
        self.status_code = response.status_code
        self.ok = response.status_code < 400
        self.headers = response.headers
        # Streamed files (downloads) have no content to decode
        self.content = (
            b"".join(response.streaming_content)
            if response.streaming
            else response.content
        )
        self.text = self.content.decode(errors="replace")
        self._response = response

    def iter_content(self, size):
        yield self.content

    def json(self):
        return self._response.json()


class CLITest(TestCase):
    """The real CLI against the API, requests through the test client"""

    def setUp(self):
        self.api_client = Client()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for patcher in [
            patch.object(biwak_cli.core.requests, "request", self.request),
            patch.object(biwak_cli.core, "CONFIG", Path(directory.name) / "b.toml"),
            patch.object(biwak_cli.core.console, "_width", 200),
        ]:
            patcher.start()
            self.addCleanup(patcher.stop)
        biwak_cli.core._check_version.cache_clear()
        biwak_cli.core._client = False
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada, visible=True
        )

    def request(
        self,
        method,
        url,
        *,
        headers,
        timeout,
        params=None,
        json=None,
        files=None,
        data=None,
        stream=False,
    ):
        path = urllib.parse.urlsplit(url).path
        if method == "GET":
            response = self.api_client.get(path, params, headers=headers)
        elif files:
            body = {
                field: SimpleUploadedFile(name, file.read())
                for field, (name, file) in files.items()
            } | (data or {})
            if method == "POST":
                response = self.api_client.post(path, body, headers=headers)
            else:  # PUT: multipart by hand, the test client only does POST
                response = self.api_client.generic(
                    method,
                    path,
                    encode_multipart(BOUNDARY, body),
                    content_type=MULTIPART_CONTENT,
                    headers=headers,
                )
        else:
            response = getattr(self.api_client, method.lower())(
                path, json, content_type="application/json", headers=headers
            )
        return Response(response)

    def biwak(self, *args, access="write", input=None, terminal=False, user=None):
        """``terminal``: as in a terminal with colors and links; as ``user``
        (Ada without)"""
        _token, token = APIToken.create_for(
            user=user or self.ada, title="T", access=access
        )
        biwak_cli.core.write_config({"url": "http://testserver", "token": token})
        system = ColorSystem.TRUECOLOR if terminal else None
        with patch.object(biwak_cli.core.console, "_color_system", system):
            result = CliRunner().invoke(
                biwak_cli.cli, [str(a) for a in args], input=input
            )
        if result.exception and not isinstance(result.exception, SystemExit):
            raise result.exception
        return result


class CLICommandsTest(CLITest):
    """The core's commands; the base class has no tests to rerun"""

    @patch.object(cli_version, "MINIMUM", (0, 14, 0))
    def test_version_warnings(self):
        for version, warning in [
            ("0.14.0", "available"),  # older than the server's
            ("99.0.0", "This Biwak is older than your biwak"),
            (cli_version.LATEST, None),
        ]:
            with self.subTest(version=version):
                biwak_cli.core._check_version.cache_clear()
                with patch.object(biwak_cli.core, "VERSION", version):
                    result = self.biwak("me")
                self.assertEqual(result.exit_code, 0, result.output)
                if warning is None:
                    self.assertNotIn("older than", result.output)
                    self.assertNotIn("is available", result.output)
                else:
                    self.assertIn(warning, result.output)
                    self.assertEqual(result.output.count(warning), 1)
        biwak_cli.core._check_version.cache_clear()
        with patch.object(biwak_cli.core, "VERSION", "0.14.0"):
            result = self.biwak("me")
        self.assertIn(f"biwak {cli_version.LATEST} is available", result.output)
        self.assertIn(cli_version.UPGRADE, result.output)

    def test_titles_link_to_the_page(self):
        """In a terminal, titles are links (OSC 8) to the page, as in gov
        and wb; piped or redirected, plain text"""
        todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        url = f"/todos/{todo.pk}/\x1b\\Order the tent"
        for args in [
            ("todos", "--list", self.list.pk),
            ("todos", "show", todo.pk),
            ("lists", "--project", self.project.pk),
            ("projects",),
        ]:
            with self.subTest(args=args):
                linked = self.biwak(*args, terminal=True).output
                self.assertIn("\x1b]8;", linked)
                self.assertNotIn("\x1b]8;", self.biwak(*args).output)
        self.assertIn(url, self.biwak("todos", "show", todo.pk, terminal=True).output)

    def test_headings_by_project_without_markup_tags(self):
        """The console prints no markup (names may have brackets): the
        headings are styled, not tagged"""
        group = ops.create_group(todolist=self.list.todolist, title="[Week 1]")
        ops.create_todo(
            todolist=self.list,
            title="Order the tent",
            creator=self.ada,
            group=group,
            assignees=[self.ada],
        )
        output = self.biwak("todos", "--mine").output
        self.assertNotIn("[bold]", output)
        self.assertNotIn("[dim]", output)
        self.assertIn(f"{self.project.name}\n  Launch\n    [Week 1]\n", output)

    def test_a_blank_line_above_each_heading(self):
        """Between one table and the next heading, as on the page; none
        above the first"""
        other = ops.create_group(todolist=self.list.todolist, title="Week 2")
        for title, group in [("Order the tent", None), ("Book the band", other)]:
            ops.create_todo(
                todolist=self.list,
                title=title,
                creator=self.ada,
                group=group,
                assignees=[self.ada],
            )
        output = self.biwak("todos", "--mine").output
        self.assertTrue(output.startswith(f"{self.project.name}\n"), output)
        self.assertRegex(output, r"Order the tent[^\n]*\n\n    Week 2\n")

    def test_completion_scripts(self):
        for shell in ["bash", "zsh", "fish"]:
            with self.subTest(shell=shell):
                self.assertIn("_BIWAK_COMPLETE", self.biwak("completion", shell).output)

    def test_bash_completion(self):
        """Commands with their descriptions when there are several (bash
        has none of its own), a single one alone, which bash inserts"""

        def complete(words):
            env = {"COMP_WORDS": words, "COMP_CWORD": str(len(words.split(" ")) - 1)}
            with patch.dict("os.environ", env):
                bash = get_completion_class("bash")(
                    biwak_cli.cli, {}, "biwak", "_BIWAK_COMPLETE"
                )
                return bash.complete().splitlines()

        self.assertEqual(complete("biwak complet"), ["plain,completion"])
        listed = complete("biwak todos ")
        self.assertTrue(
            any(
                line.startswith("plain,complete ") and "  -- " in line
                for line in listed
            ),
            listed,
        )
        # Nothing typed after a command without subcommands: its options
        options = complete("biwak settings ")
        self.assertTrue(
            any(line.startswith("plain,--language") for line in options), options
        )

    def test_workflow(self):
        self.assertIn("Ada Example", self.biwak("me").output)
        self.assertIn("Website", self.biwak("projects").output)
        output = self.biwak("lists", "--project", self.project.pk).output
        self.assertIn("Launch", output)
        self.assertIn("[clients]", output)

        result = self.biwak(
            "todos",
            "create",
            self.list.pk,
            "Order the tent",
            "--due",
            "2026-12-01",
            "--assign",
            self.ada.pk,
            "--json",
        )
        data = json.loads(result.stdout)
        self.assertEqual(data["due_on"], "2026-12-01")
        self.assertIn(
            "Order the tent", self.biwak("todos", "--list", self.list.pk).output
        )

        self.biwak("todos", "update", data["id"], "--due", "none")
        self.assertIsNone(Item.objects.get(pk=data["id"]).todo.due_on)

        result = self.biwak("todos", "comment", data["id"], input="Done *soon*\n")
        self.assertIn("Clients can see this comment.", result.output)
        self.assertIn(
            "Done *soon*", self.biwak("todos", "show", data["id"], "--comments").output
        )

        self.biwak("todos", "complete", data["id"])
        self.assertIn(
            "Order the tent",
            self.biwak("todos", "--list", self.list.pk, "--completed").output,
        )

    def test_obsolete(self):
        """Completed, but not done (specs/stale-todos.md)"""
        first = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        second = ops.create_todo(todolist=self.list, title="Stove", creator=self.ada)
        output = self.biwak("todos", "obsolete", first.pk, second.pk).output
        self.assertIn(f"Marked #{first.pk} Tent as obsolete.", output)
        self.assertIn(f"Marked #{second.pk} Stove as obsolete.", output)
        self.assertTrue(Todo.objects.get(item=first).obsolete)
        output = self.biwak("todos", "--list", self.list.pk, "--completed").output
        self.assertIn("Tent (obsolete)", output)
        self.assertIn("(obsolete)", self.biwak("todos", "show", first.pk).output)
        self.biwak("todos", "reopen", first.pk)
        self.assertFalse(Todo.objects.get(item=first).obsolete)
        # Keeping a warned one open (specs/stale-todos.md)
        Todo.objects.filter(item=first).update(stale_warned_at=timezone.now())
        output = self.biwak("todos", "keep", first.pk).output
        self.assertIn(f"Kept #{first.pk} Tent open.", output)
        self.assertIsNone(Todo.objects.get(item=first).stale_warned_at)
        # Not a completed one
        result = self.biwak("todos", "keep", second.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Completed to-dos can't be kept open.", result.output)

    def test_obsolete_leaves_completed_ones(self):
        """Says only what changed (verification round 4, 2026-11-29)"""
        done = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        ops.complete(done, actor=self.ada)
        output = self.biwak("todos", "obsolete", done.pk).output
        self.assertNotIn("Marked", output)
        self.assertIn(f"#{done.pk} Tent was completed already.", output)
        self.assertFalse(Todo.objects.get(item=done).obsolete)

    def test_obsolete_already(self):
        """Not marked again, and says so (verification round 5)"""
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        ops.mark_obsolete(todo, actor=self.ada)
        before = Todo.objects.get(item=todo).completed_at
        output = self.biwak("todos", "obsolete", todo.pk).output
        self.assertNotIn("Marked", output)
        self.assertIn(f"#{todo.pk} Tent was obsolete already.", output)
        self.assertEqual(Todo.objects.get(item=todo).completed_at, before)

    def test_completing_an_obsolete_one_makes_it_done(self):
        """Decided 2026-11-29 by the user, verification round 5"""
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        ops.mark_obsolete(todo, actor=self.ada)
        output = self.biwak("todos", "complete", todo.pk).output
        self.assertIn(f"Completed #{todo.pk} Tent.", output)
        self.assertFalse(Todo.objects.get(item=todo).obsolete)

    def test_obsolete_and_keep_several_all_or_nothing(self):
        """One request (decided 2026-11-28 by the user, verification round
        3: a request per to-do stopped halfway)"""
        first = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        second = ops.create_todo(todolist=self.list, title="Stove", creator=self.ada)
        Todo.objects.filter(item__in=[first, second]).update(
            stale_warned_at=timezone.now()
        )
        ops.complete(second, actor=self.ada)
        result = self.biwak("todos", "keep", first.pk, second.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("1 of the selected to-dos is completed", result.output)
        self.assertIsNotNone(Todo.objects.get(item=first).stale_warned_at)
        ops.reopen(second, actor=self.ada)
        data = json.loads(
            self.biwak("todos", "keep", first.pk, second.pk, "--json").stdout
        )
        self.assertEqual([t["id"] for t in data], [first.pk, second.pk])
        self.assertIsNone(Todo.objects.get(item=first).stale_warned_at)
        gone = ops.create_todo(todolist=self.list, title="Gone", creator=self.ada)
        ops.trash(gone, actor=self.ada)
        result = self.biwak("todos", "obsolete", first.pk, gone.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Nothing was changed.", result.output)
        self.assertFalse(Todo.objects.get(item=first).obsolete)

    def test_a_list_by_assignee(self):
        """``--mine`` and ``--assignee`` with ``--list``, as the list's
        filter (specs/todos.md, "Filters on a list")"""
        bob = person("Bob")
        self.project.memberships.create(user=bob)
        ops.create_todo(
            todolist=self.list,
            title="Ada's tent",
            creator=self.ada,
            assignees=[self.ada],
        )
        done = ops.create_todo(
            todolist=self.list, title="Bob's map", creator=self.ada, assignees=[bob]
        )
        ops.complete(done, actor=self.ada)
        ops.create_todo(
            todolist=self.list, title="Bob's stove", creator=self.ada, assignees=[bob]
        )
        output = self.biwak("todos", "--list", self.list.pk, "--mine").output
        self.assertIn("Ada's tent", output)
        self.assertNotIn("Bob's stove", output)
        output = self.biwak(
            "todos", "--list", self.list.pk, "--assignee", bob.pk
        ).output
        self.assertIn("Bob's stove", output)
        self.assertNotIn("Ada's tent", output)
        output = self.biwak(
            "todos", "--list", self.list.pk, "--assignee", bob.pk, "--completed"
        ).output
        self.assertIn("Bob's map", output)
        result = self.biwak("todos", "--list", self.list.pk, "--assigned-by-me")
        self.assertNotEqual(result.exit_code, 0)

    def test_a_list_by_group(self):
        """``--group`` with ``--list``, as the list's filter (specs/todos.md,
        "Filters on a list")"""
        group = ops.create_group(todolist=self.list.todolist, title="Packing")
        ops.create_todo(
            todolist=self.list, title="Pack the stove", creator=self.ada, group=group
        )
        ops.create_todo(todolist=self.list, title="Book the hut", creator=self.ada)
        output = self.biwak("todos", "--list", self.list.pk, "--group", group.pk).output
        self.assertIn("Pack the stove", output)
        self.assertNotIn("Book the hut", output)
        output = self.biwak("todos", "--list", self.list.pk, "--group", "none").output
        self.assertIn("Book the hut", output)
        self.assertNotIn("Pack the stove", output)
        result = self.biwak("todos", "--group", group.pk)
        self.assertNotEqual(result.exit_code, 0)

    def test_settings_language(self):
        output = self.biwak("settings").output
        self.assertIn("Language: auto", output)
        self.assertIn("Single-key shortcuts: on", output)
        self.assertIn("Language: de", self.biwak("settings", "--language", "de").output)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.language, "de")
        # The CLI stays English (specs/languages.md)
        self.assertIn("Theme: auto", self.biwak("settings").output)
        data = json.loads(self.biwak("settings", "--language", "auto", "--json").output)
        self.assertEqual(data["language"], "")
        self.assertNotEqual(self.biwak("settings", "--language", "fr").exit_code, 0)

    def test_groups_list_and_need_what_they_list(self):
        """The group alone lists (specs/cli-style.md); what it lists by is an
        option only listing needs"""
        for group, option in [
            ("lists", "--project"),
            ("members", "--project"),
            ("messages", "--project"),
            ("checkins", "--project"),
            ("files", "--project"),
            ("links", "--project"),
            ("subscriptions", "--item"),
        ]:
            with self.subTest(group=group):
                result = self.biwak(group)
                self.assertEqual(result.exit_code, 2)
                self.assertIn(f"Missing option '{option}'", result.output)
        self.assertIn(
            "Launch", self.biwak("lists", "--project", self.project.pk).output
        )
        self.assertEqual(self.biwak("todos").exit_code, 0)
        self.assertIn("Commands:", self.biwak("docs").output)

    def test_archiving_lists(self):
        self.assertIn(
            "Archived Launch", self.biwak("lists", "archive", self.list.pk).output
        )
        self.assertNotIn(
            "Launch", self.biwak("lists", "--project", self.project.pk).output
        )
        archived = self.biwak(
            "lists", "--project", self.project.pk, "--archived", "--json"
        )
        self.assertEqual([i["title"] for i in json.loads(archived.stdout)], ["Launch"])
        data = json.loads(
            self.biwak("lists", "unarchive", self.list.pk, "--json").stdout
        )
        self.assertEqual(data["status"], "active")
        self.assertIn(
            "Launch", self.biwak("lists", "--project", self.project.pk).output
        )

    # Small pages, server and CLI: every list comes in several of them
    @patch.object(api_conventions, "PAGE_SIZE", 3)
    @patch.object(api_conventions, "MAX_PAGE_SIZE", 4)
    @patch.object(biwak_cli.core, "MAX_PAGE_SIZE", 4)
    def test_long_lists_are_complete(self):
        """Not only the first page: completed to-dos, comments, to-dos
        across projects"""
        todos = [
            ops.create_todo(todolist=self.list, title=f"Task {n}", creator=self.ada)
            for n in range(10)
        ]
        for todo in todos[:5]:
            ops.complete(todo, actor=self.ada)
        for n in range(5):
            ops.add_comment(todos[0], author=self.ada, content=f"Comment {n}")

        def count(*args):
            return len(json.loads(self.biwak(*args, "--json").stdout))

        self.assertEqual(count("todos", "--list", self.list.pk, "--completed"), 5)
        self.assertEqual(count("todos"), 5)
        self.assertEqual(count("todos", "--completed"), 5)
        data = json.loads(
            self.biwak("todos", "show", todos[0].pk, "--comments", "--json").stdout
        )
        self.assertEqual(len(data["comments"]), 5)
        for todo in todos[:6]:
            ops.reopen(todo, actor=self.ada)
        self.assertEqual(count("todos"), 10)

    @patch.object(biwak_cli.core, "MAX_PAGE_SIZE", 2)
    def test_pages_follow_next_with_its_order(self):
        """The board's order changed between two pages: the next one is
        read in the first's (decided 2026-12-09, verification round 22)"""
        from biwak.files.operations import set_messages_order

        old = ops.create_message(project=self.project, title="Old", creator=self.ada)
        Item.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - dt.timedelta(days=1)
        )
        ops.refresh_message_activity(old)
        for n in range(3):
            ops.create_message(project=self.project, title=f"M{n}", creator=self.ada)
        ops.add_comment(old, author=self.ada, content="Still on?")
        request = biwak_cli.core.request
        calls = []

        def changing(*args, **kwargs):
            calls.append(args)
            if len(calls) == 2:
                set_messages_order(self.project, "newest", actor=self.ada)
            return request(*args, **kwargs)

        self.biwak("me")  # logs in
        with patch.object(biwak_cli.core, "request", changing):
            data = json.loads(
                self.biwak("messages", "--project", self.project.pk, "--json").stdout
            )
        titles = [m["title"] for m in data]
        self.assertEqual(titles[:2], ["Old", "M2"])
        self.assertEqual(len(titles), len(set(titles)))

    def test_no_content(self):
        """request() decoded every answer as JSON: a 204 crashed"""
        group = ops.create_group(todolist=self.list.todolist, title="Later")
        self.biwak("me")  # logs in
        self.assertIsNone(biwak_cli.core.request("DELETE", f"groups/{group.pk}/"))
        self.assertFalse(self.list.todolist.groups.exists())

    def test_groups(self):
        """Groups with their colors (specs/core.md, "Group colors")"""
        output = self.biwak(
            "groups", "create", self.list.pk, "Later", "--color", "lake"
        )
        self.assertIn("Later (Lake)", output.output)
        group = self.list.todolist.groups.get()
        self.assertEqual(group.color, "lake")
        self.biwak("groups", "create", self.list.pk, "Soon")
        listed = self.biwak("groups", "--list", self.list.pk).output
        self.assertIn("Later", listed)
        self.assertIn("Lake", listed)
        output = self.biwak("groups", "update", group.pk, "--color", "none").output
        self.assertIn("Later (no color)", output)
        data = json.loads(
            self.biwak(
                "groups", "update", group.pk, "--title", "Next", "--color", "berry",
                "--index", "1", "--json",
            ).stdout
        )  # fmt: skip
        self.assertEqual(
            (data["title"], data["color"], data["position"]), ("Next", "berry", 2)
        )
        result = self.biwak("groups", "update", group.pk, "--color", "amber")
        self.assertEqual(result.exit_code, 2)
        # A backlog keeps its untouched to-dos for a year (specs/stale-todos.md)
        output = self.biwak("groups", "update", group.pk, "--keep-for-a-year").output
        self.assertIn("untouched to-dos kept for a year", output)
        group.refresh_from_db()
        self.assertEqual(group.stale_after, 365)
        self.biwak("groups", "update", group.pk, "--no-keep-for-a-year")
        group.refresh_from_db()
        self.assertEqual(group.stale_after, 90)
        self.biwak("groups", "create", self.list.pk, "Ideas", "--keep-for-a-year")
        ideas = self.list.todolist.groups.get(title="Ideas")
        self.assertEqual(ideas.stale_after, 365)
        ideas.delete()
        self.assertEqual(self.biwak("groups", "update", group.pk).exit_code, 2)
        self.assertEqual(self.biwak("groups").exit_code, 2)
        self.biwak("groups", "delete", group.pk)
        self.assertEqual(
            list(self.list.todolist.groups.values_list("title", flat=True)), ["Soon"]
        )

    def test_repeat(self):
        result = self.biwak(
            "todos", "create", self.list.pk, "Pay rent", "--due", "2026-11-20",
            "--repeat", "monthly", "--json",
        )  # fmt: skip
        data = json.loads(result.stdout)
        self.assertEqual(data["recurrence"], "FREQ=MONTHLY;BYMONTHDAY=20")
        self.assertIn(
            "Repeats: the 20th of every month",
            self.biwak("todos", "show", data["id"]).output,
        )
        # Stored and shown in the canonical form (decided 2026-11-21)
        result = self.biwak(
            "todos",
            "update",
            data["id"],
            "--repeat",
            "FREQ=WEEKLY;BYDAY=TH,MO",
            "--json",
        )
        self.assertEqual(
            json.loads(result.stdout)["recurrence"], "FREQ=WEEKLY;BYDAY=MO,TH"
        )
        self.assertEqual(
            Item.objects.get(pk=data["id"]).todo.recurrence, "FREQ=WEEKLY;BYDAY=MO,TH"
        )
        self.biwak("todos", "update", data["id"], "--repeat", "none")
        self.assertEqual(Item.objects.get(pk=data["id"]).todo.recurrence, "")
        result = self.biwak("todos", "update", data["id"], "--repeat", "sometimes")
        self.assertEqual(result.exit_code, 1)

    def test_project_colors(self):
        from biwak.accounts.models import Color

        # The CLI has its own copy of the palette's names
        self.assertEqual(biwak_cli.core.PALETTE, Color.values)
        output = self.biwak(
            "projects", "update", self.project.pk, "--color", "lake"
        ).output
        self.assertIn("Lake", output)
        self.project.refresh_from_db()
        self.assertEqual(self.project.color, "lake")
        self.assertIn("Lake", self.biwak("projects").output)
        data = json.loads(
            self.biwak(
                "projects", "update", self.project.pk, "--color", "none", "--json"
            ).output
        )
        self.assertEqual((data["color"], data["color_name"]), ("", ""))
        # Not a color of the palette
        self.assertNotEqual(
            self.biwak(
                "projects", "update", self.project.pk, "--color", "amber"
            ).exit_code,
            0,
        )
        self.assertNotEqual(
            self.biwak("projects", "update", self.project.pk).exit_code, 0
        )
        data = json.loads(
            self.biwak("projects", "create", "Camp", "--color", "bark", "--json").output
        )
        self.assertEqual(data["color"], "bark")
        data = json.loads(self.biwak("projects", "create", "Other", "--json").output)
        self.assertNotEqual(data["color"], "")

    def test_project_colors_are_staff_only(self):
        client = person("Kim", client=True)
        self.project.memberships.create(user=client)
        self.ada = client
        result = self.biwak("projects", "update", self.project.pk, "--color", "lake")
        self.assertNotEqual(result.exit_code, 0)
        self.project.refresh_from_db()
        self.assertEqual(self.project.color, "")

    def test_checklists(self):
        todo = ops.create_todo(
            todolist=self.list,
            title="Pack",
            creator=self.ada,
            notes="- [x] tent\n- [ ] stove",
        )
        self.assertIn("Checklist: 1/2", self.biwak("todos", "show", todo.pk).output)
        data = json.loads(self.biwak("todos", "show", todo.pk, "--json").stdout)
        self.assertEqual((data["checklist_done"], data["checklist_total"]), (1, 2))
        self.assertIn('type="checkbox"', data["notes_html"])
        # Editing the text changes the count
        self.biwak("todos", "update", todo.pk, "--notes", "- [x] a\n- [x] b\n- [x] c")
        self.assertIn("Checklist: 3/3", self.biwak("todos", "show", todo.pk).output)
        plain = ops.create_todo(todolist=self.list, title="Plain", creator=self.ada)
        self.assertNotIn("Checklist", self.biwak("todos", "show", plain.pk).output)

    def test_todos_across_projects(self):
        other = project("Other", members=[self.ada])
        other_list = ops.create_list(project=other, title="Chores", creator=self.ada)
        ops.create_todo(
            todolist=self.list,
            title="Mine",
            creator=self.ada,
            assignees=[self.ada],
            due_on=dt.date(2020, 1, 1),
        )
        ops.create_todo(todolist=self.list, title="Nobodys", creator=self.ada)
        ops.create_todo(todolist=other_list, title="Elsewhere", creator=self.ada)
        output = self.biwak("todos").output
        # By project, with headings
        for title in [
            "Mine",
            "Nobodys",
            "Elsewhere",
            "Website",
            "Launch",
            "2020-01-01",
        ]:
            self.assertIn(title, output)
        self.assertNotIn("Website / Launch", output)
        self.assertLess(output.index("Other"), output.index("Website"))
        self.assertLess(output.index("Chores"), output.index("Elsewhere"))
        self.assertLess(output.index("Website"), output.index("Launch"))
        # By due date: a column with project and list
        output = self.biwak("todos", "--by-due").output
        for title in ["Mine", "Website / Launch", "Other / Chores"]:
            self.assertIn(title, output)
        self.assertLess(output.index("Mine"), output.index("Nobodys"))
        output = self.biwak("todos", "--mine").output
        self.assertIn("Mine", output)
        self.assertNotIn("Nobodys", output)
        output = self.biwak("todos", "--project", other.pk).output
        self.assertIn("Elsewhere", output)
        self.assertNotIn("Mine", output)
        output = self.biwak("todos", "--due", "overdue").output
        self.assertIn("Mine", output)
        self.assertNotIn("Elsewhere", output)
        data = json.loads(self.biwak("todos", "--due", "none", "--json").stdout)
        self.assertEqual({t["title"] for t in data}, {"Nobodys", "Elsewhere"})
        self.assertEqual(data[0]["due_group"], "none")
        for group in ["next_week", "later"]:
            result = self.biwak("todos", "--due", group, "--json")
            self.assertEqual(result.exit_code, 0, group)
            self.assertEqual(json.loads(result.stdout), [])
        self.assertEqual(
            self.biwak("todos", "--list", self.list.pk, "--project", 1).exit_code, 1
        )
        self.assertEqual(
            self.biwak("todos", "--list", self.list.pk, "--by-due").exit_code, 1
        )
        # The list's own to-dos stay
        self.assertIn("Nobodys", self.biwak("todos", "--list", self.list.pk).output)

    def test_todos_assigned_by_me(self):
        ops.create_todo(
            todolist=self.list, title="Mine", creator=self.ada, assignees=[self.ada]
        )
        ops.create_todo(todolist=self.list, title="Nobodys", creator=self.ada)
        eve = person("Zoe")
        Membership.objects.create(project=self.project, user=eve)
        ops.create_todo(
            todolist=self.list, title="Theirs", creator=eve, assignees=[eve]
        )
        ops.create_todo(
            todolist=self.list, title="Given", creator=self.ada, assignees=[eve]
        )
        # To anybody else: not what Ada gave herself
        output = self.biwak("todos", "--assigned-by-me").output
        self.assertIn("Given", output)
        self.assertNotIn("Mine", output)
        self.assertNotIn("Theirs", output)
        self.assertNotIn("Nobodys", output)
        output = self.biwak("todos", "--assigned-by-me", "--mine").output
        self.assertIn("Mine", output)
        self.assertNotIn("Given", output)
        data = json.loads(self.biwak("todos", "--assigned-by-me", "--json").stdout)
        self.assertEqual({t["title"] for t in data}, {"Given"})
        self.assertEqual(data[0]["assignees"][0]["assigned_by"]["id"], self.ada.pk)
        self.assertEqual(
            self.biwak("todos", "--list", self.list.pk, "--assigned-by-me").exit_code, 1
        )

    def test_optional_arguments_show_in_brackets(self):
        for command, usage in [
            (["todos", "move"], "move [OPTIONS] [TODO]..."),
            (["checkins", "resume"], "resume [OPTIONS] [QUESTION]"),
        ]:
            with self.subTest(command=command):
                self.assertIn(usage, self.biwak(*command, "--help").output)

    def test_read_only_and_errors(self):
        result = self.biwak("todos", "create", self.list.pk, "Nope", access="read")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("only allows reading", result.output)
        result = self.biwak("todos", "show", 999999)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("404", result.output)

    def test_logout(self):
        self.biwak("logout")
        self.assertFalse(APIToken.objects.exists())

    def test_an_old_cli_logs_out(self):
        """Revoking the current token is exempt from ``MINIMUM`` (decided
        2026-11-29 by the user, verification round 5: a 426, the token
        stayed); everything else still refuses it"""
        with patch.object(biwak_cli.core, "VERSION", "0.1.0"):
            result = self.biwak("me")
            self.assertIn("too old", result.output)
            APIToken.objects.all().delete()
            result = self.biwak("logout")
        self.assertIn("Logged out from", result.output)
        self.assertFalse(APIToken.objects.exists())

    def test_a_cli_without_the_merge_key_is_too_old(self):
        """``MINIMUM`` 0.94.0 (verification round 9): older CLIs merge
        projects without the plan's key and are refused over and over
        (0.87.0 before: ``projects --discover``)"""
        for version, refused in [("0.86.9", True), ("0.93.0", True), ("0.94.0", False)]:
            with (
                self.subTest(version=version),
                patch.object(biwak_cli.core, "VERSION", version),
            ):
                self.assertEqual("too old" in self.biwak("me").output, refused)

    def test_lists_merge(self):
        """Says first what it does with the plan's key, then merges
        (specs/merging-lists.md)"""
        tasks = ops.create_list(project=self.project, title="Tasks", creator=self.ada)
        ops.create_todo(todolist=tasks, title="Water", creator=self.ada)
        result = self.biwak("lists", "merge", tasks.pk, "--into", self.list.pk)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Moves 1 open to-do to Launch.", result.output)
        self.assertIn("Then Tasks goes to the trash, empty.", result.output)
        key = ops.list_merge_plan(tasks, self.list).key()
        self.assertIn(f"Add --confirm {key} to merge.", result.output)
        result = self.biwak(
            "lists", "merge", tasks.pk, "--into", self.list.pk, "--confirm", key
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.output, f"Merged #{tasks.pk} into #{self.list.pk} Launch.\n"
        )
        self.assertEqual(Item.objects.get(title="Water").parent_id, self.list.pk)

    def test_attach(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        plan = Path(directory.name) / "plan.pdf"
        plan.write_bytes(b"%PDF-1.7")
        sketch = Path(directory.name) / "sketch.png"
        sketch.write_bytes(b"\x89PNG\r\n")

        result = self.biwak(
            "todos",
            "create",
            self.list.pk,
            "Pitch the tent",
            "--attach",
            plan,
            "--json",
        )
        data = json.loads(result.stdout)
        attachment = Attachment.objects.get()
        self.assertEqual(attachment.item_id, data["id"])
        self.assertEqual(data["notes"], f"[plan.pdf](attachment:{attachment.key})")

        self.biwak("todos", "update", data["id"], "--attach", sketch)
        notes = Item.objects.get(pk=data["id"]).todo.notes
        self.assertIn("[plan.pdf]", notes)
        self.assertIn("![sketch.png]", notes)

        self.biwak(
            "todos", "comment", data["id"], "Both", "--attach", plan, "--attach", sketch
        )
        comment = Comment.objects.get()
        self.assertTrue(comment.content.startswith("Both\n\n[plan.pdf](attachment:"))
        self.assertEqual(Attachment.objects.filter(item_id=data["id"]).count(), 4)

    def test_attach_after_an_open_fence(self):
        """The fence is closed first, as below a mail's text (decided
        2026-12-08 by the user, verification round 20: the reference was
        code, the file deleted the next day)"""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        plan = Path(directory.name) / "plan.pdf"
        plan.write_bytes(b"%PDF-1.7")
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        self.biwak(
            "todos", "comment", todo.pk, "The log:\n\n~~~~\nerror 42", "--attach", plan
        )
        attachment = Attachment.objects.get()
        self.assertEqual(
            Comment.objects.get().content,
            f"The log:\n\n~~~~\nerror 42\n~~~~\n\n[plan.pdf](attachment:{attachment.key})",
        )
        self.assertEqual(attachment.item_id, todo.pk)

    def test_closed_as_the_server_closes(self):
        from biwak.files import references

        for text in [
            "Plain",
            "```\ncode",
            "```\ncode\n```",
            "- item\n\n  ```\n  code",
            "> ```\n> quoted",
            "````\n```\nstill",
            "    indented",
            "```js\nlet a",
        ]:
            with self.subTest(text):
                self.assertEqual(biwak_cli.core.closed(text), references.closed(text))

    def test_notifications(self):
        output = self.biwak("notifications").output
        self.assertIn("Level: everything", output)
        self.assertIn("Delivery: each", output)
        self.biwak("notifications", "--level", "concerns_me", "--delivery", "digest")
        self.ada.refresh_from_db()
        self.assertEqual(
            (self.ada.notification_level, self.ada.mail_delivery),
            ("concerns_me", "digest"),
        )
        data = json.loads(self.biwak("notifications", "--json").stdout)
        self.assertEqual(
            data,
            {
                "level": "concerns_me",
                "delivery": "digest",
                "lantern_in_favicon": True,
                "quiet_hours": False,
                "working_days": [0, 1, 2, 3, 4],
                "working_from": "08:00:00",
                "working_until": "18:00:00",
                "time_zone": "Europe/Zurich",
            },
        )
        self.biwak("notifications", "--delivery", "none")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.mail_delivery, "none")
        self.biwak("notifications", "--delivery", "digest")

        # A project's and an item's own level
        project_id = self.project.pk
        self.assertIn(
            "Level: as usual",
            self.biwak("notifications", "--project", project_id).output,
        )
        self.biwak("notifications", "--project", project_id, "--level", "concerns_me")
        self.assertIn(
            "Level: concerns_me",
            self.biwak("notifications", "--project", project_id).output,
        )
        self.biwak("notifications", "--project", project_id, "--level", "default")
        self.assertFalse(LevelOverride.objects.exists())
        result = self.biwak(
            "notifications", "--item", self.list.pk, "--level", "everything", "--json"
        )
        self.assertEqual(
            json.loads(result.stdout), {"item_id": self.list.pk, "level": "everything"}
        )

        # Mistakes
        for args in [
            ["--project", project_id, "--item", self.list.pk],
            ["--project", project_id, "--delivery", "each"],
            ["--project", project_id, "--quiet-hours", "on"],
            ["--level", "default"],
        ]:
            self.assertEqual(self.biwak("notifications", *args).exit_code, 1)
        # Somebody else's project
        other = project("Other", all_access=False)
        result = self.biwak("notifications", "--project", other.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("404", result.output)


class CLIEventsWithoutActorTest(CLITest):
    """Biwak itself acts without an actor (stale to-dos marked obsolete,
    specs/stale-todos.md; the importer): the API answers ``"actor": null``
    and the CLI names it "Biwak", as the pages do"""

    def setUp(self):
        super().setUp()
        self.cleo = person("Cleo")
        self.todo = ops.create_todo(todolist=self.list, title="Old", creator=self.cleo)
        subscribe(self.ada, self.todo)
        with self.captureOnCommitCallbacks(execute=True):
            ops.mark_obsolete(self.todo, actor=None)

    def test_feed(self):
        result = self.biwak("feed", "--project", self.project.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertRegex(result.output, r"Biwak +marked obsolete")

    def test_lantern(self):
        result = self.biwak("lantern")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertRegex(result.output, r"Biwak +marked obsolete")

    def test_todos_show(self):
        """A completion by nobody (the importer; decided 2026-11-28 by the
        user, verification round 2: it said "somebody")"""
        todo = ops.create_todo(todolist=self.list, title="Done", creator=self.cleo)
        ops.complete(todo, actor=self.cleo)
        Event.objects.filter(item=todo, action=Action.COMPLETED).update(actor=None)
        result = self.biwak("todos", "show", todo.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Completed by Biwak,", result.output)


class CLIRefusalsNameOptionsTest(CLITest):
    """Where the API says what to send, the CLI names its own options
    (decided 2026-11-28 by the user, verification round 2)"""

    def setUp(self):
        super().setUp()
        self.cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=self.cleo)
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        self.lonely = project("Lonely", members=[self.ada])

    def refused(self, *args):
        result = self.biwak(*args)
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertNotIn("Send", result.output)
        self.assertNotIn("“", result.output)
        return result.output

    def test_moves(self):
        shown = "Makes 1 to-do and 0 comments visible to 1 client."
        output = self.refused("todos", "move", self.todo.pk, "--list", self.list.pk)
        self.assertEqual(
            output, f"400: {shown} Add --show-to-clients to move anyway.\n"
        )
        elsewhere = ops.create_list(
            project=self.lonely, title="Elsewhere", creator=self.ada, visible=True
        )
        visible = ops.create_todo(todolist=self.list, title="Open", creator=self.ada)
        ops.assign(visible, [self.cleo], actor=self.ada)
        output = self.refused("todos", "move", visible.pk, "--list", elsewhere.pk)
        self.assertRegex(output, r"Add --confirm \w+ to move\.")
        folder = ops.create_folder(
            project=self.project, title="Specs", creator=self.ada, visible=True
        )
        doc = ops.create_doc(project=self.project, title="Notes", creator=self.ada)
        output = self.refused("folders", "move", doc.pk, folder.pk)
        self.assertIn("Add --show-to-clients to move anyway.", output)
        output = self.refused("items", "move", self.list.pk, "--to", self.lonely.pk)
        self.assertRegex(output, r"Add --confirm \w+ to move\.")

    def test_move_changed_under_the_locks(self):
        """Asked again with the new key (verification round 11)"""
        visible = ops.create_todo(todolist=self.list, title="Open", creator=self.ada)
        key = ops.move_key(self.list, self.lonely)
        real = ops.move_to_project

        def meanwhile(*args, **kwargs):
            with locks.meanwhile():
                ops.assign(visible, [self.cleo], actor=self.ada)
            return real(*args, **kwargs)

        with patch.object(ops, "move_to_project", meanwhile):
            output = self.refused(
                "items", "move", self.list.pk, "--to", self.lonely.pk, "--confirm", key
            )
        self.assertIn("changed meanwhile", output)
        self.assertRegex(output, r"Add --confirm \w+ to move\.")
        self.assertNotIn(key, output)

    def test_link_in_an_archived_project(self):
        """Refused with the API's text (decided 2026-11-29 by the user,
        verification round 11)"""
        project_ops.archive_project(self.lonely, actor=self.ada)
        output = self.refused("links", "create", self.lonely.pk, "https://example.org")
        self.assertEqual(output, "400: Nothing can be added to an archived project.\n")

    def test_visible_in_a_project_without_clients(self):
        reason = "This project has no clients: what's created in it is internal."
        pk = self.lonely.pk
        for args, option in [
            (("messages", "create", pk, "News", "Hi", "--visible"), "--visible"),
            (("folders", "create", pk, "Specs", "--visible"), "--visible"),
            (("docs", "create", pk, "Notes", "Hi", "--visible"), "--visible"),
            (("links", "create", pk, "https://example.org", "--clients"), "--clients"),
            (
                ("checkins", "create", pk, "How?", "--schedule", "weekly",
                 "--time", "09:00", "--clients"),
                "--clients",
            ),
            (("lists", "copy", self.list.pk, "--to", pk, "--visible"), "--visible"),
            (("files", "upload", pk, __file__, "--visible"), "--visible"),
        ]:  # fmt: skip
            with self.subTest(args=args[:2]):
                output = self.refused(*args)
                self.assertTrue(
                    output.endswith(f"400: {reason} Leave out {option}.\n"), output
                )


class CLIInvalidNamesOptionsTest(CLITest):
    """What the API's schema refuses (422) names the command's options and
    arguments, not the API's fields (decided 2026-11-28 by the user,
    verification round 3)"""

    def invalid(self, *args):
        result = self.biwak(*args)
        self.assertEqual(result.exit_code, 1, result.output)
        return result.output

    def test_options(self):
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        output = self.invalid(
            "todos", "create", self.list.pk, "Stove", "--due", "2026-13-01"
        )
        self.assertTrue(output.startswith("--due: "), output)
        output = self.invalid("todos", "update", todo.pk, "--starts", "someday")
        self.assertTrue(output.startswith("--starts: "), output)
        output = self.invalid("todos", "dates", todo.pk, "--shift", "99999")
        self.assertTrue(output.startswith("--shift: "), output)
        output = self.invalid(
            "lists", "copy", self.list.pk, "--to", self.project.pk, "--shift", "99999"
        )
        self.assertTrue(output.startswith("--shift: "), output)
        question = self.biwak(
            "checkins", "create", self.project.pk, "How?", "--schedule", "weekly",
            "--time", "09:00", "--json",
        ).stdout  # fmt: skip
        question_id = json.loads(question)["id"]
        output = self.invalid("checkins", "update", question_id, "--time", "25:00")
        self.assertTrue(output.startswith("--time: "), output)

    def test_arguments(self):
        output = self.invalid("people", "rename", self.ada.pk, " ")
        self.assertTrue(output.startswith("NAME: "), output)
        output = self.invalid("todos", "create", self.list.pk, " ")
        self.assertTrue(output.startswith("TITLE: "), output)


class CLIListsAndVisibilityTest(CLITest):
    """Creating a to-do list, switching an item's visibility (decided
    2026-11-28 by the user, verification round 3)"""

    def setUp(self):
        super().setUp()
        self.cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=self.cleo)

    def test_lists_create(self):
        output = self.biwak(
            "lists", "create", self.project.pk, "Packing", "--description", "*All*"
        ).output
        created = Item.objects.get(title="Packing")
        self.assertTrue(output.startswith(f"Created #{created.pk} Packing: "))
        self.assertTrue(output.endswith(f"{created.get_absolute_url()}\n"), output)
        self.assertFalse(created.is_client_visible)
        self.assertEqual(TodoList.objects.get(item=created).description, "*All*")
        data = json.loads(
            self.biwak(
                "lists", "create", self.project.pk, "Shared", "--visible", "--json"
            ).stdout
        )
        self.assertTrue(data["visible_to_clients"])
        output = self.biwak(
            "lists", "create", self.project.pk, "Again", "--visible"
        ).output
        self.assertIn("[clients]", output)
        # Clients don't create lists
        result = self.biwak("lists", "create", self.project.pk, "Mine", user=self.cleo)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("403: Only staff create lists.", result.output)
        # No clients, no switch
        lonely = project("Lonely", members=[self.ada])
        result = self.biwak("lists", "create", lonely.pk, "Plans", "--visible")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Leave out --visible.", result.output)

    def test_items_visibility(self):
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        # Showing asks first, like "Show to clients…" (decided 2026-11-28 by
        # the user, verification round 3)
        result = self.biwak("items", "show-to-clients", internal.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(
            result.output,
            "400: Makes this list, 0 to-dos and 0 comments visible to 1 client."
            " Add --show-to-clients to show it anyway.\n",
        )
        internal.refresh_from_db()
        self.assertFalse(internal.is_client_visible)
        result = self.biwak(
            "items", "show-to-clients", internal.pk, "--show-to-clients"
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(
            f"#{internal.pk} Internal is visible to clients. [clients]", result.output
        )
        internal.refresh_from_db()
        self.assertTrue(internal.is_client_visible)
        data = json.loads(
            self.biwak("items", "hide-from-clients", internal.pk, "--json").stdout
        )
        self.assertFalse(data["visible_to_clients"])
        internal.refresh_from_db()
        self.assertFalse(internal.is_client_visible)
        # Only items with a switch, only staff
        todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        result = self.biwak("items", "hide-from-clients", todo.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("400: ", result.output)
        result = self.biwak("items", "hide-from-clients", self.list.pk, user=self.cleo)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("403: Only staff can change what clients see.", result.output)

    def test_items_trash_and_restore(self):
        """Decided 2026-11-29 by the user, verification round 5: the API
        had them, the CLI didn't"""
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        tent = ops.create_todo(todolist=internal, title="Tent", creator=self.ada)
        output = self.biwak("items", "trash", tent.pk).output
        self.assertEqual(output, f"Moved #{tent.pk} Tent to the trash.\n")
        self.assertEqual(Item.objects.get(pk=tent.pk).status, ItemStatus.TRASHED)
        # Clients only what they created
        result = self.biwak("items", "trash", self.list.pk, user=self.cleo)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("403: You can only trash what you created.", result.output)
        # Restoring into a place clients see now asks first
        ops.set_visibility(internal, visible=True, actor=self.ada)
        result = self.biwak("items", "restore", tent.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("visible to 1 client", result.output)
        self.assertIn("Add --show-to-clients to restore it anyway.", result.output)
        self.assertEqual(Item.objects.get(pk=tent.pk).status, ItemStatus.TRASHED)
        output = self.biwak("items", "restore", tent.pk, "--show-to-clients").output
        self.assertEqual(output, f"Restored #{tent.pk} Tent. [clients]\n")
        self.assertEqual(Item.objects.get(pk=tent.pk).status, ItemStatus.ACTIVE)
        data = json.loads(self.biwak("items", "trash", tent.pk, "--json").stdout)
        self.assertEqual(data["id"], tent.pk)
        result = self.biwak("items", "restore", tent.pk, user=self.cleo)
        self.assertIn("403: Only staff restore from the trash.", result.output)

    def test_trash(self):
        """A project's trash (decided 2026-11-29 by the user, verification
        round 6: the API had it, the CLI didn't)"""
        self.assertEqual(
            self.biwak("trash", "--project", self.project.pk).output,
            "The trash is empty.\n",
        )
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        ops.create_todo(todolist=internal, title="Tent", creator=self.ada)
        tarp = ops.create_todo(todolist=self.list, title="Tarp", creator=self.ada)
        ops.trash(internal, actor=self.ada)
        ops.trash(tarp, actor=self.ada)
        output = self.biwak("trash", "--project", self.project.pk).output
        self.assertIn(f"{internal.pk}  list  Internal", output)
        self.assertIn(f"{tarp.pk}  todo  Tarp", output)
        tarp_line = next(line for line in output.splitlines() if "Tarp" in line)
        self.assertIn("[clients]", tarp_line)
        # Not what went with its list
        self.assertNotIn("Tent", output)
        data = json.loads(
            self.biwak("trash", "--project", self.project.pk, "--json").stdout
        )
        self.assertEqual({d["id"] for d in data}, {internal.pk, tarp.pk})
        result = self.biwak("trash")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Missing option '--project'", result.output)
        result = self.biwak("trash", "--project", self.project.pk, user=self.cleo)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("403: Only staff see the trash.", result.output)

    def test_clients_dont_keep_todos_open(self):
        """Keeping a stale to-do open is staff's (decided 2026-12-04 by the
        user, specs/stale-todos.md)"""
        tent = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        tarp = ops.create_todo(todolist=self.list, title="Tarp", creator=self.ada)
        Todo.objects.filter(item__in=[tent, tarp]).update(
            stale_warned_at=timezone.now()
        )
        for ids in [[tent.pk], [tent.pk, tarp.pk]]:
            result = self.biwak("todos", "keep", *ids, user=self.cleo)
            self.assertEqual(result.exit_code, 1)
            self.assertIn("403: Only staff keep to-dos open.", result.output)
        self.assertEqual(Todo.objects.filter(stale_warned_at__isnull=False).count(), 2)
        self.assertIn("(staff)", self.biwak("todos", "keep", "--help").output)

    def test_doc_versions(self):
        """A doc's versions and restoring one (decided 2026-11-29 by the
        user, verification round 6)"""
        from biwak.files import operations as file_ops

        doc = ops.create_doc(
            project=self.project, title="Minutes", content="One", creator=self.ada
        )
        file_ops.update_doc(
            doc, actor=self.ada, content="# Minutes\n\nTwo", new_version=True
        )
        old, current = doc.doc.versions.last(), doc.doc.versions.first()
        output = self.biwak("docs", "versions", doc.pk).output
        lines = output.splitlines()
        self.assertTrue(lines[1].startswith(f"{current.pk}  Minutes"), output)
        self.assertIn("current", lines[1])
        self.assertTrue(lines[2].startswith(f"{old.pk}  Minutes"), output)
        self.assertIn("Ada", lines[2])
        self.assertNotIn("current", lines[2])
        data = json.loads(self.biwak("docs", "versions", doc.pk, "--json").stdout)
        self.assertEqual([d["id"] for d in data], [current.pk, old.pk])
        result = self.biwak("docs", "restore-version", doc.pk, old.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(
            result.output, f"Restored version #{old.pk} of #{doc.pk} Minutes.\n"
        )
        doc.doc.refresh_from_db()
        self.assertEqual(doc.doc.content, "# Minutes\n\nOne")
        # The current one is refused (the API's 400)
        newest = doc.doc.versions.first().pk
        result = self.biwak("docs", "restore-version", doc.pk, newest, "--json")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("400: That's the doc's current version.", result.output)
        result = self.biwak("docs", "versions")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Missing argument 'DOC'", result.output)
        result = self.biwak("docs", "versions", self.list.pk)
        self.assertEqual(result.exit_code, 1)


class CLITimesTest(CLITest):
    """The API's timestamps in the installation's time zone, which the API
    names in a header; the machine's without it (decided 2026-11-28 by the
    user, verification round 2: the CLI cut UTC timestamps)"""

    def test_in_the_installations_zone(self):
        self.biwak("me")
        self.assertEqual(
            biwak_cli.core.when("2026-07-01T07:05:09.123Z"), "2026-07-01 09:05"
        )
        self.assertEqual(
            biwak_cli.core.when("2026-12-31T23:30:00Z"), "2027-01-01 00:30"
        )
        self.assertEqual(
            biwak_cli.core.when("2026-12-31T23:30:00Z", date=True), "2027-01-01"
        )
        self.assertEqual(biwak_cli.core.when(None), "")

    def test_the_feed(self):
        ops.create_todo(todolist=self.list, title="Late", creator=self.ada)
        Event.objects.update(
            created_at=dt.datetime(2026, 11, 27, 23, 30, tzinfo=dt.UTC)
        )
        output = self.biwak("feed", "--project", self.project.pk).output
        self.assertIn("2026-11-28 00:30", output)

    def test_without_the_header_the_machines(self):
        with (
            patch.object(biwak_cli.core, "_zone", None),
            patch.dict("os.environ", {"TZ": "America/New_York"}),
        ):
            import time

            time.tzset()
            self.addCleanup(time.tzset)
            self.assertEqual(
                biwak_cli.core.when("2026-07-01T07:05:00Z"), "2026-07-01 03:05"
            )


class CLIChecklistsTest(CLITest):
    """Ticking a box in place (decided 2026-11-28 by the user,
    verification round 2)"""

    def setUp(self):
        super().setUp()
        self.todo = ops.create_todo(
            todolist=self.list,
            title="Pack",
            creator=self.ada,
            notes="- [ ] tent\n- [x] stove",
        )

    def test_list_and_tick(self):
        output = self.biwak("checklists", "--item", self.todo.pk).output
        self.assertIn("0 [ ] tent", output)
        self.assertIn("1 [x] stove", output)
        self.assertIn("Version: ", output)
        result = self.biwak("checklists", "tick", self.todo.pk, 0)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Ticked 0 of #", result.output)
        self.todo.todo.refresh_from_db()
        self.assertEqual(self.todo.todo.notes, "- [x] tent\n- [x] stove")
        data = json.loads(
            self.biwak(
                "checklists", "tick", self.todo.pk, 1, "--uncheck", "--json"
            ).stdout
        )
        self.assertEqual(data["checklist_done"], 1)
        # A version from before: the text changed since
        result = self.biwak(
            "checklists", "tick", self.todo.pk, 0, "--version", "0123456789abcdef"
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("409: Changed by you", result.output)

    def test_a_comments_boxes(self):
        comment = ops.add_comment(self.todo, author=self.ada, content="- [ ] call")
        args = ("--comment", comment.pk)
        self.assertIn(
            "0 [ ] call", self.biwak("checklists", "--item", self.todo.pk, *args).output
        )
        self.biwak("checklists", "tick", self.todo.pk, 0, *args)
        comment.refresh_from_db()
        self.assertEqual(comment.content, "- [x] call")


class CLIImageTest(CLITest):
    def picture(self):
        from biwak.accounts.test_images import picture

        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [f.unlink() for f in directory.iterdir()])
        path = directory / "ada.png"
        path.write_bytes(picture())
        return path

    def test_setting_and_removing_the_profile_image(self):
        path = self.picture()
        result = self.biwak("me", "image", path)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(
            f"Your profile image: {settings.BASE_URL}/accounts/people/", result.output
        )
        self.ada.refresh_from_db()
        self.assertTrue(self.ada.image)
        data = json.loads(self.biwak("me", "--json").output)
        self.assertTrue(data["image_url"].endswith(self.ada.image_url))
        result = self.biwak("me", "image", "--remove")
        self.assertIn("Removed your profile image.", result.output)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.image, "")

    def test_json(self):
        data = json.loads(self.biwak("me", "image", self.picture(), "--json").output)
        self.assertIsNotNone(data["image_url"])

    def test_a_file_or_remove_but_not_both_or_neither(self):
        self.assertNotEqual(self.biwak("me", "image").exit_code, 0)
        self.assertNotEqual(
            self.biwak("me", "image", self.picture(), "--remove").exit_code, 0
        )

    def test_a_wrong_file_says_so(self):
        path = self.picture()
        path.write_bytes(b"text")
        result = self.biwak("me", "image", path)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("JPEG, PNG or WebP", result.output)


class CLIExpiredLoginTest(CLITest):
    """An expired token, in a terminal: the CLI logs in again through the
    browser and repeats the request (found 2026-11-28, verification round
    2: the repeat sent the file read to its end, an empty upload)"""

    def run_expired(self, *args):
        from types import SimpleNamespace

        biwak_cli.core.write_config({
            "url": "http://testserver",
            "token": "biwak_expired",
            "access": "write",
        })

        def browser_login(url, access):
            _token, secret = APIToken.create_for(
                user=self.ada, title="T", access=access
            )
            biwak_cli.core.save_login(url, secret, access)
            return secret

        terminal = SimpleNamespace(
            stdin=SimpleNamespace(isatty=lambda: True), stderr=sys.stderr, exit=sys.exit
        )
        with (
            patch.object(biwak_cli.core, "browser_login", browser_login),
            patch.object(biwak_cli.core, "sys", terminal),
        ):
            result = CliRunner().invoke(biwak_cli.cli, [str(a) for a in args])
        if result.exception and not isinstance(result.exception, SystemExit):
            raise result.exception
        return result

    def test_the_repeated_upload_has_the_file(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "plan.txt"
        path.write_bytes(b"The whole plan")
        result = self.run_expired("files", "upload", self.project.pk, path)
        self.assertEqual(result.exit_code, 0, result.output)
        version = Item.objects.get(kind=Kind.FILE).upload.versions.get()
        self.assertEqual(version.size, len(b"The whole plan"))

    def test_a_look_before_a_change_renews_it_too(self):
        """``peek()`` (found 2026-11-29, verification round 9: the 401 read
        as a refusal, a completed to-do reported as marked obsolete)"""
        done = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        ops.complete(done, actor=self.ada)
        result = self.run_expired("todos", "obsolete", done.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("Marked", result.output)
        self.assertIn(f"#{done.pk} Tent was completed already.", result.output)


class CLIClientMarkersTest(CLITest):
    """Clients' CLI doesn't mark what they see "[clients]": everything they
    see is visible to them; ``--json`` keeps ``visible_to_clients``
    (decided 2026-12-13 by the user, verification round 27)"""

    def setUp(self):
        super().setUp()
        self.cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=self.cleo)
        self.todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        ops.add_comment(self.todo, author=self.ada, content="Which one?")
        self.message = ops.create_message(
            project=self.project,
            title="Kick-off",
            content="Monday",
            creator=self.ada,
            visible=True,
        )

    def outputs(self, user):
        return [
            self.biwak(*args, user=user).output
            for args in [
                ("lists", "--project", self.project.pk),
                ("todos", "show", self.todo.pk),
                ("comments", "--item", self.todo.pk),
                ("messages", "show", self.message.pk),
                ("subscriptions", "--item", self.todo.pk),
            ]
        ]

    def test_staff_see_the_marker(self):
        for output in self.outputs(self.ada):
            with self.subTest(output=output):
                self.assertIn("[clients]", output)
                self.assertNotIn("Error", output)

    def test_clients_dont(self):
        for output in self.outputs(self.cleo):
            with self.subTest(output=output):
                self.assertNotIn("[clients]", output)
        data = json.loads(
            self.biwak("todos", "show", self.todo.pk, "--json", user=self.cleo).stdout
        )
        self.assertTrue(data["visible_to_clients"])
        # Staff after a client in the same process see it again
        self.assertIn("[clients]", self.biwak("todos", "show", self.todo.pk).output)


@on_the_checkins_day
class CLIClientWarningsTest(CLITest):
    """A client's CLI doesn't warn "Clients can see this …": everything they
    see is visible to them; staff's still does (found 2026-12-13,
    verification round 28)"""

    def setUp(self):
        super().setUp()
        self.cleo = person("Cleo", client=True)
        self.bob = person("Bob")
        for user in [self.bob, self.cleo]:
            Membership.objects.create(project=self.project, user=user)
        self.todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )
        self.question = checkin_ops.create_question(
            project=self.project,
            title="How are you?",
            creator=self.ada,
            people=[self.ada, self.cleo],
            visible=True,
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        checkin_ops.ask_due(now=at("2027-03-22 09:00"))

    def warnings(self, user):
        """The warnings of commands clients may use too"""
        commands = [
            ("todos", "comment", self.todo.pk, "Which one?"),
            ("comments", "create", "--item", self.todo.pk, "And this?"),
            ("checkins", "answer", self.question.pk, "Fine"),
            ("messages", "create", self.project.pk, "News", "Hi", "--visible"),
            ("subscriptions", "add", self.todo.pk, "--people", self.bob.pk),
        ]
        warnings = []
        for args in commands:
            result = self.biwak(*args, user=user)
            self.assertEqual(result.exit_code, 0, result.output)
            warnings += [
                line for line in result.stderr.splitlines() if "Clients can see" in line
            ]
        return warnings

    def test_staff_are_warned(self):
        self.assertEqual(
            self.warnings(self.ada),
            [
                "Clients can see this comment.",
                "Clients can see this comment.",
                "Clients can see this answer.",
                "Clients can see this message.",
                "Clients can see this.",
            ],
        )

    def test_clients_arent(self):
        self.assertEqual(self.warnings(self.cleo), [])
        # Staff after a client in the same process are warned again
        result = self.biwak("todos", "comment", self.todo.pk, "Fine")
        self.assertIn("Clients can see this comment.", result.stderr)

    def test_staff_only_commands(self):
        """Docs and files: staff are warned after it's done, a client's
        refusal says no more"""
        result = self.biwak(
            "docs", "create", self.project.pk, "Notes", "Hi", "--visible"
        )
        self.assertIn("Clients can see this doc.", result.stderr)
        result = self.biwak("files", "upload", self.project.pk, __file__, "--visible")
        self.assertIn("Clients can see this file.", result.stderr)
        for args in [
            ("docs", "create", self.project.pk, "Notes", "Hi", "--visible"),
            ("files", "upload", self.project.pk, __file__, "--visible"),
        ]:
            with self.subTest(args=args[:2]):
                result = self.biwak(*args, user=self.cleo)
                self.assertNotEqual(result.exit_code, 0)
                self.assertNotIn("Clients can see", result.output)
