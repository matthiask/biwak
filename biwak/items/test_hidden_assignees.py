"""Clients losing sight of to-dos assigned to them, because the list is
hidden or the to-dos moved into an internal one, are unassigned from the
open ones, trashed ones too; completed to-dos keep them (decided
2026-11-29 by the user, verification round 5: "people losing sight are
unassigned from open to-dos they can't open any more", specs/access.md).
Through ``unassign()``: an event, nobody told. Showing the list again
doesn't bring them back."""

import json

from django.core import mail
from django.test import TestCase

from biwak import test_cli
from biwak.accounts.models import APIToken
from biwak.activity.models import Action, Event
from biwak.items import operations as ops
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership
from biwak.test_utils import external, person, project


class HiddenAssigneesTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.open = ops.create_todo(
            todolist=self.shared,
            title="Copy",
            creator=self.ada,
            assignees=[self.ada, self.cleo],
        )
        self.trashed = ops.create_todo(
            todolist=self.shared,
            title="Photos",
            creator=self.ada,
            assignees=[self.cleo],
        )
        ops.trash(self.trashed, actor=self.ada)
        self.done = ops.create_todo(
            todolist=self.shared,
            title="Logo",
            creator=self.ada,
            assignees=[self.cleo],
        )
        ops.complete(self.done, actor=self.ada)
        mail.outbox = []

    def assignees(self, item):
        return set(item.todo.assignees.all())

    def assertUnassigned(self):
        self.assertEqual(self.assignees(self.open), {self.ada})
        self.assertEqual(self.assignees(self.trashed), set())
        # Completed to-dos are history
        self.assertEqual(self.assignees(self.done), {self.cleo})
        events = Event.objects.filter(action=Action.UNASSIGNED)
        self.assertEqual({e.item_id for e in events}, {self.open.pk, self.trashed.pk})
        self.assertEqual({e.actor for e in events}, {self.ada})
        self.assertEqual(mail.outbox, [])

    def test_hiding_the_list(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.assertUnassigned()
        # Showing it again doesn't bring them back
        ops.set_visibility(self.shared, visible=True, actor=self.ada)
        self.assertEqual(self.assignees(self.open), {self.ada})

    def test_hiding_through_the_page(self):
        self.client.force_login(self.ada)
        response = self.client.post(f"/items/{self.shared.pk}/switch/", {"visible": ""})
        self.assertLess(response.status_code, 400)
        self.shared.refresh_from_db()
        self.assertFalse(self.shared.is_client_visible)
        self.assertUnassigned()

    def test_showing_keeps_them(self):
        ops.set_visibility(self.shared, visible=True, actor=self.ada)
        self.assertEqual(self.assignees(self.open), {self.ada, self.cleo})
        self.assertFalse(Event.objects.filter(action=Action.UNASSIGNED).exists())

    def test_moving_into_an_internal_list(self):
        ops.restore(self.trashed, actor=self.ada)
        ops.move_todos(
            [self.open, self.trashed, self.done],
            todolist=self.internal,
            actor=self.ada,
        )
        self.assertEqual(self.assignees(self.open), {self.ada})
        self.assertEqual(self.assignees(self.trashed), set())
        self.assertEqual(self.assignees(self.done), {self.cleo})

    def test_moving_within_the_list_keeps_them(self):
        ops.move_todos([self.open], todolist=self.shared, index=0, actor=self.ada)
        self.assertEqual(self.assignees(self.open), {self.ada, self.cleo})

    def test_moving_through_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            "/api/v1/todos/move/",
            {"ids": [self.open.pk], "list_id": self.internal.pk},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.assignees(self.open), {self.ada})

    def test_staff_keep_theirs(self):
        bob = person("Bob")
        ops.assign(self.open, [bob], actor=self.ada)
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.assertEqual(self.assignees(self.open), {self.ada, bob})

    def test_inactive_clients_too(self):
        """Judged as if active, as ``unassign_unseen()``: they wouldn't see
        it either once activated"""
        self.cleo.is_active = False
        self.cleo.save()
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.assertEqual(self.assignees(self.open), {self.ada})


class ReopenedTest(TestCase):
    """Reopening a to-do unassigns those who can't open it any more
    (decided 2026-12-02 by the user, the risks of verification rounds 12
    and 13): removed from the project, clients after its list went
    internal, as hiding and moving do for open to-dos. Through every entry
    point: the operation, the page, the API, the CLI (below), the
    importer (``biwak/importer/test_importer.py``)."""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.pia = external("Pia")
        self.project = project(members=[self.ada, self.cleo, self.pia])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.shared,
            title="Copy",
            creator=self.ada,
            assignees=[self.ada, self.cleo, self.pia],
        )
        ops.complete(self.todo, actor=self.ada)
        # Completed to-dos keep them, as everywhere
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        project_ops.remove_member(self.project, self.pia, actor=self.ada)
        self.assertEqual(
            set(self.todo.todo.assignees.all()), {self.ada, self.cleo, self.pia}
        )
        mail.outbox = []

    def assertUnassigned(self):
        self.todo.refresh_from_db()
        self.assertFalse(self.todo.todo.is_completed)
        self.assertEqual(set(self.todo.todo.assignees.all()), {self.ada})
        reopened, unassigned = Event.objects.filter(
            item=self.todo, action__in=[Action.REOPENED, Action.UNASSIGNED]
        ).order_by("pk")
        self.assertEqual(reopened.action, Action.REOPENED)
        self.assertEqual(unassigned.action, Action.UNASSIGNED)
        self.assertEqual(unassigned.actor, self.ada)
        self.assertEqual(
            sorted(unassigned.data["assignees"]), sorted([self.cleo.pk, self.pia.pk])
        )
        self.assertEqual(mail.outbox, [])

    def test_the_operation(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.reopen(self.todo, actor=self.ada)
        self.assertUnassigned()

    def test_the_page(self):
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f"/todos/{self.todo.pk}/toggle/", {"done": "0"})
        self.assertEqual(response.status_code, 302)
        self.assertUnassigned()

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/api/v1/todos/{self.todo.pk}/reopen/",
                headers={"authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([a["id"] for a in response.json()["assignees"]], [self.ada.pk])
        self.assertUnassigned()

    def test_those_who_see_it_keep_it(self):
        ops.set_visibility(self.shared, visible=True, actor=self.ada)
        project_ops.add_member(self.project, self.pia, actor=self.ada)
        ops.reopen(self.todo, actor=self.ada)
        self.assertEqual(
            set(self.todo.todo.assignees.all()), {self.ada, self.cleo, self.pia}
        )
        self.assertFalse(
            Event.objects.filter(item=self.todo, action=Action.UNASSIGNED).exists()
        )


class ReopenedCLITest(test_cli.CLITest):
    def test_reopen(self):
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=cleo)
        todo = ops.create_todo(
            todolist=self.list, title="Copy", creator=self.ada, assignees=[cleo]
        )
        ops.complete(todo, actor=self.ada)
        ops.set_visibility(self.list, visible=False, actor=self.ada)
        result = self.biwak("todos", "reopen", todo.pk, "--json")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(json.loads(result.stdout)["assignees"], [])
        self.assertFalse(todo.todo.assignees.exists())
