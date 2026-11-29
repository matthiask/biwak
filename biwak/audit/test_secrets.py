"""Secrets stay out of the audit log (specs/auditing.md, "Left out on
purpose")"""

import importlib

from django.db import connection
from django.test import TestCase

from biwak.audit.models import LoggedAction


# Per table the secrets its trigger leaves out; None: not audited at all
SECRETS = {
    "accounts_user": ["password"],
    "accounts_apitoken": ["key_hash"],
    "accounts_pushsubscription": ["endpoint", "p256dh", "auth"],
    "mfa_authenticator": ["data"],
    "accounts_calendartoken": None,
    # The provider's profile (verification round 7: checked here too)
    "socialaccount_socialaccount": ["extra_data"],
    "socialaccount_socialtoken": None,
    "inbound_replytoken": None,
    "public_links_publiclink": None,
}


def excluded_columns():
    """``{table: [excluded columns]}`` of every audited table, from its row
    trigger's argument"""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgrelid::regclass::text, tgargs FROM pg_trigger"
            " WHERE tgname = 'audit_trigger_row'"
        )
        rows = cursor.fetchall()
    tables = {}
    for table, args in rows:
        first = bytes(args).split(b"\x00")[0].decode()
        tables[table] = first.strip("{}").split(",") if first else []
    return tables


class SecretsTest(TestCase):
    def test_every_trigger_leaves_the_secrets_out(self):
        """A migration redoing ``audit_tables()`` without them would put
        hashes back (verification round 6's risk)"""
        tables = excluded_columns()
        self.assertIn("items_item", tables)
        # The tables named exist (a typo would pass as not audited)
        existing = set(connection.introspection.table_names())
        self.assertLessEqual(set(SECRETS), existing)
        for table, secrets in SECRETS.items():
            with self.subTest(table=table):
                if secrets is None:
                    self.assertNotIn(table, tables)
                else:
                    self.assertLessEqual(set(secrets), set(tables[table]))


class EmptiedRowsTest(TestCase):
    def test_deleted(self):
        """Updates the scrubs left with nothing changed go (decided
        2026-11-29 by the user, verification round 6)"""
        LoggedAction.objects.all().delete()
        with connection.cursor() as cursor:
            for table, action, changed in [
                ("accounts_user", "U", ""),
                ("accounts_user", "U", None),
                ("accounts_user", "U", '"full_name"=>"Ada"'),
                ("accounts_user", "I", ""),
                ("accounts_apitoken", "U", ""),
                ("items_item", "U", ""),
            ]:
                cursor.execute(
                    "INSERT INTO audit_logged_actions"
                    " (table_name, user_name, created_at, action, row_data,"
                    " changed_fields)"
                    " VALUES (%s, '', NOW(), %s, ''::hstore, %s::hstore)",
                    [table, action, changed],
                )
        migration = importlib.import_module(
            "biwak.audit.migrations.0005_emptied_rows_deleted"
        )
        with connection.schema_editor() as schema_editor:
            migration.delete_emptied(None, schema_editor)
        self.assertEqual(
            sorted(
                (row.table_name, row.action)
                for row in LoggedAction.objects.order_by("event_id")
            ),
            [("accounts_user", "I"), ("accounts_user", "U"), ("items_item", "U")],
        )
