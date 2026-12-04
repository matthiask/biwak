"""Addresses are unique ignoring case (decided 2026-12-04 by the user,
verification round 15: the Django admin added an account whose address
differed from another only in case, and every lookup is ``iexact``)"""

import importlib

from django.apps import apps
from django.db import IntegrityError, transaction
from django.test import TestCase

from biwak.accounts.models import User
from biwak.test_utils import person


TAKEN = "Another account has this address already (capitals don&#x27;t count)."


class EmailCaseTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.client.force_login(self.root)

    def test_the_database_refuses_a_case_twin(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create(email="ADA@example.org")

    def test_the_admin_refuses_a_case_twin(self):
        response = self.client.post(
            "/admin/accounts/user/add/",
            {
                "email": "Ada@Example.org",
                "full_name": "Ada Twin",
                "short_name": "",
                "language": "",
                "is_active": "on",
            },
        )
        self.assertContains(response, TAKEN)
        self.assertEqual(
            User.objects.filter(email__iexact="ada@example.org").count(), 1
        )
        bob = person("Bob")
        response = self.client.post(
            f"/admin/accounts/user/{bob.pk}/change/",
            {
                "email": "ADA@example.org",
                "full_name": bob.full_name,
                "short_name": "",
                "language": "",
                "organization": bob.organization_id,
                "is_active": "on",
                "mail_undeliverable_at_0": "",
                "mail_undeliverable_at_1": "",
            },
        )
        self.assertContains(response, TAKEN)
        bob.refresh_from_db()
        self.assertEqual(bob.email, "bob@example.org")
        # The same address exactly: the same message, once
        response = self.client.post(
            f"/admin/accounts/user/{bob.pk}/change/",
            {
                "email": "ada@example.org",
                "full_name": bob.full_name,
                "short_name": "",
                "language": "",
                "organization": bob.organization_id,
                "is_active": "on",
                "mail_undeliverable_at_0": "",
                "mail_undeliverable_at_1": "",
            },
        )
        self.assertContains(response, TAKEN, count=1)
        # Their own address in other case is theirs
        response = self.client.post(
            f"/admin/accounts/user/{bob.pk}/change/",
            {
                "email": "Bob@example.org",
                "full_name": bob.full_name,
                "short_name": "",
                "language": "",
                "organization": bob.organization_id,
                "is_active": "on",
                "mail_undeliverable_at_0": "",
                "mail_undeliverable_at_1": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        bob.refresh_from_db()
        self.assertEqual(bob.email, "Bob@example.org")

    def test_the_migration_stops_on_case_twins(self):
        migration = importlib.import_module(
            "biwak.accounts.migrations.0035_email_unique_ignoring_case"
        )
        migration.check_case_twins(apps, None)  # none
        # As before the constraint: a twin made without it
        with transaction.atomic():
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute("DROP INDEX accounts_user_email_ci")
            User.objects.create(email="ADA@example.org")
            with self.assertRaisesMessage(
                RuntimeError, "ada@example.org: ADA@example.org, ada@example.org"
            ):
                migration.check_case_twins(apps, None)
            transaction.set_rollback(True)
