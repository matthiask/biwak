"""Merging projects through the API (specs/merging-projects.md)"""

from unittest import mock

from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.test_utils import external, person, project


class MergeAPITest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.pia = external("Pia")
        self.pitch = project("Pitch", members=[self.ada, self.cleo, self.pia])
        self.website = project("Website", members=[self.ada, self.cleo, self.pia])
        self.secret = project("Secret", members=[self.bob], all_access=False)
        ops.create_list(project=self.pitch, title="Launch", creator=self.ada)

    def post(self, user, project=None, **data):
        _token, secret = APIToken.create_for(user=user, title="Test", access="write")
        return self.client.post(
            f"/api/v1/projects/{(project or self.pitch).pk}/merge/",
            {"into_id": self.website.pk} | data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def key(self):
        return project_ops.merge_plan(self.pitch, self.website).key()

    def test_says_first(self):
        response = self.post(self.ada)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("Moves 1 list to Website.", data["detail"])
        self.assertIn(
            "Pitch will be archived, marked as merged into Website.", data["detail"]
        )
        key = project_ops.merge_plan(self.pitch, self.website).key()
        self.assertIn(f"Send “confirm”: “{key}” to merge them.", data["detail"])
        self.assertEqual(data["send"][0]["field"], "confirm")
        self.assertEqual(data["send"][0]["value"], key)
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_changed_under_the_locks_asks_again(self):
        """The plan changed between the question and the locks: refused
        with the new key, like the first time (found 2026-11-29,
        verification round 11: a plain 400 without it)"""
        key = self.key()
        real = project_ops.merge_project

        def meanwhile(*args, **kwargs):
            with locks.meanwhile():
                ops.create_list(project=self.pitch, title="Later", creator=self.ada)
            return real(*args, **kwargs)

        with mock.patch.object(project_ops, "merge_project", meanwhile):
            response = self.post(self.ada, confirm=key)
        self.assertEqual(response.status_code, 400, response.content)
        data = response.json()
        self.assertIn("changed meanwhile", data["detail"])
        self.assertIn("Moves 2 lists to Website.", data["detail"])
        # The new key (the request's changes are rolled back with it)
        self.assertNotEqual(data["send"][0]["value"], key)

    def test_merges(self):
        response = self.post(self.ada, confirm=self.key())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], self.website.pk)
        self.assertFalse(Item.objects.filter(project=self.pitch).exists())
        self.pitch.refresh_from_db()
        self.assertEqual(self.pitch.merged_into, self.website)
        _token, secret = APIToken.create_for(user=self.ada, title="Read", access="read")
        response = self.client.get(
            f"/api/v1/projects/{self.pitch.pk}/",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.json()["merged_into_id"], self.website.pk)

    def test_merged_into_only_where_it_opens(self):
        self.post(self.ada, confirm=self.key())
        Project.objects.filter(pk=self.website.pk).update(is_all_access=False)
        Membership.objects.filter(project=self.website, user=self.ada).delete()
        Membership.objects.create(project=self.pitch, user=self.bob)
        _token, secret = APIToken.create_for(user=self.bob, title="Read", access="read")
        response = self.client.get(
            f"/api/v1/projects/{self.pitch.pk}/",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertIsNone(response.json()["merged_into_id"])

    def test_own_staff_only(self):
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                response = self.post(user, confirm=self.key())
                self.assertEqual(response.status_code, 403)
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_what_isnt_open(self):
        self.assertEqual(self.post(self.ada, into_id=self.secret.pk).status_code, 404)
        self.assertEqual(self.post(self.ada, project=self.secret).status_code, 404)

    def test_refused(self):
        response = self.post(self.ada, into_id=self.pitch.pk)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"], "A project can't be merged into itself."
        )
        archived = project("Archived", members=[self.ada])
        archived.archived_at = archived.created_at
        archived.save()
        response = self.post(self.ada, into_id=archived.pk, confirm=self.key())
        self.assertEqual(
            response.json()["detail"],
            "Nothing moves into or out of an archived project.",
        )

    def test_changed_meanwhile(self):
        """The plan's key from the first answer, the plan changed since:
        refused like the page, with the new plan and its key (decided
        2026-11-29 by the user, verification round 9: ``confirm: true``
        merged whatever the plan was now)"""
        key = self.key()
        Membership.objects.create(project=self.pitch, user=self.bob)
        for confirm in [key, "true"]:
            with self.subTest(confirm=confirm):
                response = self.post(self.ada, confirm=confirm)
                self.assertEqual(response.status_code, 400)
                data = response.json()
                self.assertTrue(
                    data["detail"].startswith(
                        "Pitch or Website changed meanwhile: nothing was merged."
                        " Moves 1 list to Website."
                    ),
                    data["detail"],
                )
                self.assertEqual(data["send"][0]["value"], self.key())
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())
        self.assertEqual(self.post(self.ada, confirm=self.key()).status_code, 200)
