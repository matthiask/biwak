"""A title made longer than its field by its mentions is refused, not a
500: the pages' forms check the length after making the labels safe, the
API after resolving (decided 2026-12-09 by the user, verification round
23)"""

from django.test import TestCase
from django.urls import reverse

from biwak.accounts.models import APIToken
from biwak.items import operations as ops
from biwak.test_utils import organization, person, project


class TitleLengthTest(TestCase):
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
        self.todo = ops.create_todo(
            todolist=self.list, title="Order the tent", creator=self.ada
        )

    def test_a_page_form(self):
        # The address becomes "Someone at Example Partners Ltd": longer
        syntax = f"[@zed@example.org](person:{self.zed.pk})"
        typed = "x" * (499 - len(syntax)) + " " + syntax
        self.assertEqual(len(typed), 500)
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("todo_edit", args=[self.todo.pk]),
            {"form": "todo", "title": typed, "notes": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Mentions count with the full name.")
        self.todo.refresh_from_db()
        self.assertEqual(self.todo.title, "Order the tent")

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        title = "x" * 494 + " @Bob"
        for method, path in [
            ("post", f"/api/v1/lists/{self.list.pk}/todos/"),
            ("patch", f"/api/v1/todos/{self.todo.pk}/"),
        ]:
            with self.subTest(method):
                response = getattr(self.client, method)(
                    path,
                    {"title": title},
                    content_type="application/json",
                    headers={"authorization": f"Bearer {secret}"},
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(
                    "Mentions count with the full name.", response.json()["detail"]
                )
        self.todo.refresh_from_db()
        self.assertEqual(self.todo.title, "Order the tent")
