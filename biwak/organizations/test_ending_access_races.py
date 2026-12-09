"""Deactivating somebody, or resetting their sign-in, while they're at
work: what ending their access deletes (API tokens, authenticators,
calendar links, push devices, sessions) is locked before anything else,
so their own request finishes first (decided 2026-12-08 by the user,
verification round 20, specs/access.md)"""

import json
from types import SimpleNamespace
from unittest.mock import patch

from allauth.mfa.models import Authenticator
from allauth.usersessions.models import UserSession
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from biwak.accounts import operations as account_ops
from biwak.accounts.models import (
    APIToken,
    CalendarToken,
    PushSubscription,
    User,
    today,
)
from biwak.accounts.test_two_factor import RECENTLY, code_for
from biwak.activity.test_push import KEYS
from biwak.items import operations as ops
from biwak.items.models import Comment, Todo
from biwak.items.test_checked_under_locks import meanwhile
from biwak.items.test_lock_order import Race
from biwak.organizations import activation
from biwak.projects import locks
from biwak.projects.locks import LockOrderError
from biwak.projects.models import Project
from biwak.test_utils import person, project


ACTIVATE_APP = "/accounts/2fa/totp/activate/"
SIGNED_OUT = "You have been signed out meanwhile. Please sign in again."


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


class RequestWritingNothingTest(TransactionTestCase):
    """A token used today already isn't written (decided 2026-12-08 by the
    user, verification round 21), so its request doesn't wait for a
    deactivation at the token's row: it's refused once it gets the
    project lock the deactivation held (``locks.check_actor()``)"""

    def setUp(self):
        self.bea = person("Bea", is_admin=True)
        self.pia = person("Pia")
        self.website = project("Website", members=[self.bea, self.pia])
        todos = ops.create_list(
            project=self.website, title="Chores", creator=self.bea, visible=True
        )
        self.todo = ops.create_todo(todolist=todos, title="Water", creator=self.bea)
        self.path = f"/api/v1/todos/{self.todo.pk}/"

    def race(self, client, second, **kwargs):
        responses = []

        def request():
            responses.append(
                client.patch(
                    self.path,
                    {"notes": "Feed them"},
                    content_type="application/json",
                    **kwargs,
                )
            )

        race = Race(
            lambda: second(fresh(self.pia), actor=fresh(self.bea)),
            request,
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(Todo.objects.get(pk=self.todo.pk).notes, "")
        return responses[0]

    def token(self):
        _token, secret = APIToken.create_for(user=self.pia, title="CLI", access="write")
        APIToken.objects.filter(user=self.pia).update(last_used_on=today())
        return {"headers": {"authorization": f"Bearer {secret}"}}

    def test_deactivated(self):
        response = self.race(
            Client(),
            lambda user, actor: activation.deactivate([user], actor=actor),
            **self.token(),
        )
        self.assertEqual(response.status_code, 401)

    def test_a_session(self):
        client = Client()
        client.force_login(self.pia)
        response = self.race(
            client,
            lambda user, actor: activation.deactivate([user], actor=actor),
        )
        self.assertEqual(response.status_code, 401)


class JudgedAtPeoplesRowsTest(TransactionTestCase):
    """Found 2026-12-09, verification round 22: a request that waited for
    a deactivation at a person's row and takes no project lock wasn't
    judged again, it answered 200 with its token gone. Decided by the
    user: judged again at the operation's first lock of a person's or an
    organization's row too, as at the first project lock."""

    def setUp(self):
        self.bea = person("Bea", is_admin=True)
        self.quinn = person("Quinn", is_admin=True)
        self.pia = person("Pia", is_admin=True)
        Authenticator.objects.create(
            user=self.pia, type=Authenticator.Type.TOTP, data={"secret": "x"}
        )
        _token, secret = APIToken.create_for(
            user=self.quinn, title="CLI", access="write"
        )
        APIToken.objects.filter(user=self.quinn).update(last_used_on=today())
        self.headers = {"authorization": f"Bearer {secret}"}

    def race(self, method, path, data=None):
        responses = []
        race = Race(
            lambda: activation.deactivate([fresh(self.quinn)], actor=fresh(self.bea)),
            lambda: responses.append(
                getattr(Client(), method)(
                    path, data, content_type="application/json", headers=self.headers
                )
            ),
        )
        self.assertEqual(race.errors, {})
        return responses[0]

    def test_resetting_somebody(self):
        response = self.race("post", f"/api/v1/people/{self.pia.pk}/reset-sign-in/")
        self.assertEqual(response.status_code, 401)
        self.assertTrue(Authenticator.objects.filter(user=self.pia).exists())

    def test_deactivating_somebody(self):
        response = self.race("post", f"/api/v1/people/{self.pia.pk}/deactivate/")
        self.assertEqual(response.status_code, 401)
        self.assertTrue(fresh(self.pia).is_active)

    def test_their_own_settings(self):
        # Their own row, written
        response = self.race("put", "/api/v1/me/", {"theme": "light"})
        self.assertEqual(response.status_code, 401)
        self.assertNotEqual(fresh(self.quinn).theme, "light")


class ResettingEachOtherTest(TransactionTestCase):
    """Found 2026-12-09, verification round 22: two admins' first requests
    of the day resetting each other's sign-in. Each request's token row
    is written (``APIToken.objects.extend()``) before the reset locks the
    other's sign-in: a deadlock, a 500."""

    def test_no_deadlock(self):
        bea = person("Bea", is_admin=True)
        quinn = person("Quinn", is_admin=True)
        responses = {}

        def request(actor, other):
            _token, secret = APIToken.create_for(
                user=actor, title="CLI", access="write"
            )

            def send():
                responses[actor.pk] = Client().post(
                    f"/api/v1/people/{other.pk}/reset-sign-in/",
                    headers={"authorization": f"Bearer {secret}"},
                )

            return send

        race = Race(
            request(bea, quinn),
            request(quinn, bea),
            pause="biwak.projects.locks.lock_sign_in",
        )
        self.assertEqual(race.errors, {})
        # One reset, the other busy (try again): never both
        self.assertEqual(
            sorted(response.status_code for response in responses.values()),
            [200, 503],
        )
        self.assertEqual(APIToken.objects.count(), 1)


class SignedOutPageTest(TestCase):
    def test_deactivated_before_the_first_lock(self):
        """Deactivated after the request signed in, before its first
        project lock: refused there, a 403 naming them on a page (the API's
        is a 401, ``RequestWritingNothingTest``; verification round 21)"""
        bea = person("Bea", is_admin=True)
        pia = person("Pia")
        website = project("Website", members=[bea, pia])
        todos = ops.create_list(
            project=website, title="Chores", creator=bea, visible=True
        )
        todo = ops.create_todo(todolist=todos, title="Water", creator=bea)
        self.client.force_login(pia)
        with meanwhile(
            ops,
            "add_comment",
            lambda: User.objects.filter(pk=pia.pk).update(is_active=False),
        ):
            response = self.client.post(
                todo.get_absolute_url(), {"form": "comment", "content": "Done"}
            )
        self.assertContains(
            response, "Pia Example has been deactivated.", status_code=403
        )
        self.assertFalse(Comment.objects.exists())

    def test_deactivated_before_a_persons_row(self):
        """Resetting somebody takes no project lock: refused at the first
        lock of a person's row (verification round 22)"""
        bea = person("Bea", is_admin=True)
        quinn = person("Quinn", is_admin=True)
        pia = person("Pia")
        Authenticator.objects.create(
            user=pia, type=Authenticator.Type.TOTP, data={"secret": "x"}
        )
        self.client.force_login(quinn)
        with meanwhile(
            locks,
            "lock_sign_in",
            lambda: User.objects.filter(pk=quinn.pk).update(is_active=False),
        ):
            response = self.client.post(reverse("person_reset_sign_in", args=[pia.pk]))
        self.assertContains(
            response, "Quinn Example has been deactivated.", status_code=403
        )
        self.assertTrue(Authenticator.objects.filter(user=pia).exists())
        self.assertTrue(fresh(bea).is_active)

    def test_signed_out_after_the_change(self):
        """A request not refused keeps its answer when its session ends
        before the response: the ended session isn't saved again (decided
        2026-12-09 by the user, verification round 23: it was a 400 with
        the change kept)"""
        bea = person("Bea", is_admin=True)
        pia = person("Pia")
        website = project("Website", members=[bea, pia])
        todos = ops.create_list(
            project=website, title="Chores", creator=bea, visible=True
        )
        todo = ops.create_todo(todolist=todos, title="Water", creator=bea)
        self.client.force_login(pia)
        real = ops.add_comment

        def add_comment(*args, **kwargs):
            comment = real(*args, **kwargs)
            # Logged out elsewhere, as a reset or a deactivation ends it
            with locks.meanwhile():
                self.client.session.delete()
            return comment

        with patch.object(ops, "add_comment", add_comment):
            response = self.client.post(
                todo.get_absolute_url(), {"form": "comment", "content": "Done"}
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Comment.objects.exists())


class SignInRowsWhileEndingAccessTest(TransactionTestCase):
    """Found 2026-12-08, the risks of verification round 20: the other
    rows ending the access deletes, locked by a request that then needs
    the person's row"""

    def setUp(self):
        self.bea = person("Bea", is_admin=True)
        self.pia = person("Pia")
        self.cleo = person("Cleo", client=True)
        project("Website", members=[self.bea, self.pia, self.cleo])

    def test_a_new_calendar_link(self):
        # The old link deleted, the new one naming them, checked at the
        # commit
        CalendarToken.renew(self.pia)
        race = Race(
            lambda: CalendarToken.renew(fresh(self.pia)),
            lambda: activation.deactivate([fresh(self.pia)], actor=fresh(self.bea)),
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(CalendarToken.objects.exists())

    def test_a_device_changing_hands(self):
        # Somebody's browser subscribed for somebody else
        PushSubscription.objects.create(
            user=self.pia, endpoint="https://push.example.org/1", p256dh="k", auth="a"
        )
        data = {
            "endpoint": "https://push.example.org/1",
            "keys": {"p256dh": "k", "auth": "a"},
        }
        race = Race(
            lambda: account_ops.add_device(fresh(self.cleo), data),
            lambda: activation.deactivate(
                [fresh(self.pia), fresh(self.cleo)], actor=fresh(self.bea)
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(PushSubscription.objects.exists())

    def test_signing_in_with_an_authenticator(self):
        # Its use recorded, then the sign-in on their row
        Authenticator.objects.create(
            user=self.pia, type=Authenticator.Type.TOTP, data={"secret": "x"}
        )

        def used():
            Authenticator.objects.filter(user=self.pia).update(
                last_used_at=timezone.now()
            )

        def signed_in():
            User.objects.filter(pk=self.pia.pk).update(last_login=timezone.now())

        race = Race(
            used,
            lambda: activation.reset_sign_in(fresh(self.pia), actor=fresh(self.bea)),
            then=signed_in,
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(Authenticator.objects.filter(user=self.pia).exists())


class MadeWhileEndingAccessTest(TransactionTestCase):
    """Found 2026-12-08, verification round 21: a calendar link (API
    token, push device) made by the person's own request that waited for
    the deactivation survived its after-commit run and worked again once
    they came back. Decided by the user: refused under the person's row
    lock when they're inactive."""

    def setUp(self):
        self.bea = person("Bea", is_admin=True)
        self.pia = person("Pia")
        project("Website", members=[self.bea, self.pia])

    def deactivate(self):
        activation.deactivate([fresh(self.pia)], actor=fresh(self.bea))

    def assertRefused(self, race):
        self.assertEqual(set(race.errors), {"second"})
        self.assertIsInstance(race.errors["second"], PermissionDenied)
        self.assertFalse(fresh(self.pia).is_active)
        activation.activate([fresh(self.pia)], actor=fresh(self.bea))

    def test_a_calendar_link(self):
        CalendarToken.renew(self.pia)
        race = Race(self.deactivate, lambda: CalendarToken.renew(fresh(self.pia)))
        self.assertRefused(race)
        self.assertFalse(CalendarToken.objects.exists())

    def test_an_api_token(self):
        race = Race(
            self.deactivate,
            lambda: APIToken.create_for(
                user=fresh(self.pia), title="x", access="write"
            ),
        )
        self.assertRefused(race)
        self.assertFalse(APIToken.objects.exists())

    def test_a_push_device(self):
        data = {
            "endpoint": "https://push.example.org/1",
            "keys": {"p256dh": "k", "auth": "a"},
        }
        race = Race(
            self.deactivate, lambda: account_ops.add_device(fresh(self.pia), data)
        )
        self.assertRefused(race)
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_page_request(self):
        """The 403 page, not Django's 400 for saving the session the
        deactivation ended (found 2026-12-09, verification round 23)"""
        client, responses = Client(), []
        client.force_login(self.pia)
        UserSession.objects.create(
            user=self.pia,
            session_key=client.session.session_key,
            ip="127.0.0.1",
            user_agent="Firefox",
        )
        race = Race(
            self.deactivate,
            lambda: responses.append(
                client.post(reverse("api_tokens"), {"title": "CLI", "access": "write"})
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertContains(
            responses[0], "Pia Example has been deactivated.", status_code=403
        )
        self.assertFalse(APIToken.objects.exists())


@override_settings(**KEYS)
class MadeWhileResettingTest(TransactionTestCase):
    """Found 2026-12-09, verification round 22: an API token, calendar
    link or push device made by the person's own request that waited for
    a reset of their sign-in survived it (the person stays active, the
    after-commit run ends sessions only). Decided by the user: a request
    whose session or token the reset ended is refused once it has the
    person's lock."""

    def setUp(self):
        self.bea = person("Bea", is_admin=True)
        self.pia = person("Pia")
        project("Website", members=[self.bea, self.pia])
        Authenticator.objects.create(
            user=self.pia, type=Authenticator.Type.TOTP, data={"secret": "x"}
        )

    def signed_in(self):
        client = Client()
        client.force_login(self.pia)
        # As allauth records it
        UserSession.objects.create(
            user=self.pia,
            session_key=client.session.session_key,
            ip="127.0.0.1",
            user_agent="Firefox",
        )
        return client

    def race(self, path, data, *, client=None, **kwargs):
        client, responses = client or self.signed_in(), []
        race = Race(
            lambda: activation.reset_sign_in(fresh(self.pia), actor=fresh(self.bea)),
            lambda: responses.append(client.post(path, data, **kwargs)),
        )
        self.assertEqual(race.errors, {})
        # Refused (``SignedOut``): the page saying so, not Django's 400 for
        # saving the ended session (``SessionInterrupted``; found
        # 2026-12-09, verification round 23, decided by the user)
        self.assertContains(responses[0], SIGNED_OUT, status_code=403)
        self.assertContains(responses[0], "data-refusal", status_code=403)
        self.assertFalse(Authenticator.objects.exists())
        # Signed out: the next request signs in again
        self.assertEqual(client.get(reverse("settings")).status_code, 302)

    def test_an_api_token(self):
        self.race(reverse("api_tokens"), {"title": "Other", "access": "write"})
        self.assertFalse(APIToken.objects.exists())

    def test_in_a_modal(self):
        """htmx shows the page's message, as for the other refusals"""
        self.race(
            reverse("api_tokens"),
            {"title": "Other", "access": "write"},
            headers={"HX-Request": "true", "HX-Modal": "true"},
        )
        self.assertFalse(APIToken.objects.exists())

    def test_a_calendar_link(self):
        self.race(reverse("calendar_link"), {})
        self.assertFalse(CalendarToken.objects.exists())

    def test_a_push_device(self):
        self.race(
            reverse("push_subscription"),
            json.dumps({
                "endpoint": "https://push.example.org/1",
                "keys": {"p256dh": "k", "auth": "a"},
            }),
            content_type="application/json",
        )
        self.assertFalse(PushSubscription.objects.exists())

    def test_an_authenticator_app(self):
        """Found 2026-12-09, verification round 23: allauth inserts it
        without locking anything, its key waits for the reset only at the
        commit. Decided by the user: refused too."""
        Authenticator.objects.filter(user=self.pia).delete()
        Authenticator.objects.create(
            user=self.pia, type=Authenticator.Type.WEBAUTHN, data={"name": "Old"}
        )
        client = self.signed_in()
        with patch(RECENTLY, return_value=True):
            secret = client.get(ACTIVATE_APP).context["secret"]
            self.race(ACTIVATE_APP, {"code": code_for(secret)}, client=client)

    def test_a_passkey(self):
        """The same, once the passkey offer is done (adding the first one
        writes their row, where they're judged)"""
        User.objects.filter(pk=self.pia.pk).update(passkey_offer_done=True)
        binding = SimpleNamespace(is_user_verified=lambda: True)
        with (
            patch(RECENTLY, return_value=True),
            patch("allauth.mfa.webauthn.internal.auth.parse_registration_response"),
            patch(
                "allauth.mfa.webauthn.internal.auth.complete_registration",
                return_value=binding,
            ),
        ):
            self.race(
                "/accounts/2fa/webauthn/add/",
                {"name": "Key", "credential": '{"id": "x"}'},
            )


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
