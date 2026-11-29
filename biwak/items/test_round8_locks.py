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
        # Gone, a 410 in the API (verification round 9, 2026-11-29)
        with self.assertRaises(ops.Gone):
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
        # Gone, a 410 in the API (verification round 9, 2026-11-29)
        with self.assertRaises(ops.Gone):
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
        the item's visibility the same: refused since verification round
        10 (``ops.MovedAway``), what the request read was the old project"""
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
        with self.assertRaises(ops.MovedAway):
            ops.restore(stale, actor=ada)
        # Asked again, it goes ahead
        ops.restore(fresh(todo), actor=ada)


class EditFormAssignWhileHiddenTest(TestCase):
    def test_the_page_refuses_like_the_api(self):
        """The to-do's edit form assigning a client to a to-do whose list
        was hidden meanwhile: the form's error, not a 500 (the API's 400)"""
        from biwak.items.test_checked_under_locks import meanwhile

        ada = person("Ada")
        bea = person("Bea")
        cleo = person("Cleo", client=True)
        website = project("Website", members=[ada, bea, cleo])
        todolist = ops.create_list(
            project=website, title="Launch", creator=ada, visible=True
        )
        todo = ops.create_todo(todolist=todolist, title="Copy", creator=ada)
        self.client.force_login(ada)

        def hide():
            ops.set_visibility(fresh(todolist), visible=False, actor=bea)

        with meanwhile(ops, "update_todo", hide):
            response = self.client.post(
                todo.get_absolute_url(),
                {"form": "todo", "title": "Copy", "notes": "", "assignees": [cleo.pk]},
            )
        self.assertContains(response, "be assigned to this to-do")
        self.assertFalse(todo.todo.assignees.exists())


class AssignMovedMeanwhileTest(TestCase):
    """ "Assign…" on to-dos whose list moved meanwhile to another project:
    judged against the old project, ``assign()``'s plain ``ValueError`` was
    a 500 (``lock_todo_lists()`` takes the parent, not the project); since
    verification round 10 refused (``ops.MovedAway``, a 410)"""

    def setUp(self):
        from biwak.items.test_checked_under_locks import meanwhile

        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada, self.cleo])
        self.shop = project("Shop", members=[self.ada])
        self.launch = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        self.copy = ops.create_todo(
            todolist=self.launch, title="Copy", creator=self.ada
        )
        self.moved = meanwhile(
            ops,
            "lock_todo_lists",
            lambda: ops.move_to_project(
                fresh(self.launch), project=self.shop, actor=self.ada
            ),
        )
        self.client.force_login(self.ada)

    def test_the_api(self):
        with self.moved:
            response = self.client.post(
                "/api/v1/todos/assign/",
                {"ids": [self.copy.pk], "people": [self.cleo.pk]},
                content_type="application/json",
            )
        self.assertContains(
            response, "moved to another project meanwhile", status_code=410
        )
        self.assertFalse(self.copy.todo.assignees.exists())

    def test_the_page(self):
        with self.moved:
            response = self.client.post(
                f"/todos/assign/?items={self.copy.pk}", {"people": [self.cleo.pk]}
            )
        self.assertContains(
            response, "moved to another project meanwhile", status_code=410
        )
        self.assertFalse(self.copy.todo.assignees.exists())


class GroupDeletedMeanwhileTest(TestCase):
    """Renaming or moving a group deleted meanwhile: a 500 (saved on a
    deleted row, refreshed after its move)"""

    def setUp(self):
        self.ada = person("Ada")
        self.website = project("Website", members=[self.ada])
        self.launch = ops.create_list(
            project=self.website, title="Launch", creator=self.ada
        )
        self.group = ops.create_group(todolist=self.launch.todolist, title="Later")
        self.client.force_login(self.ada)

    def deleted_first(self, name):
        from biwak.items.test_checked_under_locks import meanwhile

        return meanwhile(
            ops, name, lambda: ops.delete_group(ops.Group.objects.get(pk=self.group.pk))
        )

    def test_renaming_through_the_api(self):
        with self.deleted_first("update_group"):
            response = self.client.patch(
                f"/api/v1/groups/{self.group.pk}/",
                {"title": "Soon"},
                content_type="application/json",
            )
        self.assertContains(response, "deleted meanwhile", status_code=410)

    def test_moving_through_the_api(self):
        with self.deleted_first("move_group"):
            response = self.client.patch(
                f"/api/v1/groups/{self.group.pk}/",
                {"index": 0},
                content_type="application/json",
            )
        self.assertContains(response, "deleted meanwhile", status_code=410)

    def test_renaming_on_the_page(self):
        with self.deleted_first("update_group"):
            response = self.client.post(
                f"/groups/{self.group.pk}/edit/", {"title": "Soon"}
            )
        self.assertContains(response, "deleted meanwhile")

    def test_dragging_on_the_page(self):
        with self.deleted_first("move_group"):
            response = self.client.post(
                f"/groups/{self.group.pk}/move/", {"index": "0", "quiet": "1"}
            )
        self.assertContains(response, "deleted meanwhile", status_code=400)

    def test_the_buttons_on_the_page(self):
        with self.deleted_first("move_group"):
            response = self.client.post(
                f"/groups/{self.group.pk}/move/", {"index": "0"}, follow=True
            )
        self.assertRedirects(response, self.launch.get_absolute_url())
        self.assertContains(response, "deleted meanwhile")


class TrashUnderTheLockTest(TestCase):
    """``trash()`` decides on the row locked and read again (verification
    round 8, 2026-11-29)"""

    def setUp(self):
        self.ada = person("Ada")
        self.first = project("First", members=[self.ada])
        self.list = ops.create_list(
            project=self.first, title="Chores", creator=self.ada
        )
        self.todo = ops.create_todo(todolist=self.list, title="Water", creator=self.ada)

    def trashed(self):
        from biwak.activity.models import Action, Event

        return list(
            Event.objects.filter(item=self.todo, action=Action.TRASHED).values_list(
                "project__name", flat=True
            )
        )

    def test_twice_at_once(self):
        """Two events before"""
        stale = fresh(self.todo)
        ops.trash(fresh(self.todo), actor=self.ada)
        ops.trash(stale, actor=self.ada)
        self.assertEqual(self.trashed(), ["First"])


class ShownAnywayTest(TestCase):
    """The API's ``show_to_clients: true`` says to show it whatever it
    shows: shown meanwhile, the move goes ahead (decided 2026-11-29,
    verification round 8; refused with ``ShownMeanwhile`` before)"""

    def setUp(self):
        from biwak.items.test_checked_under_locks import APIMixin

        self.ada = person("Ada")
        self.bea = person("Bea")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bea, self.cleo])
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.later = ops.create_list(
            project=self.project, title="Later", creator=self.ada
        )
        self.budget = ops.create_todo(
            todolist=self.internal, title="Raise the rate", creator=self.ada
        )
        self.api = lambda *args: APIMixin.api(self, *args)

    def show(self, item):
        return lambda: ops.set_visibility(fresh(item), visible=True, actor=self.bea)

    def test_moving_a_to_do(self):
        from biwak.items.test_checked_under_locks import meanwhile

        for path, data in [
            (f"todos/{self.budget.pk}/move/", {"list_id": self.later.pk}),
            ("todos/move/", {"ids": [self.budget.pk], "list_id": self.later.pk}),
            (f"lists/{self.later.pk}/todos/move/", {"todo_ids": [self.budget.pk]}),
        ]:
            with self.subTest(path):
                ops.move_todos(
                    [fresh(self.budget)], todolist=fresh(self.internal), actor=self.ada
                )
                ops.set_visibility(fresh(self.later), visible=False, actor=self.ada)
                with meanwhile(ops, "lock_lists", self.show(self.later)):
                    response = self.api(
                        "post", path, data | {"show_to_clients": True}, self.ada
                    )
                self.assertEqual(response.status_code, 200, response.content)
                self.assertTrue(fresh(self.budget).is_client_visible)

    def test_moving_a_doc(self):
        from biwak.items import visibility
        from biwak.items.test_checked_under_locks import meanwhile

        folder = ops.create_folder(project=self.project, title="F", creator=self.ada)
        doc = ops.create_doc(
            project=self.project, title="Plan", content="Text", creator=self.ada
        )
        with meanwhile(visibility, "lock_roots", self.show(folder)):
            response = self.api(
                "post",
                f"items/{doc.pk}/move/",
                {"parent_id": folder.pk, "show_to_clients": True},
                self.ada,
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(fresh(doc).is_client_visible)

    def test_a_client_hidden_meanwhile_is_still_refused(self):
        todo = ops.create_todo(todolist=self.internal, title="Mine", creator=self.ada)
        ops.set_visibility(fresh(self.later), visible=True, actor=self.ada)
        ops.set_visibility(fresh(self.internal), visible=True, actor=self.ada)
        stale = fresh(self.later)
        ops.set_visibility(fresh(self.later), visible=False, actor=self.ada)
        with self.assertRaises(ops.ShownMeanwhile), ops.shown_anyway():
            ops.move_todos([fresh(todo)], todolist=stale, actor=self.cleo)
