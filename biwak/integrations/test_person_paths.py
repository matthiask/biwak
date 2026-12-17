"""Integrations are managed only on their page (decided 2026-12-17 by the
user, verification round 34): the person paths (activating, deactivating,
names, away; pages and API) refuse them, its own token too"""

import datetime as dt

from django.test import TestCase
from django.utils import timezone

from biwak.accounts.models import APIToken
from biwak.test_utils import integration, person, project


REFUSAL = "Newsletter outreach is an integration: manage it on its page."


class Base(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.tool = integration()
        self.website = project("Website", members=[self.root, self.tool])
        _token, secret = APIToken.create_for(
            user=self.root, title="CLI", access="write"
        )
        self.admin_headers = {"authorization": f"Bearer {secret}"}
        _token, secret = APIToken.create_for(
            user=self.tool, title="Workbench", access="write"
        )
        self.tool_headers = {"authorization": f"Bearer {secret}"}

    def send(self, method, path, data=None, *, headers):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers=headers,
        )


class ActivationTest(Base):
    def setUp(self):
        super().setUp()
        self.tool.is_active = False
        self.tool.save(update_fields=["is_active"])

    def test_api_activate_with_the_mail(self):
        for path, data in [
            (f"people/{self.tool.pk}/activate/", {"mail": True}),
            ("people/activate/", {"ids": [self.tool.pk], "mail": True}),
            (f"people/{self.tool.pk}/activate/", {}),
        ]:
            with self.subTest(path, data=data):
                response = self.send("post", path, data, headers=self.admin_headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"], REFUSAL)
        self.tool.refresh_from_db()
        self.assertFalse(self.tool.is_active)
        self.assertIsNone(self.tool.invited_at)
        response = self.send("get", "invitations/", headers=self.admin_headers)
        self.assertEqual(response.status_code, 200)

    def test_api_deactivate(self):
        self.tool.is_active = True
        self.tool.save(update_fields=["is_active"])
        for path, data in [
            (f"people/{self.tool.pk}/deactivate/", None),
            ("people/deactivate/", {"ids": [self.tool.pk]}),
        ]:
            with self.subTest(path):
                response = self.send("post", path, data, headers=self.admin_headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"], REFUSAL)
        self.tool.refresh_from_db()
        self.assertTrue(self.tool.is_active)

    def test_pages(self):
        self.client.force_login(self.root)
        for name in ("activate", "deactivate"):
            with self.subTest(name):
                response = self.client.post(
                    f"/people/{self.tool.pk}/{name}/", {"mail": "on"}
                )
                self.assertEqual(response.status_code, 403)
        self.tool.refresh_from_db()
        self.assertFalse(self.tool.is_active)
        self.assertIsNone(self.tool.invited_at)

    def test_its_page_still_activates_it(self):
        self.client.force_login(self.root)
        response = self.client.post(f"/integrations/{self.tool.pk}/activate/")
        self.assertEqual(response.status_code, 302)
        self.tool.refresh_from_db()
        self.assertTrue(self.tool.is_active)

    def test_activating_with_the_mail_refused(self):
        """The operation itself: no invitation for an integration"""
        from biwak.organizations import activation

        with self.assertRaisesMessage(PermissionError, REFUSAL):
            activation.activate([self.tool], actor=self.root, mail=True)
        self.tool.refresh_from_db()
        self.assertFalse(self.tool.is_active)

    def test_an_integration_invited_before_isnt_listed(self):
        """Invited by the bug before this fix: the list doesn't crash"""
        self.tool.is_active = True
        self.tool.invited_by, self.tool.invited_at = self.root, timezone.now()
        self.tool.save(update_fields=["is_active", "invited_by", "invited_at"])
        response = self.send("get", "invitations/", headers=self.admin_headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])


class NameTest(Base):
    def test_api(self):
        for headers in (self.tool_headers, self.admin_headers):
            with self.subTest(headers=headers):
                response = self.send(
                    "put",
                    f"people/{self.tool.pk}/name/",
                    {"full_name": "Ada Lovelace"},
                    headers=headers,
                )
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"], REFUSAL)
        self.tool.refresh_from_db()
        self.assertEqual(self.tool.full_name, "Newsletter outreach")

    def test_page(self):
        self.client.force_login(self.root)
        response = self.client.post(
            f"/people/{self.tool.pk}/name/", {"full_name": "Ada Lovelace"}
        )
        self.assertEqual(response.status_code, 403)
        self.tool.refresh_from_db()
        self.assertEqual(self.tool.full_name, "Newsletter outreach")

    def test_its_page_still_renames_it(self):
        self.client.force_login(self.root)
        response = self.client.post(
            f"/integrations/{self.tool.pk}/edit/", {"name": "Outreach"}
        )
        self.assertEqual(response.status_code, 302)
        self.tool.refresh_from_db()
        self.assertEqual(self.tool.full_name, "Outreach")


class AwayTest(Base):
    def test_api(self):
        until = (timezone.localdate() + dt.timedelta(days=3)).isoformat()
        for headers in (self.tool_headers, self.admin_headers):
            for method, data in (("put", {"until": until}), ("delete", None)):
                with self.subTest(method, headers=headers):
                    response = self.send(
                        method, f"people/{self.tool.pk}/away/", data, headers=headers
                    )
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json()["detail"], REFUSAL)
        self.tool.refresh_from_db()
        self.assertIsNone(self.tool.away_until)

    def test_page(self):
        self.client.force_login(self.root)
        until = timezone.localdate() + dt.timedelta(days=3)
        response = self.client.post(
            f"/people/{self.tool.pk}/away/", {"away_until": until.isoformat()}
        )
        self.assertEqual(response.status_code, 404)
        self.tool.refresh_from_db()
        self.assertIsNone(self.tool.away_until)


class JoinAndSubscribeTest(Base):
    """Decided 2026-12-17 by the user, verification round 34"""

    def test_joining_refused(self):
        response = self.send(
            "post", f"projects/{self.website.pk}/join/", headers=self.tool_headers
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "Only staff can join projects.")

    def test_subscribing_refused(self):
        from biwak.activity.models import Subscription
        from biwak.items import operations as ops

        todolist = ops.create_list(
            project=self.website, title="Outreach", creator=self.root
        )
        todo = ops.create_todo(todolist=todolist, title="Call", creator=self.root)
        response = self.send(
            "put", f"items/{todo.pk}/subscription/", headers=self.tool_headers
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "Integrations aren't subscribed.")
        self.assertFalse(Subscription.objects.filter(user=self.tool).exists())
