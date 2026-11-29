"""``biwak lists copy`` and ``biwak items move`` (specs/lists-across-projects.md);
the CLI test case is the one of test_cli.py"""

import datetime as dt
import json
import re

from biwak import test_cli
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects.models import Membership
from biwak.test_utils import person, project


class AcrossCLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada])
        self.tent = ops.create_todo(
            todolist=self.list,
            title="Tent",
            creator=self.ada,
            due_on=dt.date(2026, 12, 1),
        )

    def test_list_copy(self):
        result = self.biwak("lists", "copy", self.list.pk, "--to", self.project.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        copy = Item.objects.get(title="Launch (copy)")
        self.assertIn(f"Copied to #{copy.pk} Launch (copy): http", result.output)
        self.assertNotIn("[clients]", result.output)
        # "Visible to clients" where there are clients (specs/access.md)
        self.shop.memberships.create(user=person("Cleo", client=True))
        data = json.loads(
            self.biwak(
                "lists",
                "copy",
                self.list.pk,
                "--to",
                self.shop.pk,
                "--shift",
                "-1",
                "--visible",
                "--json",
            ).stdout
        )
        self.assertEqual(data["project_id"], self.shop.pk)
        self.assertTrue(data["visible_to_clients"])
        self.assertEqual(
            Item.objects.get(parent=data["id"]).todo.due_on, dt.date(2026, 11, 30)
        )
        data = json.loads(
            self.biwak(
                "lists",
                "copy",
                self.list.pk,
                "--to",
                self.shop.pk,
                "--no-dates",
                "--title",
                "Next",
                "--json",
            ).stdout
        )
        self.assertEqual(data["title"], "Next")
        self.assertIsNone(Item.objects.get(parent=data["id"]).todo.due_on)
        result = self.biwak(
            "lists",
            "copy",
            self.list.pk,
            "--to",
            self.shop.pk,
            "--shift",
            "1",
            "--no-dates",
        )
        self.assertNotEqual(result.exit_code, 0)

    def test_list_copy_asks_for_confirm(self):
        """Like the moves (decided 2026-11-29 by the user, verification
        round 5)"""
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=cleo)
        ops.assign(self.tent, [cleo], actor=self.ada)
        result = self.biwak("lists", "copy", self.list.pk, "--to", self.shop.pk)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Cleo Example won't see the copy", result.output)
        self.assertIn("Add --confirm to copy anyway.", result.output)
        self.assertFalse(Item.objects.filter(project=self.shop).exists())
        result = self.biwak(
            "lists", "copy", self.list.pk, "--to", self.shop.pk, "--confirm"
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(Item.objects.filter(project=self.shop).exists())

    def test_move(self):
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=cleo)
        ops.assign(self.tent, [cleo], actor=self.ada)
        result = self.biwak("items", "move", self.list.pk, "--to", self.shop.pk)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Cleo Example won't see it in Shop", result.output)
        # The plan's key (decided 2026-11-29 by the user, verification
        # round 10)
        key = re.search(r"Add --confirm (\w+) to move\.", result.output)[1]
        result = self.biwak(
            "items", "move", self.list.pk, "--to", self.shop.pk, "--confirm", key
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(
            f"Moved #{self.list.pk} to project {self.shop.pk}. [clients]",
            result.output,
        )
        self.list.refresh_from_db()
        self.assertEqual(self.list.project, self.shop)

    def test_clients_dont_move(self):
        """Staff only (decided 2026-11-29 by the user, verification round 4)"""
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=cleo)
        Membership.objects.create(project=self.shop, user=cleo)
        message = ops.create_message(
            project=self.project, title="Hi", creator=cleo, visible=True
        )
        result = self.biwak(
            "items",
            "move",
            message.pk,
            "--to",
            self.shop.pk,
            "--confirm",
            "x",
            user=cleo,
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Only staff move things to another project.", result.output)
        message.refresh_from_db()
        self.assertEqual(message.project, self.project)
