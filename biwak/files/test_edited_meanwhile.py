"""Editing a message or a file hidden from the editor or trashed after the
request read it (found 2026-12-21, verification round 38: the page's
edit committed, the API's was rolled back by its final ``item_for()``):
refused under the lock, ``ops.Gone``, as for to-dos (specs/access.md,
"Decided under the locks")"""

from django.core.files.base import ContentFile
from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.files import operations
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_checked_under_locks import meanwhile
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.get(pk=item.pk)


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])

    def api(self, user, path, data):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return self.client.patch(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )


class MessageEditedMeanwhileTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.message = ops.create_message(
            project=self.project, title="Hello", creator=self.cleo, visible=True
        )

    def hide(self):
        ops.set_visibility(fresh(self.message), visible=False, actor=self.ada)

    def trash(self):
        ops.trash(fresh(self.message), actor=self.ada)

    def test_hidden_on_the_page(self):
        self.client.force_login(self.cleo)
        with meanwhile(operations, "update_message", self.hide):
            response = self.client.post(
                f"/messages/{self.message.pk}/edit/",
                {"title": "Changed", "content": "Text"},
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.message).title, "Hello")

    def test_hidden_through_the_api(self):
        with meanwhile(operations, "update_message", self.hide):
            response = self.api(
                self.cleo, f"messages/{self.message.pk}/", {"title": "Changed"}
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.message).title, "Hello")

    def test_trashed_on_the_page(self):
        self.client.force_login(self.ada)
        with meanwhile(operations, "update_message", self.trash):
            response = self.client.post(
                f"/messages/{self.message.pk}/edit/",
                {"title": "Changed", "content": "Text"},
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.message).title, "Hello")


class FileEditedMeanwhileTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.file = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="plan.txt"),
            creator=self.ada,
        )

    def trash(self):
        ops.trash(fresh(self.file), actor=self.ada)

    def test_trashed_on_the_page(self):
        self.client.force_login(self.ada)
        with meanwhile(operations, "update_upload", self.trash):
            response = self.client.post(
                f"/files/{self.file.pk}/edit/",
                {"title": "Changed", "description": ""},
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.file).title, "plan.txt")

    def test_trashed_through_the_api(self):
        with meanwhile(operations, "update_upload", self.trash):
            response = self.api(
                self.ada, f"files/{self.file.pk}/", {"title": "Changed"}
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.file).title, "plan.txt")
