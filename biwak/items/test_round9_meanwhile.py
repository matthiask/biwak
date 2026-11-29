"""Gone meanwhile, checked under the locks (found 2026-11-29, verification
round 9): a client's edit, comment or drag of a to-do hidden from them
or trashed after the request read it, comments on what was trashed
meanwhile, a move to another project of something trashed meanwhile,
and the API answering 410 for all of it, as for folders
(specs/access.md, "Decided under the locks"; specs/api-cli.md)"""

from unittest import mock

from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.items import operations as ops
from biwak.items.models import Comment, Item, Status
from biwak.items.test_checked_under_locks import meanwhile
from biwak.projects import locks
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


def after_reading(module, name, change, *, call=1):
    """Patches ``module.name`` to run ``change()`` after its ``call``-th
    call returned: another request committing after this one read the
    rows"""
    real = getattr(module, name)
    calls = []

    def reading(*args, **kwargs):
        found = real(*args, **kwargs)
        calls.append(1)
        if len(calls) == call:
            # Another transaction for the lock order check
            with locks.meanwhile():
                change()
        return found

    return mock.patch.object(module, name, reading)


class APIMixin:
    def post(self, user, url, data):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return self.client.post(
            f"/api/v1/{url}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )


class ClientOnTodoHiddenMeanwhileTest(TestCase):
    """A client's edit, comment, completion or drag decided on the to-do
    while its list was visible; staff hide the list before the operation
    locks it: done on the old instance, it went through"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.first = ops.create_todo(
            todolist=self.list, title="Tent", creator=self.cleo
        )
        self.second = ops.create_todo(
            todolist=self.list, title="Stove", creator=self.cleo
        )

    def hide(self):
        ops.set_visibility(fresh(self.list), visible=False, actor=self.ada)

    def test_edit(self):
        stale = fresh(self.first)
        self.hide()
        with self.assertRaises(ops.Gone):
            ops.update_todo(stale, actor=self.cleo, title="Changed by Cleo")
        self.assertEqual(fresh(self.first).title, "Tent")

    def test_completing(self):
        stale = fresh(self.first)
        self.hide()
        with self.assertRaises(ops.Gone):
            ops.complete(stale, actor=self.cleo)

    def test_comment(self):
        stale = fresh(self.first)
        self.hide()
        with self.assertRaises(ops.Gone):
            ops.add_comment(stale, author=self.cleo, content="Hello")
        self.assertFalse(Comment.objects.exists())

    def test_drag_within_the_list(self):
        stale, todolist = fresh(self.second), fresh(self.list)
        self.hide()
        with self.assertRaises(ops.Gone):
            ops.move_todos([stale], todolist=todolist, index=0, actor=self.cleo)
        self.assertEqual(fresh(self.second).position, stale.position)

    def test_drag_of_a_to_do_trashed_meanwhile(self):
        stale, todolist = fresh(self.second), fresh(self.list)
        ops.trash(fresh(self.second), actor=self.ada)
        with self.assertRaises(ops.Gone):
            ops.move_todos([stale], todolist=todolist, index=0, actor=self.ada)

    def test_staff_still_edit(self):
        stale = fresh(self.first)
        self.hide()
        ops.update_todo(stale, actor=self.ada, title="Changed by Ada")
        self.assertEqual(fresh(self.first).title, "Changed by Ada")


class CommentMeanwhileTest(APIMixin, TestCase):
    """Comments lock the item's root and read it again: trashed (or hidden
    from a client) after the request read it, they're refused; the API
    answers from the item read again"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Chores", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(todolist=self.list, title="Call", creator=self.ada)

    def comment(self, user, change):
        from biwak.items import api

        with after_reading(api, "item_for", change):
            return self.post(
                user, f"items/{self.todo.pk}/comments/", {"content": "Done on my side"}
            )

    def hide(self):
        ops.set_visibility(fresh(self.list), visible=False, actor=self.ada)

    def test_staff_on_a_to_do_trashed_meanwhile(self):
        stale = fresh(self.todo)
        ops.trash(fresh(self.todo), actor=self.ada)
        with self.assertRaises(ops.Gone):
            ops.add_comment(stale, author=self.ada, content="Hello")

    def test_api_client_hidden_meanwhile(self):
        response = self.comment(self.cleo, self.hide)
        self.assertEqual(response.status_code, 410, response.content)
        self.assertFalse(Comment.objects.exists())
        # Not subscribed by the refused comment either
        self.assertFalse(self.todo.subscriptions.filter(user=self.cleo).exists())

    def test_api_trashed_meanwhile(self):
        response = self.comment(
            self.ada, lambda: ops.trash(fresh(self.todo), actor=self.ada)
        )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertFalse(Comment.objects.exists())

    def test_api_answers_as_it_is_now(self):
        response = self.comment(self.ada, self.hide)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertFalse(response.json()["visible_to_clients"])

    def test_page_keeps_the_text(self):
        self.client.force_login(self.cleo)
        with meanwhile(
            ops, "add_comment", lambda: ops.trash(fresh(self.todo), actor=self.ada)
        ):
            response = self.client.post(
                self.todo.get_absolute_url(),
                {"form": "comment", "content": "Done on my side"},
            )
        self.assertContains(response, "Done on my side")
        self.assertContains(response, "This isn’t here anymore")
        self.assertFalse(Comment.objects.exists())

    def test_page_of_a_message(self):
        message = ops.create_message(
            project=self.project, title="News", content="Hi", creator=self.ada
        )
        self.client.force_login(self.ada)
        with meanwhile(
            ops, "add_comment", lambda: ops.trash(fresh(message), actor=self.ada)
        ):
            response = self.client.post(
                message.get_absolute_url(),
                {"form": "comment", "content": "Thanks"},
            )
        self.assertContains(response, "This isn’t here anymore")
        self.assertFalse(Comment.objects.exists())


class MoveToProjectTrashedMeanwhileTest(APIMixin, TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.first = project("First", members=[self.ada])
        self.second = project("Second", members=[self.ada])
        self.list = ops.create_list(project=self.first, title="Tent", creator=self.ada)

    def trash(self):
        ops.trash(fresh(self.list), actor=self.ada)

    def test_operation(self):
        stale = fresh(self.list)
        self.trash()
        with self.assertRaises(ops.Gone):
            ops.move_to_project(stale, project=self.second, actor=self.ada)
        self.assertEqual(fresh(self.list).project_id, self.first.pk)

    def test_moving_the_trashed_on_purpose(self):
        """The merge moves what's in the trash too"""
        self.trash()
        ops.move_to_project(
            fresh(self.list), project=self.second, actor=self.ada, trashed=True
        )
        self.assertEqual(fresh(self.list).project_id, self.second.pk)

    def test_api(self):
        from biwak.files import api

        with after_reading(api, "item_for", self.trash):
            response = self.post(
                self.ada,
                f"items/{self.list.pk}/move/",
                {"project_id": self.second.pk, "confirm": True},
            )
        self.assertEqual(response.status_code, 410, response.content)

    def test_page(self):
        from biwak.items import across

        self.client.force_login(self.ada)
        with after_reading(across, "item_for", self.trash):
            response = self.client.post(
                f"/items/{self.list.pk}/move-to-project/",
                {"project": self.second.pk, "confirmed": str(self.second.pk)},
            )
        self.assertContains(response, "This isn’t here anymore")
        item = fresh(self.list)
        self.assertEqual(item.status, Status.TRASHED)
        self.assertEqual(item.project_id, self.first.pk)


class GoneIsGoneTest(APIMixin, TestCase):
    """To-dos and lists trashed meanwhile are 410 like folders, docs and
    files (decided 2026-11-29 by the user, verification round 9); archived
    stays 400"""

    def setUp(self):
        self.ada = person("Ada")
        self.p = project(members=[self.ada])
        self.list = ops.create_list(project=self.p, title="Chores", creator=self.ada)
        self.other = ops.create_list(project=self.p, title="Other", creator=self.ada)
        self.todo = ops.create_todo(todolist=self.list, title="Call", creator=self.ada)

    def trashing(self, item, call=1):
        from biwak.items import api

        return after_reading(
            api, "item_for", lambda: ops.trash(fresh(item), actor=self.ada), call=call
        )

    def test_create_in_a_list_trashed_meanwhile(self):
        with self.trashing(self.list):
            response = self.post(
                self.ada, f"lists/{self.list.pk}/todos/", {"title": "Go"}
            )
        self.assertEqual(response.status_code, 410, response.content)

    def test_create_in_a_list_archived_meanwhile(self):
        from biwak.items import api

        with after_reading(
            api, "item_for", lambda: ops.archive(fresh(self.list), actor=self.ada)
        ):
            response = self.post(
                self.ada, f"lists/{self.list.pk}/todos/", {"title": "Go"}
            )
        self.assertContains(
            response, "No to-dos can be added to this list.", status_code=400
        )

    def test_move_into_a_list_trashed_meanwhile(self):
        with self.trashing(self.other, call=2):
            response = self.post(
                self.ada, f"todos/{self.todo.pk}/move/", {"list_id": self.other.pk}
            )
        self.assertEqual(response.status_code, 410, response.content)

    def test_move_of_a_to_do_trashed_meanwhile(self):
        with self.trashing(self.todo, call=2):
            response = self.post(
                self.ada, f"todos/{self.todo.pk}/move/", {"list_id": self.other.pk}
            )
        self.assertEqual(response.status_code, 410, response.content)

    def test_from_text_into_a_list_trashed_meanwhile(self):
        with self.trashing(self.list):
            response = self.post(
                self.ada, f"lists/{self.list.pk}/todos/from-text/", {"text": "- Go\n"}
            )
        self.assertEqual(response.status_code, 410, response.content)

    def test_from_text_page(self):
        from biwak.items import from_text_views

        self.client.force_login(self.ada)
        with meanwhile(
            from_text_views.ops,
            "add_from_text",
            lambda: ops.trash(fresh(self.list), actor=self.ada),
        ):
            response = self.client.post(
                f"/lists/{self.list.pk}/from-text/",
                {"todolist": self.list.pk, "text": "- Go\n"},
            )
        self.assertContains(response, "This isn’t here anymore")


class FromTextMovedAwayTest(APIMixin, TestCase):
    """A client's to-dos from text into a list moved meanwhile to a project
    they're not in: 410, as creating one"""

    def setUp(self):
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.first = project("First", members=[self.bob, self.cleo])
        self.second = project("Second", members=[self.bob], all_access=False)
        self.list = ops.create_list(
            project=self.first, title="Chores", creator=self.bob, visible=True
        )

    def test_from_text(self):
        from biwak.items import api

        with after_reading(
            api,
            "item_for",
            lambda: ops.move_to_project(
                fresh(self.list), project=self.second, actor=self.bob
            ),
        ):
            response = self.post(
                self.cleo, f"lists/{self.list.pk}/todos/from-text/", {"text": "- Go\n"}
            )
        self.assertEqual(response.status_code, 410, response.content)


class DeletedMeanwhileTest(TestCase):
    """Trashing or restoring an item deleted for good meanwhile (purged
    from the trash, a draft deleted): ``Gone``, not an ``IndexError``"""

    def setUp(self):
        self.ada = person("Ada")
        self.list = ops.create_list(
            project=project(members=[self.ada]), title="Old", creator=self.ada
        )

    def test_trash(self):
        stale = fresh(self.list)
        Item.objects.filter(pk=self.list.pk).delete()
        with self.assertRaises(ops.Gone):
            ops.trash(stale, actor=self.ada)

    def test_restore(self):
        ops.trash(fresh(self.list), actor=self.ada)
        stale = fresh(self.list)
        Item.objects.filter(pk=self.list.pk).delete()
        with self.assertRaises(ops.Gone):
            ops.restore(stale, actor=self.ada)
