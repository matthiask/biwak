"""Filing a forwarded mail as a to-do into a list closed after the page or
the API checked it (archived, trashed, its project archived): refused
with the operation's message, the mail kept (found 2026-11-29, after
verification round 6: a 500, ``create_todo()``'s ``ValueError``)"""

import json
from contextlib import contextmanager
from unittest.mock import patch

from django.urls import reverse

from biwak.forwarding import operations
from biwak.forwarding.models import ForwardedMail
from biwak.forwarding.test_operations import FilingTestCase
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects import operations as project_ops


REFUSED = "No to-dos can be added to this list."
# Trashed meanwhile is gone, a 410 (decided 2026-11-29 by the user,
# verification round 9)
GONE = "This isn’t here anymore: it was trashed, or you can’t see it anymore."


class ClosedMeanwhileTest(FilingTestCase):
    def closings(self):
        return {
            "archived": lambda: ops.archive(self.fresh(), actor=self.bea),
            "trashed": lambda: ops.trash(self.fresh(), actor=self.bea),
            "project archived": lambda: project_ops.archive_project(
                self.fresh().project, actor=self.bea
            ),
        }

    def fresh(self):
        return Item.objects.select_related("project").get(pk=self.internal.pk)

    @contextmanager
    def closed_after_the_check(self, close):
        real = operations._check

        def checking(mail, actor):
            there = real(mail, actor)
            close()
            return there

        with patch.object(operations, "_check", checking):
            yield

    def assertNothingFiled(self, forwarded):
        self.assertFalse(Item.objects.filter(kind="todo").exists())
        self.assertTrue(ForwardedMail.objects.filter(pk=forwarded.pk).exists())

    def test_the_page(self):
        self.client.force_login(self.ada)
        for name, close in self.closings().items():
            with self.subTest(name), self.closed_after_the_check(close):
                forwarded = self.forwarded("apple_mail_en.eml")
                response = self.client.post(
                    reverse("forwarded_file_todo", args=[forwarded.pk]),
                    {"title": "Fix the footer link", "target": str(self.internal.pk)},
                )
                self.assertContains(response, GONE if name == "trashed" else REFUSED)
                self.assertNothingFiled(forwarded)

    def test_the_api(self):
        self.client.force_login(self.ada)
        for name, close in self.closings().items():
            with self.subTest(name), self.closed_after_the_check(close):
                forwarded = self.forwarded("apple_mail_en.eml")
                response = self.client.post(
                    f"/api/v1/forwarded/{forwarded.pk}/file/",
                    json.dumps({"kind": "todo", "list_id": self.internal.pk}),
                    content_type="application/json",
                )
                gone = name == "trashed"
                self.assertEqual(
                    response.status_code, 410 if gone else 400, response.content
                )
                self.assertEqual(response.json()["detail"], GONE if gone else REFUSED)
                self.assertNothingFiled(forwarded)


class MessageInArchivedProjectTest(ClosedMeanwhileTest):
    """Filed as a message into a project archived after the check: refused
    like to-dos (decided 2026-11-29 by the user)"""

    REFUSED = "No messages can be posted in an archived project."

    def archive(self):
        project_ops.archive_project(self.fresh().project, actor=self.bea)

    def assertNoMessage(self, forwarded):
        self.assertFalse(Item.objects.filter(kind="message").exists())
        self.assertTrue(ForwardedMail.objects.filter(pk=forwarded.pk).exists())

    def test_the_page(self):
        self.client.force_login(self.ada)
        forwarded = self.forwarded("apple_mail_en.eml")
        with self.closed_after_the_check(self.archive):
            response = self.client.post(
                reverse("forwarded_file_message", args=[forwarded.pk]),
                {
                    "title": "Fix the footer link",
                    "project": str(self.internal.project_id),
                },
            )
        self.assertContains(response, self.REFUSED)
        self.assertNoMessage(forwarded)

    def test_the_api(self):
        self.client.force_login(self.ada)
        forwarded = self.forwarded("apple_mail_en.eml")
        with self.closed_after_the_check(self.archive):
            response = self.client.post(
                f"/api/v1/forwarded/{forwarded.pk}/file/",
                json.dumps({"kind": "message", "project_id": self.internal.project_id}),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["detail"], self.REFUSED)
        self.assertNoMessage(forwarded)


class FiledMeanwhileTest(FilingTestCase):
    """Filed twice at once (a double click, two CLI runs): the second read
    the mail before the first deleted it and made a second item (found
    2026-11-29, verification round 7); now refused, nothing filed twice"""

    REFUSED = "This mail has been filed or deleted already."

    @contextmanager
    def filed_meanwhile(self, name):
        real = getattr(operations, name)

        def filing(mail, **kwargs):
            # The first filing, from another request, with its own instance
            real(ForwardedMail.objects.get(pk=mail.pk), **kwargs)
            return real(mail, **kwargs)

        with patch.object(operations, name, filing):
            yield

    def test_the_operations(self):
        for name, target in [
            ("file_as_message", {"project": self.project}),
            ("file_as_todo", {"todolist": self.internal}),
        ]:
            with self.subTest(name):
                forwarded = self.forwarded()
                stale = ForwardedMail.objects.get(pk=forwarded.pk)
                getattr(operations, name)(
                    forwarded, title="Quote", actor=self.ada, **target
                )
                with self.assertRaisesMessage(ValueError, self.REFUSED):
                    getattr(operations, name)(
                        stale, title="Quote", actor=self.ada, **target
                    )
        self.assertEqual(Item.objects.filter(kind__in=["message", "todo"]).count(), 2)
        # Deleting what's gone deletes nothing more
        forwarded = self.forwarded()
        stale = ForwardedMail.objects.get(pk=forwarded.pk)
        operations.delete(forwarded, actor=self.ada)
        operations.delete(stale, actor=self.ada)

    def test_the_page(self):
        self.client.force_login(self.ada)
        forwarded = self.forwarded()
        with self.filed_meanwhile("file_as_message"):
            response = self.client.post(
                reverse("forwarded_file_message", args=[forwarded.pk]),
                {"title": "Quote", "project": self.project.pk},
            )
        self.assertContains(response, self.REFUSED)
        self.assertEqual(Item.objects.filter(kind="message").count(), 1)

    def test_the_api(self):
        self.client.force_login(self.ada)
        forwarded = self.forwarded()
        with self.filed_meanwhile("file_as_todo"):
            response = self.client.post(
                f"/api/v1/forwarded/{forwarded.pk}/file/",
                json.dumps({"kind": "todo", "list_id": self.internal.pk}),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["detail"], self.REFUSED)
        # (The API's refusal rolls its request back, the first filing with
        # it here: in one request only in this test)
