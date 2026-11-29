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
            real(mail, actor)
            close()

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
                self.assertContains(response, REFUSED)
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
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json()["detail"], REFUSED)
                self.assertNothingFiled(forwarded)
