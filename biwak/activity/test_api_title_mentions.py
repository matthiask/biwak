"""The API resolves ``@Name`` in the titles of lists, messages, docs and
files as in to-dos', with their labels made safe and the same 400 when that
makes a title too long; copies' titles get their labels made safe
(decided 2026-12-10 by the user, verification round 24: only to-dos'
titles went through ``resolve()``, the others kept backticks and
addresses in labels as typed, clients read an address in a visible
message's title). Check-in questions' and folders' titles too (decided
2026-12-13 by the user, verification round 29: questions' were stored as
sent, folders' kept ``@Bob`` as text)"""

import datetime as dt

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.activity.models import Mention
from biwak.checkins import operations as checkin_ops
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_utils import organization, person, project


class APITitleMentionsTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.zed = person("Zed", organization=organization("Example Partners Ltd"))
        self.zed.full_name = ""
        self.zed.save()
        self.project = project(members=[self.ada, self.bob, self.zed])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.message = ops.create_message(
            project=self.project, title="Kickoff", creator=self.ada
        )
        self.file = ops.create_upload(
            project=self.project,
            file=SimpleUploadedFile("plan.txt", b"Plan"),
            creator=self.ada,
        )
        self.folder = ops.create_folder(
            project=self.project, title="Assets", creator=self.ada
        )
        self.question = checkin_ops.create_question(
            project=self.project,
            title="How are you?",
            creator=self.ada,
            rule="FREQ=WEEKLY;BYDAY=MO",
            starts_on=dt.date(2027, 3, 22),
            time_of_day=dt.time(9),
        )
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        self.headers = {"authorization": f"Bearer {secret}"}
        self.bob_syntax = f"[@Bob](person:{self.bob.pk})"
        # As typed: an address as the label, and backticks
        self.typed = f"Ask [@zed@example.org](person:{self.zed.pk}) and [@B`o`b](person:{self.bob.pk})"
        self.safe = (
            f"Ask [@Someone at Example Partners Ltd](person:{self.zed.pk})"
            f" and {self.bob_syntax}"
        )

    def send(self, method, path, data):
        if path.endswith("/checkins/"):
            data = data | {"schedule": "weekly", "time_of_day": "09:00"}
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers=self.headers,
        )

    def endpoints(self):
        """(method, path, the item it changes or None for a new one)"""
        p = self.project.pk
        return [
            ("post", f"projects/{p}/lists/", None),
            ("patch", f"lists/{self.list.pk}/", self.list),
            ("post", f"projects/{p}/messages/", None),
            ("patch", f"messages/{self.message.pk}/", self.message),
            ("patch", f"files/{self.file.pk}/", self.file),
            ("post", f"projects/{p}/checkins/", None),
            ("patch", f"checkins/{self.question.pk}/", self.question),
            ("post", f"projects/{p}/folders/", None),
            ("patch", f"folders/{self.folder.pk}/", self.folder),
        ]

    def stored(self, response, item):
        self.assertIn(response.status_code, {200, 201}, response.content)
        return Item.objects.get(pk=item.pk if item else response.json()["id"])

    def test_at_name_resolved_and_told(self):
        for method, path, item in [
            *self.endpoints(),
            ("post", f"projects/{self.project.pk}/docs/", None),
        ]:
            with self.subTest(path):
                stored = self.stored(
                    self.send(method, path, {"title": "Ask @Bob"}), item
                )
                self.assertEqual(stored.title, f"Ask {self.bob_syntax}")
                self.assertTrue(
                    Mention.objects.filter(item=stored, user=self.bob).exists()
                )

    def test_labels_made_safe(self):
        p = self.project.pk
        for method, path, item in [
            *self.endpoints(),
            ("post", f"projects/{p}/docs/", None),
            ("post", f"lists/{self.list.pk}/copy/", None),
        ]:
            with self.subTest(path):
                data = {"title": self.typed}
                if path.endswith("copy/"):
                    data["project_id"] = p
                stored = self.stored(self.send(method, path, data), item)
                self.assertEqual(stored.title.removesuffix(" (copy)"), self.safe)

    def test_too_long(self):
        title = "x" * 494 + " @Bob"
        for method, path, item in self.endpoints():
            with self.subTest(path):
                response = self.send(method, path, {"title": title})
                self.assertEqual(response.status_code, 400)
                self.assertIn(
                    "Mentions count with the full name.", response.json()["detail"]
                )
                if item is not None:
                    self.assertNotEqual(Item.objects.get(pk=item.pk).title[:3], "xxx")


class APIFolderInFolderMentionsTest(TestCase):
    """A folder made inside a folder takes its parent's visibility
    (``create_folder()``): its title's mentions resolve for that, not for
    the request's ``visible_to_clients`` (found 2026-12-14 in verification
    round 30)"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        self.headers = {"authorization": f"Bearer {secret}"}

    def create(self, parent, **data):
        response = self.client.post(
            f"/api/v1/projects/{self.project.pk}/folders/",
            {"title": "Ask @Cleo", "parent_id": parent.pk} | data,
            content_type="application/json",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 201, response.content)
        return Item.objects.get(pk=response.json()["id"])

    def test_inside_a_visible_folder(self):
        parent = ops.create_folder(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        folder = self.create(parent)
        self.assertTrue(folder.is_client_visible)
        self.assertEqual(folder.title, f"Ask [@Cleo](person:{self.cleo.pk})")
        self.assertTrue(Mention.objects.filter(item=folder, user=self.cleo).exists())

    def test_inside_an_internal_folder(self):
        parent = ops.create_folder(
            project=self.project, title="Internal", creator=self.ada
        )
        folder = self.create(parent, visible_to_clients=True)
        self.assertFalse(folder.is_client_visible)
        self.assertEqual(folder.title, "Ask @Cleo")
        self.assertFalse(Mention.objects.filter(item=folder, user=self.cleo).exists())
