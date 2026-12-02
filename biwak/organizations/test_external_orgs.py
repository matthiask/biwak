"""Admins manage the own team, staff externals, clients and their
organizations (decided 2026-12-02 by the user, verification round 12,
specs/organizations.md; until then admins managed externals too): who
belongs to the own organization and moving own staff and admins are for
admins; external and client organizations, their people and merging
them are all own staff's. Through the operations, the pages, the
invitations, the API and the CLI."""

import json

from django.db import transaction
from django.test import TestCase

from biwak import test_cli
from biwak.accounts.models import APIToken, User
from biwak.activity.models import Action, Event
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.palette.test_actions import palette_data
from biwak.projects import operations as project_ops
from biwak.test_utils import external, invite_data, organization, person, project


class ExternalOrgsTestCase(TestCase):
    def setUp(self):
        self.own = organization("Example Team", is_own=True)
        self.ada = person("Ada")  # own staff, no admin
        self.root = person("Root", is_admin=True)
        self.agency = organization(
            "Example Agency", kind="external", domains=["agency.example"]
        )
        self.pia = external("Pia", organization_name="Example Agency")
        self.clients = organization("Example Ltd", domains=["clients.example"])
        self.cleo = person("Cleo", client=True, organization=self.clients)
        self.others = organization("Other Ltd")
        self.partners = organization("Other Agency", kind="external")
        self.project = project("Camp", members=[self.ada])


class OperationsTest(ExternalOrgsTestCase):
    def test_external_organization(self):
        self.assertTrue(self.agency.is_external)
        self.assertFalse(self.clients.is_external)
        self.assertFalse(self.own.is_external)
        self.assertEqual(
            set(Organization.objects.external()), {self.agency, self.partners}
        )

    def test_staff_change_external_and_client_organizations(self):
        bob = person("Bob")  # own staff
        finn = person("Finn", organization=None)  # an external
        refused = [
            # The own team stays with admins
            lambda actor: org_ops.set_organization(bob, self.agency, actor=actor),
            lambda actor: org_ops.set_organization(bob, None, actor=actor),
            lambda actor: org_ops.set_organization(self.pia, self.own, actor=actor),
            lambda actor: org_ops.set_organization(finn, self.own, actor=actor),
            lambda actor: org_ops.set_organization(self.root, None, actor=actor),
            lambda actor: org_ops.merge(self.agency, self.own, actor=actor),
        ]
        for change in refused:
            with self.assertRaises(PermissionError), transaction.atomic():
                change(self.ada)
        # Externals between external organizations or none: staff
        org_ops.set_organization(self.pia, self.partners, actor=self.ada)
        org_ops.set_organization(self.pia, None, actor=self.ada)
        org_ops.set_organization(finn, self.agency, actor=self.ada)
        org_ops.merge(self.agency, self.partners, actor=self.ada)
        finn.refresh_from_db()
        self.assertEqual(finn.organization, self.partners)
        # Renaming stays everybody's, and the domains of an external
        # organization no longer make anybody external (decided 2026-11-28)
        org_ops.update_organization(
            self.partners, name="Other Agency AG", actor=self.ada
        )
        org_ops.update_organization(
            self.partners, domains=["agency.example", "more.example"], actor=self.ada
        )
        # Clients between client organizations: staff
        org_ops.set_organization(self.cleo, self.others, actor=self.ada)
        org_ops.set_organization(self.cleo, None, actor=self.ada)
        org_ops.update_organization(
            self.clients, domains=["clients.example", "x.example"], actor=self.ada
        )
        org_ops.merge(self.clients, self.others, actor=self.ada)

    def test_admins_change_everything(self):
        org_ops.update_organization(
            self.agency, domains=["agency.example", "more.example"], actor=self.root
        )
        org_ops.set_organization(self.pia, self.partners, actor=self.root)
        org_ops.merge(self.agency, self.partners, actor=self.root)
        self.assertFalse(Organization.objects.filter(pk=self.agency.pk).exists())

    def test_inviting(self):
        def invite(email, actor, organization=None, *, is_client=True):
            return project_ops.invite_people(
                [self.project],
                [
                    {
                        "email": email,
                        "full_name": "",
                        "organization": organization,
                        "is_client": is_client,
                    }
                ],
                actor=actor,
            )

        with self.assertRaisesMessage(
            project_ops.InvitationErrors,
            "dora@example.org is a client and Example Agency an external"
            " organization, which has only staff.",
        ):
            invite("dora@example.org", self.ada, self.agency)
        with self.assertRaisesMessage(
            project_ops.InvitationErrors, "Only admins add people to your own"
        ):
            invite("dora@example.org", self.ada, self.own)
        # A client doesn't fit the domain's external organization
        invite("dan@agency.example", self.ada)
        self.assertIsNone(User.objects.get(email="dan@agency.example").organization)
        invite("eve@clients.example", self.ada)
        self.assertEqual(
            User.objects.get(email="eve@clients.example").organization, self.clients
        )
        # Nor where they don't fit
        invite("fay@agency.example", self.root)
        self.assertIsNone(User.objects.get(email="fay@agency.example").organization)
        invite("gus@agency.example", self.root, is_client=False)
        self.assertEqual(
            User.objects.get(email="gus@agency.example").organization, self.agency
        )
        invite("hal@example.org", self.root, self.agency, is_client=False)
        with self.assertRaisesMessage(
            project_ops.InvitationErrors, "which has only clients"
        ):
            invite("ian@example.org", self.root, self.clients, is_client=False)


class PagesTest(ExternalOrgsTestCase):
    def test_moving_people(self):
        self.client.force_login(self.ada)
        url = f"/people/{self.cleo.pk}/organization/"
        response = self.client.post(url, {"organization": "Example Agency"})
        self.assertContains(response, "an external organization, which has only staff")
        self.client.post(url, {"organization": "Other Ltd"})
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.organization, self.others)
        # Externals: staff too, but not into the own organization
        response = self.client.post(
            f"/people/{self.pia.pk}/organization/", {"organization": "Example Team"}
        )
        self.assertContains(response, "Only admins change who belongs")
        response = self.client.post(
            f"/people/{self.pia.pk}/organization/", {"organization": "Other Ltd"}
        )
        self.assertContains(response, "a client organization, which has only clients")
        self.client.post(
            f"/people/{self.pia.pk}/organization/", {"organization": "Other Agency"}
        )
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.organization, self.partners)
        # Own staff: admins
        response = self.client.post(
            f"/people/{self.root.pk}/organization/", {"organization": "Other Agency"}
        )
        self.assertContains(response, "Only admins change who belongs")
        self.client.force_login(self.root)
        self.client.post(
            f"/people/{self.pia.pk}/organization/", {"organization": "Example Team"}
        )
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.organization, self.own)

    def test_buttons(self):
        self.client.force_login(self.ada)
        for org, member in [(self.agency, self.pia), (self.clients, self.cleo)]:
            response = self.client.get(org.get_absolute_url())
            self.assertContains(response, f"/organizations/{org.pk}/merge/")
            self.assertContains(response, f"/people/{member.pk}/organization/")
            # The palette offers what the buttons do
            labels = {a["label"] for a in palette_data(response)["actions"]}
            self.assertIn("Merge…", labels)
        # Not the own organization's
        response = self.client.get(self.own.get_absolute_url())
        self.assertNotContains(response, f"/organizations/{self.own.pk}/merge/")
        self.assertNotContains(response, f"/people/{self.root.pk}/organization/")
        labels = {a["label"] for a in palette_data(response)["actions"]}
        self.assertNotIn("Merge…", labels)
        # The People page: "Change organization" for clients and externals
        response = self.client.get("/people/")
        self.assertContains(response, f"/people/{self.cleo.pk}/organization/")
        self.assertContains(response, f"/people/{self.pia.pk}/organization/")
        self.assertNotContains(response, f"/people/{self.root.pk}/organization/")
        self.client.force_login(self.root)
        response = self.client.get(self.own.get_absolute_url())
        self.assertIn("Merge…", {a["label"] for a in palette_data(response)["actions"]})
        self.assertContains(response, f"/people/{self.ada.pk}/organization/")

    def test_merging(self):
        self.client.force_login(self.ada)
        self.assertEqual(
            self.client.get(f"/organizations/{self.own.pk}/merge/").status_code, 403
        )
        response = self.client.get(f"/organizations/{self.clients.pk}/merge/")
        self.assertContains(response, "Other Ltd")
        self.assertNotContains(response, "Example Agency")
        self.assertNotContains(response, "Example Team")
        response = self.client.post(
            f"/organizations/{self.clients.pk}/merge/", {"into": self.agency.pk}
        )
        self.assertContains(response, "Select a valid choice")
        self.assertTrue(Organization.objects.filter(pk=self.clients.pk).exists())
        # External organizations: staff, not into the own one
        url = f"/organizations/{self.agency.pk}/merge/"
        response = self.client.get(url)
        self.assertContains(response, "Other Agency")
        self.assertNotContains(response, "Example Team")
        response = self.client.post(url, {"into": self.own.pk})
        self.assertContains(response, "Select a valid choice")
        self.client.post(url, {"into": self.partners.pk})
        self.assertFalse(Organization.objects.filter(pk=self.agency.pk).exists())
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.organization, self.partners)

    def test_domains(self):
        # Staff's too (decided 2026-11-28): they make nobody an external
        self.client.force_login(self.ada)
        url = f"/organizations/{self.agency.pk}/edit/"
        response = self.client.get(url)
        self.assertNotContains(response, "only admins change its domains")
        self.client.post(
            url, {"name": "Example Agency", "kind": "external", "domains": "x.example"}
        )
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.domains, ["x.example"])

    def test_inviting_several_rows(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/projects/{self.project.pk}/people/invite/",
            invite_data(
                [self.project],
                {"email": "dora@example.org", "organization": "Example Agency"},
                {"email": "eve@example.org", "organization": "Example Ltd"},
            ),
        )
        self.assertContains(response, "an external organization, which has only staff")
        self.assertFalse(User.objects.filter(email="eve@example.org").exists())
        response = self.client.post(
            f"/projects/{self.project.pk}/people/invite/",
            invite_data(
                [self.project],
                {"email": "eve@example.org", "organization": "Example Ltd"},
            ),
        )
        self.assertEqual(response.status_code, 302)


class APITest(ExternalOrgsTestCase):
    def call(self, method, path, data=None, *, user):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_the_own_team_stays_with_admins(self):
        bob = person("Bob")  # own staff
        changes = [
            ("put", f"people/{bob.pk}/organization/", {"organization_id": None}),
            (
                "put",
                f"people/{self.pia.pk}/organization/",
                {"organization_id": self.own.pk},
            ),
            (
                "post",
                f"organizations/{self.agency.pk}/merge/",
                # Admins confirm the own organization's sign-in
                {"into_id": self.own.pk, "confirm": True},
            ),
        ]
        for method, path, data in changes:
            with self.subTest(path=path):
                response = self.call(method, path, data, user=self.ada)
                self.assertEqual(response.status_code, 403, response.content)
        for method, path, data in changes:
            with self.subTest(path=path, user="root"):
                response = self.call(method, path, data, user=self.root)
                self.assertEqual(response.status_code, 200, response.content)

    def test_staff_manage_externals_and_clients(self):
        changes = [
            ("put", f"people/{self.pia.pk}/organization/", {"organization_id": None}),
            (
                "put",
                f"people/{self.pia.pk}/organization/",
                {"organization_id": self.partners.pk},
            ),
            (
                "post",
                f"organizations/{self.partners.pk}/merge/",
                {"into_id": self.agency.pk},
            ),
        ]
        for method, path, data in changes:
            with self.subTest(path=path):
                response = self.call(method, path, data, user=self.ada)
                self.assertEqual(response.status_code, 200, response.content)
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.organization, self.agency)
        response = self.call(
            "post",
            f"projects/{self.project.pk}/members/invite/",
            {
                "email": "dora@example.org",
                "name": "Dora Example",
                "organization_id": self.agency.pk,
            },
            user=self.ada,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("external organization", response.json()["detail"])
        # Client organizations: staff, and the domains of an external one
        response = self.call(
            "put",
            f"people/{self.cleo.pk}/organization/",
            {"organization_id": self.others.pk},
            user=self.ada,
        )
        self.assertEqual(response.status_code, 200)
        response = self.call(
            "patch",
            f"organizations/{self.agency.pk}/",
            {"domains": ["x.example"]},
            user=self.ada,
        )
        self.assertEqual(response.status_code, 200)
        # Nobody puts a client into an external organization
        for user in [self.ada, self.root]:
            response = self.call(
                "put",
                f"people/{self.cleo.pk}/organization/",
                {"organization_id": self.agency.pk},
                user=user,
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("which has only staff", response.json()["detail"])


class CLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.agency = organization("Example Agency", kind="external")
        self.pia = external("Pia", organization_name="Example Agency")
        self.clients = organization("Example Ltd")
        self.cleo = person("Cleo", client=True, organization=self.clients)

    def test_staff_move_clients_and_externals(self):
        result = self.biwak("orgs", "move", self.cleo.pk, self.agency.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("which has only staff", result.output)
        # Own staff: admins (the CLI's user is own staff, no admin)
        bob = person("Bob")
        result = self.biwak("orgs", "move", bob.pk)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Only admins", result.output)
        result = self.biwak("orgs", "merge", self.agency.pk, self.clients.pk)
        self.assertEqual(result.exit_code, 1)
        result = self.biwak("orgs", "move", self.cleo.pk, "--json")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIsNone(json.loads(result.stdout)["organization_id"])
        result = self.biwak("orgs", "move", self.pia.pk, "--json")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIsNone(json.loads(result.stdout)["organization_id"])


class StaffMovedOutTest(TestCase):
    """Own staff moved to an external organization (or none) are unassigned
    in templates, so projects made from them don't add them (decided
    2026-11-28 by the user, verification round 2), like ``made_client()``,
    and leave the people asked of their check-ins (decided 2026-11-28 by
    the user, verification)"""

    def setUp(self):
        import datetime as dt

        from biwak.checkins import operations as checkin_ops
        from biwak.items import operations as item_ops

        self.own = organization("Example Team", is_own=True)
        self.root = person("Root", is_admin=True)
        self.bob = person("Bob")
        self.agency = organization("Example Agency", kind="external")
        self.template = project_ops.create_template(name="Web project", actor=self.root)
        todolist = item_ops.create_list(
            project=self.template, title="Onboarding", creator=self.root
        )
        self.kickoff = item_ops.create_todo(
            todolist=todolist,
            title="Kick-off",
            creator=self.root,
            assignees=[self.bob, self.root],
        )
        self.question = checkin_ops.create_question(
            project=self.template,
            title="What did you do?",
            creator=self.root,
            rule="FREQ=WEEKLY;BYDAY=MO",
            starts_on=dt.date.today(),
            time_of_day=dt.time(9),
            people=[self.bob, self.root],
        )
        website = project("Website", members=[self.bob])
        self.work = item_ops.create_todo(
            todolist=item_ops.create_list(
                project=website, title="Launch", creator=self.root
            ),
            title="Copy",
            creator=self.root,
            assignees=[self.bob],
        )
        # Assigned in an all-access project without being a member (moved
        # there before verification round 5)
        shop = project("Shop", members=[self.root])
        self.blind = item_ops.create_todo(
            todolist=item_ops.create_list(
                project=shop, title="Plans", creator=self.root
            ),
            title="Prices",
            creator=self.root,
        )
        self.blind.todo.assignees.add(self.bob)

    def assignees(self, item):
        return set(item.todo.assignees.all())

    def asked(self, question):
        return set(question.question.people.all())

    def check(self):
        self.assertEqual(self.assignees(self.kickoff), {self.root})
        self.assertEqual(self.asked(self.question), {self.root})
        # Their project's to-dos keep them (they're a member); those they
        # can't open any more don't (decided 2026-11-29 by the user,
        # verification round 5)
        self.assertEqual(self.assignees(self.work), {self.bob})
        self.assertEqual(self.assignees(self.blind), set())
        self.assertTrue(
            Event.objects.filter(
                item=self.blind, action=Action.UNASSIGNED, data__assignees=[self.bob.pk]
            ).exists()
        )
        new = project_ops.create_from_template(
            self.template, name="Shop", actor=self.root
        )
        self.assertFalse(new.is_member(self.bob))

    def test_the_operation(self):
        org_ops.set_organization(self.bob, self.agency, actor=self.root)
        self.check()

    def test_none_is_an_external_too(self):
        org_ops.set_organization(self.bob, None, actor=self.root)
        self.check()

    def test_assigned_in_a_limited_project_without_being_a_member(self):
        """Its project's lock is taken with the others at the start
        (``locks.lock_access()``; found 2026-12-02, the risks of
        verification rounds 12 and 13: unassigning took it after the rows'
        locks, a ``LockOrderError``)"""
        from biwak.items import operations as item_ops

        intranet = project("Intranet", members=[self.root], all_access=False)
        hidden = item_ops.create_todo(
            todolist=item_ops.create_list(
                project=intranet, title="Ops", creator=self.root
            ),
            title="Lion feed",
            creator=self.root,
        )
        hidden.todo.assignees.add(self.bob)
        org_ops.set_organization(self.bob, self.agency, actor=self.root)
        self.assertEqual(self.assignees(hidden), set())
        self.assertTrue(
            Event.objects.filter(
                item=hidden, action=Action.UNASSIGNED, data__assignees=[self.bob.pk]
            ).exists()
        )

    def test_another_own_organization_change_keeps_them(self):
        org_ops.set_organization(self.bob, self.own, actor=self.root)
        self.assertEqual(self.assignees(self.kickoff), {self.bob, self.root})
        self.assertEqual(self.assignees(self.blind), {self.bob})
        self.assertEqual(self.asked(self.question), {self.bob, self.root})

    def test_marking_another_organization_as_the_own(self):
        """Everybody who stops being own staff (decided 2026-11-28 by the
        user, verification)"""
        User.objects.filter(pk=self.root.pk).update(organization=self.agency)
        org_ops.mark_own(self.agency, actor=self.root)
        self.bob.refresh_from_db()
        self.assertTrue(self.bob.is_external)
        self.root = User.objects.get(pk=self.root.pk)
        self.check()

    def test_the_django_admin(self):
        self.client.force_login(self.root)
        data = {
            "email": self.bob.email,
            "full_name": self.bob.full_name,
            "short_name": "",
            "language": "",
            "organization": self.agency.pk,
            "is_active": "on",
            "is_admin": "",
            "mail_undeliverable_at_0": "",
            "mail_undeliverable_at_1": "",
        }
        response = self.client.post(f"/admin/accounts/user/{self.bob.pk}/change/", data)
        self.assertEqual(response.status_code, 302)
        self.check()

    def test_made_a_client_in_the_django_admin(self):
        """Leaves the templates' people asked too (decided 2026-11-29 by
        the user, verification round 4)"""
        clients = organization("Example Ltd")
        self.client.force_login(self.root)
        data = {
            "email": self.bob.email,
            "full_name": self.bob.full_name,
            "short_name": "",
            "language": "",
            "organization": clients.pk,
            "is_client": "on",
            "is_active": "on",
            "is_admin": "",
            "mail_undeliverable_at_0": "",
            "mail_undeliverable_at_1": "",
        }
        response = self.client.post(f"/admin/accounts/user/{self.bob.pk}/change/", data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.asked(self.question), {self.root})
        self.assertEqual(self.assignees(self.kickoff), {self.root})


class OwnDomainsTest(ExternalOrgsTestCase):
    """The own organization's domains are admins' only, with or without
    single sign-on (decided 2026-12-02 by the user, verification round 13)"""

    def setUp(self):
        super().setUp()
        # Without single sign-on (it's Google's by default)
        Organization.objects.filter(pk=self.own.pk).update(
            domains=["team.example"], signin="codes", idp=""
        )
        self.own.refresh_from_db()

    def test_the_operation(self):
        self.assertFalse(org_ops.can_change_domains(self.ada, self.own))
        self.assertTrue(org_ops.can_change_domains(self.root, self.own))
        with self.assertRaisesMessage(
            PermissionError, "Only admins change the domains of your own organization."
        ):
            org_ops.update_organization(
                self.own, domains=["team.example", "evil.example"], actor=self.ada
            )
        # Renaming stays staff's
        org_ops.update_organization(self.own, name="Example Crew", actor=self.ada)
        org_ops.update_organization(
            self.own, domains=["team.example", "more.example"], actor=self.root
        )
        self.own.refresh_from_db()
        self.assertEqual(self.own.domains, ["team.example", "more.example"])

    def test_the_page(self):
        self.client.force_login(self.ada)
        url = f"/organizations/{self.own.pk}/edit/"
        self.assertContains(
            self.client.get(url),
            "Your own organization: only admins change its domains.",
        )
        self.client.post(url, {"name": "Example Team", "domains": "evil.example"})
        self.own.refresh_from_db()
        self.assertEqual(self.own.domains, ["team.example"])
        self.client.force_login(self.root)
        self.assertNotContains(self.client.get(url), "only admins change its domains")

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.patch(
            f"/api/v1/organizations/{self.own.pk}/",
            {"domains": ["evil.example"]},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.own.refresh_from_db()
        self.assertEqual(self.own.domains, ["team.example"])


class InvitingAtTheOwnDomainTest(ExternalOrgsTestCase):
    """Staff can't invite an address at the own organization's domains as
    staff, whatever organization they name: "Only admins invite your own
    staff." (decided 2026-12-02 by the user, verification round 13: naming
    an external organization got around it)"""

    def setUp(self):
        super().setUp()
        Organization.objects.filter(pk=self.own.pk).update(domains=["team.example"])

    def invite(self, actor, named):
        return project_ops.invite_people(
            [self.project],
            [
                {
                    "email": "sam@team.example",
                    "full_name": "Sam Example",
                    "organization": named,
                    "is_client": False,
                }
            ],
            actor=actor,
        )

    def test_the_operation(self):
        for named in [self.agency, None]:
            with (
                self.subTest(organization=named),
                self.assertRaisesMessage(
                    project_ops.InvitationErrors, "Only admins invite your own staff."
                ),
                transaction.atomic(),
            ):
                self.invite(self.ada, named)
        self.assertFalse(User.objects.filter(email="sam@team.example").exists())
        # Admins may
        self.invite(self.root, self.agency)
        self.assertEqual(
            User.objects.get(email="sam@team.example").organization, self.agency
        )

    def test_the_page(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/projects/{self.project.pk}/people/invite/",
            invite_data(
                [self.project],
                {
                    "email": "sam@team.example",
                    "organization": "Example Agency",
                    "is_client": "",
                },
            ),
        )
        self.assertContains(response, "Only admins invite your own staff.")
        self.assertFalse(User.objects.filter(email="sam@team.example").exists())

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            "/api/v1/invitations/",
            {
                "people": [
                    {
                        "email": "sam@team.example",
                        "name": "Sam Example",
                        "is_client": False,
                        "organization_id": self.agency.pk,
                    }
                ],
                "projects": [self.project.pk],
            },
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(
            response.json()["errors"],
            [{"index": 0, "detail": "Only admins invite your own staff."}],
        )
