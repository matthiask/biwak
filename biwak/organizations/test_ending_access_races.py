"""Deactivating somebody, or resetting their sign-in, while they're at
work: what ending their access deletes (API tokens, authenticators,
calendar links, push devices, sessions) is locked before anything else,
so their own request finishes first (decided 2026-12-08 by the user,
verification round 20, specs/access.md)"""

from django.db import transaction
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from biwak.accounts.models import APIToken, User
from biwak.items import operations as ops
from biwak.items.models import Todo
from biwak.items.test_lock_order import Race
from biwak.organizations import activation
from biwak.projects import locks
from biwak.projects.locks import LockOrderError
from biwak.projects.models import Project
from biwak.test_utils import person, project


def fresh(user):
    return User.objects.get(pk=user.pk)


class ApiRequestWhileEndingAccessTest(TransactionTestCase):
    """Found 2026-12-08, verification round 20: the request updates its
    token's row first, the deactivation deleted the tokens holding the
    project locks and the person's row, the request waited for one of
    them: a deadlock, a 500"""

    def setUp(self):
        self.bea = person("Bea", is_admin=True)
        self.pia = person("Pia")
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.bea, self.pia, self.cleo])

    def call(self, user, method, path, data):
        _token, secret = APIToken.create_for(user=user, title="CLI", access="write")
        client, responses = Client(), []

        def request():
            responses.append(
                getattr(client, method)(
                    path,
                    data,
                    content_type="application/json",
                    headers={"authorization": f"Bearer {secret}"},
                )
            )

        return request, responses

    def assertFinishedFirst(self, race, responses, status=200):
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, status, responses[0].content)
        self.assertFalse(fresh(self.pia).is_active and fresh(self.cleo).is_active)

    def test_creating_a_project(self):
        # Its membership names the person, checked at the commit
        request, responses = self.call(
            self.pia, "post", "/api/v1/projects/", {"name": "Camp"}
        )
        race = Race(
            request,
            lambda: activation.deactivate([fresh(self.pia)], actor=fresh(self.bea)),
            pause="biwak.projects.locks.lock_created",
        )
        self.assertFinishedFirst(race, responses, status=201)
        self.assertTrue(Project.objects.filter(name="Camp").exists())
        self.assertFalse(APIToken.objects.exists())

    def test_editing_a_todo(self):
        todos = ops.create_list(
            project=self.website, title="Chores", creator=self.bea, visible=True
        )
        todo = ops.create_todo(todolist=todos, title="Water", creator=self.cleo)
        request, responses = self.call(
            self.cleo, "patch", f"/api/v1/todos/{todo.pk}/", {"notes": "Feed them"}
        )
        race = Race(
            request,
            lambda: activation.deactivate([fresh(self.cleo)], actor=fresh(self.bea)),
            pause="biwak.projects.locks._take",
        )
        self.assertFinishedFirst(race, responses)
        self.assertEqual(Todo.objects.get(pk=todo.pk).notes, "Feed them")

    def test_preferences(self):
        # Their own row after the token's
        request, responses = self.call(
            self.pia, "put", "/api/v1/me/", {"theme": "light"}
        )
        race = Race(
            request,
            lambda: activation.deactivate([fresh(self.pia)], actor=fresh(self.bea)),
            pause="biwak.accounts.operations.set_preferences",
        )
        self.assertFinishedFirst(race, responses)

    def test_away(self):
        request, responses = self.call(
            self.pia,
            "put",
            "/api/v1/me/away/",
            {"until": timezone.localdate().isoformat()},
        )
        race = Race(
            request,
            lambda: activation.deactivate([fresh(self.pia)], actor=fresh(self.bea)),
            pause="biwak.accounts.operations.set_away",
        )
        self.assertFinishedFirst(race, responses)

    def test_resetting_the_sign_in(self):
        request, responses = self.call(
            self.pia, "put", "/api/v1/me/", {"theme": "light"}
        )
        race = Race(
            request,
            lambda: activation.reset_sign_in(fresh(self.pia), actor=fresh(self.bea)),
            pause="biwak.accounts.operations.set_preferences",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 200)
        self.assertFalse(APIToken.objects.exists())

    def test_the_request_after_it_is_refused(self):
        # Waiting for the deactivation, it finds its token gone
        request, responses = self.call(
            self.pia, "post", "/api/v1/projects/", {"name": "Camp"}
        )
        race = Race(
            lambda: activation.deactivate([fresh(self.pia)], actor=fresh(self.bea)),
            request,
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 401)
        self.assertFalse(Project.objects.filter(name="Camp").exists())


class SignInLockOrderTest(TestCase):
    def setUp(self):
        self.pia = person("Pia")
        self.website = project("Website", members=[self.pia])

    def test_first_in_the_operation(self):
        with (
            self.assertRaisesMessage(LockOrderError, "after a project lock"),
            transaction.atomic(),
        ):
            locks.lock_projects(self.website)
            locks.lock_sign_in([self.pia])

    def test_taken_once(self):
        # Deactivating after the admin's save or a withdrawal took it
        with transaction.atomic():
            locks.lock_sign_in([self.pia])
            locks.lock_projects(self.website)
            with self.assertNumQueries(0):
                locks.lock_sign_in([self.pia.pk])
