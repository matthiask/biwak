"""``biwak people`` (specs/activation.md)"""

import json

from django.core import mail
from django.utils import timezone

from biwak import test_cli
from biwak.accounts.models import User
from biwak.projects.models import Membership
from biwak.test_utils import external, person, project


class PeopleCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.cleo = person("Cleo", client=True, is_active=False)
        self.dora = person("Dora", client=True, is_active=False)
        self.pia = external("Pia", is_active=False)

    def active(self, user):
        user.refresh_from_db()
        return user.is_active

    def test_rename(self):
        """As "Edit the name…" (decided 2026-11-28 by the user, verification
        round 2)"""
        Membership.objects.create(project=self.project, user=self.cleo)
        output = self.biwak("people", "rename", self.cleo.pk, "Cleo Example").output
        self.assertIn("Renamed #", output)
        self.assertIn("Cleo Example (Cleo)", output)
        data = json.loads(
            self.biwak(
                "people", "rename", self.cleo.pk, "Cleo Example", "--short-name",
                "C.", "--json",
            ).stdout
        )  # fmt: skip
        self.assertEqual(data["short_name"], "C.")
        root = person("Root", is_admin=True)
        result = self.biwak("people", "rename", root.pk, "Rooty")
        self.assertEqual(result.exit_code, 1)
        self.assertIn(
            "403: Only admins change the names of your own staff.", result.output
        )
        # Externals' by staff (decided 2026-12-02, verification round 12)
        Membership.objects.create(project=self.project, user=self.pia)
        result = self.biwak("people", "rename", self.pia.pk, "Pia Externa")
        self.assertEqual(result.exit_code, 0, result.output)
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.full_name, "Pia Externa")

    def test_rename_keeps_the_short_name(self):
        """Sent only with ``--short-name`` (decided 2026-11-28 by the user,
        verification round 3: renaming cleared it)"""
        self.cleo.short_name = "C."
        self.cleo.save()
        Membership.objects.create(project=self.project, user=self.cleo)
        output = self.biwak("people", "rename", self.cleo.pk, "Cleo Example").output
        self.assertIn("Cleo Example (C.)", output)
        self.biwak("people", "rename", self.cleo.pk, "Cleo E", "--short-name", "")
        self.cleo.refresh_from_db()
        self.assertEqual((self.cleo.full_name, self.cleo.short_name), ("Cleo E", ""))

    def test_list_inactive(self):
        output = self.biwak("people", "--inactive").output
        self.assertIn("cleo@example.org", output)
        self.assertNotIn("ada@example.org", output)
        data = json.loads(self.biwak("people", "--inactive", "--json").stdout)
        self.assertEqual(
            {p["id"] for p in data}, {self.cleo.pk, self.dora.pk, self.pia.pk}
        )
        self.assertIn("ada@example.org", self.biwak("people").output)

    def test_list_who_left(self):
        """``--inactive`` lists those waiting to be activated, ``--left``
        those who left, with the day (specs/activation.md)"""
        import datetime as dt

        User.objects.filter(pk=self.dora.pk).update(left_at=dt.date(2025, 3, 3))
        output = self.biwak("people", "--left").output
        self.assertIn("dora@example.org", output)
        self.assertIn("2025-03-03", output)
        self.assertNotIn("cleo@example.org", output)
        data = json.loads(self.biwak("people", "--left", "--json").stdout)
        self.assertEqual([p["left_at"] for p in data], ["2025-03-03"])
        data = json.loads(self.biwak("people", "--inactive", "--json").stdout)
        self.assertEqual({p["id"] for p in data}, {self.cleo.pk, self.pia.pk})
        result = self.biwak("people", "--inactive", "--left")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("not both", result.output)

    def test_activate_with_the_mail(self):
        site = project("Site")
        for user in [self.cleo, self.dora]:
            Membership.objects.create(project=site, user=user)
        with self.captureOnCommitCallbacks(execute=True):
            output = self.biwak(
                "people", "activate", self.cleo.pk, self.dora.pk, "--mail"
            ).output
        self.assertIn(f"Activated: Cleo Example ({self.cleo.pk}) (mailed)", output)
        self.assertTrue(self.active(self.dora))
        self.assertEqual(len(mail.outbox), 2)

    def test_with_the_mail_not_in_any_project(self):
        result = self.biwak("people", "activate", self.cleo.pk, "--mail")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("isn't in any project", result.output)
        self.assertFalse(self.active(self.cleo))

    def test_activate_without_the_mail(self):
        self.biwak("people", "activate", self.cleo.pk)
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)

    def test_staff_may_not_activate_own_staff_and_nothing_changes(self):
        stan = person("Stan", is_active=False)
        result = self.biwak("people", "activate", self.cleo.pk, stan.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("only admins change your own staff", result.output)
        self.assertFalse(self.active(self.cleo))
        root = person("Root", is_admin=True)
        result = self.biwak("people", "deactivate", root.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(self.active(root))

    def test_staff_manage_externals(self):
        # Admins manage staff, staff manages externals, and staff manages
        # clients (decided 2026-12-02 by the user, verification round 12)
        self.biwak("people", "activate", self.pia.pk)
        self.assertTrue(self.active(self.pia))
        result = self.biwak("people", "reset-sign-in", self.pia.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        output = self.biwak("people", "deactivate", self.pia.pk).output
        self.assertIn("Deactivated: Pia Example", output)
        self.assertFalse(self.active(self.pia))

    def test_admins_and_deactivate(self):
        User.objects.filter(pk=self.ada.pk).update(is_admin=True)
        self.biwak("people", "activate", self.pia.pk)
        self.assertTrue(self.active(self.pia))
        output = self.biwak("people", "deactivate", self.pia.pk).output
        self.assertIn("Deactivated: Pia Example", output)
        self.assertFalse(self.active(self.pia))
        result = self.biwak("people", "deactivate", self.ada.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("yourself", result.output)

    def test_bounced_is_not_mailed(self):
        User.objects.filter(pk=self.cleo.pk).update(
            mail_undeliverable_at=timezone.now()
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.biwak("people", "activate", self.cleo.pk, "--mail")
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)

    def test_reset_sign_in(self):
        """specs/two-factor.md"""
        from allauth.mfa.models import Authenticator

        from biwak.accounts.models import CalendarToken, PushSubscription
        from biwak.accounts.test_two_factor import app, passkey

        User.objects.filter(pk=self.cleo.pk).update(is_active=True)
        app(self.cleo)
        passkey(self.cleo)
        PushSubscription.objects.create(
            user=self.cleo, endpoint="https://push.example.org/1", p256dh="k", auth="a"
        )
        CalendarToken.renew(self.cleo)
        with self.captureOnCommitCallbacks(execute=True):
            output = self.biwak("people", "reset-sign-in", self.cleo.pk).output
        self.assertIn(
            f"Reset: Cleo Example ({self.cleo.pk}), removed authenticator app,"
            " 1 passkey(s), 1 push device(s), calendar link, signed out everywhere",
            output,
        )
        self.assertFalse(Authenticator.objects.filter(user=self.cleo).exists())
        self.assertEqual(len(mail.outbox), 1)
        data = json.loads(
            self.biwak("people", "reset-sign-in", self.cleo.pk, "--json").stdout
        )
        self.assertFalse(data["reset"])
        result = self.biwak("people", "reset-sign-in", self.ada.pk)
        self.assertEqual(result.exit_code, 1)

    def test_reset_two_factor_is_an_alias(self):
        from biwak.accounts.test_two_factor import app

        User.objects.filter(pk=self.cleo.pk).update(is_active=True)
        app(self.cleo)
        output = self.biwak("people", "reset-two-factor", self.cleo.pk).output
        self.assertIn(f"Reset: Cleo Example ({self.cleo.pk})", output)
        self.assertNotIn("reset-two-factor", self.biwak("people", "--help").output)
