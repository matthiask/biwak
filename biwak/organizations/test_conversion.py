"""Changing an external organization into a client one while staff belong
to it (decided 2026-11-30 by the user, specs/organizations.md): asked
first, naming them and what they lose, then they all become clients
(active or not), as the Django admin makes staff clients
(``org_ops.made_client()``); a confirmation of other people is stale.
Client into external stays refused."""

import json

from django.core.exceptions import ValidationError
from django.test import TestCase

from biwak import test_cli
from biwak.accounts.models import APIToken
from biwak.activity.models import Subscription
from biwak.activity.operations import subscribe
from biwak.items import operations as ops
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Kind
from biwak.teams.models import Team, TeamMember
from biwak.test_utils import MODAL, external, organization, person, project


class ConversionTestCase(TestCase):
    def setUp(self):
        self.own = organization("Example Team", is_own=True)
        self.ada = person("Ada")  # own staff
        self.root = person("Root", is_admin=True)
        self.agency = organization("Example Agency", kind="external")
        self.pia = external("Pia", organization_name="Example Agency")
        # Left: inactive, converted too
        self.lia = external("Lia", organization_name="Example Agency", is_active=False)
        self.website = project("Website", members=[self.ada, self.pia, self.lia])
        self.internal = ops.create_list(
            project=self.website, title="Budget", creator=self.ada
        )
        self.secret = ops.create_todo(
            todolist=self.internal,
            title="Giraffe pricing",
            creator=self.ada,
            assignees=[self.pia],
        )
        self.shared = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        self.open = ops.create_todo(
            todolist=self.shared,
            title="Zebra copy",
            creator=self.ada,
            assignees=[self.pia],
        )
        subscribe(self.pia, self.secret)
        team = Team.objects.create(name="Designers")
        TeamMember.objects.create(team=team, user=self.pia)


class OperationTest(ConversionTestCase):
    def test_asks_then_makes_them_all_clients(self):
        plan = org_ops.conversion(self.agency, Kind.CLIENT)
        self.assertEqual(plan.people, [self.lia, self.pia])
        self.assertEqual(
            plan.question(),
            "Lia Example and Pia Example are staff, and a client organization"
            " has only clients. Changing the kind makes them clients: they no"
            " longer see the internal items of their projects, lose their"
            " assignments and subscriptions there and leave their teams.",
        )
        with self.assertRaisesMessage(ValidationError, "Changing the kind"):
            org_ops.update_organization(self.agency, kind="client", actor=self.ada)
        self.pia.refresh_from_db()
        self.assertFalse(self.pia.is_client)

        org_ops.update_organization(
            self.agency, kind="client", actor=self.ada, confirm=plan.key()
        )
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.CLIENT)
        for user in [self.pia, self.lia]:
            user.refresh_from_db()
            self.assertTrue(user.is_client)
            # Their period as staff ended (``made_client()``)
            self.assertIsNotNone(user.staff_periods[-1][1])
        self.assertFalse(self.lia.is_active)
        # What a client can't see goes; what they see stays
        self.assertFalse(self.secret.todo.assignees.filter(pk=self.pia.pk).exists())
        self.assertTrue(self.open.todo.assignees.filter(pk=self.pia.pk).exists())
        self.assertFalse(
            Subscription.objects.filter(user=self.pia, item=self.secret).exists()
        )
        self.assertFalse(TeamMember.objects.filter(user=self.pia).exists())

    def test_a_stale_confirmation(self):
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        external("Finn", organization_name="Example Agency")
        with self.assertRaisesMessage(
            ValidationError, "The people of Example Agency changed meanwhile"
        ):
            org_ops.update_organization(
                self.agency, kind="client", actor=self.ada, confirm=key
            )
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.EXTERNAL)

    def test_client_into_external_stays_refused(self):
        clients = organization("Example Ltd")
        person("Cleo", client=True, organization=clients)
        self.assertIsNone(org_ops.conversion(clients, Kind.EXTERNAL))
        with self.assertRaisesMessage(ValidationError, "move them first"):
            org_ops.update_organization(
                clients, kind="external", actor=self.ada, confirm="anything"
            )

    def test_never_an_admin(self):
        # Admins are always own staff; one left from before isn't made a
        # client (``User.clean()``)
        self.pia.is_admin = True
        self.pia.save()
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        with self.assertRaisesMessage(ValidationError, "make Pia Example no admin"):
            org_ops.update_organization(
                self.agency, kind="client", actor=self.root, confirm=key
            )

    def test_an_admin_is_refused_before_asking(self):
        """Refused before the question, as ``check_kind()`` refuses
        (verification round 12: only after the destructive confirmation)"""
        self.pia.is_admin = True
        self.pia.save()
        with self.assertRaisesMessage(ValidationError, "make Pia Example no admin"):
            org_ops.update_organization(self.agency, kind="client", actor=self.root)

    def test_only_staff(self):
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        with self.assertRaises(PermissionError):
            org_ops.update_organization(
                self.agency, kind="client", actor=self.pia, confirm=key
            )


class AssignedElsewhereTest(ConversionTestCase):
    def test_in_a_project_they_arent_a_member_of(self):
        """Unassigned from an open to-do in a limited project they aren't a
        member of, its project's lock taken with the others at the start
        (``locks.lock_access()``; found 2026-12-02, the risks of
        verification rounds 12 and 13: taken after the rows' locks, a
        ``LockOrderError``)"""
        from biwak.activity.models import Action, Event

        other = project("Intranet", members=[self.ada], all_access=False)
        todos = ops.create_list(project=other, title="Ops", creator=self.ada)
        todo = ops.create_todo(todolist=todos, title="Lion feed", creator=self.ada)
        todo.todo.assignees.add(self.pia)
        plan = org_ops.conversion(self.agency, Kind.CLIENT)
        org_ops.update_organization(
            self.agency, kind="client", actor=self.ada, confirm=plan.key()
        )
        self.assertFalse(todo.todo.assignees.exists())
        self.assertTrue(
            Event.objects.filter(
                item=todo, action=Action.UNASSIGNED, data__assignees=[self.pia.pk]
            ).exists()
        )


class VisibilityTest(ConversionTestCase):
    """A converted person no longer sees internal items: the pages, the
    feed, search and the API"""

    def setUp(self):
        super().setUp()
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        org_ops.update_organization(
            self.agency, kind="client", actor=self.root, confirm=key
        )
        self.pia.refresh_from_db()

    def test_pages_feed_and_search(self):
        self.client.force_login(self.pia)
        self.assertEqual(
            self.client.get(self.secret.get_absolute_url()).status_code, 404
        )
        self.assertEqual(self.client.get(self.open.get_absolute_url()).status_code, 200)
        response = self.client.get("/feed/")
        self.assertNotContains(response, "Giraffe pricing")
        self.assertContains(response, "Zebra copy")
        response = self.client.get("/search/?q=Giraffe")
        self.assertNotContains(response, self.secret.get_absolute_url())
        response = self.client.get("/search/?q=Zebra")
        self.assertContains(response, self.open.get_absolute_url())

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.pia, title="T", access="read")
        headers = {"authorization": f"Bearer {secret}"}
        response = self.client.get(f"/api/v1/todos/{self.secret.pk}/", headers=headers)
        self.assertEqual(response.status_code, 404)
        response = self.client.get(f"/api/v1/todos/{self.open.pk}/", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["visible_to_clients"])


class PagesTest(ConversionTestCase):
    def post(self, **data):
        return self.client.post(
            f"/organizations/{self.agency.pk}/edit/",
            {"name": "Example Agency", "kind": "client", "domains": "", **data},
            headers=MODAL,
        )

    def test_the_confirmation(self):
        self.client.force_login(self.ada)
        response = self.post()
        self.assertContains(response, "data-conversion")
        self.assertContains(
            response, "Lia Example and Pia Example are staff, and a client"
        )
        self.assertContains(response, "btn-destructive")
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.EXTERNAL)
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        self.assertContains(response, f'value="{key}"')
        response = self.post(confirmed=key)
        self.assertEqual(
            response.headers["HX-Redirect"], self.agency.get_absolute_url()
        )
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.CLIENT)
        self.pia.refresh_from_db()
        self.assertTrue(self.pia.is_client)

    def test_a_stale_key_asks_again(self):
        self.client.force_login(self.ada)
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        external("Finn", organization_name="Example Agency")
        response = self.post(confirmed=key)
        self.assertContains(response, "The people of Example Agency changed meanwhile")
        self.assertContains(response, "Finn Example, Lia Example and Pia Example")
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.EXTERNAL)
        new = org_ops.conversion(self.agency, Kind.CLIENT).key()
        self.assertContains(response, f'value="{new}"')
        self.post(confirmed=new)
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.CLIENT)

    def test_an_admin_is_refused_before_asking(self):
        """Refused at once on the kind, not under "Domains" after the
        destructive question (verification round 12)"""
        self.pia.is_admin = True
        self.pia.save()
        self.client.force_login(self.root)
        response = self.post()
        self.assertNotContains(response, "data-conversion")
        self.assertNotContains(response, "btn-destructive")
        form = response.context["form"]
        self.assertIn("make Pia Example no admin", str(form.errors["kind"]))
        self.assertNotIn("domains", form.errors)
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.EXTERNAL)

    def test_the_page_without_javascript(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/organizations/{self.agency.pk}/edit/",
            {"name": "Example Agency", "kind": "client", "domains": ""},
        )
        self.assertContains(response, "Changing the kind makes them clients")
        self.assertContains(response, "<h1")


class APITest(ConversionTestCase):
    def patch(self, data):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        return self.client.patch(
            f"/api/v1/organizations/{self.agency.pk}/",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_confirm_with_the_key(self):
        response = self.patch({"kind": "client"})
        self.assertEqual(response.status_code, 400)
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        self.assertIn(
            "Lia Example and Pia Example are staff", response.json()["detail"]
        )
        self.assertEqual(
            response.json()["send"][0]["field"], "confirm", response.json()
        )
        self.assertEqual(response.json()["send"][0]["value"], key)
        # Stale: a key of other people
        response = self.patch({"kind": "client", "confirm": "0" * 16})
        self.assertEqual(response.status_code, 400)
        self.assertIn("changed meanwhile", response.json()["detail"])
        response = self.patch({"kind": "client", "confirm": key})
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(response.json()["kind"], "client")
        self.assertTrue(all(p["is_client"] for p in response.json()["people"]))

    def test_an_admin_is_refused_before_asking(self):
        self.pia.is_admin = True
        self.pia.save()
        response = self.patch({"kind": "client"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("make Pia Example no admin", response.json()["detail"])
        self.assertNotIn("send", response.json())


class CLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.agency = organization("Example Agency", kind="external")
        self.pia = external("Pia", organization_name="Example Agency")

    def test_update_kind_with_confirm(self):
        result = self.biwak("orgs", "update", self.agency.pk, "--kind", "client")
        self.assertEqual(result.exit_code, 1)
        key = org_ops.conversion(self.agency, Kind.CLIENT).key()
        self.assertIn("Pia Example is staff", result.output)
        self.assertIn(f"--confirm {key}", result.output)
        result = self.biwak(
            "orgs",
            "update",
            self.agency.pk,
            "--kind",
            "client",
            "--confirm",
            key,
            "--json",
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(json.loads(result.stdout)["kind"], "client")
        self.pia.refresh_from_db()
        self.assertTrue(self.pia.is_client)
