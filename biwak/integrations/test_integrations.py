"""Integrations (specs/integrations.md): the operations, the pages, the
palette, the API, the Django admin, the audit log and the daily mail about
unused tokens"""

import datetime as dt
from unittest import mock

from django.core import mail
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken, User, today
from biwak.accounts.test_images import picture
from biwak.audit.models import LoggedAction
from biwak.integrations import operations as ops
from biwak.organizations import activation
from biwak.outbox.models import Kind as MailKind, OutgoingMail
from biwak.palette.test_actions import palette_data
from biwak.projects import operations as project_ops
from biwak.test_utils import (
    assert_modal,
    assert_modal_redirect,
    external,
    integration,
    person,
    project,
)


def png():
    return picture()


class OperationsTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")

    def test_admins_make_and_change_integrations(self):
        tool = ops.create(name="  Newsletter outreach ", actor=self.root)
        self.assertTrue(tool.is_integration)
        self.assertIsNone(tool.email)
        self.assertIsNone(tool.organization)
        self.assertEqual(tool.full_name, "Newsletter outreach")
        ops.rename(tool, name="Outreach", actor=self.root)
        tool.refresh_from_db()
        self.assertEqual(str(tool), "Outreach")
        for actor in (self.ada, external("Pia"), person("Cleo", client=True)):
            with self.subTest(actor), self.assertRaises(PermissionError):
                ops.create(name="Invoices", actor=actor)
            with self.subTest(actor), self.assertRaises(PermissionError):
                ops.rename(tool, name="Mine", actor=actor)

    def test_tokens(self):
        tool = integration()
        token, secret = ops.create_token(
            tool, title="Workbench production", access="write", actor=self.root
        )
        self.assertTrue(secret.startswith("biwak_"))
        self.assertIsNone(token.expires_on)
        self.assertEqual(token.created_by, self.root)
        with self.assertRaises(PermissionError):
            ops.create_token(tool, title="Mine", access="read", actor=self.ada)
        with self.assertRaises(PermissionError):
            ops.revoke_token(token, actor=self.ada)
        self.assertTrue(ops.revoke_token(token, actor=self.root))
        self.assertFalse(APIToken.objects.filter(pk=token.pk).exists())

    def test_a_token_made_while_deactivated_meanwhile_is_refused(self):
        tool = integration()
        User.objects.filter(pk=tool.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            ops.create_token(tool, title="Late", access="read", actor=self.root)
        self.assertFalse(APIToken.objects.exists())

    def test_deactivating_revokes_its_tokens_admins_only(self):
        tool = integration()
        token, _secret = ops.create_token(
            tool, title="Workbench", access="read", actor=self.root
        )
        self.assertFalse(activation.can_change(self.ada, tool))
        with self.assertRaisesMessage(
            PermissionError, "Only admins manage integrations."
        ):
            activation.deactivate([tool], actor=self.ada)
        activation.deactivate([tool], actor=self.root)
        tool.refresh_from_db()
        self.assertFalse(tool.is_active)
        self.assertFalse(APIToken.objects.filter(pk=token.pk).exists())
        # Activating gives no token back
        activation.activate([tool], actor=self.root)
        tool.refresh_from_db()
        self.assertTrue(tool.is_active)
        self.assertFalse(tool.api_tokens.exists())

    def test_admins_add_it_to_projects_others_may_remove_it(self):
        tool = integration()
        website = project(members=[self.ada])
        self.assertNotIn(tool, project_ops.addable_people(website, self.ada))
        self.assertIn(tool, project_ops.addable_people(website, self.root))
        with self.assertRaises(PermissionError):
            project_ops.add_member(website, tool, actor=self.ada)
        project_ops.add_member(website, tool, actor=self.root)
        self.assertTrue(website.memberships.filter(user=tool).exists())
        # Nothing mailed it: it has no address
        self.assertFalse(OutgoingMail.objects.exists())
        project_ops.remove_member(website, tool, actor=self.ada)
        self.assertFalse(website.memberships.filter(user=tool).exists())

    def test_a_merge_takes_it_along(self):
        tool = integration()
        source = project("Source", members=[self.ada, tool])
        target = project("Target", members=[self.ada])
        project_ops.merge_project(source, into=target, actor=self.ada)
        self.assertTrue(target.memberships.filter(user=tool).exists())

    def test_no_reset_of_its_sign_in(self):
        tool = integration()
        ops.create_token(tool, title="Workbench", access="read", actor=self.root)
        self.assertFalse(activation.can_reset_sign_in(self.root, tool))
        with self.assertRaises(activation.ActivationError):
            activation.reset_sign_in(tool, actor=self.root)
        self.assertTrue(tool.api_tokens.exists())


class PagesTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.tool = integration()
        self.website = project("Website", members=[self.tool])
        self.secret_project = project("Secret", members=[self.tool], all_access=False)
        self.token, _secret = ops.create_token(
            self.tool, title="Workbench production", access="write", actor=self.root
        )
        self.client.force_login(self.root)

    def test_the_list_and_the_page(self):
        response = self.client.get("/integrations/")
        self.assertContains(response, "Newsletter outreach")
        self.assertContains(response, "Workbench production")
        self.assertContains(response, "never used")
        self.assertContains(response, self.website.get_absolute_url())
        # A limited project the admin isn't in: named, not linked
        self.assertContains(response, "Secret")
        self.assertNotContains(response, self.secret_project.get_absolute_url())
        self.assertContains(
            response, 'class="wb-avatar wb-avatar-md wb-mark wb-mark-integration"'
        )
        response = self.client.get(f"/integrations/{self.tool.pk}/")
        self.assertContains(response, "Revoke…")
        self.assertContains(response, "New token…")
        self.assertContains(response, "Deactivate…")

    def test_the_empty_state(self):
        User.objects.filter(pk=self.tool.pk).delete()
        response = self.client.get("/integrations/")
        self.assertContains(response, "No integrations yet.")

    def test_admins_only(self):
        for user, status in [
            (self.ada, 403),
            (external("Pia"), 404),
            (person("Cleo", client=True), 404),
        ]:
            self.client.force_login(user)
            for url in [
                "/integrations/",
                "/integrations/new/",
                f"/integrations/{self.tool.pk}/",
                f"/integrations/{self.tool.pk}/edit/",
                f"/integrations/{self.tool.pk}/tokens/new/",
                f"/integrations/{self.tool.pk}/tokens/{self.token.pk}/revoke/",
                f"/integrations/{self.tool.pk}/deactivate/",
            ]:
                with self.subTest(user=user, url=url):
                    self.assertEqual(self.client.get(url).status_code, status)
        # A person isn't an integration
        self.client.force_login(self.root)
        self.assertEqual(
            self.client.get(f"/integrations/{self.ada.pk}/").status_code, 404
        )

    def test_new_integration(self):
        response = self.client.get("/integrations/new/", headers={"HX-Modal": "true"})
        assert_modal(self, response, title="New integration")
        response = self.client.post(
            "/integrations/new/", {"name": "Invoices"}, headers={"HX-Modal": "true"}
        )
        made = User.objects.get(full_name="Invoices")
        assert_modal_redirect(self, response, f"/integrations/{made.pk}/")
        self.assertTrue(made.is_integration)
        response = self.client.post("/integrations/new/", {"name": "  "})
        self.assertContains(response, "This field is required.")

    def test_edit_with_an_image(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        response = self.client.post(
            f"/integrations/{self.tool.pk}/edit/",
            {
                "name": "Outreach",
                "image": SimpleUploadedFile("tool.png", png(), "image/png"),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.tool.refresh_from_db()
        self.assertEqual(self.tool.full_name, "Outreach")
        self.assertTrue(self.tool.image)
        response = self.client.post(
            f"/integrations/{self.tool.pk}/edit/",
            {"name": "Outreach", "remove_image": "on"},
        )
        self.tool.refresh_from_db()
        self.assertFalse(self.tool.image)

    def test_a_token_shows_its_secret_once(self):
        response = self.client.post(
            f"/integrations/{self.tool.pk}/tokens/new/",
            {"title": "Staging", "access": "read"},
            headers={"HX-Modal": "true"},
        )
        self.assertEqual(response.status_code, 200)
        token = self.tool.api_tokens.get(title="Staging")
        self.assertEqual(token.access, "read")
        secret = response.context["secret"]
        self.assertContains(response, secret)
        self.assertEqual(APIToken.objects.for_secret(secret), token)
        # No access chosen: the admin decides
        response = self.client.post(
            f"/integrations/{self.tool.pk}/tokens/new/", {"title": "Other"}
        )
        self.assertContains(response, "This field is required.")
        self.assertFalse(self.tool.api_tokens.filter(title="Other").exists())
        response = self.client.get(f"/integrations/{self.tool.pk}/")
        self.assertNotContains(response, secret)

    def test_revoke_deactivate_activate(self):
        url = f"/integrations/{self.tool.pk}/tokens/{self.token.pk}/revoke/"
        assert_modal(
            self,
            self.client.get(url, headers={"HX-Modal": "true"}),
            title="Revoke the token Workbench production?",
        )
        self.client.post(url)
        self.assertFalse(APIToken.objects.filter(pk=self.token.pk).exists())
        self.client.post(f"/integrations/{self.tool.pk}/deactivate/")
        self.tool.refresh_from_db()
        self.assertFalse(self.tool.is_active)
        response = self.client.get(f"/integrations/{self.tool.pk}/")
        self.assertContains(response, "Activate…")
        self.assertNotContains(response, "New token…")
        self.client.post(f"/integrations/{self.tool.pk}/activate/")
        self.tool.refresh_from_db()
        self.assertTrue(self.tool.is_active)

    def test_the_people_pages(self):
        response = self.client.get("/people/")
        self.assertContains(response, 'data-people-group="integration"')
        self.assertContains(response, reverse("integrations"))
        response = self.client.get(f"/people/{self.tool.pk}/")
        self.assertContains(response, "Manage the integration")
        self.assertContains(response, "integration")
        # Not the people's questions
        self.assertNotContains(response, "Edit the name…")
        self.assertNotContains(response, "Reset sign-in…")
        self.assertNotContains(response, "Change organization")
        # Staff see it, not its management
        self.client.force_login(self.ada)
        response = self.client.get("/people/")
        self.assertContains(response, 'data-people-group="integration"')
        self.assertNotContains(response, reverse("integrations"))
        response = self.client.get(f"/people/{self.tool.pk}/")
        self.assertNotContains(response, "Manage the integration")
        self.assertNotContains(response, "Deactivate…")
        # A project's people page lists it with its mark, also for clients
        cleo = person("Cleo", client=True)
        self.website.memberships.create(user=cleo)
        for user in (self.ada, cleo):
            self.client.force_login(user)
            response = self.client.get(f"/projects/{self.website.pk}/people/")
            with self.subTest(user):
                self.assertContains(response, 'data-people-group="integration"')
                self.assertContains(response, "Newsletter outreach")
        # Clients don't find it on the People page
        response = self.client.get("/people/")
        self.assertNotContains(response, 'data-people-group="integration"')

    def test_no_address_shown(self):
        """Without an address nothing is printed in its place, not "None"
        (verification round 35)"""
        pia = external("Pia")
        self.website.memberships.create(user=pia)
        pages = [
            "/people/",
            f"/people/{self.tool.pk}/",
            f"/projects/{self.website.pk}/people/",
        ]
        for user in (self.root, self.ada, pia):
            self.client.force_login(user)
            for url in pages:
                with self.subTest(user=user, url=url):
                    content = self.client.get(url).content.decode()
                    self.assertNotRegex(content, r">\s*None\s*<")
        self.client.force_login(self.root)
        for left_at, url in [
            (None, "/people/?inactive=1"),
            (today(), "/people/?left=1"),
        ]:
            User.objects.filter(pk=self.tool.pk).update(
                is_active=False, left_at=left_at
            )
            with self.subTest(url):
                response = self.client.get(url)
                self.assertContains(response, "Newsletter outreach")
                self.assertNotRegex(response.content.decode(), r">\s*None\s*<")

    def test_staff_dont_get_it_offered_to_add(self):
        other = project("Shop", members=[self.ada])
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{other.pk}/people/add/")
        self.assertNotContains(response, "Newsletter outreach")
        self.client.force_login(self.root)
        response = self.client.get(f"/projects/{other.pk}/people/add/")
        self.assertContains(response, "Newsletter outreach")

    def test_not_among_the_assignees_to_filter_by(self):
        """Nothing is assigned to it, so the to-dos page's "Assigned to"
        leaves it out (decided 2026-12-17 by the user, verification round
        35); Ada, a member too, is offered"""
        self.website.memberships.create(user=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get("/todos/")
        values = [
            value
            for value, _label in response.context["form"].fields["assignee"].choices
        ]
        self.assertIn(str(self.ada.pk), values)
        self.assertNotIn(str(self.tool.pk), values)
        self.assertNotContains(response, "Newsletter outreach")


class PaletteTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.tool = integration()

    def actions(self, url):
        return palette_data(self.client.get(url))["actions"]

    def labels(self, url, group="page"):
        return [a["label"] for a in self.actions(url) if a["group"] == group]

    def test_admins(self):
        self.client.force_login(self.root)
        self.assertIn("Go to integrations", self.labels("/projects/", "everywhere"))
        self.assertEqual(self.labels("/integrations/"), ["New integration"])
        self.assertEqual(
            self.labels(f"/integrations/{self.tool.pk}/"),
            ["New token…", "Edit", "Deactivate…"],
        )
        self.assertEqual(
            self.labels(f"/people/{self.tool.pk}/"), ["Manage the integration"]
        )

    def test_staff(self):
        self.client.force_login(person("Ada"))
        self.assertNotIn("Go to integrations", self.labels("/projects/", "everywhere"))
        self.assertEqual(self.labels(f"/people/{self.tool.pk}/"), [])


class APITest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.tool = integration()
        self.website = project("Website", members=[self.tool])

    def headers(self, user, access="write"):
        _token, secret = APIToken.create_for(user=user, title="Test", access=access)
        return {"authorization": f"Bearer {secret}"}

    def send(self, method, path, headers, data=None):
        return getattr(self.client, method)(
            f"/api/v1/{path}", data, content_type="application/json", headers=headers
        )

    def test_admins_manage_integrations(self):
        root = self.headers(self.root)
        response = self.send("get", "integrations/", root)
        [out] = response.json()
        self.assertEqual(out["name"], "Newsletter outreach")
        self.assertTrue(out["is_integration"])
        self.assertEqual(out["mark"], "integration")
        self.assertEqual(out["projects"][0]["name"], "Website")
        response = self.send("post", "integrations/", root, {"name": "Invoices"})
        self.assertEqual(response.status_code, 201)
        made = response.json()["id"]
        self.assertEqual(
            self.send("post", "integrations/", root, {"name": " "}).status_code, 400
        )
        response = self.send(
            "patch", f"integrations/{made}/", root, {"name": "Invoicing"}
        )
        self.assertEqual(response.json()["name"], "Invoicing")
        response = self.send(
            "post",
            f"integrations/{made}/tokens/",
            root,
            {"title": "Workbench", "access": "read"},
        )
        self.assertEqual(response.status_code, 201)
        secret = response.json()["secret"]
        token_id = response.json()["id"]
        self.assertEqual(response.json()["created_by"]["id"], self.root.pk)
        listed = self.send("get", f"integrations/{made}/tokens/", root).json()
        self.assertEqual([t["id"] for t in listed], [token_id])
        self.assertNotIn("secret", listed[0])
        # The token works as the integration
        me = self.send("get", "me/", {"authorization": f"Bearer {secret}"}).json()
        self.assertEqual(me["id"], made)
        response = self.send("delete", f"integrations/{made}/tokens/{token_id}/", root)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.send("get", "me/", {"authorization": f"Bearer {secret}"}).status_code,
            401,
        )
        response = self.send("post", f"integrations/{made}/deactivate/", root)
        self.assertFalse(response.json()["is_active"])
        self.assertEqual(
            self.send("get", "integrations/", root).json()[0]["id"], self.tool.pk
        )
        self.assertEqual(
            [
                i["id"]
                for i in self.send("get", "integrations/?inactive=1", root).json()
            ],
            [made],
        )
        response = self.send(
            "post",
            f"integrations/{made}/tokens/",
            root,
            {"title": "Late", "access": "read"},
        )
        self.assertEqual(response.status_code, 400)
        response = self.send("post", f"integrations/{made}/activate/", root)
        self.assertTrue(response.json()["is_active"])

    def test_the_image(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        root = self.headers(self.root)
        response = self.client.put(
            f"/api/v1/integrations/{self.tool.pk}/image/",
            encode_multipart(
                BOUNDARY, {"image": SimpleUploadedFile("tool.png", png())}
            ),
            content_type=MULTIPART_CONTENT,
            headers=root,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["image_url"])
        response = self.send("delete", f"integrations/{self.tool.pk}/image/", root)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["image_url"])

    def test_others_are_refused(self):
        for user, status in [
            (self.ada, 403),
            (external("Pia"), 404),
            (person("Cleo", client=True), 404),
            (self.tool, 404),
        ]:
            headers = self.headers(user)
            with self.subTest(user):
                self.assertEqual(
                    self.send("get", "integrations/", headers).status_code, status
                )
                self.assertEqual(
                    self.send(
                        "post", "integrations/", headers, {"name": "Mine"}
                    ).status_code,
                    status,
                )
                self.assertEqual(
                    self.send(
                        "post",
                        f"integrations/{self.tool.pk}/tokens/",
                        headers,
                        {"title": "Mine", "access": "write"},
                    ).status_code,
                    status,
                )

    def test_adding_to_projects_admins_only(self):
        other = project("Shop", members=[self.ada])
        data = {"person_id": self.tool.pk}
        response = self.send(
            "post", f"projects/{other.pk}/members/", self.headers(self.ada), data
        )
        self.assertEqual(response.status_code, 403)
        response = self.send(
            "post", f"projects/{other.pk}/members/", self.headers(self.root), data
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["is_integration"])
        self.assertIsNone(response.json()["notify"])

    def test_personal_settings_are_refused(self):
        headers = self.headers(self.tool)
        for method, path, data in [
            ("put", "me/", {"theme": "dark"}),
            ("delete", "me/image/", None),
            ("put", "me/away/", {"until": str(today() + dt.timedelta(days=1))}),
            ("delete", "me/away/", None),
            ("get", "tokens/", None),
            ("get", "me/notifications/", None),
            ("put", "me/notifications/", {"quiet_hours": True}),
            ("get", "me/push-subscriptions/", None),
        ]:
            with self.subTest(path=path, method=method):
                response = self.send(method, path, headers, data)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(
                    response.json()["detail"],
                    "Integrations have no personal settings.",
                )
        # It reads who it is, and ends its own token
        self.assertTrue(self.send("get", "me/", headers).json()["is_integration"])
        self.assertEqual(
            self.send("delete", "tokens/current/", headers).status_code, 200
        )
        self.assertEqual(self.send("get", "me/", headers).status_code, 401)


class AdminTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.tool = integration()
        self.client.force_login(self.root)

    def test_read_only_for_integrations(self):
        url = reverse("admin:accounts_user_change", args=[self.tool.pk])
        response = self.client.get(url)
        self.assertContains(
            response, "Integrations are managed on the integrations page."
        )
        response = self.client.post(url, {"full_name": "Changed", "is_active": ""})
        self.assertEqual(response.status_code, 403)
        self.tool.refresh_from_db()
        self.assertEqual(self.tool.full_name, "Newsletter outreach")
        # The add form makes people
        response = self.client.get(reverse("admin:accounts_user_add"))
        self.assertNotContains(response, 'name="is_integration"')
        self.assertContains(
            self.client.get(reverse("admin:accounts_user_changelist")),
            "Newsletter outreach",
        )


class AuditTest(TestCase):
    def test_making_and_revoking_a_token_is_logged_under_the_admin(self):
        root = person("Root", is_admin=True)
        tool = integration()
        LoggedAction.objects.all().delete()
        self.client.force_login(root)
        self.client.post(
            f"/integrations/{tool.pk}/tokens/new/",
            {"title": "Workbench", "access": "read"},
        )
        token = tool.api_tokens.get()
        self.client.post(f"/integrations/{tool.pk}/tokens/{token.pk}/revoke/")
        rows = LoggedAction.objects.filter(table_name="accounts_apitoken").order_by(
            "pk"
        )
        self.assertEqual([row.action for row in rows], ["I", "D"])
        for row in rows:
            self.assertIn(f"user-{root.pk}-", row.user_name)
            self.assertEqual(row.row_data["created_by_id"], str(root.pk))
            self.assertNotIn("key_hash", row.row_data)
            self.assertNotIn("unused_told_on", row.row_data)


class UnusedTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True, language="de")
        self.ida = person("Ida", is_admin=True)
        self.ada = person("Ada")
        self.tool = integration()
        self.token, _secret = ops.create_token(
            self.tool, title="Workbench production", access="read", actor=self.root
        )
        self.day = today()

    def on(self, days):
        """``tell_unused()`` ``days`` after today, at noon"""
        moment = timezone.make_aware(
            dt.datetime.combine(self.day + dt.timedelta(days=days), dt.time(12)),
            timezone.get_default_timezone(),
        )
        with mock.patch("biwak.outbox.sending.timezone.now", return_value=moment):
            return ops.tell_unused(now=moment)

    def mails(self):
        return OutgoingMail.objects.filter(kind=MailKind.INTEGRATION)

    def used(self, days):
        APIToken.objects.filter(pk=self.token.pk).update(
            last_used_on=self.day + dt.timedelta(days=days), unused_told_on=None
        )

    def test_the_29th_30th_and_31st_day(self):
        self.used(0)
        self.assertEqual(self.on(29), 0)
        self.assertEqual(self.on(30), 1)
        # One mail per admin, staff none
        self.assertEqual(
            sorted(row.recipients[0] for row in self.mails()),
            ["ida@example.org", "root@example.org"],
        )
        self.token.refresh_from_db()
        self.assertEqual(self.token.unused_told_on, self.day + dt.timedelta(days=30))
        # Told once
        self.assertEqual(self.on(31), 0)
        self.assertEqual(self.mails().count(), 2)

    def test_never_used(self):
        self.assertEqual(self.on(29), 0)
        self.assertEqual(self.on(30), 1)

    def test_used_again_and_stopped_again(self):
        self.used(0)
        self.on(30)
        # Its next use clears the mark (``extend()``)
        self.used(40)
        self.assertEqual(self.on(69), 0)
        self.assertEqual(self.on(70), 1)
        self.assertEqual(self.mails().count(), 4)

    def test_deactivated_integrations_left_out(self):
        User.objects.filter(pk=self.tool.pk).update(is_active=False)
        self.assertEqual(self.on(30), 0)

    def test_the_mail(self):
        self.used(0)
        self.on(30)
        mail.outbox.clear()
        for row in self.mails():
            message = row.message
            with self.subTest(row.recipients):
                if row.recipients == ["root@example.org"]:
                    # German for the admin who chose it
                    self.assertIn("30 Tage", message["subject"])
                else:
                    self.assertEqual(
                        message["subject"],
                        "[Biwak] An integration's token wasn't used for 30 days",
                    )
                    self.assertIn(
                        "The token “Workbench production” of Newsletter"
                        " outreach was last used on",
                        message["body"],
                    )
                    self.assertIn(f"/integrations/{self.tool.pk}/", message["body"])

    def test_several_tokens_in_one_mail(self):
        ops.create_token(self.tool, title="Staging", access="read", actor=self.root)
        self.assertEqual(self.on(30), 2)
        self.assertEqual(self.mails().count(), 2)
        row = self.mails().get(recipients=["ida@example.org"])
        self.assertEqual(
            row.message["subject"],
            "[Biwak] 2 tokens of integrations weren't used for 30 days",
        )
        self.assertIn("never used since it was made", row.message["body"])

    def test_in_fairy_tasks(self):
        from django.core.management import call_command

        APIToken.objects.filter(pk=self.token.pk).update(
            created_at=timezone.now() - dt.timedelta(days=40)
        )
        call_command("fairy_tasks")
        self.assertEqual(self.mails().count(), 2)
