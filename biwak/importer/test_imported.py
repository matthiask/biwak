"""``import_basecamp --imported``: updating every project imported before
which is still active in Basecamp, each in its own process
(specs/import-basecamp.md, decided 2026-12-13 by the user)"""

import io
import sys
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.management import CommandError, call_command
from django.test import TestCase

from biwak.importer import support
from biwak.importer.models import ImportedObject
from biwak.projects.models import Project
from biwak.test_utils import person, project


COMMAND = "biwak.importer.management.commands.import_basecamp"


def mapped(basecamp_id, target, basecamp_type="Project", **kwargs):
    return ImportedObject.objects.create(
        basecamp_id=basecamp_id,
        basecamp_type=basecamp_type,
        content_type=ContentType.objects.get_for_model(Project),
        object_id=target.pk,
        **kwargs,
    )


class ImportedTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = person("Ada", is_admin=True)
        mapped(101, project("Kitchen"))
        mapped(102, project("Tents"))
        # Archived in Basecamp: not listed
        mapped(103, project("Old camp"))
        # Its mapping deleted
        mapped(104, project("Gone"), deleted_at="2026-12-01T09:00:00Z")
        # A template, also when Basecamp listed its ID
        template = project("Menu template")
        Project.objects.filter(pk=template.pk).update(is_template=True)
        mapped(105, template)
        mapped(106, template, basecamp_type="Template")

    def setUp(self):
        self.client_ = support.FakeClient()
        self.client_.data["/projects.json"] = [
            {"id": 102, "name": "Tents"},
            # Never imported
            {"id": 200, "name": "Not yet"},
            {"id": 101, "name": "Kitchen"},
            {"id": 104, "name": "Gone"},
            {"id": 105, "name": "Menu template"},
            {"id": 106, "name": "Menu template"},
        ]
        self.err = io.StringIO()
        self.out = io.StringIO()

    def call(self, *args, statuses=None, env=None):
        statuses = iter(statuses or [])
        runs = []

        def run_project(command):
            runs.append(command)
            return next(statuses, 0)

        with (
            mock.patch.dict("os.environ", env or {"BASECAMP_TOKEN": "secret"}),
            mock.patch(f"{COMMAND}.make_client", return_value=self.client_),
            mock.patch(f"{COMMAND}.run_project", side_effect=run_project),
        ):
            call_command(
                "import_basecamp",
                "--account",
                "1000",
                "--imported",
                *args,
                stdout=self.out,
                stderr=self.err,
            )
        return runs

    def projects(self, runs):
        return [run[run.index("--project") + 1] for run in runs]

    def test_imported_projects_still_active(self):
        """Imported, not deleted, no template, listed as active (fresh), in
        the listing's order; a process each of ``manage.py``"""
        runs = self.call()
        self.assertEqual(self.projects(runs), ["102", "101"])
        self.assertIn("/projects.json", self.client_.fresh)
        self.assertEqual(runs[0][0], sys.executable)
        self.assertTrue(runs[0][1].endswith("manage.py"))
        self.assertEqual(runs[0][2], "import_basecamp")
        progress = self.err.getvalue()
        self.assertIn("[1/2] Tents (102)", progress)
        self.assertIn("[2/2] Kitchen (101)", progress)
        self.assertIn("2 of 2 projects updated", self.out.getvalue())

    def test_not_listed_reported(self):
        """Imported projects Basecamp doesn't list (archived there, or the
        token's owner isn't on them) are named before the run, also with
        ``-v 0`` (decided 2026-12-14 by the user, verification round 30:
        they were left out silently)"""
        self.call("-v", "0")
        self.assertEqual(
            self.err.getvalue(),
            "1 imported project not listed by Basecamp (archived or trashed,"
            " or you aren't on it): Old camp (103)\n",
        )
        mapped(107, project("Barn"))
        self.err = io.StringIO()
        self.call()
        self.assertTrue(
            self.err.getvalue().startswith(
                "2 imported projects not listed by Basecamp (archived or"
                " trashed, or you aren't on them): Barn (107), Old camp"
                " (103)\n[1/2] Tents (102)"
            ),
            self.err.getvalue(),
        )

    def test_not_listed_after_a_merge(self):
        """A merged source is named by the merge's target, as the archived
        line (decided 2026-12-14 by the user, verification round 32)"""
        from biwak.projects import operations as project_ops

        old_camp = Project.objects.get(name="Old camp")
        barn = project("Barn", members=[self.ada])
        project_ops.merge_project(old_camp, into=barn, actor=self.ada)
        self.call("-v", "0")
        self.assertEqual(
            self.err.getvalue(),
            "1 imported project not listed by Basecamp (archived or trashed,"
            " or you aren't on it): Barn (103)\n",
        )

    def test_archived_in_biwak_reported(self):
        """Projects archived in Biwak which it still updates are named
        (decided 2026-12-14 by the user, verification round 31), by the
        name of the project the updates go to"""
        Project.objects.filter(name__in=["Tents", "Kitchen"]).update(
            archived_at="2026-12-01T09:00:00Z"
        )
        self.client_.data["/projects.json"].append({"id": 103, "name": "Old camp"})
        runs = self.call("-v", "0")
        self.assertEqual(self.projects(runs), ["102", "101", "103"])
        self.assertEqual(
            self.err.getvalue(),
            "2 imported projects archived in Biwak, still updated: Kitchen"
            " (101), Tents (102)\n",
        )

    def test_archived_after_a_merge(self):
        """Merged into another project, the updates go there: only that
        one archived counts"""
        from biwak.projects import operations as project_ops

        self.client_.data["/projects.json"].append({"id": 103, "name": "Old camp"})
        tents = Project.objects.get(name="Tents")
        barn = project("Barn", members=[self.ada])
        project_ops.merge_project(tents, into=barn, actor=self.ada)
        self.call("-v", "0")
        self.assertEqual(self.err.getvalue(), "")
        project_ops.archive_project(barn, actor=self.ada)
        self.call("-v", "0")
        self.assertEqual(
            self.err.getvalue(),
            "1 imported project archived in Biwak, still updated: Barn (102)\n",
        )

    def test_deleted_in_biwak_reported(self):
        """Mappings whose project was deleted in Biwak are named with
        Basecamp's name when Basecamp lists them (decided 2026-12-14 by the
        user, verification round 31): not imported again"""
        self.client_.data["/projects.json"].append({"id": 103, "name": "Old camp"})
        Project.objects.filter(name="Old camp").delete()
        runs = self.call("-v", "0")
        self.assertEqual(self.projects(runs), ["102", "101"])
        self.assertEqual(
            self.err.getvalue(),
            "1 imported project deleted in Biwak, not imported again: Old camp (103)\n",
        )
        # Not listed by Basecamp either: nothing to say
        self.client_.data["/projects.json"].pop()
        self.err = io.StringIO()
        self.call("-v", "0")
        self.assertEqual(self.err.getvalue(), "")

    def test_deleted_in_biwak_marked_by_a_project_run(self):
        """A mapping a ``--project`` run marked deleted (``deleted_at``)
        is named too while its project is gone (decided 2026-12-14 by the
        user, verification round 32); one marked deleted whose project
        exists ("Gone") isn't"""
        self.client_.data["/projects.json"].append({"id": 103, "name": "Old camp"})
        Project.objects.filter(name="Old camp").delete()
        ImportedObject.objects.filter(basecamp_id=103).update(
            deleted_at="2026-12-02T09:00:00Z"
        )
        runs = self.call("-v", "0")
        self.assertEqual(self.projects(runs), ["102", "101"])
        self.assertEqual(
            self.err.getvalue(),
            "1 imported project deleted in Biwak, not imported again: Old camp (103)\n",
        )

    def test_all_listed_nothing_reported(self):
        self.client_.data["/projects.json"].append({"id": 103, "name": "Old camp"})
        self.call("-v", "0")
        self.assertEqual(self.err.getvalue(), "")

    def test_options_passed_on(self):
        runs = self.call(
            "--dry-run",
            "--archive",
            "--full",
            "--include-disabled",
            "--since",
            "2026-11-01",
            "--user",
            "ada@example.org",
            "--cache-dir",
            "/srv/cache",
            "--answers-max-age",
            "0.5",
            "--token-command",
            "basecamp auth token",
            "-v",
            "2",
            "--traceback",
        )
        args = runs[0][3:]
        for flag in (
            "--dry-run",
            "--archive",
            "--full",
            "--include-disabled",
            "--traceback",
        ):
            self.assertIn(flag, args)
        for option, value in {
            "--account": "1000",
            "--since": "2026-11-01",
            "--user": "ada@example.org",
            "--cache-dir": "/srv/cache",
            "--answers-max-age": "0.5",
            "--token-command": "basecamp auth token",
            "--verbosity": "2",
        }.items():
            self.assertEqual(args[args.index(option) + 1], value, option)
        self.assertNotIn("--imported", args)
        self.assertNotIn("--no-cache", args)
        # The token stays in the environment, off the command lines
        self.assertFalse(any("secret" in arg for run in runs for arg in run))

    def test_no_cache_passed_on(self):
        args = self.call("--no-cache")[0]
        self.assertIn("--no-cache", args)
        self.assertNotIn("--cache-dir", args)
        self.assertNotIn("--dry-run", args)

    def test_a_token_command_alone(self):
        """Without ``BASECAMP_TOKEN`` the listing's token comes from the
        command; each process runs it itself"""
        runs = self.call(
            "--token-command", "sh -c 'echo fresh'", env={"BASECAMP_TOKEN": ""}
        )
        self.assertEqual(len(runs), 2)
        self.assertEqual(
            runs[0][runs[0].index("--token-command") + 1], "sh -c 'echo fresh'"
        )
        self.assertNotIn("fresh", runs[0])

    def test_a_failure_goes_on_and_is_reported(self):
        with self.assertRaisesMessage(
            CommandError, "Failed: Tents (102, exit status 1)"
        ):
            self.call(statuses=[1, 0])
        self.assertIn("failed (exit status 1)", self.err.getvalue())
        self.assertIn("[2/2] Kitchen (101)", self.err.getvalue())
        self.assertIn("1 of 2 projects updated", self.out.getvalue())

    def test_a_process_not_started(self):
        def run_project(command):
            raise FileNotFoundError("no python")

        with (
            mock.patch.dict("os.environ", {"BASECAMP_TOKEN": "secret"}),
            mock.patch(f"{COMMAND}.make_client", return_value=self.client_),
            mock.patch(f"{COMMAND}.run_project", side_effect=run_project),
            self.assertRaisesMessage(CommandError, "Kitchen (101, no python)"),
        ):
            call_command(
                "import_basecamp",
                "--account",
                "1000",
                "--imported",
                stdout=self.out,
                stderr=self.err,
            )

    def test_not_with_project_or_templates(self):
        for other in (["--project", "101"], ["--templates"]):
            with self.assertRaisesMessage(CommandError, "--imported alone"):
                self.call(*other)

    def test_staff_needed_before_starting(self):
        with self.assertRaisesMessage(CommandError, "No active staff member"):
            self.call("--user", "nobody@example.com")
        self.assertFalse(self.err.getvalue())
