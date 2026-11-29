"""Moves to another project confirm their people plan, a key compared
under the locks, like merging (decided 2026-11-29 by the user,
verification round 10: "Move to…" confirmed the target only, so somebody
assigned between the question and the confirmation was added to a
limited project unannounced)"""

from unittest import mock

from django.test import TestCase
from django.urls import reverse

from biwak.items import operations as ops
from biwak.projects import locks
from biwak.projects.models import Membership
from biwak.test_utils import person, project


class MovePlanTest(TestCase):
    def setUp(self):
        self.ada, self.bob, self.eve = person("Ada"), person("Bob"), person("Eve")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.eve])
        self.secret = project("Secret", members=[self.ada], all_access=False)
        self.tent = ops.create_list(project=self.pitch, title="Tent", creator=self.ada)
        self.water = ops.create_todo(
            todolist=self.tent, title="Water", creator=self.ada, assignees=[self.bob]
        )
        self.client.force_login(self.ada)

    def meanwhile(self):
        """Eve assigned between the question and the confirmation"""
        return ops.create_todo(
            todolist=self.tent, title="Pegs", creator=self.ada, assignees=[self.eve]
        )

    def eve_joined(self):
        return Membership.objects.filter(project=self.secret, user=self.eve).exists()

    def test_the_operation(self):
        key = ops.move_key(self.tent, self.secret)
        self.meanwhile()
        with self.assertRaises(ops.PlanChanged):
            ops.move_to_project(self.tent, project=self.secret, actor=self.ada, key=key)
        self.tent.refresh_from_db()
        self.assertEqual(self.tent.project, self.pitch)
        self.assertFalse(self.eve_joined())
        ops.move_to_project(
            self.tent,
            project=self.secret,
            actor=self.ada,
            key=ops.move_key(self.tent, self.secret),
        )
        self.assertTrue(self.eve_joined())

    def test_the_page_asks_again(self):
        url = reverse("item_move_project", args=[self.tent.pk])
        response = self.client.post(url, {"project": self.secret.pk})
        self.assertContains(response, "Bob Example will be added")
        self.assertNotContains(response, "Eve Example")
        confirmed = response.context["form"]["confirmed"].value()
        self.assertIn(ops.move_key(self.tent, self.secret), confirmed)
        self.meanwhile()
        response = self.client.post(
            url, {"project": self.secret.pk, "confirmed": confirmed}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Eve Example")
        self.assertFalse(self.eve_joined())
        # Confirmed as it is now
        confirmed = response.context["form"]["confirmed"].value()
        response = self.client.post(
            url, {"project": self.secret.pk, "confirmed": confirmed}
        )
        self.assertRedirects(response, self.tent.get_absolute_url())
        self.assertTrue(self.eve_joined())

    def test_the_api(self):
        url = f"/api/v1/items/{self.tent.pk}/move/"
        response = self.client.post(
            url, {"project_id": self.secret.pk}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        key = ops.move_key(self.tent, self.secret)
        self.assertEqual(response.json()["send"][0]["value"], key)
        self.assertIn(key, response.json()["detail"])
        # Older CLIs' true only gets the question
        response = self.client.post(
            url,
            {"project_id": self.secret.pk, "confirm": True},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.meanwhile()
        response = self.client.post(
            url,
            {"project_id": self.secret.pk, "confirm": key},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("changed meanwhile", response.json()["detail"])
        self.assertIn("Eve Example", response.json()["detail"])
        self.assertFalse(self.eve_joined())
        key = response.json()["send"][0]["value"]
        response = self.client.post(
            url,
            {"project_id": self.secret.pk, "confirm": key},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(self.eve_joined())

    def test_the_api_changed_under_the_locks(self):
        """Changed between the API's question and the locks: refused with
        the new key, like the first time (found 2026-11-29, verification
        round 11: a plain 400 without it)"""
        key = ops.move_key(self.tent, self.secret)
        real = ops.move_to_project

        def meanwhile(*args, **kwargs):
            with locks.meanwhile():
                self.meanwhile()
            return real(*args, **kwargs)

        with mock.patch.object(ops, "move_to_project", meanwhile):
            response = self.client.post(
                f"/api/v1/items/{self.tent.pk}/move/",
                {"project_id": self.secret.pk, "confirm": key},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("changed meanwhile", response.json()["detail"])
        self.assertIn("Eve Example", response.json()["detail"])
        # The new key (the request's changes are rolled back with it)
        self.assertNotEqual(response.json()["send"][0]["value"], key)
        self.assertFalse(self.eve_joined())


class SelectionMovePlanTest(TestCase):
    """The selection's "Move…" and ``todos/move/``"""

    def setUp(self):
        self.ada, self.bob, self.eve = person("Ada"), person("Bob"), person("Eve")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.eve])
        self.secret = project("Secret", members=[self.ada], all_access=False)
        tent = ops.create_list(project=self.pitch, title="Tent", creator=self.ada)
        self.water = ops.create_todo(
            todolist=tent, title="Water", creator=self.ada, assignees=[self.bob]
        )
        self.there = ops.create_list(
            project=self.secret, title="There", creator=self.ada
        )
        self.client.force_login(self.ada)

    def meanwhile(self):
        ops.assign(self.water, [self.eve], actor=self.ada)

    def eve_joined(self):
        return Membership.objects.filter(project=self.secret, user=self.eve).exists()

    def test_the_operation(self):
        key = ops.todos_move_key([self.water], self.secret, visible=False)
        self.meanwhile()
        with self.assertRaises(ops.PlanChanged):
            ops.move_todos_to(
                [self.water], todolist=self.there, actor=self.ada, key=key
            )
        self.assertFalse(self.eve_joined())

    def test_the_page_asks_again(self):
        url = reverse("todos_move_selected") + f"?items={self.water.pk}"
        data = {
            "project": self.secret.pk,
            "shown": self.secret.pk,
            "target": str(self.there.pk),
            "index": "end",
        }
        response = self.client.post(url, data)
        self.assertContains(response, "Bob Example will be added")
        confirmed = response.context["form"]["confirmed"].value()
        self.meanwhile()
        response = self.client.post(url, data | {"confirmed": confirmed})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Eve Example")
        self.assertFalse(self.eve_joined())
        confirmed = response.context["form"]["confirmed"].value()
        response = self.client.post(url, data | {"confirmed": confirmed})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.eve_joined())

    def test_the_api(self):
        data = {"ids": [self.water.pk], "list_id": self.there.pk}
        response = self.client.post(
            "/api/v1/todos/move/", data, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        key = response.json()["send"][0]["value"]
        self.meanwhile()
        response = self.client.post(
            "/api/v1/todos/move/",
            data | {"confirm": key},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("changed meanwhile", response.json()["detail"])
        self.assertFalse(self.eve_joined())

    def test_the_api_changed_under_the_locks(self):
        """Like ``items/{id}/move/`` (verification round 11)"""
        key = ops.todos_move_key([self.water], self.secret, visible=False)
        real = ops.move_todos_to

        def meanwhile(*args, **kwargs):
            with locks.meanwhile():
                self.meanwhile()
            return real(*args, **kwargs)

        with mock.patch.object(ops, "move_todos_to", meanwhile):
            response = self.client.post(
                "/api/v1/todos/move/",
                {"ids": [self.water.pk], "list_id": self.there.pk, "confirm": key},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("changed meanwhile", response.json()["detail"])
        self.assertIn("Eve Example", response.json()["detail"])
        # The new key (the request's changes are rolled back with it)
        self.assertNotEqual(response.json()["send"][0]["value"], key)
        self.assertFalse(self.eve_joined())
