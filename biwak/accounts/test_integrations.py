"""Integrations' accounts and tokens in the model (specs/integrations.md):
no address, never a client or an admin, tokens that never expire"""

import datetime as dt

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from biwak.accounts import sso
from biwak.accounts.models import (
    INTEGRATION_MARK,
    APIToken,
    User,
    prune_api_tokens,
    today,
)
from biwak.organizations.models import Organization
from biwak.test_utils import integration, person, project


class AccountTest(TestCase):
    def test_a_person_has_an_address_an_integration_none(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create(email=None, full_name="Nobody")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create(
                email="tool@example.org", full_name="Tool", is_integration=True
            )
        # Several integrations: no address doesn't count as taken
        integration("Newsletter outreach")
        integration("Invoices")
        self.assertEqual(User.objects.filter(email__isnull=True).count(), 2)

    def test_never_a_client_or_an_admin(self):
        for field in ("is_client", "is_admin"):
            with (
                self.subTest(field),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                integration(**{field: True})
        tool = integration()
        tool.is_admin = True
        with self.assertRaises(ValidationError):
            tool.clean()

    def test_names_mark_and_reach(self):
        tool = integration()
        self.assertEqual(str(tool), "Newsletter outreach")
        # A tool has no first name
        self.assertEqual(tool.get_short_name(), "Newsletter outreach")
        self.assertEqual(tool.mark, INTEGRATION_MARK)
        self.assertEqual(tool.avatar_color, "slate")
        self.assertFalse(tool.sees_all_access)
        self.assertFalse(tool.is_external)
        # Whatever its organization
        tool.organization = Organization.objects.own()
        self.assertFalse(tool.sees_all_access)
        # No allauth address
        self.assertFalse(tool.emailaddress_set.exists())

    def test_own_staff_leaves_it_out(self):
        from biwak.accounts.models import own_staff

        tool = integration(organization=Organization.objects.own())
        ada = person("Ada")
        self.assertEqual(list(User.objects.filter(own_staff())), [ada])
        self.assertNotIn(tool, User.objects.filter(own_staff()))


class TokenTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.tool = integration()
        self.project = project(members=[self.tool])

    def test_never_expires_and_writes_only_its_last_use(self):
        token, secret = APIToken.create_for(
            user=self.tool,
            title="Workbench production",
            access="write",
            created_by=self.root,
        )
        self.assertIsNone(token.expires_on)
        self.assertEqual(token.created_by, self.root)
        APIToken.objects.filter(pk=token.pk).update(
            last_used_on=today() - dt.timedelta(days=400),
            unused_told_on=today() - dt.timedelta(days=5),
        )
        headers = {"authorization": f"Bearer {secret}"}
        response = self.client.get("/api/v1/me/", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["is_integration"])
        self.assertIsNone(response.json()["email"])
        token.refresh_from_db()
        self.assertEqual(token.last_used_on, today())
        self.assertIsNone(token.unused_told_on)
        self.assertIsNone(token.expires_on)

    def test_read_only_refuses_changes(self):
        _token, secret = APIToken.create_for(
            user=self.tool, title="Reader", access="read"
        )
        headers = {"authorization": f"Bearer {secret}"}
        response = self.client.post(
            "/api/v1/projects/",
            {"name": "Zoo"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(response.status_code, 403)

    def test_pruning_leaves_it_alone(self):
        token, _secret = APIToken.create_for(
            user=self.tool, title="Workbench", access="read"
        )
        APIToken.objects.filter(pk=token.pk).update(
            created_at=timezone.now() - dt.timedelta(days=1000)
        )
        ada = person("Ada")
        old, _secret = APIToken.create_for(user=ada, title="Old", access="read")
        APIToken.objects.filter(pk=old.pk).update(
            expires_on=today() - dt.timedelta(days=31)
        )
        prune_api_tokens()
        self.assertTrue(APIToken.objects.filter(pk=token.pk).exists())
        self.assertFalse(APIToken.objects.filter(pk=old.pk).exists())

    def test_single_sign_on_doesnt_limit_it(self):
        token, _secret = APIToken.create_for(
            user=self.tool, title="Workbench", access="read"
        )
        self.assertIsNone(sso.token_expiry(self.tool, created_at=timezone.now()))
        APIToken.objects.filter(pk=token.pk).update(
            created_at=timezone.now() - dt.timedelta(days=10)
        )
        token.refresh_from_db()
        self.assertTrue(sso.token_counts(token))

    def test_a_personal_token_without_expiry_doesnt_work(self):
        """Only integrations' tokens live without ``expires_on``"""
        ada = person("Ada")
        token, secret = APIToken.create_for(user=ada, title="T", access="read")
        APIToken.objects.filter(pk=token.pk).update(expires_on=None)
        self.assertIsNone(APIToken.objects.for_secret(secret))

    def test_refused_for_a_deactivated_integration(self):
        User.objects.filter(pk=self.tool.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            APIToken.create_for(user=self.tool, title="T", access="read")

    def test_the_personal_tokens_page_stays_personal(self):
        APIToken.create_for(user=self.tool, title="Workbench", access="read")
        self.client.force_login(self.root)
        response = self.client.get("/accounts/api-tokens/")
        self.assertNotContains(response, "Workbench")
