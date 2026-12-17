"""The all-access switch and archiving are own staff only: externals and
integrations change a project's name, description and color, not who
sees it or whether it's archived (decided 2026-12-17 by the user,
verification round 34, specs/access.md)"""

from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.projects import operations as project_ops
from biwak.test_utils import MODAL, external, integration, person, project


class Base(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.pia = external("Pia")
        self.tool = integration()
        self.website = project("Website", members=[self.ada, self.pia, self.tool])

    def patch(self, user, data):
        _token, secret = APIToken.create_for(user=user, title="CLI", access="write")
        return self.client.patch(
            f"/api/v1/projects/{self.website.pk}/",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )


class APITest(Base):
    def test_refused_to_externals_and_integrations(self):
        for user in (self.pia, self.tool):
            for data, text in [
                (
                    {"is_all_access": False},
                    "Only own staff switch projects between all-access and limited.",
                ),
                ({"archived": True}, "Only own staff archive projects."),
            ]:
                with self.subTest(str(user), data=data):
                    response = self.patch(user, data)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json()["detail"], text)
        self.website.refresh_from_db()
        self.assertTrue(self.website.is_all_access)
        self.assertIsNone(self.website.archived_at)

    def test_the_rest_they_change(self):
        for user in (self.pia, self.tool):
            with self.subTest(str(user)):
                response = self.patch(user, {"name": f"Website {user.pk}"})
                self.assertEqual(response.status_code, 200)
                # The same value: nothing switched
                response = self.patch(user, {"is_all_access": True})
                self.assertEqual(response.status_code, 200)

    def test_own_staff(self):
        response = self.patch(self.ada, {"is_all_access": False})
        self.assertEqual(response.status_code, 200)
        response = self.patch(self.ada, {"archived": True})
        self.assertEqual(response.status_code, 200)
        self.website.refresh_from_db()
        self.assertFalse(self.website.is_all_access)
        self.assertIsNotNone(self.website.archived_at)

    def test_unarchiving(self):
        project_ops.archive_project(self.website, actor=self.ada)
        response = self.patch(self.pia, {"archived": False})
        self.assertEqual(response.status_code, 403)
        self.website.refresh_from_db()
        self.assertIsNotNone(self.website.archived_at)


class OperationTest(Base):
    def test_update_project(self):
        with self.assertRaises(PermissionError):
            project_ops.update_project(
                self.website, actor=self.pia, is_all_access=False
            )
        project_ops.update_project(self.website, actor=self.pia, name="Site")
        self.website.refresh_from_db()
        self.assertTrue(self.website.is_all_access)
        self.assertEqual(self.website.name, "Site")


class PagesTest(Base):
    def test_an_external(self):
        self.client.force_login(self.pia)
        response = self.client.get(self.website.get_absolute_url())
        self.assertContains(response, f"/projects/{self.website.pk}/edit/")
        self.assertNotContains(response, f"/projects/{self.website.pk}/archive/")
        response = self.client.get(f"/projects/{self.website.pk}/edit/", headers=MODAL)
        self.assertContains(response, 'name="name"')
        self.assertNotContains(response, 'name="is_all_access"')
        # Posted anyway: left alone
        self.client.post(
            f"/projects/{self.website.pk}/edit/",
            {"name": "Site", "description": "", "color": ""},
        )
        self.website.refresh_from_db()
        self.assertEqual(self.website.name, "Site")
        self.assertTrue(self.website.is_all_access)
        response = self.client.post(f"/projects/{self.website.pk}/archive/")
        self.assertEqual(response.status_code, 403)
        self.website.refresh_from_db()
        self.assertIsNone(self.website.archived_at)

    def test_own_staff(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.website.get_absolute_url())
        self.assertContains(response, f"/projects/{self.website.pk}/archive/")
        response = self.client.get(f"/projects/{self.website.pk}/edit/", headers=MODAL)
        self.assertContains(response, 'name="is_all_access"')
