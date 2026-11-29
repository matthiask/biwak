"""Who the audit log names (specs/auditing.md): a person by ``user-<id>-``,
several typists by ``users-5,7``. Several typists were logged by their
short names joined with ", " before 2026-11-29: such a row starting with a
short name like ``user-<id>-`` isn't read as that person (found
2026-11-29, verification round 4), so single names have no comma."""

from django.db import connection
from django.test import TestCase

from biwak.accounts.middleware import set_user_name
from biwak.audit.models import audit_user_ids
from biwak.test_utils import person


class UserNamesTest(TestCase):
    def test_read(self):
        self.assertEqual(audit_user_ids("user-5-Ada"), [5])
        self.assertEqual(audit_user_ids("user-5-Smith,"), [5])
        self.assertEqual(audit_user_ids("users-5,7"), [5, 7])
        self.assertEqual(audit_user_ids("Fairy tasks"), [])
        self.assertEqual(audit_user_ids(None), [])

    def test_old_rows_of_several_typists_stay_text(self):
        self.assertEqual(audit_user_ids("Bob, Ada"), [])
        self.assertEqual(audit_user_ids("user-5-x, Ada"), [])

    def test_a_short_name_with_a_comma(self):
        ada = person("Ada")
        ada.short_name = "Ada, PM"
        ada.save()
        set_user_name(ada)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('application_name')")
            (name,) = cursor.fetchone()
        self.assertEqual(name, f"user-{ada.pk}-Ada PM")
        self.assertEqual(audit_user_ids(name), [ada.pk])

    def test_a_short_name_with_a_fullwidth_comma(self):
        """NFKD makes "，" a comma: dropped after normalizing (found
        2026-11-29, verification round 8)"""
        ada = person("Ada")
        ada.short_name = "Ada\uff0c PM"
        ada.save()
        set_user_name(ada)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('application_name')")
            (name,) = cursor.fetchone()
        self.assertEqual(name, f"user-{ada.pk}-Ada PM")
        self.assertEqual(audit_user_ids(name), [ada.pk])
