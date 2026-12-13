"""Moves and creates deciding on rows read before their locks (found
2026-11-29, verification round 6): what's inside is collected, the
project taken and the target's status read under the locks
(specs/access.md, specs/todos.md, specs/files.md)"""

import datetime as dt

from django.core.files.base import ContentFile
from django.test import TestCase, TransactionTestCase

from biwak.items import operations as ops
from biwak.items.models import Item, Status, Todo
from biwak.items.test_lock_order import Race
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


class MoveToProjectRaceTest(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.first = project("First", members=[self.ada])
        self.second = project("Second", members=[self.ada])
        self.list = ops.create_list(
            project=self.first, title="Chores", creator=self.ada
        )
        self.folder = ops.create_folder(
            project=self.first, title="Plans", creator=self.ada
        )

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v) for k, v in race.errors.items()}, {})

    def move(self, item):
        return lambda: ops.move_to_project(
            fresh(item), project=self.second, actor=self.ada
        )

    def test_a_to_do_created_while_its_list_moves(self):
        """It went along unseen: in the old project inside a list of the
        new one, its clients seeing it"""
        race = Race(
            lambda: ops.create_todo(
                todolist=fresh(self.list), title="Water", creator=self.ada
            ),
            self.move(self.list),
        )
        self.assertNoErrors(race)
        todo = Item.objects.get(parent=self.list)
        self.assertEqual(todo.project_id, self.second.pk)

    def test_a_to_do_created_in_a_list_just_moved(self):
        """The request's list in the old project: a 500"""
        stale = fresh(self.list)
        race = Race(
            self.move(self.list),
            lambda: ops.create_todo(todolist=stale, title="Water", creator=self.ada),
        )
        self.assertNoErrors(race)
        todo = Item.objects.get(parent=self.list)
        self.assertEqual(todo.project_id, self.second.pk)

    def test_adding_from_text_to_a_list_just_moved(self):
        stale = fresh(self.list)
        race = Race(
            self.move(self.list),
            lambda: ops.add_from_text(stale, "- Water\n", actor=self.ada),
        )
        self.assertNoErrors(race)
        todo = Item.objects.get(parent=self.list)
        self.assertEqual(todo.project_id, self.second.pk)

    def test_a_doc_created_while_its_folder_moves(self):
        race = Race(
            lambda: ops.create_doc(
                project=self.first,
                title="Notes",
                creator=self.ada,
                parent=fresh(self.folder),
            ),
            self.move(self.folder),
        )
        self.assertNoErrors(race)
        doc = Item.objects.get(parent=self.folder)
        self.assertEqual(doc.project_id, self.second.pk)

    def test_a_file_uploaded_into_a_folder_just_moved(self):
        stale = fresh(self.folder)
        race = Race(
            self.move(self.folder),
            lambda: ops.create_upload(
                project=self.first,
                file=ContentFile(b"Tent", name="tent.txt"),
                creator=self.ada,
                parent=stale,
            ),
        )
        # Refused: the request decided on the old project (decided
        # 2026-11-29 by the user, verification round 10)
        self.assertIsInstance(race.errors.get("second"), ops.MovedAway)
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())


class MoveTodosToRaceTest(TransactionTestCase):
    def test_into_a_list_moved_to_another_project_meanwhile(self):
        """The target's project was taken before its lock; refused since
        verification round 7 (2026-11-29): who's added and dropped was
        decided on the old project"""
        ada = person("Ada")
        first = project("First", members=[ada])
        second = project("Second", members=[ada])
        third = project("Third", members=[ada])
        here = ops.create_list(project=first, title="Here", creator=ada)
        there = ops.create_list(project=second, title="There", creator=ada)
        todo = ops.create_todo(todolist=here, title="Tent", creator=ada)
        stale = fresh(there)
        race = Race(
            lambda: ops.move_to_project(fresh(there), project=third, actor=ada),
            lambda: ops.move_todos_to([fresh(todo)], todolist=stale, actor=ada),
        )
        self.assertNotIn("first", race.errors)
        self.assertIsInstance(race.errors["second"], ops.MovedMeanwhile)
        todo.refresh_from_db()
        self.assertEqual((todo.parent_id, todo.project_id), (here.pk, first.pk))


class DragCompletedMeanwhileRaceTest(TransactionTestCase):
    def test_a_drag_waiting_for_the_lock_of_a_to_do_being_completed(self):
        """Refused as the request's own check refuses a completed one (the
        risks of verification round 28: read again under the lock without
        its completion, it was moved)"""
        ada = person("Ada")
        here = ops.create_list(
            project=project("First", members=[ada]), title="Here", creator=ada
        )
        one = ops.create_todo(todolist=here, title="One", creator=ada)
        ops.create_todo(todolist=here, title="Two", creator=ada)
        stale = fresh(one)
        race = Race(
            lambda: ops.complete(fresh(one), actor=ada),
            lambda: ops.move_todos(
                [stale], todolist=fresh(here), actor=ada, open_only=True
            ),
        )
        self.assertNotIn("first", race.errors)
        self.assertEqual(
            repr(race.errors["second"]),
            repr(ValueError("Completed to-dos can't be moved.")),
        )
        self.assertEqual(fresh(one).position, 1)


class StaleTodosTest(TestCase):
    """To-dos given as read before somebody else moved them"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.other = ops.create_list(
            project=self.project, title="Other", creator=self.ada, visible=True
        )
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )

    def todo(self, todolist, title="Water", **kwargs):
        return ops.create_todo(
            todolist=todolist, title=title, creator=self.ada, **kwargs
        )

    def test_a_clients_drag_of_a_to_do_staff_just_made_internal(self):
        """It came back into a visible list, its internal comments with
        it"""
        item = self.todo(self.shared)
        stale = fresh(item)
        ops.move_todos([fresh(item)], todolist=self.internal, actor=self.ada)
        with self.assertRaises(ValueError):
            ops.move_todos([stale], todolist=self.other, actor=self.cleo)
        item.refresh_from_db()
        self.assertEqual(item.parent_id, self.internal.pk)
        self.assertFalse(item.is_client_visible)

    def test_staffs_move_of_a_to_do_moved_meanwhile(self):
        """Judged on the list it was in: the question whether to show it
        to clients wasn't asked"""
        item = self.todo(self.shared)
        stale = fresh(item)
        ops.move_todos([fresh(item)], todolist=self.internal, actor=self.ada)
        with self.assertRaises(ValueError):
            ops.move_todos([stale], todolist=self.other, actor=self.ada)
        item.refresh_from_db()
        self.assertEqual(item.parent_id, self.internal.pk)

    def test_reordering_a_to_do_dragged_to_a_column_meanwhile(self):
        """Only its list counts: the group is read again"""
        column = ops.create_group(todolist=self.shared.todolist, title="Doing")
        first, second = self.todo(self.shared, "One"), self.todo(self.shared, "Two")
        stale = fresh(second)
        ops.move_todos(
            [fresh(second)], todolist=self.shared, group=column, actor=self.ada
        )
        ops.move_todos([stale], todolist=self.shared, index=0, actor=self.ada)
        second.refresh_from_db()
        first.refresh_from_db()
        self.assertIsNone(Todo.objects.get(item=second).group_id)
        self.assertEqual((second.position, first.position), (1, 2))

    def test_reopening_a_to_do_moved_meanwhile(self):
        """Positioned among the old list's to-dos"""
        for title in ["A", "B", "C", "D"]:
            self.todo(self.shared, title)
        self.todo(self.other, "E")
        item = self.todo(self.shared)
        ops.complete(item, actor=self.ada)
        stale = fresh(item)
        ops.move_todos_to([fresh(item)], todolist=self.other, actor=self.ada)
        ops.reopen(stale, actor=self.ada)
        item.refresh_from_db()
        self.assertEqual((item.parent_id, item.position), (self.other.pk, 2))

    def test_completing_a_repeating_to_do_moved_to_another_project(self):
        """The next one was created in the old project: a 500. Refused now
        (decided 2026-11-29 by the user, verification round 10)"""
        elsewhere = project("Elsewhere", members=[self.ada])
        there = ops.create_list(project=elsewhere, title="There", creator=self.ada)
        item = self.todo(
            self.shared, due_on=dt.date(2026, 11, 20), recurrence="FREQ=DAILY"
        )
        stale = fresh(item)
        ops.move_todos_to([fresh(item)], todolist=there, actor=self.ada)
        with self.assertRaises(ops.MovedAway):
            ops.complete(stale, actor=self.ada)
        self.assertFalse(Item.objects.filter(todo__previous=item).exists())
        self.assertFalse(fresh(item).todo.is_completed)


class FolderTrashedMeanwhileTest(TestCase):
    """A folder trashed while a request moves or creates something in it:
    refused, nothing active inside a trashed folder (purged with it)"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        top = ops.create_folder(project=self.project, title="Top", creator=self.ada)
        self.folder = ops.create_folder(
            project=self.project, title="Drafts", creator=self.ada, parent=top
        )
        self.doc = ops.create_doc(project=self.project, title="Plan", creator=self.ada)
        self.stale = fresh(self.folder)
        ops.trash(fresh(top), actor=self.ada)

    def test_moving_a_doc_into_it(self):
        with self.assertRaises(ValueError):
            ops.move_item(fresh(self.doc), parent=self.stale, actor=self.ada)
        self.doc.refresh_from_db()
        self.assertIsNone(self.doc.parent_id)

    def test_creating_a_doc_in_it(self):
        with self.assertRaises(ValueError):
            ops.create_doc(
                project=self.project, title="Notes", creator=self.ada, parent=self.stale
            )
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())

    def test_creating_a_draft_in_it(self):
        with self.assertRaises(ValueError):
            ops.create_draft(project=self.project, creator=self.ada, parent=self.stale)
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())

    def test_creating_a_folder_in_it(self):
        with self.assertRaises(ValueError):
            ops.create_folder(
                project=self.project, title="Old", creator=self.ada, parent=self.stale
            )
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())

    def test_uploading_into_it(self):
        with self.assertRaises(ValueError):
            ops.create_upload(
                project=self.project,
                file=ContentFile(b"Tent", name="tent.txt"),
                creator=self.ada,
                parent=self.stale,
            )
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())


class ListTrashedMeanwhileTest(TestCase):
    """Archiving decided on the instance's status: a list trashed meanwhile
    came out of the trash without its to-dos"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        ops.create_todo(todolist=self.list, title="Call", creator=self.ada)

    def test_archiving(self):
        stale = fresh(self.list)
        ops.trash(fresh(self.list), actor=self.ada)
        with self.assertRaises(ValueError):
            ops.archive(stale, actor=self.ada)
        self.assertEqual(fresh(self.list).status, Status.TRASHED)

    def test_unarchiving(self):
        ops.archive(fresh(self.list), actor=self.ada)
        stale = fresh(self.list)
        ops.trash(fresh(self.list), actor=self.ada)
        with self.assertRaises(ValueError):
            ops.unarchive(stale, actor=self.ada)
        self.assertEqual(fresh(self.list).status, Status.TRASHED)


class APIMeanwhileTest(TestCase):
    """The API's answers for the races above: a 400 (410 for what went meanwhile, decided 2026-11-29), not a 500"""

    def setUp(self):
        from biwak.accounts.models import APIToken

        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.folder = ops.create_folder(
            project=self.project, title="Drafts", creator=self.ada
        )
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        self.headers = {"authorization": f"Bearer {secret}"}

    def trashed_meanwhile(self, module, name, trashed):
        """Patches ``module.name`` to trash ``trashed`` after it read it"""
        from unittest.mock import patch

        real = getattr(module, name)

        def reading(*args, **kwargs):
            found = real(*args, **kwargs)
            ops.trash(fresh(trashed), actor=self.ada)
            return found

        return patch.object(module, name, reading)

    def restored(self):
        if fresh(self.folder).status == Status.TRASHED:
            ops.restore(fresh(self.folder), actor=self.ada)

    def post(self, url, data, **kwargs):
        return self.client.post(
            f"/api/v1/{url}",
            data,
            content_type="application/json",
            headers=self.headers,
            **kwargs,
        )

    def test_creating_a_to_do_in_a_list_trashed_meanwhile(self):
        from biwak.items import api

        with self.trashed_meanwhile(api, "item_for", self.list):
            response = self.post(f"lists/{self.list.pk}/todos/", {"title": "Call"})
        # Gone meanwhile is 410 everywhere (decided 2026-11-29 by the user,
        # verification round 9; a 400 before)
        self.assertEqual(response.status_code, 410, response.content)
        self.assertIn("This isn’t here anymore", response.json()["detail"])

    def test_archiving_a_list_trashed_meanwhile(self):
        from biwak.items import api

        with self.trashed_meanwhile(api, "changeable_list", self.list):
            response = self.client.patch(
                f"/api/v1/lists/{self.list.pk}/",
                {"archived": True},
                content_type="application/json",
                headers=self.headers,
            )
        # Refused, changing nothing (the patched trashing rolled back too)
        self.assertEqual(response.status_code, 410, response.content)

    def test_unarchiving_a_list_trashed_meanwhile(self):
        from biwak.items import api

        ops.archive(fresh(self.list), actor=self.ada)
        with self.trashed_meanwhile(api, "changeable_list", self.list):
            response = self.client.patch(
                f"/api/v1/lists/{self.list.pk}/",
                {"archived": False},
                content_type="application/json",
                headers=self.headers,
            )
        # Refused, changing nothing (the patched trashing rolled back too)
        self.assertEqual(response.status_code, 410, response.content)

    def test_moving_a_doc_into_a_folder_trashed_meanwhile(self):
        from biwak.files import api

        doc = ops.create_doc(project=self.project, title="Plan", creator=self.ada)
        with self.trashed_meanwhile(api, "parent_folder", self.folder):
            response = self.post(f"items/{doc.pk}/move/", {"parent_id": self.folder.pk})
        self.assertEqual(response.status_code, 410, response.content)
        self.assertNotContains(response, "into itself", status_code=410)
        self.assertIsNone(fresh(doc).parent_id)

    def test_creating_in_a_folder_trashed_meanwhile(self):
        from biwak.files import api

        for url, data in [
            ("folders/", {"title": "Old"}),
            ("docs/", {"title": "Notes"}),
        ]:
            with (
                self.subTest(url),
                self.trashed_meanwhile(api, "parent_folder", self.folder),
            ):
                self.restored()
                response = self.post(
                    f"projects/{self.project.pk}/{url}",
                    data | {"parent_id": self.folder.pk},
                )
                self.assertEqual(response.status_code, 410, response.content)
        with self.trashed_meanwhile(api, "parent_folder", self.folder):
            self.restored()
            response = self.client.post(
                f"/api/v1/projects/{self.project.pk}/files/",
                {
                    "file": ContentFile(b"Tent", name="tent.txt"),
                    "parent_id": self.folder.pk,
                },
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertFalse(Item.objects.filter(parent=self.folder).exists())


class FoldersIntoEachOtherTest(TransactionTestCase):
    def test_two_folders_moved_into_each_other_at_once(self):
        """The check that a folder isn't moved into itself ran before the
        locks: the second move was refused by the tree, with its message,
        not the operation's (found 2026-11-29, after verification round
        6)"""
        ada = person("Ada")
        p = project(members=[ada])
        one = ops.create_folder(project=p, title="One", creator=ada)
        two = ops.create_folder(project=p, title="Two", creator=ada)
        race = Race(
            lambda: ops.move_item(fresh(one), parent=fresh(two), actor=ada),
            lambda: ops.move_item(fresh(two), parent=fresh(one), actor=ada),
            pause="biwak.items.operations.record",
        )
        self.assertNotIn("first", race.errors)
        self.assertEqual(
            repr(race.errors.get("second")),
            repr(ValueError("A folder can't be moved into itself.")),
        )
        self.assertEqual((fresh(one).parent_id, fresh(two).parent_id), (two.pk, None))


class RestoredTwiceTest(TestCase):
    def test_two_restores_at_once(self):
        """Both decided on the instance's status: two "restored" events
        (found 2026-11-29, after verification round 6)"""
        from biwak.activity.models import Action

        ada = person("Ada")
        p = project(members=[ada])
        doc = ops.create_doc(project=p, title="Plan", creator=ada)
        ops.trash(fresh(doc), actor=ada)
        first, second = fresh(doc), fresh(doc)
        ops.restore(first, actor=ada)
        with self.assertRaisesMessage(ValueError, "The item isn't in the trash."):
            ops.restore(second, actor=ada)
        self.assertEqual(doc.events.filter(action=Action.RESTORED).count(), 1)

    def test_restoring_twice_on_the_page(self):
        """A double submit: the second says why, not "restore what it was
        in first" """
        ada = person("Ada")
        p = project(members=[ada])
        doc = ops.create_doc(project=p, title="Plan", creator=ada)
        ops.trash(fresh(doc), actor=ada)
        self.client.force_login(ada)
        self.client.post(f"/items/{doc.pk}/restore/")
        response = self.client.post(f"/items/{doc.pk}/restore/", follow=True)
        self.assertContains(response, "The item isn&#x27;t in the trash.")
