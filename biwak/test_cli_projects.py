"""The ``biwak projects`` command of projects-overview.md"""

import json
import re

from biwak import test_cli
from biwak.bookmarks import operations as bookmarks
from biwak.items import operations as ops
from biwak.items.models import Group
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.test_utils import person, project


class ProjectsCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.zebra = project("Zebra", members=[self.ada])
        Membership.objects.get_or_create(project=self.zebra, user=self.ada)

    def names(self, *args):
        return [
            p["name"]
            for p in json.loads(self.biwak("projects", "--json", *args).stdout)
        ]

    def test_favorites_marked_and_first(self):
        self.assertEqual(self.names("--order", "name"), ["Website", "Zebra"])
        bookmarks.add_bookmark(self.ada, project=self.zebra)
        self.assertEqual(self.names("--order", "name"), ["Zebra", "Website"])
        output = self.biwak("projects", "--order", "name").output
        lines = [line for line in output.splitlines() if "Zebra" in line]
        self.assertTrue(lines[0].lstrip().startswith("*"))
        website = [line for line in output.splitlines() if "Website" in line]
        self.assertFalse(website[0].lstrip().startswith("*"))

    def test_order_and_last_activity(self):
        data = json.loads(self.biwak("projects", "--json").stdout)
        self.assertTrue(all("last_activity_at" in p for p in data))
        self.assertTrue(all("is_bookmarked" in p for p in data))
        # The CLI test case's project has events, Zebra none: it comes last
        self.assertEqual(self.names("--order", "activity"), ["Website", "Zebra"])
        self.assertIn("20", self.biwak("projects").output)
        self.assertEqual(self.biwak("projects", "--order", "x").exit_code, 2)

    def test_discover(self):
        """The all-access projects Ada isn't in and hasn't bookmarked, as on
        the page (specs/projects-overview.md)"""
        project("Other")
        marked = project("Marked")
        bookmarks.add_bookmark(self.ada, project=marked)
        self.assertEqual(self.names("--order", "name"), ["Marked", "Website", "Zebra"])
        self.assertEqual(self.names("--discover"), ["Other"])
        output = self.biwak("projects", "--discover").output
        self.assertIn("Other", output)
        self.assertNotIn("Zebra", output)
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.zebra, user=cleo)
        self.assertEqual(
            self.biwak("projects", "--discover", "--json", user=cleo).stdout.strip(),
            "[]",
        )

    def test_discover_with_what_it_doesnt_take(self):
        """A usage error instead of ignoring one (found 2026-11-29,
        verification round 7): templates aren't to discover, and the list
        is by name; ``--joinable`` and ``--all`` are other lists"""
        for args, message in [
            (["--templates"], "--discover and --templates"),
            (["--order", "activity"], "--discover lists by name"),
            # Found 2026-11-29, verification round 8
            (["--joinable"], "Only one of --discover, --joinable and --all"),
            (["--all"], "Only one of --discover, --joinable and --all"),
        ]:
            with self.subTest(args):
                result = self.biwak("projects", "--discover", *args)
                self.assertEqual(result.exit_code, 2)
                self.assertIn(message, result.output)

    def test_archive_and_unarchive(self):
        """The API had ``archived`` (decided 2026-11-28 by the user,
        verification round 2)"""
        output = self.biwak("projects", "archive", self.zebra.pk).output
        self.assertEqual(output, f"Archived #{self.zebra.pk} Zebra.\n")
        self.zebra.refresh_from_db()
        self.assertIsNotNone(self.zebra.archived_at)
        # Archived already: said so (decided 2026-12-14 by the user,
        # verification round 32)
        result = self.biwak("projects", "archive", self.zebra.pk)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(
            result.output, f"#{self.zebra.pk} Zebra is archived already.\n"
        )
        data = json.loads(
            self.biwak("projects", "unarchive", self.zebra.pk, "--json").stdout
        )
        self.assertEqual(data["id"], self.zebra.pk)
        self.zebra.refresh_from_db()
        self.assertIsNone(self.zebra.archived_at)
        # Not archived: said so (decided 2026-12-14 by the user,
        # verification round 32)
        result = self.biwak("projects", "unarchive", self.zebra.pk)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.output, f"#{self.zebra.pk} Zebra isn't archived.\n")
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.zebra, user=cleo)
        result = self.biwak("projects", "archive", self.zebra.pk, user=cleo)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Only staff can change projects.", result.output)


class ProjectGapsCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.root = person("Root", is_admin=True)
        self.limited = project("HR", members=[self.ada], all_access=False)

    def test_add(self):
        output = self.biwak("projects", "create", "Fresh", "--limited").output
        self.assertIn("Fresh (limited)", output)
        created = Project.objects.get(name="Fresh")
        self.assertFalse(created.is_all_access)
        self.assertTrue(created.is_member(self.ada))
        data = json.loads(self.biwak("projects", "create", "Open", "--json").stdout)
        self.assertTrue(data["is_all_access"])

    def test_join(self):
        team = project("Team")
        self.assertIn("Joined", self.biwak("projects", "join", team.pk).output)
        self.assertTrue(team.is_member(self.ada))
        # Like the page (decided 2026-11-29 by the user, verification round 8)
        self.assertEqual(
            self.biwak("projects", "join", team.pk).output,
            "Already a member of Team.\n",
        )
        # Ada isn't an admin: she can't join anything she doesn't see
        result = self.biwak("projects", "join", project("Secret", all_access=False).pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("404", result.output)
        self.assertEqual(
            self.biwak("projects", "--joinable", "--json").stdout.strip(), "[]"
        )

    def test_remove_anybody_including_oneself(self):
        """Own staff remove anybody, themselves included (decided 2026-11-22)"""
        bob = person("Bob")
        Membership.objects.create(project=self.project, user=bob)
        output = self.biwak("members", "remove", self.project.pk, bob.pk).output
        self.assertIn("Removed Bob Example", output)
        self.assertFalse(self.project.is_member(bob))
        self.biwak("members", "remove", self.project.pk, self.ada.pk)
        self.assertFalse(self.project.is_member(self.ada))

    def test_admin_joins_limited(self):
        self.ada.is_admin = True
        self.ada.save()
        other = project("Finance", all_access=False)
        output = self.biwak("projects", "--joinable").output
        self.assertIn("Finance", output)
        self.assertNotIn("HR", output)
        self.biwak("projects", "join", other.pk)
        self.assertTrue(other.is_member(self.ada))
        self.assertNotIn("Finance", self.biwak("projects", "--joinable").output)


class TodoMoveCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.other = ops.create_list(
            project=self.project, title="Later", creator=self.ada
        )
        self.group = Group.objects.create(todolist=self.other.todolist, title="Soon")

    def todos(self):
        self.a = ops.create_todo(todolist=self.list, title="A", creator=self.ada)
        self.b = ops.create_todo(todolist=self.list, title="B", creator=self.ada)

    def test_move_one(self):
        self.todos()
        output = self.biwak("todos", "move", self.a.pk, "--list", self.other.pk).output
        self.assertIn(f"Moved #{self.a.pk} A.", output)
        self.a.refresh_from_db()
        self.assertEqual(self.a.parent_id, self.other.pk)
        self.assertIsNone(self.a.todo.group)
        data = json.loads(
            self.biwak(
                "todos",
                "move",
                self.a.pk,
                "--list",
                self.other.pk,
                "--group",
                self.group.pk,
                "--json",
            ).stdout
        )
        self.assertEqual(data["group"]["title"], "Soon")

    def test_move_several(self):
        self.todos()
        output = self.biwak(
            "todos",
            "move",
            "--todos",
            f"{self.b.pk},{self.a.pk}",
            "--list",
            self.other.pk,
            "--group",
            self.group.pk,
        ).output
        self.assertIn("Moved", output)
        for todo in [self.a, self.b]:
            todo.refresh_from_db()
            self.assertEqual(todo.parent_id, self.other.pk)
            self.assertEqual(todo.todo.group_id, self.group.pk)
        self.assertLess(self.b.position, self.a.position)

    def test_arguments_and_errors(self):
        self.todos()
        for args in [
            ["todos", "move", "--list", self.other.pk],
            ["todos", "move", self.a.pk, "--todos", "1", "--list", self.other.pk],
            ["todos", "move", "--todos", "x", "--list", self.other.pk],
            ["todos", "move", self.a.pk],
        ]:
            with self.subTest(args=args):
                self.assertNotEqual(self.biwak(*args).exit_code, 0)
        # Into another project: who's added first (specs/handover.md)
        elsewhere = ops.create_list(
            project=project("Other", members=[self.ada], all_access=False),
            title="X",
            creator=self.ada,
        )
        ops.assign(self.a, [person("Bob")], actor=self.ada)
        result = self.biwak("todos", "move", self.a.pk, "--list", elsewhere.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Bob Example will be added to Other.", result.output)
        # The plan's key (decided 2026-11-29 by the user, verification
        # round 10)
        key = re.search(r"Add --confirm (\w+) to move\.", result.output)[1]
        result = self.biwak(
            "todos", "move", self.a.pk, "--list", elsewhere.pk, "--confirm", key
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.a.refresh_from_db()
        self.assertEqual(self.a.parent_id, elsewhere.pk)


class MergeCLITest(test_cli.CLITest):
    """``biwak projects merge`` (specs/merging-projects.md)"""

    def setUp(self):
        super().setUp()
        self.bob = person("Bob")
        self.pitch = project("Pitch", members=[self.ada, self.bob])
        ops.create_list(project=self.pitch, title="Tent", creator=self.ada)

    def test_says_first_then_merges(self):
        result = self.biwak(
            "projects", "merge", self.pitch.pk, "--into", self.project.pk
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Moves 1 list to Website.", result.output)
        self.assertIn("Bob Example will be added to Website.", result.output)
        key = project_ops.merge_plan(self.pitch, self.project).key()
        self.assertIn(f"Add --confirm {key} to merge.", result.output)
        self.assertTrue(self.pitch.items.exists())
        data = json.loads(
            self.biwak(
                "projects",
                "merge",
                self.pitch.pk,
                "--into",
                self.project.pk,
                "--confirm",
                key,
                "--json",
            ).stdout
        )
        self.assertEqual(data["id"], self.project.pk)
        self.assertFalse(self.pitch.items.exists())
        self.pitch.refresh_from_db()
        self.assertIsNotNone(self.pitch.archived_at)
        output = self.biwak("projects", "--archived", "--json").stdout
        merged = next(p for p in json.loads(output) if p["id"] == self.pitch.pk)
        self.assertEqual(merged["merged_into_id"], self.project.pk)

    def key(self):
        return project_ops.merge_plan(self.pitch, self.project).key()

    def test_the_output(self):
        result = self.biwak(
            "projects",
            "merge",
            self.pitch.pk,
            "--into",
            self.project.pk,
            "--confirm",
            self.key(),
        )
        self.assertEqual(
            result.output, f"Merged #{self.pitch.pk} into #{self.project.pk} Website.\n"
        )

    def test_refused(self):
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.pitch, user=cleo)
        Membership.objects.create(project=self.project, user=cleo)
        result = self.biwak(
            "projects",
            "merge",
            self.pitch.pk,
            "--into",
            self.project.pk,
            "--confirm",
            self.key(),
            user=cleo,
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Only own staff merge projects.", result.output)
        result = self.biwak(
            "projects",
            "merge",
            self.pitch.pk,
            "--into",
            self.pitch.pk,
            "--confirm",
            "x",
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("A project can't be merged into itself.", result.output)

    def test_changed_since(self):
        """The plan changed after the command said what it does: refused,
        saying the new plan and its key (decided 2026-11-29 by the user,
        verification round 9)"""
        key = self.key()
        ops.create_list(project=self.pitch, title="Water", creator=self.ada)
        result = self.biwak(
            "projects",
            "merge",
            self.pitch.pk,
            "--into",
            self.project.pk,
            "--confirm",
            key,
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Pitch or Website changed meanwhile", result.output)
        self.assertIn("Moves 2 lists to Website.", result.output)
        self.assertIn(f"Add --confirm {self.key()} to merge.", result.output)
        self.assertTrue(self.pitch.items.exists())
