"""Single sign-on made required, or a person moved into an organization
requiring it, while they're at work: what ``sso.enforce_required()``
deletes and cuts (authenticators, API tokens, calendar links, sessions)
is locked before anything else, as deactivating does, so their own
request finishes first (found 2026-12-08, verification round 21; decided
by the user, specs/access.md)"""

from allauth.mfa.models import Authenticator
from django.db import transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from biwak.accounts import sso
from biwak.accounts.models import APIToken, User
from biwak.items import operations as ops
from biwak.items.models import Todo
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Kind, Organization
from biwak.projects import locks
from biwak.projects.locks import Busy, LockOrderError
from biwak.test_utils import SSO_PROVIDERS, organization, person, project


def fresh(user):
    return User.objects.get(pk=user.pk)


def api_call(user, method, path, data):
    """A request with a new token of ``user`` and the list its response
    goes into"""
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


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class ApiRequestWhileSsoRequiredTest(TransactionTestCase):
    """The request updates its token's row first; ``enforce_required()``
    cut the tokens holding the project locks and the person's row, the
    request waited for one of them: a deadlock, a 500"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.acme = organization("Acme", kind=Kind.CLIENT, domains=["acme.example"])
        self.group = organization(
            "Acme Group",
            kind=Kind.CLIENT,
            domains=["acme-group.example"],
            signin="sso_required",
            idp="google",
        )
        self.cleo = person("Cleo", client=True, organization=self.acme)
        self.website = project("Website", members=[self.root, self.cleo])
        todos = ops.create_list(
            project=self.website, title="Chores", creator=self.root, visible=True
        )
        self.todo = ops.create_todo(todolist=todos, title="Water", creator=self.cleo)
        self.request, self.responses = api_call(
            self.cleo, "patch", f"/api/v1/todos/{self.todo.pk}/", {"notes": "Feed"}
        )

    def assertFinishedFirst(self, race):
        self.assertEqual(race.errors, {})
        self.assertEqual(self.responses[0].status_code, 200, self.responses[0].content)
        self.assertEqual(Todo.objects.get(pk=self.todo.pk).notes, "Feed")
        for token in APIToken.objects.filter(user=self.cleo):
            limit = sso.token_expiry(fresh(self.cleo), created_at=token.created_at)
            self.assertLessEqual(token.expires_on, limit)

    def test_merged_into_one(self):
        race = Race(
            self.request,
            lambda: org_ops.merge(
                self.acme, self.group, actor=fresh(self.root), confirmed=True
            ),
            pause="biwak.projects.locks._take",
        )
        self.assertFinishedFirst(race)

    def test_moved_into_one(self):
        race = Race(
            self.request,
            lambda: org_ops.set_organization(
                fresh(self.cleo), self.group, actor=fresh(self.root)
            ),
            pause="biwak.projects.locks._take",
        )
        self.assertFinishedFirst(race)

    def test_requiring_it(self):
        race = Race(
            self.request,
            lambda: org_ops.set_signin(
                self.acme, signin="sso_required", idp="google", actor=fresh(self.root)
            ),
            pause="biwak.projects.locks._take",
        )
        self.assertFinishedFirst(race)

    def test_changing_its_domains(self):
        org_ops.set_signin(
            self.acme, signin="sso_required", idp="google", actor=self.root
        )
        self.request, self.responses = api_call(
            fresh(self.cleo),
            "patch",
            f"/api/v1/todos/{self.todo.pk}/",
            {"notes": "Feed"},
        )
        race = Race(
            self.request,
            lambda: org_ops.update_organization(
                Organization.objects.get(pk=self.acme.pk),
                domains=["acme.example", "acme.test"],
                actor=fresh(self.root),
            ),
            pause="biwak.projects.locks._take",
        )
        self.assertFinishedFirst(race)

    def test_a_token_written_after_the_move(self):
        # It waited for the token's row the move cut: cut again, not 30
        # days from the organization it read (the risks of verification
        # round 21)
        race = Race(
            lambda: org_ops.set_organization(
                fresh(self.cleo), self.group, actor=fresh(self.root)
            ),
            self.request,
        )
        self.assertFinishedFirst(race)

    def test_the_own_one_renamed_while_requiring_it(self):
        # The request locks the organization's row, which requiring it
        # locks after its people's tokens
        own = organization("Example", is_own=True, domains=["example.org"])
        ada = person("Ada", is_admin=True)
        request, responses = api_call(
            ada, "patch", f"/api/v1/organizations/{own.pk}/", {"name": "Renamed"}
        )
        race = Race(
            request,
            lambda: org_ops.set_signin(
                own, signin="sso_required", idp="google", actor=fresh(self.root)
            ),
            pause="biwak.organizations.operations.read_again",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 200, responses[0].content)


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class AuthenticatorWhileMovedTest(TransactionTestCase):
    def test_signing_in_while_moved_into_one(self):
        # Its use recorded, then the sign-in on their row
        root = person("Root", is_admin=True)
        acme = organization("Acme", kind=Kind.CLIENT, domains=["acme.example"])
        group = organization(
            "Acme Group",
            kind=Kind.CLIENT,
            domains=["acme-group.example"],
            signin="sso_required",
            idp="google",
        )
        cleo = person("Cleo", client=True, organization=acme)
        project("Website", members=[root, cleo])
        Authenticator.objects.create(
            user=cleo, type=Authenticator.Type.TOTP, data={"secret": "x"}
        )

        def used():
            Authenticator.objects.filter(user=cleo).update(last_used_at=timezone.now())

        def signed_in():
            User.objects.filter(pk=cleo.pk).update(last_login=timezone.now())

        race = Race(
            used,
            lambda: org_ops.set_organization(fresh(cleo), group, actor=fresh(root)),
            then=signed_in,
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(Authenticator.objects.filter(user=cleo).exists())


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class EnforcingLockOrderTest(TestCase):
    def test_without_their_sign_in_locked(self):
        # Every way there locks it first; one that doesn't fails in tests
        group = organization(
            "Acme Group",
            kind=Kind.CLIENT,
            domains=["acme-group.example"],
            signin="sso_required",
            idp="google",
        )
        cleo = person("Cleo", client=True, organization=group)
        with (
            self.assertRaisesMessage(LockOrderError, "single sign-on"),
            transaction.atomic(),
        ):
            sso.enforce_required([cleo])

    def test_required_after_reading_it(self):
        """The organization read before the locks didn't require single
        sign-on (or the person wasn't in it): required under its row's lock,
        "try again", which then locks their sign-in first"""
        group = organization(
            "Acme Group",
            kind=Kind.CLIENT,
            domains=["acme-group.example"],
            signin="sso_required",
            idp="google",
        )
        cleo = person("Cleo", client=True, organization=group)
        with transaction.atomic():
            with self.assertRaises(Busy):
                org_ops.check_sign_in_locked(group, [cleo])
            locks.lock_sign_in([cleo])
            org_ops.check_sign_in_locked(group, [cleo.pk])
            org_ops.check_sign_in_locked(None, [cleo])

    def test_moved_in_the_django_admin(self):
        # Locked before the person's projects and row
        root = person("Root", is_admin=True)
        acme = organization("Acme", kind=Kind.CLIENT, domains=["acme.example"])
        group = organization(
            "Acme Group",
            kind=Kind.CLIENT,
            domains=["acme-group.example"],
            signin="sso_required",
            idp="google",
        )
        cleo = person("Cleo", client=True, organization=acme)
        project("Website", members=[root, cleo])
        Authenticator.objects.create(
            user=cleo, type=Authenticator.Type.TOTP, data={"secret": "x"}
        )
        self.client.force_login(root)
        data = {
            "email": cleo.email,
            "full_name": cleo.full_name,
            "short_name": "",
            "language": "",
            "organization": group.pk,
            "is_client": "on",
            "is_active": "on",
            "is_admin": "",
            "mail_undeliverable_at_0": "",
            "mail_undeliverable_at_1": "",
        }
        response = self.client.post(f"/admin/accounts/user/{cleo.pk}/change/", data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(fresh(cleo).organization, group)
        self.assertFalse(Authenticator.objects.filter(user=cleo).exists())
