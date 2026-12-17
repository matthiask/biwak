"""``biwak integrations`` and ``biwak integration-tokens``
(specs/integrations.md)"""

import json

from biwak import test_cli
from biwak.accounts.models import APIToken, User
from biwak.items import operations as ops
from biwak.projects import operations as project_ops
from biwak.test_utils import integration, person


class IntegrationsCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.root = person("Root", is_admin=True)

    def root_biwak(self, *args):
        return self.biwak(*args, user=self.root)

    def test_round_trip(self):
        output = self.root_biwak("integrations", "create", "Newsletter outreach").output
        self.assertIn("Created: Newsletter outreach", output)
        tool = User.objects.get(full_name="Newsletter outreach")
        self.assertTrue(tool.is_integration)
        project_ops.add_member(self.project, tool, actor=self.root)

        output = self.root_biwak("integrations").output
        self.assertIn("Newsletter outreach", output)
        self.assertIn("Website", output)

        result = self.root_biwak(
            "integration-tokens", "create", tool.pk, "Workbench production",
            "--access", "write",
        )  # fmt: skip
        self.assertEqual(result.exit_code, 0, result.output)
        secret = result.stdout.strip().splitlines()[-1]
        self.assertTrue(secret.startswith("biwak_"))
        token = APIToken.objects.get(user=tool)
        self.assertIsNone(token.expires_on)

        output = self.root_biwak("integration-tokens", "--integration", tool.pk).output
        self.assertIn("Workbench production", output)
        self.assertIn("never", output)
        data = json.loads(
            self.root_biwak("integrations", "show", tool.pk, "--json").stdout
        )
        self.assertEqual(data["tokens"][0]["title"], "Workbench production")

        output = self.root_biwak(
            "integrations", "update", tool.pk, "--name", "Outreach"
        ).output
        self.assertIn("Outreach", output)

        output = self.root_biwak("integration-tokens", "delete", token.pk).output
        self.assertIn("Revoked: Workbench production", output)
        self.assertFalse(APIToken.objects.filter(pk=token.pk).exists())

        output = self.root_biwak("integrations", "deactivate", tool.pk).output
        self.assertIn("Deactivated Outreach", output)
        self.assertNotIn("Outreach", self.root_biwak("integrations").output)
        self.assertIn("Outreach", self.root_biwak("integrations", "--inactive").output)
        output = self.root_biwak("integrations", "activate", tool.pk).output
        self.assertIn("Activated Outreach", output)

    def test_the_image(self):
        from biwak.accounts.test_images import picture

        tool = integration()
        with self.subTest("set"):
            import tempfile

            with tempfile.NamedTemporaryFile(suffix=".png") as file:
                file.write(picture())
                file.flush()
                result = self.root_biwak("integrations", "image", tool.pk, file.name)
            self.assertEqual(result.exit_code, 0, result.output)
            tool.refresh_from_db()
            self.assertTrue(tool.image)
        result = self.root_biwak("integrations", "image", tool.pk, "--remove")
        self.assertEqual(result.exit_code, 0, result.output)
        tool.refresh_from_db()
        self.assertFalse(tool.image)

    def test_staff_are_refused(self):
        result = self.biwak("integrations", "create", "Mine")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Only admins manage integrations.", result.output)

    def test_as_the_integration(self):
        """Its own token: `biwak me` names it; people lists name it"""
        tool = integration()
        project_ops.add_member(self.project, tool, actor=self.root)
        output = self.biwak("me", user=tool).output
        self.assertIn("Newsletter outreach, integration, write access", output)
        ops.create_todo(todolist=self.list, title="Call Example Ltd", creator=tool)
        result = self.biwak("feed", "--project", self.project.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Newsletter outreach", result.output)
        output = self.biwak("members", "--project", self.project.pk).output
        self.assertIn("Newsletter outreach (integration)", output)
        output = self.root_biwak("people").output
        self.assertIn("Newsletter outreach (integration)", output)
