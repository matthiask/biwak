"""An organization's kind, stored (decided 2026-11-28 by the user,
specs/organizations.md): own, client or external; a client organization
has only clients, an external one only staff. Staff and admins choose it
and change it while everybody in it fits; moving, inviting, making people
clients or staff and merging refuse what doesn't fit, through the
operations, the pages, the API, the CLI and the Django admin."""

import json

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase

from biwak import test_cli
from biwak.accounts.models import APIToken, User
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Kind, Organization
from biwak.projects import operations as project_ops
from biwak.test_utils import MODAL, external, organization, person, project


class KindsTestCase(TestCase):
    def setUp(self):
        self.own = organization("Example Team", is_own=True)
        self.ada = person("Ada")  # own staff
        self.root = person("Root", is_admin=True)
        self.clients = organization("Example Ltd")
        self.cleo = person("Cleo", client=True, organization=self.clients)
        self.agency = organization("Example Agency", kind="external")
        self.pia = external("Pia", organization_name="Example Agency")
        self.empty = organization("Empty Ltd")


class ModelTest(KindsTestCase):
    def test_who_fits(self):
        self.assertTrue(self.clients.fits(is_client=True))
        self.assertFalse(self.clients.fits(is_client=False))
        self.assertTrue(self.agency.fits(is_client=False))
        self.assertFalse(self.agency.fits(is_client=True))
        self.assertTrue(self.own.fits(is_client=True))
        self.assertTrue(self.own.fits(is_client=False))
        self.assertEqual(Organization.objects.own().kind, Kind.OWN)
        self.assertEqual(Organization.objects.create(name="New Ltd").kind, Kind.CLIENT)


class OperationsTest(KindsTestCase):
    def test_moving_only_who_fits(self):
        for user, org, message in [
            (self.cleo, self.agency, "an external organization, which has only staff"),
            (self.pia, self.empty, "a client organization, which has only clients"),
        ]:
            # Admins neither, also into an organization without people
            with (
                self.subTest(user=user),
                self.assertRaisesMessage(ValidationError, message),
            ):
                org_ops.set_organization(user, org, actor=self.root)
        org_ops.set_organization(self.cleo, self.empty, actor=self.ada)
        org_ops.set_organization(self.pia, None, actor=self.root)

    def test_creating_and_changing_the_kind(self):
        # Staff create external organizations and change the kind
        agency = org_ops.create_organization(
            name="Other Agency", kind="external", actor=self.ada
        )
        self.assertEqual(agency.kind, Kind.EXTERNAL)
        with self.assertRaises(ValidationError):
            org_ops.create_organization(name="Ours too", kind="own", actor=self.root)
        org_ops.update_organization(agency, kind="client", actor=self.ada)
        agency.refresh_from_db()
        self.assertEqual(agency.kind, Kind.CLIENT)
        # Refused for everybody while people in it don't fit, naming them
        person("Dora", client=True, organization=self.clients)
        for actor in [self.ada, self.root]:
            with (
                self.subTest(actor=actor),
                self.assertRaisesMessage(
                    ValidationError,
                    "Cleo Example and Dora Example are clients, and an external"
                    " organization has only staff: move them first.",
                ),
            ):
                org_ops.update_organization(self.clients, kind="external", actor=actor)
        with self.assertRaisesMessage(ValidationError, "Pia Example is staff"):
            org_ops.update_organization(self.agency, kind="client", actor=self.root)
        # The own one is marked, not chosen
        with self.assertRaisesMessage(ValidationError, "always your own"):
            org_ops.update_organization(self.own, kind="client", actor=self.root)
        with self.assertRaises(ValidationError):
            org_ops.update_organization(self.empty, kind="own", actor=self.root)
        self.clients.refresh_from_db()
        self.assertEqual(self.clients.kind, Kind.CLIENT)

    def test_merging_only_the_same_kind(self):
        with self.assertRaisesMessage(
            ValidationError, "only organizations of the same kind are merged"
        ):
            org_ops.merge(self.empty, self.agency, actor=self.root)
        with self.assertRaisesMessage(
            ValidationError, "only organizations of the same kind are merged"
        ):
            org_ops.merge(self.agency, self.clients, actor=self.root)
        org_ops.merge(self.empty, self.clients, actor=self.ada)
        # Everybody fits into the own one
        org_ops.merge(self.agency, self.own, actor=self.root, confirmed=True)
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.organization, self.own)

    def test_inviting_only_who_fits(self):
        camp = project("Camp", members=[self.root])
        with self.assertRaisesMessage(
            project_ops.InvitationError, "which has only clients"
        ):
            project_ops.invite(
                camp,
                email="sam@example.net",
                is_client=False,
                organization=self.clients,
                actor=self.root,
            )
        sam, _created = project_ops.invite(
            camp,
            email="sam@example.net",
            is_client=False,
            organization=self.empty_agency(),
            actor=self.root,
        )
        self.assertTrue(sam.is_external)

    def empty_agency(self):
        return organization("Empty Agency", kind="external")

    def test_marking_another_one(self):
        """The one unmarked becomes external with staff, client without;
        refused with staff and clients, who would fit neither (decided
        2026-11-28)"""
        User.objects.filter(pk=self.root.pk).update(organization=self.agency)
        gil = person("Gil", client=True, organization=self.own)
        with self.assertRaisesMessage(
            ValidationError,
            "Gil Example is a client, and an external organization has only staff",
        ):
            org_ops.mark_own(self.agency, actor=self.root)
        gil.delete()
        org_ops.mark_own(self.agency, actor=self.root)
        self.own.refresh_from_db()
        self.assertEqual(self.own.kind, Kind.EXTERNAL)
        self.ada.refresh_from_db()
        self.assertTrue(self.ada.is_external)

    def test_unmarked_without_staff_becomes_a_client_organization(self):
        User.objects.filter(organization=self.own).update(organization=self.agency)
        person("Gil", client=True, organization=self.own)
        org_ops.mark_own(self.agency, actor=self.root)
        self.own.refresh_from_db()
        self.assertEqual(self.own.kind, Kind.CLIENT)


class PagesTest(KindsTestCase):
    def test_create_an_external_organization_as_staff(self):
        self.client.force_login(self.ada)
        response = self.client.get("/organizations/new/")
        self.assertContains(response, 'name="kind"')
        self.assertContains(response, "External: only staff")
        response = self.client.post(
            "/organizations/new/",
            {"name": "Other Agency", "kind": "external", "domains": ""},
        )
        agency = Organization.objects.get(name="Other Agency")
        self.assertRedirects(response, agency.get_absolute_url())
        self.assertEqual(agency.kind, Kind.EXTERNAL)
        response = self.client.get("/organizations/")
        self.assertContains(
            response, '<span class="badge wb-tone-neutral">External</span>'
        )
        self.assertContains(
            response, '<span class="badge wb-client-badge">Client</span>'
        )
        response = self.client.get(agency.get_absolute_url())
        self.assertContains(
            response, '<span class="badge wb-tone-neutral">External</span>'
        )

    def test_change_the_kind(self):
        self.client.force_login(self.ada)
        url = f"/organizations/{self.clients.pk}/edit/"
        response = self.client.post(
            url,
            {"name": "Example Ltd", "kind": "external", "domains": ""},
            headers=MODAL,
        )
        self.assertContains(response, "Cleo Example is a client, and an external")
        self.clients.refresh_from_db()
        self.assertEqual(self.clients.kind, Kind.CLIENT)
        url = f"/organizations/{self.empty.pk}/edit/"
        self.client.post(url, {"name": "Empty Ltd", "kind": "external", "domains": ""})
        self.empty.refresh_from_db()
        self.assertEqual(self.empty.kind, Kind.EXTERNAL)
        # The own one's is marked in the Django admin
        response = self.client.get(f"/organizations/{self.own.pk}/edit/")
        self.assertNotContains(response, 'name="kind"')

    def test_moving_and_merging(self):
        self.client.force_login(self.root)
        response = self.client.post(
            f"/people/{self.cleo.pk}/organization/", {"organization": "Example Agency"}
        )
        self.assertContains(response, "which has only staff")
        # A new organization is of the kind they fit into
        self.client.post(
            f"/people/{self.pia.pk}/organization/",
            {"organization": "New Agency", "create_organization": "on"},
        )
        self.pia.refresh_from_db()
        self.assertEqual(self.pia.organization.kind, Kind.EXTERNAL)
        # The merge offers only the same kind and the own one
        response = self.client.get(f"/organizations/{self.empty.pk}/merge/")
        self.assertContains(response, "Example Ltd")
        self.assertContains(response, "Example Team")
        self.assertNotContains(response, "New Agency")

    def test_inviting_fills_in_the_role_by_the_kind(self):
        """An external organization without people suggests staff (it was
        "client" while nobody made it external)"""
        agency = organization(
            "Empty Agency", kind="external", domains=["empty.example"]
        )
        self.assertFalse(agency.people.exists())
        self.client.force_login(self.root)
        response = self.client.get(
            "/people/invite/address/", {"email": "sam@empty.example"}
        )
        self.assertEqual(
            response.json(),
            {
                "organization": {"id": agency.pk, "name": "Empty Agency"},
                "role": "staff",
                "name": None,
            },
        )

    def test_people_page_groups_by_the_kind(self):
        # A client in an external organization, from before the kind was
        # stored: still its external group
        person("Gil", client=True, organization=self.agency)
        self.client.force_login(self.ada)
        response = self.client.get("/people/")
        content = response.content.decode()
        heading = content.index("Example Agency")
        self.assertIn(
            '<span class="badge wb-tone-neutral">External</span>',
            content[heading : heading + 600],
        )


class DjangoAdminTest(KindsTestCase):
    def post_person(self, user, **changes):
        self.client.force_login(self.root)
        return self.client.post(
            f"/admin/accounts/user/{user.pk}/change/",
            {
                "email": user.email,
                "full_name": user.full_name,
                "short_name": "",
                "language": "",
                "organization": user.organization_id or "",
                "is_active": "on",
                **({"is_client": "on"} if user.is_client else {}),
            }
            | changes,
        )

    def test_people_fit(self):
        for user, changes, message in [
            (self.pia, {"is_client": "on"}, "which has only staff"),
            (self.cleo, {"is_client": ""}, "which has only clients"),
            (self.cleo, {"organization": self.agency.pk}, "which has only staff"),
            (self.pia, {"organization": self.empty.pk}, "which has only clients"),
        ]:
            with self.subTest(user=user, changes=changes):
                response = self.post_person(user, **changes)
                self.assertContains(response, message)
        self.pia.refresh_from_db()
        self.assertFalse(self.pia.is_client)
        self.assertEqual(self.pia.organization, self.agency)
        # Both at once
        response = self.post_person(
            self.cleo, is_client="", organization=self.agency.pk
        )
        self.assertEqual(response.status_code, 302)
        self.cleo.refresh_from_db()
        self.assertFalse(self.cleo.is_client)

    def test_somebody_left_who_doesnt_fit(self):
        """A client left in an external organization (from before the kind
        was stored): changing something else, deactivating too, isn't
        refused (verification round 4, 2026-11-29)"""
        gil = person("Gil", client=True, organization=self.agency)
        response = self.post_person(gil, full_name="Gil Renamed")
        self.assertEqual(response.status_code, 302)
        gil.refresh_from_db()
        response = self.post_person(gil, is_active="")
        self.assertEqual(response.status_code, 302)
        gil.refresh_from_db()
        self.assertFalse(gil.is_active)
        self.assertEqual(gil.full_name, "Gil Renamed")
        # Changing the organization or "is client" still checks
        response = self.post_person(gil, organization=self.empty.pk, is_client="")
        self.assertContains(response, "which has only clients")

    def test_the_kind(self):
        self.client.force_login(self.root)
        url = f"/admin/organizations/organization/{self.clients.pk}/change/"
        data = {"name": "Example Ltd", "domains": "", "signin": "codes"}
        response = self.client.post(url, data | {"kind": "external"})
        self.assertContains(response, "Cleo Example is a client")
        url = f"/admin/organizations/organization/{self.empty.pk}/change/"
        response = self.client.post(
            url, data | {"name": "Empty Ltd", "kind": "external"}
        )
        self.assertEqual(response.status_code, 302)
        self.empty.refresh_from_db()
        self.assertEqual(self.empty.kind, Kind.EXTERNAL)


class APITest(KindsTestCase):
    def call(self, method, path, data=None, *, user):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_kind_in_and_out(self):
        response = self.call("get", f"organizations/{self.own.pk}/", user=self.ada)
        # is_own stays for older CLIs
        self.assertEqual(
            (response.json()["kind"], response.json()["is_own"]), ("own", True)
        )
        # Without a kind, as older CLIs create: a client organization
        response = self.call(
            "post", "organizations/", {"name": "New Ltd"}, user=self.ada
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["kind"], "client")
        response = self.call(
            "post",
            "organizations/",
            {"name": "New Agency", "kind": "external"},
            user=self.ada,
        )
        self.assertEqual(response.json()["kind"], "external")
        response = self.call(
            "post", "organizations/", {"name": "Ours", "kind": "own"}, user=self.root
        )
        self.assertEqual(response.status_code, 422)
        response = self.call(
            "patch",
            f"organizations/{self.clients.pk}/",
            {"kind": "external"},
            user=self.root,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Cleo Example is a client", response.json()["detail"])
        response = self.call(
            "patch",
            f"organizations/{self.empty.pk}/",
            {"kind": "external"},
            user=self.ada,
        )
        self.assertEqual(response.json()["kind"], "external")
        response = self.call(
            "put",
            f"people/{self.cleo.pk}/organization/",
            {"organization_id": self.agency.pk},
            user=self.root,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("which has only staff", response.json()["detail"])


class CLITest(test_cli.CLITest):
    def setUp(self):
        super().setUp()
        self.clients = organization("Example Ltd")
        self.cleo = person("Cleo", client=True, organization=self.clients)

    def test_create_update_and_list(self):
        result = self.biwak("orgs", "create", "New Agency", "--kind", "external")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("external organization", result.output)
        agency = Organization.objects.get(name="New Agency")
        self.assertEqual(agency.kind, Kind.EXTERNAL)
        result = self.biwak("orgs", "update", self.clients.pk, "--kind", "external")
        self.assertEqual(result.exit_code, 1)
        self.assertIn("Cleo Example is a client", result.output)
        result = self.biwak("orgs", "update", agency.pk, "--kind", "client", "--json")
        self.assertEqual(json.loads(result.stdout)["kind"], "client")
        result = self.biwak("orgs")
        self.assertIn("client", result.output)
        self.assertIn("own", result.output)


class MigrationTest(TransactionTestCase):
    """The kind filled in from what was derived (decided 2026-11-28): own,
    external with staff, client otherwise"""

    def test_from_the_derivation(self):
        own = organization("Example Team", is_own=True)
        person("Ada")
        agency = organization("Example Agency")  # with staff: external
        person("Pia", organization=agency)
        clients = organization("Example Ltd", kind="external")  # only clients
        person("Cleo", client=True, organization=clients)
        empty = organization("Empty Agency", kind="external")
        executor = MigrationExecutor(connection)
        executor.migrate([("organizations", "0007_external_help_text")])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        kinds = dict(Organization.objects.values_list("pk", "kind"))
        self.assertEqual(
            [kinds[org.pk] for org in [own, agency, clients, empty]],
            ["own", "external", "client", "client"],
        )


class DeletingTest(KindsTestCase):
    def test_staff_delete_an_empty_external_organization(self):
        """Nobody moves (decided 2026-11-28: it was admins' only because
        external organizations were those with staff)"""
        agency = organization("Empty Agency", kind="external")
        self.client.force_login(self.ada)
        response = self.client.get(agency.get_absolute_url())
        self.assertContains(response, f"/organizations/{agency.pk}/delete/")
        response = self.client.post(f"/organizations/{agency.pk}/delete/")
        self.assertRedirects(response, "/organizations/")
        self.assertFalse(Organization.objects.filter(pk=agency.pk).exists())
        response = self.client.post(f"/organizations/{self.own.pk}/delete/")
        self.assertTrue(Organization.objects.filter(pk=self.own.pk).exists())
