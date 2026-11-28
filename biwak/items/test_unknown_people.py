"""Pickers don't name people the reader may not know, and keep them
(found 2026-11-28, verification round 2): the to-do's edit form,
"Assign…", the API's ``todos/assign/`` and a to-do's ``PATCH``, a
check-in's "People asked". A member removed from the project stays
assigned to a completed to-do (and asked by a check-in); clients and
externals don't learn about them (``Project.people_known_to()``)."""

from django.test import TestCase
from django.urls import reverse

from biwak.checkins import operations as checkin_ops
from biwak.checkins.support import MONDAY_9, at
from biwak.items import operations as ops
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership
from biwak.test_utils import external, person, project, rule_post


class TodoTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada, self.bob, self.cleo])
        todolist = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=todolist,
            title="Copy",
            creator=self.ada,
            assignees=[self.bob, self.cleo],
        )
        ops.complete(self.todo, actor=self.ada)
        project_ops.remove_member(self.website, self.bob, actor=self.ada)
        self.assertEqual(self.assignees(), {self.bob, self.cleo})

    def assignees(self):
        return set(self.todo.todo.assignees.all())

    def test_the_edit_form(self):
        self.client.force_login(self.cleo)
        url = reverse("todo_edit", args=[self.todo.pk])
        response = self.client.get(url)
        self.assertNotContains(response, "Bob Example")
        self.assertNotContains(response, f'value="{self.bob.pk}"')
        response = self.client.post(
            url, {"form": "todo", "title": "Copy text", "assignees": []}
        )
        self.assertEqual(response.status_code, 302)
        self.todo.refresh_from_db()
        self.assertEqual(self.todo.title, "Copy text")
        # Cleo took herself out; Bob stays
        self.assertEqual(self.assignees(), {self.bob})
        # Staff see and change everybody
        self.client.force_login(self.ada)
        self.assertContains(self.client.get(url), f'value="{self.bob.pk}"')

    def test_assign(self):
        self.client.force_login(self.cleo)
        url = reverse("todos_assign") + f"?items={self.todo.pk}"
        response = self.client.get(url)
        self.assertNotContains(response, "Bob Example")
        self.assertNotContains(response, f'value="{self.bob.pk}"')
        response = self.client.post(url, {"people": [self.cleo.pk], "replace": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.assignees(), {self.bob, self.cleo})
        # Not offered, so not posted either
        response = self.client.post(url, {"people": [self.bob.pk]})
        self.assertEqual(response.status_code, 200)

    def test_the_api(self):
        self.client.force_login(self.cleo)
        response = self.client.post(
            "/api/v1/todos/assign/",
            {"ids": [self.todo.pk], "people": [self.bob.pk]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            "/api/v1/todos/assign/",
            {"ids": [self.todo.pk], "people": [self.cleo.pk], "replace": True},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.assignees(), {self.bob, self.cleo})
        response = self.client.patch(
            f"/api/v1/todos/{self.todo.pk}/",
            {"assignees": [self.bob.pk]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.patch(
            f"/api/v1/todos/{self.todo.pk}/",
            {"assignees": []},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.assignees(), {self.bob})


class CheckinTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.pia = external("Pia")
        self.secret = project(
            "Secret", members=[self.ada, self.bob, self.pia], all_access=False
        )
        self.item = checkin_ops.create_question(
            project=self.secret,
            title="How are you?",
            creator=self.ada,
            people=[self.ada, self.bob, self.pia],
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        Membership.objects.filter(project=self.secret, user=self.bob).delete()

    def asked(self):
        return set(self.item.question.people.all())

    def test_the_form(self):
        self.client.force_login(self.pia)
        url = reverse("question_edit", args=[self.item.pk])
        response = self.client.get(url)
        self.assertNotContains(response, "Bob Example")
        self.assertNotContains(response, f'value="{self.bob.pk}"')
        initial = response.context["form"].initial
        data = {k: v for k, v in initial.items() if v is not None and k != "rule"}
        data |= rule_post(initial["rule"], "rule")
        data["people"] = [self.pia.pk]
        response = self.client.post(url, data | {"title": "How's it going?"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.asked(), {self.bob, self.pia})

    def test_the_operation(self):
        checkin_ops.set_people(self.item, [self.ada], actor=self.pia)
        self.assertEqual(self.asked(), {self.ada, self.bob})
        # Staff who know everybody take them out
        checkin_ops.set_people(self.item, [self.ada], actor=self.ada)
        self.assertEqual(self.asked(), {self.ada})
