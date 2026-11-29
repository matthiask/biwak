"""Merging projects through the API (specs/merging-projects.md)"""

from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.items import operations as ops
from biwak.items.models import Item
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

    def test_says_first(self):
        response = self.post(self.ada)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("Moves 1 list to Website.", data["detail"])
        self.assertIn(
            "Pitch will be archived, marked as merged into Website.", data["detail"]
        )
        self.assertIn("Send “confirm”: true to merge them anyway.", data["detail"])
        self.assertEqual(data["send"][0]["field"], "confirm")
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_merges(self):
        response = self.post(self.ada, confirm=True)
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
        self.post(self.ada, confirm=True)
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
                response = self.post(user, confirm=True)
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
        response = self.post(self.ada, into_id=archived.pk, confirm=True)
        self.assertEqual(
            response.json()["detail"],
            "Nothing moves into or out of an archived project.",
        )
