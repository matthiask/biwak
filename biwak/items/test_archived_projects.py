"""Nothing new in archived projects: lists, folders, docs, drafts, files
and check-ins are refused under the project's lock, like to-dos and
messages; comments stay (decided 2026-11-29 by the user, verification
round 10, specs/archiving.md)"""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from biwak.activity.operations import importing
from biwak.checkins import operations as checkin_ops
from biwak.checkins.support import MONDAY_9
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.palette.actions import in_project
from biwak.projects import operations as project_ops
from biwak.projects.models import Project
from biwak.test_utils import person, project


REFUSED = "Nothing can be added to an archived project."


def creations(project, ada):
    """Each kind's operation, creating an item titled "Late" in
    ``project``"""
    return {
        "list": lambda: ops.create_list(project=project, title="Late", creator=ada),
        "folder": lambda: ops.create_folder(project=project, title="Late", creator=ada),
        "doc": lambda: ops.create_doc(project=project, title="Late", creator=ada),
        "draft": lambda: ops.create_draft(project=project, creator=ada),
        "file": lambda: ops.create_upload(
            project=project,
            file=SimpleUploadedFile("late.txt", b"x"),
            title="Late",
            creator=ada,
        ),
        "check-in": lambda: checkin_ops.create_question(
            project=project, title="Late", creator=ada, **MONDAY_9
        ),
    }


class ArchivedProjectTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.folder = ops.create_folder(
            project=self.project, title="Maps", creator=self.ada
        )
        self.doc = ops.create_doc(project=self.project, title="Plan", creator=self.ada)
        project_ops.archive_project(self.project, actor=self.ada)

    def test_the_operations(self):
        # The project read before it was archived: read again under its lock
        stale = Project.objects.get(pk=self.project.pk)
        stale.archived_at = None
        before = Item.objects.count()
        for kind, create in creations(stale, self.ada).items():
            with (
                self.subTest(kind),
                self.assertRaisesMessage(ops.ArchivedProject, REFUSED),
            ):
                create()
        # In a folder too
        with self.assertRaisesMessage(ops.ArchivedProject, REFUSED):
            ops.create_doc(
                project=stale, title="Late", creator=self.ada, parent=self.folder
            )
        self.assertEqual(Item.objects.count(), before)

    def test_comments_stay(self):
        ops.add_comment(self.doc, author=self.ada, content="Still here")
        self.assertEqual(self.doc.comments.count(), 1)

    def test_the_import_brings_them(self):
        with importing():
            for kind, create in creations(self.project, self.ada).items():
                with self.subTest(kind):
                    create()

    def test_the_pages(self):
        self.client.force_login(self.ada)
        pk = self.project.pk
        offered = [
            (self.project.get_absolute_url(), reverse("list_new", args=[pk])),
            (reverse("project_files", args=[pk]), reverse("folder_new", args=[pk])),
            (reverse("project_files", args=[pk]), reverse("doc_new", args=[pk])),
            (reverse("project_files", args=[pk]), reverse("file_new", args=[pk])),
            (
                reverse("project_checkins", args=[pk]),
                reverse("question_new", args=[pk]),
            ),
        ]
        for page, url in offered:
            with self.subTest(url):
                self.assertNotContains(self.client.get(page), f'href="{url}')
        before = Item.objects.count()
        for url, data in [
            (reverse("list_new", args=[pk]), {"title": "Late"}),
            (reverse("folder_new", args=[pk]), {"title": "Late"}),
            (
                reverse("question_new", args=[pk]),
                {
                    "title": "Late",
                    "rule_frequency": "weekly",
                    "rule_interval": "1",
                    "rule_weekdays": ["FR"],
                    "starts_on": "2027-03-26",
                    "time_of_day": "08:30",
                    "people": [self.ada.pk],
                },
            ),
        ]:
            with self.subTest(url):
                self.assertContains(self.client.post(url, data), REFUSED)
        response = self.client.get(reverse("doc_new", args=[pk]))
        self.assertRedirects(response, reverse("project_files", args=[pk]))
        response = self.client.post(
            reverse("file_upload", args=[pk]),
            {"file": SimpleUploadedFile("late.txt", b"x"), "batch": "b" * 32},
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["detail"], REFUSED)
        self.assertEqual(Item.objects.count(), before)

    def test_the_api(self):
        self.client.force_login(self.ada)
        base = f"/api/v1/projects/{self.project.pk}"
        for path, data in [
            ("lists/", {"title": "Late"}),
            ("folders/", {"title": "Late"}),
            ("docs/", {"title": "Late"}),
            (
                "checkins/",
                {"title": "Late", "schedule": "weekly", "time_of_day": "09:00"},
            ),
        ]:
            with self.subTest(path):
                response = self.client.post(
                    f"{base}/{path}", data, content_type="application/json"
                )
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json()["detail"], REFUSED)
        response = self.client.post(
            f"{base}/files/", {"file": SimpleUploadedFile("late.txt", b"x")}
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["detail"], REFUSED)
        self.assertFalse(Item.objects.filter(title__startswith="Late").exists())

    def test_the_palette(self):
        labels = [action["label"] for action in in_project(self.ada, self.project)]
        for label in [
            "New list",
            "New folder",
            "New doc",
            "Upload files",
            "New check-in",
        ]:
            self.assertNotIn(label, labels)
        self.assertIn("Docs and files", labels)


class CreatedWhileMergingTest(TransactionTestCase):
    """Created at the top of the source while the merge holds its lock:
    it waited, and then landed in the archived, merged source (found
    2026-11-29, verification round 10); now refused"""

    def setUp(self):
        self.ada = person("Ada")
        self.pitch = project("Pitch", members=[self.ada])
        self.website = project("Website", members=[self.ada])
        ops.create_list(project=self.pitch, title="Tent", creator=self.ada)

    def merge(self):
        project_ops.merge_project(
            Project.objects.get(pk=self.pitch.pk),
            into=Project.objects.get(pk=self.website.pk),
            actor=self.ada,
        )

    def check(self, kind):
        stale = Project.objects.get(pk=self.pitch.pk)
        race = Race(self.merge, creations(stale, self.ada)[kind])
        self.assertNotIn("first", race.errors)
        self.assertIsInstance(
            race.errors.get("second"), ops.ArchivedProject, race.errors
        )
        self.assertFalse(Item.objects.filter(project=self.pitch).exists())
        self.assertFalse(Item.objects.filter(title="Late").exists())

    def test_a_list(self):
        self.check("list")

    def test_a_folder(self):
        self.check("folder")

    def test_a_doc(self):
        self.check("doc")
