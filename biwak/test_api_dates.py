"""The API's dates are strings like "2026-12-02", nothing else
(``api_conventions.Date``; decided 2026-12-02, verification round 12:
pydantic's lax mode took ``0`` as 1970-01-01 and dropped an offset)"""

import datetime as dt

from django.test import TestCase
from pydantic import TypeAdapter, ValidationError

from biwak.accounts.models import APIToken
from biwak.api_conventions import Date
from biwak.items import operations as ops
from biwak.items.models import Todo
from biwak.test_utils import person, project


WRONG = [
    0,
    20261210,
    1.5,
    True,
    "2026-12-10T00:00:00",
    "2026-12-10T00:00:00+05:00",
    "2026-12-10T10:00:00Z",
    "2026-12-10 00:00",
    "10.12.2026",
    "20261210",
    "2026-12-1",
    " 2026-12-10",
    "2026-13-01",
]


class DateTypeTest(TestCase):
    def test_strings_only(self):
        adapter = TypeAdapter(Date)
        self.assertEqual(adapter.validate_python("2026-12-10"), dt.date(2026, 12, 10))
        # What the API returns is a date
        self.assertEqual(
            adapter.validate_python(dt.date(2026, 12, 10)), dt.date(2026, 12, 10)
        )
        for value in [*WRONG, dt.datetime(2026, 12, 10)]:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                adapter.validate_python(value)
        self.assertEqual(adapter.json_schema(), {"format": "date", "type": "string"})


class TodoDatesTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        p = project(members=[self.ada])
        self.list = ops.create_list(project=p, title="Plans", creator=self.ada)
        self.todo = ops.create_todo(todolist=self.list, title="Book", creator=self.ada)
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        self.headers = {"authorization": f"Bearer {secret}"}

    def send(self, method, path, data):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers=self.headers,
        )

    def test_refused_as_422(self):
        for value in WRONG:
            for method, path, data in [
                ("patch", f"todos/{self.todo.pk}/", {"due_on": value}),
                (
                    "post",
                    f"lists/{self.list.pk}/todos/",
                    {"title": "New", "due_on": value},
                ),
                (
                    "post",
                    "todos/dates/",
                    {"ids": [self.todo.pk], "dates": "set", "due_on": value},
                ),
            ]:
                with self.subTest(value=value, path=path):
                    response = self.send(method, path, data)
                    self.assertEqual(response.status_code, 422, response.content)
        self.assertIsNone(Todo.objects.get(item=self.todo).due_on)

    def test_a_date_and_null(self):
        response = self.send(
            "patch", f"todos/{self.todo.pk}/", {"due_on": "2026-12-10"}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["due_on"], "2026-12-10")
        response = self.send("patch", f"todos/{self.todo.pk}/", {"due_on": None})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(response.json()["due_on"])

    def test_query_parameters(self):
        response = self.client.get(
            "/api/v1/feed/?since=2026-12-01T00:00:00", headers=self.headers
        )
        self.assertEqual(response.status_code, 422, response.content)
        response = self.client.get(
            "/api/v1/feed/?since=2026-12-01", headers=self.headers
        )
        self.assertEqual(response.status_code, 200, response.content)
