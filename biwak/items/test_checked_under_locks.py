"""What a request decided on, checked again under the operation's locks
(found 2026-11-29, verification round 7): the switch, the target's
visibility, a group, the moved item's own status, the target project's
archiving (specs/access.md, specs/todos.md, specs/files.md,
specs/archiving.md, specs/lists-across-projects.md)"""

from unittest import mock

from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.items import operations as ops, visibility
from biwak.items.models import Item
from biwak.projects import locks
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


def meanwhile(module, name, change):
    """Patches ``module.name`` to run ``change()`` before its first call:
    another request committing after this one read its rows and before
    it locks them"""
    real = getattr(module, name)
    done = []

    def wrapper(*args, **kwargs):
        if not done:
            done.append(True)
            # Another transaction for the lock order check
            with locks.meanwhile():
                change()
        return real(*args, **kwargs)

    return mock.patch.object(module, name, wrapper)


class APIMixin:
    def api(self, method, path, data, user):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )


class SwitchTest(APIMixin, TestCase):
    """The switch on the item read again under its root's lock"""

    def setUp(self):
        self.ada = person("Ada")
        self.bea = person("Bea")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bea, self.cleo])
        self.doc = ops.create_doc(
            project=self.project, title="Rates", creator=self.ada, content="x"
        )
        self.folder = ops.create_folder(
            project=self.project, title="Internal", creator=self.ada
        )

    def move_doc(self):
        ops.move_item(fresh(self.doc), parent=fresh(self.folder), actor=self.ada)

    def test_showing_a_doc_moved_into_an_internal_folder_meanwhile(self):
        """It was stored visible inside the internal folder"""
        stale = fresh(self.doc)
        self.move_doc()
        with self.assertRaisesMessage(ValueError, "moved into a folder meanwhile"):
            ops.set_visibility(stale, visible=True, actor=self.bea)
        self.assertEqual(visibility.check(), [])
        self.assertFalse(Item.objects.visible_to(self.cleo).filter(pk=self.doc.pk))

    def test_hiding_a_list_moved_to_another_project_meanwhile(self):
        dora = person("Dora", client=True)
        other = project("Other", members=[self.ada, dora])
        shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=shared, title="Tent", creator=self.ada)
        stale = fresh(shared)
        ops.move_to_project(fresh(shared), project=other, actor=self.ada)
        # Refused: decided on the old project (decided 2026-11-29 by the
        # user, verification round 10; it was switched there before)
        with self.assertRaises(ops.MovedAway):
            ops.set_visibility(stale, visible=False, actor=self.ada)
        self.assertEqual(visibility.check(), [])
        self.assertTrue(Item.objects.visible_to(dora).filter(pk=todo.pk))

    def test_through_the_api(self):
        with meanwhile(ops, "_lock_docs", self.move_doc):
            response = self.api(
                "put",
                f"items/{self.doc.pk}/visibility/",
                {"visible_to_clients": True, "show_to_clients": True},
                self.bea,
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(visibility.check(), [])

    def test_on_the_page(self):
        self.client.force_login(self.bea)
        with meanwhile(ops, "_lock_docs", self.move_doc):
            response = self.client.post(
                f"/items/{self.doc.pk}/switch/", {"visible": "1"}, follow=True
            )
        self.assertContains(response, "moved into a folder meanwhile")
        self.assertEqual(visibility.check(), [])


class MoveToProjectSwitchTest(APIMixin, TestCase):
    """``move_to_project()`` takes the switch from the locked row"""

    def setUp(self):
        self.ada = person("Ada")
        self.bea = person("Bea")
        self.cleo = person("Cleo", client=True)
        self.dora = person("Dora", client=True)
        self.mine = project("Mine", members=[self.ada, self.bea, self.cleo])
        self.other = project("Other", members=[self.ada, self.bea, self.dora])

    def test_a_list_hidden_while_it_moves(self):
        """Stored visible in the new project, the switch off"""
        shared = ops.create_list(
            project=self.mine, title="Shared", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=shared, title="Raise", creator=self.ada)
        stale = fresh(shared)
        ops.set_visibility(fresh(shared), visible=False, actor=self.bea)
        ops.move_to_project(stale, project=self.other, actor=self.ada)
        self.assertEqual(visibility.check(), [])
        self.assertFalse(Item.objects.visible_to(self.dora).filter(pk=todo.pk))

    def test_a_list_hidden_while_it_moves_through_the_api(self):
        shared = ops.create_list(
            project=self.mine, title="Shared", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=shared, title="Raise", creator=self.ada)
        hide = lambda: ops.set_visibility(  # noqa: E731
            fresh(shared), visible=False, actor=self.bea
        )
        key = ops.move_key(fresh(shared), self.other)
        with meanwhile(ops, "lock_lists", hide):
            response = self.api(
                "post",
                f"items/{shared.pk}/move/",
                {"project_id": self.other.pk, "confirm": key},
                self.ada,
            )
        # The clients who'd see it changed: asks again (decided 2026-11-29
        # by the user, verification round 10, the plan's key)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertContains(response, "changed meanwhile", status_code=400)
        self.assertEqual(fresh(shared).project, self.mine)
        self.assertEqual(visibility.check(), [])
        self.assertFalse(Item.objects.visible_to(self.dora).filter(pk=todo.pk))

    def test_a_list_shown_while_it_moves(self):
        """Internal, the move asked nothing: Dora saw it without the
        question"""
        internal = ops.create_list(project=self.mine, title="Rates", creator=self.ada)
        todo = ops.create_todo(todolist=internal, title="Raise", creator=self.ada)
        show = lambda: ops.set_visibility(  # noqa: E731
            fresh(internal), visible=True, actor=self.bea
        )
        with meanwhile(ops, "lock_lists", show):
            response = self.api(
                "post",
                f"items/{internal.pk}/move/",
                {"project_id": self.other.pk, "confirm": True},
                self.ada,
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertContains(response, "meanwhile", status_code=400)
        self.assertEqual(fresh(todo).project_id, self.mine.pk)


class ArchivedMeanwhileTest(TestCase):
    """The target project's row locked and read again: the request read it
    (``project_for()``) before it was archived"""

    def setUp(self):
        from biwak.projects import operations as project_ops
        from biwak.projects.models import Project

        self.ada = person("Ada")
        self.source = project("Source", members=[self.ada])
        self.target = project("Target", members=[self.ada])
        self.stale = Project.objects.get(pk=self.target.pk)
        project_ops.archive_project(self.target, actor=self.ada)

    def test_moving_to_it(self):
        doc = ops.create_doc(project=self.source, title="Plan", creator=self.ada)
        with self.assertRaisesMessage(ValueError, "archived project"):
            ops.move_to_project(fresh(doc), project=self.stale, actor=self.ada)
        self.assertEqual(fresh(doc).project_id, self.source.pk)


class TargetShownMeanwhileTest(APIMixin, TestCase):
    """The question decided on the target as the request read it: shown
    before the move locks it, the move is refused"""

    def setUp(self):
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
        ops.add_comment(self.budget, author=self.ada, content="Cleo pays too little")

    def show(self, item):
        return lambda: ops.set_visibility(fresh(item), visible=True, actor=self.bea)

    def test_moving_a_to_do(self):
        stale = fresh(self.later)
        self.show(self.later)()
        with self.assertRaises(ops.ShownMeanwhile):
            ops.move_todos([fresh(self.budget)], todolist=stale, actor=self.ada)
        self.assertFalse(fresh(self.budget).is_client_visible)

    def test_moving_a_to_do_through_the_api(self):
        with meanwhile(ops, "lock_lists", self.show(self.later)):
            response = self.api(
                "post",
                f"todos/{self.budget.pk}/move/",
                {"list_id": self.later.pk},
                self.ada,
            )
        self.assertContains(response, "meanwhile", status_code=400)
        self.assertFalse(fresh(self.budget).is_client_visible)

    def test_the_selections_move_through_the_api(self):
        with meanwhile(ops, "lock_lists", self.show(self.later)):
            response = self.api(
                "post",
                "todos/move/",
                {"ids": [self.budget.pk], "list_id": self.later.pk},
                self.ada,
            )
        self.assertContains(response, "meanwhile", status_code=400)
        self.assertFalse(fresh(self.budget).is_client_visible)

    def test_move_to_on_the_page(self):
        self.client.force_login(self.ada)
        with meanwhile(ops, "move_todo", self.show(self.later)):
            response = self.client.post(
                f"/todos/{self.budget.pk}/move-to/",
                {"target": str(self.later.pk), "index": "end"},
            )
        self.assertContains(response, "meanwhile")
        self.assertFalse(fresh(self.budget).is_client_visible)

    def test_moving_a_doc(self):
        doc = ops.create_doc(
            project=self.project, title="Rates", creator=self.ada, content="Cleo"
        )
        folder = ops.create_folder(
            project=self.project, title="Later", creator=self.ada
        )
        with meanwhile(visibility, "lock_roots", self.show(folder)):
            response = self.api(
                "post", f"items/{doc.pk}/move/", {"parent_id": folder.pk}, self.ada
            )
        self.assertContains(response, "meanwhile", status_code=400)
        self.assertFalse(fresh(doc).is_client_visible)

    def test_moving_several_docs_on_the_page(self):
        doc = ops.create_doc(
            project=self.project, title="Rates", creator=self.ada, content="Cleo"
        )
        folder = ops.create_folder(
            project=self.project, title="Later", creator=self.ada
        )
        self.client.force_login(self.ada)
        with meanwhile(visibility, "lock_roots", self.show(folder)):
            response = self.client.post(
                f"/projects/{self.project.pk}/files/move/",
                {"items": [doc.pk], "folder": folder.pk},
            )
        self.assertContains(response, "meanwhile")
        self.assertFalse(fresh(doc).is_client_visible)

    def test_restoring(self):
        ops.trash(fresh(self.budget), actor=self.ada)
        with meanwhile(ops, "restore", self.show(self.internal)):
            response = self.api(
                "post", f"items/{self.budget.pk}/restore/", {}, self.ada
            )
        self.assertContains(response, "meanwhile", status_code=400)
        self.assertEqual(fresh(self.budget).status, "trashed")

    def test_a_clients_move_into_a_list_hidden_meanwhile(self):
        """It would hide her to-do from her"""
        shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        other = ops.create_list(
            project=self.project, title="Other", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=shared, title="Call me", creator=self.cleo)
        stale = fresh(other)
        ops.set_visibility(fresh(other), visible=False, actor=self.ada)
        with self.assertRaises(ops.ShownMeanwhile):
            ops.move_todos([fresh(todo)], todolist=stale, actor=self.cleo)
        self.assertEqual(fresh(todo).parent_id, shared.pk)

    def test_staffs_move_into_a_list_hidden_meanwhile(self):
        """Hiding asks nothing: it goes ahead"""
        shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        stale = fresh(shared)
        ops.set_visibility(fresh(shared), visible=False, actor=self.ada)
        ops.move_todos([fresh(self.budget)], todolist=stale, actor=self.ada)
        self.assertEqual(fresh(self.budget).parent_id, shared.pk)
        self.assertEqual(visibility.check(), [])


class TrashedMeanwhileTest(TestCase):
    def test_moving_a_doc_whose_folder_was_trashed_meanwhile(self):
        """It was moved out of the trashed folder into an active one,
        trashed, and didn't come back with its folder"""
        ada = person("Ada")
        p = project(members=[ada])
        old = ops.create_folder(project=p, title="Old", creator=ada)
        new = ops.create_folder(project=p, title="New", creator=ada)
        doc = ops.create_doc(project=p, title="Plan", creator=ada, parent=old)
        stale = fresh(doc)
        ops.trash(fresh(old), actor=ada)
        with self.assertRaises(ops.Gone):
            ops.move_item(stale, parent=fresh(new), actor=ada)
        ops.restore(fresh(old), actor=ada)
        self.assertEqual(fresh(doc).parent_id, old.pk)
        self.assertEqual(fresh(doc).status, "active")


from django.test import TransactionTestCase  # noqa: E402

from biwak.items.test_lock_order import Race  # noqa: E402


class AssignWhileHiddenTest(TransactionTestCase):
    def test_a_client_assigned_while_the_list_is_hidden(self):
        """Assigning read the to-do's visibility without its list's lock,
        hiding the list unassigned the clients it saw assigned: one
        assigned at the same moment stayed assigned to an internal to-do"""
        ada = person("Ada")
        cleo = person("Cleo", client=True)
        prj = project(members=[ada, cleo])
        shared = ops.create_list(project=prj, title="Shared", creator=ada, visible=True)
        todo = ops.create_todo(todolist=shared, title="Tent", creator=ada)
        race = Race(
            lambda: ops.assign(fresh(todo), [cleo], actor=ada),
            lambda: ops.set_visibility(fresh(shared), visible=False, actor=ada),
            pause="biwak.items.operations.subscribe",
        )
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})
        self.assertFalse(fresh(todo).is_client_visible)
        self.assertEqual(list(fresh(todo).todo.assignees.all()), [])


class SwitchedMeanwhileAPITest(APIMixin, TestCase):
    """The list made internal between the endpoint's checks and the
    operation"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)

    def hide(self):
        ops.set_visibility(fresh(self.list), visible=False, actor=self.ada)

    def test_assigning_a_client(self):
        """A 500"""
        with meanwhile(ops, "update_todo", self.hide):
            response = self.api(
                "patch",
                f"todos/{self.todo.pk}/",
                {"assignees": [self.cleo.pk]},
                self.ada,
            )
        self.assertContains(
            response, "can't be assigned to this to-do", status_code=400
        )
        self.assertFalse(fresh(self.todo).todo.assignees.exists())

    def test_creating_a_to_do_for_a_client(self):
        """A 400 with an untranslated message"""
        with meanwhile(ops, "create_todo", self.hide):
            response = self.api(
                "post",
                f"lists/{self.list.pk}/todos/",
                {"title": "Water", "assignees": [self.cleo.pk]},
                self.ada,
            )
        self.assertContains(
            response, "can't be assigned to this to-do", status_code=400
        )

    def test_subscribing_a_client(self):
        from biwak.items import api

        with meanwhile(api, "share", self.hide):
            response = self.api(
                "post",
                f"items/{self.todo.pk}/subscribers/",
                {"people": [self.cleo.pk]},
                self.ada,
            )
        self.assertContains(response, "can't be subscribed", status_code=400)
        self.assertFalse(self.todo.subscriptions.filter(user=self.cleo).exists())

    def test_subscribing_a_client_on_the_page(self):
        from biwak.activity import views

        self.client.force_login(self.ada)
        with meanwhile(views, "share", self.hide):
            response = self.client.post(
                f"/items/{self.todo.pk}/subscribers/", {"people": [self.cleo.pk]}
            )
        self.assertContains(response, "be subscribed to this")
        self.assertFalse(self.todo.subscriptions.filter(user=self.cleo).exists())


class MovedAwayTest(TestCase):
    """Creating into a folder or list moved meanwhile to a project the
    creator can't see it in: refused like moves (decided 2026-11-29 by the
    user, verification round 7)"""

    def setUp(self):
        self.ada = person("Ada")  # staff, not in the limited project
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.first = project("First", members=[self.ada, self.bob, self.cleo])
        self.second = project("Second", members=[self.bob], all_access=False)
        self.folder = ops.create_folder(
            project=self.first, title="Plans", creator=self.bob
        )
        self.list = ops.create_list(
            project=self.first, title="Chores", creator=self.bob, visible=True
        )

    def move_away(self, item, to=None):
        stale = fresh(item)
        ops.move_to_project(fresh(item), project=to or self.second, actor=self.bob)
        return stale

    def test_uploading_into_a_folder_moved_to_a_project_one_cant_open(self):
        from django.core.files.base import ContentFile

        stale = self.move_away(self.folder)
        with self.assertRaises(ops.Gone):
            ops.create_upload(
                project=self.first,
                file=ContentFile(b"Tent", name="tent.txt"),
                creator=self.ada,
                parent=stale,
            )
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())

    def test_a_doc_and_a_folder(self):
        stale = self.move_away(self.folder)
        with self.assertRaises(ops.Gone):
            ops.create_doc(
                project=self.first, title="Plan", creator=self.ada, parent=stale
            )
        with self.assertRaises(ops.Gone):
            ops.create_folder(
                project=self.first, title="Old", creator=self.ada, parent=stale
            )

    def test_a_clients_to_do_in_a_list_moved_away(self):
        stale = self.move_away(self.list)
        with self.assertRaises(ops.Gone):
            ops.create_todo(todolist=stale, title="Water", creator=self.cleo)
        self.assertFalse(Item.objects.filter(parent=self.list).exists())

    def test_a_clients_to_do_through_the_api(self):
        """The text kept: the client's form or command sends it again"""
        with meanwhile(ops, "create_todo", lambda: self.move_away(self.list)):
            response = APIMixin.api(
                self,
                "post",
                f"lists/{self.list.pk}/todos/",
                {"title": "Water"},
                self.cleo,
            )
        self.assertContains(response, "anymore", status_code=410)

    def test_created_there_when_one_sees_it(self):
        """Staff in an all-access project, as before"""
        third = project("Third", members=[self.bob])
        stale = self.move_away(self.list, to=third)
        todo = ops.create_todo(todolist=stale, title="Water", creator=self.ada)
        self.assertEqual(todo.project_id, third.pk)


class GroupDeletedMeanwhileTest(APIMixin, TestCase):
    """An ``IntegrityError`` (a 500) on creating or moving into it"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Board", creator=self.ada
        )
        self.group = ops.create_group(todolist=self.list.todolist, title="Doing")

    def delete(self):
        ops.delete_group(ops.Group.objects.get(pk=self.group.pk))

    def immediate(self):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_creating(self):
        stale = ops.Group.objects.get(pk=self.group.pk)
        self.delete()
        self.immediate()
        with self.assertRaises(ops.GroupGone):
            ops.create_todo(
                todolist=fresh(self.list), title="Call", creator=self.ada, group=stale
            )

    def test_moving(self):
        todo = ops.create_todo(todolist=self.list, title="Call", creator=self.ada)
        stale = ops.Group.objects.get(pk=self.group.pk)
        self.delete()
        self.immediate()
        with self.assertRaises(ops.GroupGone):
            ops.move_todos(
                [fresh(todo)], todolist=fresh(self.list), group=stale, actor=self.ada
            )

    def test_creating_through_the_api(self):
        self.immediate()
        with meanwhile(ops, "create_todo", self.delete):
            response = self.api(
                "post",
                f"lists/{self.list.pk}/todos/",
                {"title": "Call", "group_id": self.group.pk},
                self.ada,
            )
        self.assertContains(response, "deleted meanwhile", status_code=410)

    def test_the_inline_form_of_a_deleted_column(self):
        """A 404: the script said "Not saved, please try again." for ever"""
        self.delete()
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/lists/{self.list.pk}/",
            {"title": "Call", "group": self.group.pk},
            headers={"X-Biwak-Fragment": "1"},
        )
        self.assertContains(response, "deleted meanwhile", status_code=422)


class ListMovedMeanwhileTest(TestCase):
    """A to-do whose list moved to another project after the request read
    it"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.first = project("First", members=[self.ada, self.cleo])
        self.second = project("Second", members=[self.ada])
        self.shared = ops.create_list(
            project=self.first, title="Shared", creator=self.ada, visible=True
        )
        self.other = ops.create_list(
            project=self.first, title="Other", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Call", creator=self.cleo
        )

    def move_away(self):
        ops.move_to_project(fresh(self.shared), project=self.second, actor=self.ada)

    def test_moving_it(self):
        """Untranslated: "Moving to-dos between projects isn't possible" """
        stale = fresh(self.todo)
        self.move_away()
        with self.assertRaises(ops.MovedMeanwhile):
            ops.move_todos([stale], todolist=fresh(self.other), actor=self.ada)

    def test_the_selections_move(self):
        """Taken for a move from another project: across without the
        people confirmation"""
        stale = fresh(self.todo)
        self.move_away()
        with self.assertRaises(ops.MovedMeanwhile):
            ops.move_todos_to([stale], todolist=fresh(self.other), actor=self.ada)
        self.assertEqual(fresh(self.todo).project_id, self.second.pk)

    def test_a_clients_selection_move_on_the_page(self):
        """A 403"""
        from biwak.items import assigning

        self.client.force_login(self.cleo)
        with meanwhile(assigning.ops, "move_todos_to", self.move_away):
            response = self.client.post(
                f"/todos/move/?items={self.todo.pk}",
                {"target": str(self.other.pk), "index": "end"},
            )
        self.assertContains(response, "meanwhile")

    def test_into_a_list_moved_meanwhile(self):
        stale = fresh(self.other)
        ops.move_to_project(fresh(self.other), project=self.second, actor=self.ada)
        with self.assertRaisesMessage(ops.MovedMeanwhile, "another project meanwhile"):
            ops.move_todos([fresh(self.todo)], todolist=stale, actor=self.ada)


class ArchivedMeanwhileMoreTest(TestCase):
    def setUp(self):
        from biwak.projects import operations as project_ops
        from biwak.projects.models import Project

        self.ada = person("Ada")
        self.source = project("Source", members=[self.ada])
        self.target = project("Target", members=[self.ada])
        self.stale = Project.objects.get(pk=self.target.pk)
        self.launch = ops.create_list(
            project=self.target, title="Launch", creator=self.ada
        )
        self.stale_list = fresh(self.launch)
        project_ops.archive_project(self.target, actor=self.ada)

    def test_copying_a_list_into_it(self):
        todolist = ops.create_list(project=self.source, title="Plan", creator=self.ada)
        with self.assertRaisesMessage(ValueError, "archived project"):
            ops.copy_list(todolist, project=self.stale, title="Plan", actor=self.ada)

    def test_moving_to_dos_into_a_list_of_it(self):
        todolist = ops.create_list(project=self.source, title="Plan", creator=self.ada)
        todo = ops.create_todo(todolist=todolist, title="Call", creator=self.ada)
        with self.assertRaisesMessage(ValueError, "archived project"):
            ops.move_todos_to([fresh(todo)], todolist=self.stale_list, actor=self.ada)
        self.assertEqual(fresh(todo).project_id, self.source.pk)


class RepeatingTrashedMeanwhileTest(TestCase):
    def test_completing_it(self):
        """Completed in the trash, no next to-do (decided 2026-11-29 by the
        user, verification round 7: an active one was started)"""
        import datetime as dt

        from biwak.items.models import Status

        ada = person("Ada")
        p = project(members=[ada])
        todolist = ops.create_list(project=p, title="Chores", creator=ada)
        todo = ops.create_todo(
            todolist=todolist,
            title="Water",
            creator=ada,
            due_on=dt.date(2026, 11, 20),
            recurrence="FREQ=DAILY",
        )
        stale = fresh(todo)
        ops.trash(fresh(todo), actor=ada)
        ops.complete(stale, actor=ada)
        self.assertTrue(fresh(todo).todo.is_completed)
        self.assertFalse(Item.objects.filter(todo__previous=todo).exists())
        self.assertEqual(fresh(todo).todo.recurrence, "FREQ=DAILY")
        self.assertEqual(fresh(todo).status, Status.TRASHED)


class RefusedDragTest(TestCase):
    def test_the_reason_after_the_reload(self):
        """A 400 without a message: the script reloads the page"""
        ada = person("Ada")
        p = project(members=[ada])
        board = ops.create_list(project=p, title="Board", creator=ada)
        todo = ops.create_todo(todolist=board, title="Call", creator=ada)
        group = ops.create_group(todolist=board.todolist, title="Doing")
        self.client.force_login(ada)
        with meanwhile(
            ops,
            "move_todos",
            lambda: ops.delete_group(ops.Group.objects.get(pk=group.pk)),
        ):
            response = self.client.post(
                f"/lists/{board.pk}/todos/move/",
                {"todos": [todo.pk], "group": group.pk, "index": "0"},
            )
        self.assertContains(response, "deleted meanwhile", status_code=400)
        page = self.client.get(f"/lists/{board.pk}/")
        self.assertContains(page, "deleted meanwhile")
