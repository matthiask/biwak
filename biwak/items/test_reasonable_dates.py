"""Dates people enter are within 20 years of today (decided 2026-12-02 by
the user, verification round 12): due and start dates and repeats' ends,
through the pages, the API and shifting; further is an editing error"""

import datetime as dt

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken
from biwak.items import operations as ops
from biwak.items.models import Item, Todo
from biwak.items.test_several_todos import url
from biwak.test_utils import person, project


def years(n):
    today = timezone.localdate()
    return today.replace(year=today.year + n)


DAY = dt.timedelta(days=1)


class ReasonableDatesTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Plans", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.list, title="Book", creator=self.ada, due_on=years(1)
        )

    def due(self, item=None):
        return Todo.objects.get(item=item or self.todo).due_on

    def test_the_range(self):
        earliest, latest = ops.reasonable_range()
        self.assertEqual((earliest, latest), (years(-20), years(20)))
        for value in [years(-20), years(20), timezone.localdate()]:
            ops.check_reasonable(value)
        for value in [years(-20) - DAY, years(20) + DAY, dt.date(9999, 12, 31)]:
            with self.subTest(value=value), self.assertRaises(ops.InvalidDates):
                ops.check_reasonable(value)

    def test_operations(self):
        for fields in [
            {"due_on": years(21)},
            {"due_on": years(1), "starts_on": years(-21)},
            {
                "due_on": years(1),
                "recurrence": "FREQ=WEEKLY",
                "recurrence_ends_on": years(30),
            },
        ]:
            with self.subTest(fields=fields):
                with self.assertRaises(ops.InvalidDates):
                    ops.create_todo(
                        todolist=self.list, title="Far", creator=self.ada, **fields
                    )
                with self.assertRaises(ops.InvalidDates):
                    ops.update_todo(self.todo, actor=self.ada, **fields)
        self.assertFalse(Item.objects.filter(title="Far").exists())
        self.assertEqual(self.due(), years(1))

    def test_existing_dates_stay(self):
        """A date outside the range from before (or the import) isn't refused
        when something else changes"""
        Todo.objects.filter(item=self.todo).update(
            due_on=years(50), recurrence_ends_on=years(60)
        )
        ops.update_todo(self.todo, actor=self.ada, title="Book early")
        ops.update_todo(self.todo, actor=self.ada, due_on=years(50))
        self.assertEqual(self.due(), years(50))

    def test_shifting(self):
        """Past 9999 was a 500 (finding 10); out of the range refused, all
        or nothing"""
        near = ops.create_todo(
            todolist=self.list, title="Near", creator=self.ada, due_on=years(19)
        )
        with self.assertRaises(ops.InvalidDates):
            ops.date_todos(
                [self.todo, near], actor=self.ada, dates=ops.Dates.SHIFT, days=730
            )
        self.assertEqual((self.due(), self.due(near)), (years(1), years(19)))
        ops.date_todos([self.todo], actor=self.ada, dates=ops.Dates.SHIFT, days=7)
        self.assertEqual(self.due(), years(1) + 7 * DAY)

    def test_shifting_one_outside_already(self):
        """One outside the range from before moves along; past 9999 is
        refused, not a 500"""
        Todo.objects.filter(item=self.todo).update(due_on=years(50))
        ops.date_todos([self.todo], actor=self.ada, dates=ops.Dates.SHIFT, days=7)
        self.assertEqual(self.due(), years(50) + 7 * DAY)
        Todo.objects.filter(item=self.todo).update(due_on=dt.date(9999, 12, 1))
        with self.assertRaises(ops.InvalidDates):
            ops.date_todos(
                [self.todo], actor=self.ada, dates=ops.Dates.SHIFT, days=3650
            )
        self.assertEqual(self.due(), dt.date(9999, 12, 1))

    def test_setting_one_date(self):
        with self.assertRaises(ops.InvalidDates):
            ops.date_todos(
                [self.todo], actor=self.ada, dates=ops.Dates.KEEP, due_on=years(25)
            )

    def test_copying_a_list_shifted(self):
        Todo.objects.filter(item=self.todo).update(due_on=dt.date(9999, 12, 1))
        with self.assertRaises(ops.InvalidDates):
            ops.copy_list(
                self.list,
                project=self.project,
                title="Copy",
                actor=self.ada,
                dates=ops.Dates.SHIFT,
                days=3650,
            )
        self.assertFalse(Item.objects.filter(title="Copy").exists())
        Todo.objects.filter(item=self.todo).update(due_on=years(19))
        with self.assertRaises(ops.InvalidDates):
            ops.copy_list(
                self.list,
                project=self.project,
                title="Copy",
                actor=self.ada,
                dates=ops.Dates.SHIFT,
                days=730,
            )

    def test_the_pages(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            self.list.get_absolute_url(),
            {"title": "Far", "due_on": years(21).isoformat()},
        )
        self.assertContains(response, "within 20 years")
        self.assertFalse(Item.objects.filter(title="Far").exists())
        response = self.client.post(
            reverse("todo_edit", args=[self.todo.pk]),
            {
                "form": "todo",
                "title": "Book",
                "notes": "",
                "recurrence_frequency": "",
                "due_on": "9999-12-31",
            },
        )
        self.assertContains(response, "within 20 years")
        self.assertEqual(self.due(), years(1))
        target = url("todos_dates", self.todo)
        response = self.client.post(
            target, {"dates": "keep", "due_on": years(30).isoformat()}
        )
        self.assertContains(response, "within 20 years")
        Todo.objects.filter(item=self.todo).update(due_on=dt.date(9999, 12, 1))
        response = self.client.post(target, {"dates": "shift", "days": "3650"})
        self.assertContains(response, "within 20 years")
        self.assertEqual(self.due(), dt.date(9999, 12, 1))

    def test_the_edit_page_keeps_a_date_from_before(self):
        Todo.objects.filter(item=self.todo).update(due_on=years(50))
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("todo_edit", args=[self.todo.pk]),
            {
                "form": "todo",
                "title": "Book later",
                "notes": "",
                "recurrence_frequency": "",
                "due_on": years(50).isoformat(),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Item.objects.get(pk=self.todo.pk).title, "Book later")

    def api(self, method, path, data):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_the_api(self):
        far = years(21).isoformat()
        for method, path, data in [
            ("post", f"lists/{self.list.pk}/todos/", {"title": "Far", "due_on": far}),
            ("patch", f"todos/{self.todo.pk}/", {"due_on": far}),
            (
                "patch",
                f"todos/{self.todo.pk}/",
                {"recurrence": "weekly", "recurrence_ends_on": far},
            ),
            (
                "post",
                "todos/dates/",
                {"ids": [self.todo.pk], "dates": "set", "due_on": far},
            ),
        ]:
            with self.subTest(path=path, data=data):
                response = self.api(method, path, data)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("within 20 years", response.json()["detail"])
        Todo.objects.filter(item=self.todo).update(due_on=dt.date(9999, 12, 1))
        response = self.api(
            "post",
            "todos/dates/",
            {"ids": [self.todo.pk], "dates": "shift", "days": 3650},
        )
        self.assertEqual(response.status_code, 400, response.content)
        response = self.api(
            "post",
            f"lists/{self.list.pk}/copy/",
            {"project_id": self.project.pk, "dates": "shift", "days": 3650},
        )
        self.assertEqual(response.status_code, 400, response.content)
