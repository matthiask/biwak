"""What a request decided on, checked again under the operation's locks,
found in verification round 8 (2026-11-29): creating in a list hidden or
moved away meanwhile, moving into a folder moved away, restoring after its
list moved to a project with other clients (specs/access.md, "Decided
under the locks")"""

from django.test import TestCase

from biwak.activity.models import Subscription
from biwak.items import operations as ops, visibility
from biwak.items.models import Item
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("project", "parent").get(pk=item.pk)


class CreatingInAListHiddenMeanwhileTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.p = project(members=[self.ada, self.cleo])
        self.list = ops.create_list(
            project=self.p, title="Chores", creator=self.ada, visible=True
        )
        self.stale = fresh(self.list)
        ops.set_visibility(fresh(self.list), visible=False, actor=self.ada)

    def test_a_client_is_refused(self):
        """Created internal, the client's to-do was hidden from them;
        refused like their move into a list hidden meanwhile"""
        with self.assertRaises(ops.Gone):
            ops.create_todo(todolist=self.stale, title="Mine", creator=self.cleo)
        self.assertFalse(Item.objects.filter(parent=self.list).exists())

    def test_a_client_adding_from_text_is_refused(self):
        with self.assertRaises(ops.FromTextRefused):
            ops.add_from_text(self.stale, "- Water\n", actor=self.cleo)
        self.assertFalse(Item.objects.filter(parent=self.list).exists())

    def test_staff_go_ahead(self):
        todo = ops.create_todo(todolist=self.stale, title="Ours", creator=self.ada)
        self.assertFalse(fresh(todo).is_client_visible)


class AddFromTextMovedAwayTest(TestCase):
    """``create_todo()`` refuses a list moved meanwhile to a project the
    creator can't open (``refuse_moved_away()``), "Add from text" didn't"""

    def test_a_clients_add_from_text_into_a_list_moved_away(self):
        bob = person("Bob")
        cleo = person("Cleo", client=True)
        first = project("First", members=[bob, cleo])
        second = project("Second", members=[bob], all_access=False)
        todolist = ops.create_list(
            project=first, title="Chores", creator=bob, visible=True
        )
        stale = fresh(todolist)
        ops.move_to_project(fresh(todolist), project=second, actor=bob)
        with self.assertRaises(ops.FromTextRefused):
            ops.add_from_text(stale, "- Water\n- Pegs\n", actor=cleo)
        self.assertFalse(Item.objects.filter(parent=todolist).exists())
        self.assertFalse(
            Subscription.objects.filter(user=cleo, item__project=second).exists()
        )


class MovedAwayWithItsFolderTest(TestCase):
    """A folder (with the doc and the target folder in it) moved meanwhile
    to a limited project the mover can't open"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.first = project("First", members=[self.ada, self.bob])
        self.second = project("Second", members=[self.bob], all_access=False)
        self.root = ops.create_folder(
            project=self.first, title="Root", creator=self.ada
        )
        self.target = ops.create_folder(
            project=self.first, title="Target", creator=self.ada, parent=self.root
        )
        self.doc = ops.create_doc(
            project=self.first,
            title="Plan",
            content="Text",
            creator=self.ada,
            parent=self.root,
        )
        self.stale_doc, self.stale_target = fresh(self.doc), fresh(self.target)
        self.stale_root = fresh(self.root)
        ops.move_to_project(fresh(self.root), project=self.second, actor=self.bob)

    def test_into_a_folder(self):
        with self.assertRaises(ops.Gone):
            ops.move_item(self.stale_doc, parent=self.stale_target, actor=self.ada)
        self.assertEqual(fresh(self.doc).parent_id, self.root.pk)

    def test_to_the_top(self):
        with self.assertRaises(ops.Gone):
            ops.move_item(self.stale_doc, parent=None, actor=self.ada)
        self.assertEqual(fresh(self.doc).parent_id, self.root.pk)

    def test_the_switch(self):
        """Taking over the project it moved to: refused for somebody who
        can't see it there"""
        with self.assertRaises(ops.Gone):
            ops.set_visibility(self.stale_root, visible=True, actor=self.ada)
        self.assertFalse(fresh(self.root).is_client_visible)


class RestoringAfterItsListMovedTest(TestCase):
    def test_to_a_project_with_other_clients(self):
        """Restoring asks when it comes back visible to clients who didn't
        see it; its list moved meanwhile to a project with other clients,
        the item's visibility the same"""
        ada = person("Ada")
        cleo = person("Cleo", client=True)
        p = project(members=[ada, cleo])
        todolist = ops.create_list(project=p, title="Chores", creator=ada, visible=True)
        todo = ops.create_todo(todolist=todolist, title="Water", creator=ada)
        ops.trash(todo, actor=ada)
        stale = fresh(todo)
        self.assertIsNone(visibility.shown_by_restoring(stale))
        dana = person("Dana", client=True, organization="Other Client Ltd")
        other = project("Other", members=[ada, dana])
        ops.move_to_project(fresh(todolist), project=other, actor=ada)
        self.assertIsNotNone(visibility.shown_by_restoring(fresh(todo)))
        with self.assertRaises(ops.ShownMeanwhile):
            ops.restore(stale, actor=ada)
        # Asked again, it goes ahead
        ops.restore(fresh(todo), actor=ada)
