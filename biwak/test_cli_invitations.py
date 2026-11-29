"""``biwak invitations`` and its ``create`` (specs/activation.md, "Inviting")"""

import json

from django.core import mail

from biwak import test_cli
from biwak.accounts.models import User
from biwak.items import operations as ops
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


class InvitationsCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada])

    def test_invite_several_to_several_projects(self):
        bob = person("Bob")
        with self.captureOnCommitCallbacks(execute=True):
            output = self.biwak(
                "invitations",
                "create",
                "dora@example.net",
                bob.email,
                "--name",
                "Dora Example",
                "--name",
                "Bob Example",
                "--project",
                self.project.pk,
                "--project",
                self.shop.pk,
            ).output
        self.assertIn("Invited: Dora Example", output)
        self.assertIn("Added: Bob Example", output)
        dora = User.objects.get(email="dora@example.net")
        self.assertTrue(self.shop.is_member(dora))
        self.assertEqual(project_ops.notify_choice(bob, self.shop), "tagged")
        # Bob is told he was added (verification round 9)
        self.assertEqual(
            sorted(m.to for m in mail.outbox), [[bob.email], ["dora@example.net"]]
        )

    def test_names_are_required(self):
        """One ``--name`` per address, in the same order (decided
        2026-11-29 by the user, verification round 9; optional since round
        6 before)"""
        with self.captureOnCommitCallbacks(execute=True):
            output = self.biwak(
                "invitations",
                "create",
                "dora@example.net",
                "--name",
                "Dora Example",
                "--project",
                self.project.pk,
            ).output
        self.assertIn("Invited: Dora Example", output)
        dora = User.objects.get(email="dora@example.net")
        self.assertEqual(dora.full_name, "Dora Example")
        result = self.biwak(
            "invitations",
            "create",
            "eve@example.net",
            "fay@example.net",
            "--name",
            "Eve Example",
            "--project",
            self.project.pk,
        )
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Give a --name for every address", result.output)
        self.assertFalse(User.objects.filter(email="eve@example.net").exists())
        result = self.biwak(
            "invitations", "create", "eve@example.net", "--project", self.project.pk
        )
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Missing option '--name'", result.output)

    def test_a_name_for_somebody_with_an_account(self):
        """Filled in when they have none, else kept and said (decided
        2026-11-29 by the user, verification round 7)"""
        nina = person("Nina", client=True)
        nina.full_name = ""
        nina.save()
        bob = person("Bob")
        output = self.biwak(
            "invitations", "create", nina.email, "--name", "Nina Example",
            "--project", self.shop.pk,
        ).output  # fmt: skip
        self.assertIn("Added: Nina Example", output)
        self.assertNotIn("Kept", output)
        output = self.biwak(
            "invitations", "create", bob.email, "--name", "Robert Example",
            "--project", self.shop.pk,
        ).output  # fmt: skip
        self.assertIn("Added: Bob Example", output)
        self.assertIn("Kept Bob Example's name.", output)

    def test_no_name_for_staff_from_staff(self):
        """Saying why (decided 2026-11-29 by the user, verification round 8)"""
        sam = person("Sam")
        sam.full_name = ""
        sam.email = "sam.private@agency.example"
        sam.save()
        output = self.biwak(
            "invitations", "create", sam.email, "--name", "Sam Example",
            "--project", self.shop.pk,
        ).output  # fmt: skip
        self.assertIn(
            "Only admins name staff: sam.private@agency.example stays without a name.",
            output,
        )
        self.assertNotIn("Kept", output)

    def test_errors_invite_nobody(self):
        result = self.biwak(
            "invitations",
            "create",
            "dora@example.net",
            "eve@example.net",
            "--name",
            "Dora Example",
            "--name",
            "Eve Example",
            "--staff",
            "--project",
            self.project.pk,
        )
        self.assertEqual(result.exit_code, 1)
        self.assertIn("dora@example.net: Only admins can invite staff.", result.output)
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())

    def test_list_resend_withdraw(self):
        with self.captureOnCommitCallbacks(execute=True):
            dora, _created = project_ops.invite(
                self.project, email="dora@example.net", actor=self.ada
            )
        output = self.biwak("invitations").output
        self.assertIn("dora@example.net", output)
        self.assertIn("Ada Example", output)
        data = json.loads(self.biwak("invitations", "--json").stdout)
        self.assertEqual(data[0]["person"]["id"], dora.pk)
        with self.captureOnCommitCallbacks(execute=True):
            output = self.biwak("invitations", "resend", dora.pk).output
        self.assertIn("Sent again to dora@example.net.", output)
        self.assertEqual(len(mail.outbox), 2)
        output = self.biwak("invitations", "withdraw", dora.pk).output
        self.assertIn(
            f"removed from {self.project.pk}; the account is deleted.", output
        )
        self.assertFalse(User.objects.filter(pk=dora.pk).exists())

    def test_resend_to_somebody_in_no_project_is_refused(self):
        # Decided 2026-11-28 by the user, verification round 2
        with self.captureOnCommitCallbacks(execute=True):
            dora, _created = project_ops.invite(
                self.project, email="dora@example.net", actor=self.ada
            )
        project_ops.remove_member(self.project, dora, actor=self.ada)
        mail.outbox = []
        with self.captureOnCommitCallbacks(execute=True):
            result = self.biwak("invitations", "resend", dora.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("isn't in any project", result.output)
        self.assertEqual(len(mail.outbox), 0)

    def test_withdraw_deactivates_a_kept_account(self):
        with self.captureOnCommitCallbacks(execute=True):
            dora, _created = project_ops.invite(
                self.project, email="dora@example.net", actor=self.ada
            )
        ops.create_list(project=self.project, title="Copy", creator=dora)
        project("Secret", all_access=False, members=[dora])
        output = self.biwak("invitations", "withdraw", dora.pk).output
        self.assertIn(
            f"removed from {self.project.pk}, 1 other project; the account is"
            " deactivated.",
            output,
        )
        dora.refresh_from_db()
        self.assertFalse(dora.is_active)

    def test_clients_cant(self):
        cleo = person("Cleo", client=True)
        self.ada = cleo  # The CLI's token is the test case's person
        result = self.biwak(
            "invitations", "create", "x@example.net", "--name", "X",
            "--project", self.project.pk,
        )  # fmt: skip
        self.assertEqual(result.exit_code, 1)
        self.assertIn("403", result.output)
        self.assertEqual(self.biwak("invitations").exit_code, 1)

    def test_a_personal_message(self):
        """``--message`` (GitHub issue #5): quoted in the mail, stored for
        "Resend"; too long, nobody is invited"""
        with self.captureOnCommitCallbacks(execute=True):
            result = self.biwak(
                "invitations", "create", "dora@example.net", "--name", "Dora Example",
                "--project", self.project.pk, "--message", "Hi Dora,\nwelcome!",
            )  # fmt: skip
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(
            "Ada Example wrote:\n\n> Hi Dora,\n> welcome!", mail.outbox[0].body
        )
        dora = User.objects.get(email="dora@example.net")
        self.assertEqual(dora.invitation_message, "Hi Dora,\nwelcome!")
        result = self.biwak(
            "invitations", "create", "eve@example.net", "--name", "Eve Example",
            "--project", self.project.pk, "--message", "x" * 2001,
        )  # fmt: skip
        self.assertEqual(result.exit_code, 1)
        self.assertIn(
            "The personal message has at most 2000 characters.", result.output
        )
        self.assertFalse(User.objects.filter(email="eve@example.net").exists())

    def test_members_invite_with_a_message(self):
        with self.captureOnCommitCallbacks(execute=True):
            result = self.biwak(
                "members", "invite", self.shop.pk, "dora@example.net",
                "--name", "Dora Example", "--message", "See you there.",
            )  # fmt: skip
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Ada Example wrote:\n\n> See you there.\n", mail.outbox[0].body)
