"""What the audit log covers (specs/auditing.md)"""

from django.test import TestCase

from biwak.audit.models import LoggedAction
from biwak.items.models import MessageCategory


class TablesTest(TestCase):
    def test_message_categories(self):
        """Renaming or deleting one leaves a trace (decided 2026-11-24)"""
        LoggedAction.objects.all().delete()
        category = MessageCategory.objects.create(name="News", emoji="📣")
        category.name = "Updates"
        category.save()
        category.delete()
        changes = LoggedAction.objects.filter(table_name="items_messagecategory")
        self.assertEqual([c.action for c in changes], ["I", "U", "D"])
        self.assertEqual(changes[1].changed_fields, {"name": "Updates"})


class UserNameTest(TestCase):
    def test_names_beyond_ascii(self):
        """PostgreSQL keeps only ASCII in ``application_name``: the name is
        written without accents instead of as escapes"""
        from biwak.accounts.middleware import set_user_name
        from biwak.test_utils import person

        jurg = person("Jürg Müller")
        set_user_name(jurg)
        LoggedAction.objects.all().delete()
        MessageCategory.objects.create(name="News", emoji="📣")
        (change,) = LoggedAction.objects.filter(table_name="items_messagecategory")
        self.assertEqual(change.user_name, f"user-{jurg.pk}-Jurg")

    def test_signing_in_names_the_person(self):
        """What follows signing in, in the same request, is the person's
        change (found 2026-11-28, verification)"""
        from biwak.accounts.middleware import set_user_name
        from biwak.test_utils import person

        ada = person("Ada")
        set_user_name("user-0-anonymous")
        self.client.force_login(ada)
        LoggedAction.objects.all().delete()
        MessageCategory.objects.create(name="News", emoji="📣")
        (change,) = LoggedAction.objects.filter(table_name="items_messagecategory")
        self.assertEqual(change.user_name, f"user-{ada.pk}-Ada")

    def test_a_database_error_stays(self):
        """``user_name_kept()`` doesn't hide it behind "current transaction
        is aborted" (found 2026-11-28, verification)"""
        from django.db import DataError, connection, transaction

        from biwak.accounts.middleware import set_user_name, user_name_kept

        with (
            self.assertRaises(DataError),
            transaction.atomic(),
            user_name_kept(),
        ):
            set_user_name("Someone")
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1/0")

    def test_kept_after_other_errors(self):
        from django.db import connection

        from biwak.accounts.middleware import set_user_name, user_name_kept

        set_user_name("Before")
        with self.assertRaises(ValueError), user_name_kept():
            set_user_name("Someone")
            raise ValueError
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('application_name')")
            self.assertEqual(cursor.fetchone(), ("Before",))


class SignInTablesTest(TestCase):
    def test_addresses_and_linked_accounts(self):
        """Who linked a Google account or changed a sign-in address
        (decided 2026-11-28); the profile allauth writes at every sign-in
        isn't a change"""
        from allauth.account.models import EmailAddress
        from allauth.socialaccount.models import SocialAccount

        from biwak.test_utils import person

        ada = person("Ada")
        LoggedAction.objects.all().delete()
        EmailAddress.objects.create(user=ada, email="ada.e@example.org")
        account = SocialAccount.objects.create(
            user=ada, provider="google", uid="1", extra_data={"name": "Ada"}
        )
        account.extra_data = {"name": "Ada E."}
        account.save()
        account.delete()
        self.assertEqual(
            [
                (c.table_name, c.action)
                for c in LoggedAction.objects.filter(
                    table_name__in=[
                        "account_emailaddress",
                        "socialaccount_socialaccount",
                    ]
                ).order_by("event_id")
            ],
            [
                ("account_emailaddress", "I"),
                ("socialaccount_socialaccount", "I"),
                ("socialaccount_socialaccount", "D"),
            ],
        )


class CommandNameTest(TestCase):
    def test_commands_name_themselves(self):
        """What a command run by hand or a migration changes is logged under
        its name (decided 2026-11-28; jobs that set a name keep theirs)"""
        import os
        import subprocess
        import sys
        from pathlib import Path

        from django.conf import settings
        from django.db import connection

        db = connection.settings_dict
        url = "postgres://{}:{}@{}:{}/{}".format(
            db["USER"], db["PASSWORD"], db["HOST"], db["PORT"] or 5432, db["NAME"]
        )
        code = (
            "from django.db import connection\n"
            "with connection.cursor() as c:\n"
            "    c.execute(\"SELECT current_setting('application_name')\")\n"
            "    print(c.fetchone()[0])\n"
        )
        result = subprocess.run(
            [sys.executable, "manage.py", "shell", "-c", code],
            cwd=Path(settings.BASE_DIR),
            env={k: v for k, v in os.environ.items() if k != "PGAPPNAME"}
            | {"DATABASE_URL": url, "TESTING": "True", "SECRET_KEY": "testing"},
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout.splitlines()[-1], "manage.py shell")


class SecretsTest(TestCase):
    """API tokens' ``key_hash`` and push devices' ``endpoint`` are left out
    like the other secrets (decided 2026-11-28 by the user, verification
    round 2), and no excluded column is in an update's row either"""

    SECRETS = {
        "accounts_apitoken": {"key_hash"},
        "accounts_pushsubscription": {"endpoint", "p256dh", "auth"},
    }

    def rows(self):
        return LoggedAction.objects.filter(table_name__in=self.SECRETS)

    def assert_no_secrets(self):
        for row in self.rows():
            for data in [row.row_data or {}, row.changed_fields or {}]:
                self.assertFalse(
                    self.SECRETS[row.table_name] & set(data),
                    (row.table_name, row.action, data),
                )

    def make(self):
        from biwak.accounts.models import APIToken, PushSubscription
        from biwak.test_utils import person

        ada = person("Ada")
        token, _secret = APIToken.create_for(user=ada, title="T", access="read")
        token.title = "Renamed"
        token.save()
        device = PushSubscription.objects.create(
            user=ada, endpoint="https://push.example.org/ada", p256dh="k", auth="a"
        )
        device.name = "Phone"
        device.save()
        token.delete()
        device.delete()

    def test_left_out(self):
        LoggedAction.objects.all().delete()
        self.make()
        self.assertEqual(
            [r.action for r in self.rows()], ["I", "U", "I", "U", "D", "D"]
        )
        self.assert_no_secrets()

    def test_existing_rows_are_scrubbed(self):
        import importlib

        from django.db import connection

        scrub = importlib.import_module(
            "biwak.audit.migrations.0003_secrets_left_out"
        ).scrub
        LoggedAction.objects.all().delete()
        self.make()
        # As they were written before
        for row in self.rows():
            row.row_data = (row.row_data or {}) | dict.fromkeys(
                self.SECRETS[row.table_name], "secret"
            )
            LoggedAction.objects.filter(pk=row.pk).update(row_data=row.row_data)
        with connection.schema_editor() as schema_editor:
            scrub(None, schema_editor)
        self.assert_no_secrets()
        self.assertEqual(self.rows().count(), 6)


class PasswordTest(TestCase):
    """Users' ``password`` is left out (decided 2026-11-29 by the user,
    verification round 6: passwords are never checked, and
    ``changepassword`` put the hash into the audit log)"""

    def rows(self):
        return LoggedAction.objects.filter(table_name="accounts_user")

    def assert_no_passwords(self):
        for row in self.rows():
            for data in [row.row_data or {}, row.changed_fields or {}]:
                self.assertNotIn("password", data, (row.action, data))

    def test_changepassword_and_createsuperuser(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import call_command

        from biwak.test_utils import person

        LoggedAction.objects.all().delete()
        ada = person("Ada", is_admin=True)
        with mock.patch("getpass.getpass", return_value="Made-up passphrase 1"):
            call_command("changepassword", ada.email, stdout=StringIO())
        call_command(
            "createsuperuser",
            email="root@example.org",
            interactive=False,
            stdout=StringIO(),
        )
        # The new password changed nothing else: no row
        self.assertEqual([r.action for r in self.rows()], ["I", "I"])
        self.assert_no_passwords()

    def test_existing_rows_are_scrubbed(self):
        import importlib

        from django.db import connection

        from biwak.test_utils import person

        scrub = importlib.import_module(
            "biwak.audit.migrations.0004_passwords_left_out"
        ).scrub
        LoggedAction.objects.all().delete()
        ada = person("Ada")
        ada.full_name = "Adele Example"
        ada.save()
        # As they were written before
        for row in self.rows():
            LoggedAction.objects.filter(pk=row.pk).update(
                row_data=(row.row_data or {}) | {"password": "hash"},
                changed_fields=(row.changed_fields or {}) | {"password": "hash"},
            )
        with connection.schema_editor() as schema_editor:
            scrub(None, schema_editor)
        self.assert_no_passwords()
        self.assertEqual(self.rows().count(), 2)
        self.assertEqual(self.rows()[1].changed_fields, {"full_name": "Adele Example"})
