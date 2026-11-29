"""Verification round 10's risks (2026-11-29): checked again under the
project's lock"""

from unittest.mock import patch

from django.test import TestCase

from biwak.items import operations as ops
from biwak.items.models import Item, Status
from biwak.reactions import operations as reactions
from biwak.reactions.models import Reaction
from biwak.test_utils import person, project


class ReactingOutOfSightTest(TestCase):
    """The request found the item, then it was hidden from the client:
    the reaction is refused like a comment"""

    def test_hidden_meanwhile(self):
        ada, cleo = person("Ada"), person("Cleo", client=True)
        camp = project(members=[ada, cleo])
        tent = ops.create_list(project=camp, title="Tent", creator=ada, visible=True)
        todo = ops.create_todo(todolist=tent, title="Water", creator=ada)
        found = Item.objects.get(pk=todo.pk)
        ops.set_visibility(tent, visible=False, actor=ada)
        with self.assertRaises(ops.Gone):
            reactions.add_reaction(cleo, "👍", item=found)
        self.assertFalse(Reaction.objects.exists())
        # Staff still see it
        reactions.add_reaction(ada, "👍", item=found)
        self.assertEqual(Reaction.objects.count(), 1)


class UpdatingTrashedListTest(TestCase):
    def test_trashed_meanwhile(self):
        ada = person("Ada")
        camp = project(members=[ada])
        tent = ops.create_list(project=camp, title="Tent", creator=ada)
        found = Item.objects.get(pk=tent.pk)
        ops.trash(tent, actor=ada)
        with self.assertRaises(ops.Gone):
            ops.update_list(found, actor=ada, title="Renamed")
        tent.refresh_from_db()
        self.assertEqual((tent.title, tent.status), ("Tent", Status.TRASHED))

    def test_the_page_and_the_api(self):
        ada = person("Ada")
        camp = project(members=[ada])
        tent = ops.create_list(project=camp, title="Tent", creator=ada)
        self.client.force_login(ada)

        trash = ops.trash
        original = ops.update_list

        def trashed_first(item, **kwargs):
            trash(Item.objects.get(pk=item.pk), actor=ada)
            return original(item, **kwargs)

        with patch.object(ops, "update_list", trashed_first):
            response = self.client.patch(
                f"/api/v1/lists/{tent.pk}/",
                {"title": "Renamed"},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 410, response.content)
        # The request's transaction rolled the trashing back
        self.assertEqual(Item.objects.get(pk=tent.pk).status, Status.ACTIVE)
        with patch.object(ops, "update_list", trashed_first):
            response = self.client.post(
                f"/lists/{tent.pk}/edit/", {"title": "Renamed", "view": "list"}
            )
        self.assertContains(response, "This isn’t here anymore")
        tent.refresh_from_db()
        self.assertEqual(tent.title, "Tent")
