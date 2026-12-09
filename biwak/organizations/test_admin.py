from unittest import mock

from django.test import TestCase, override_settings

from biwak.accounts.admin import UserAdmin
from biwak.accounts.models import User
from biwak.organizations import operations as org_ops
from biwak.organizations.admin import OrganizationAdmin
from biwak.organizations.models import Kind, Organization
from biwak.projects import locks
from biwak.test_utils import SSO_PROVIDERS, organization, person, project


class AdminTest(TestCase):
    """The own organization is marked in the Django admin"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.own = organization("Example Team", is_own=True)
        self.other = organization("Example Agency")
        self.client.force_login(self.root)

    def test_marking_another_one_moves_the_mark(self):
        """Not while admins would be left out (here: Root)"""
        response = self.client.get("/admin/organizations/organization/")
        self.assertContains(response, "Example Agency")
        data = {
            "name": "Example Agency",
            "domains": "",
            "kind": "own",
            "signin": "codes",
        }
        url = f"/admin/organizations/organization/{self.other.pk}/change/"
        self.assertContains(self.client.post(url, data), "no admin")
        new = person("Nia", is_admin=True, organization=self.other)
        self.root.is_admin = False
        self.root.save()
        self.client.force_login(new)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(Organization.objects.get(kind="own"), self.other)

    def test_the_mark_isnt_removed(self):
        response = self.client.post(
            f"/admin/organizations/organization/{self.own.pk}/change/",
            {
                "name": "Example Team",
                "domains": "",
                "kind": "client",
                "signin": "sso_allowed",
                "idp": "google",
            },
        )
        self.assertContains(response, "There is always your own organization")

    def test_adding_checks_the_name_and_the_domains(self):
        """As the pages do (``clean_name()``, ``clean_domains()``): the own
        organization's domain or a free-mail one in a client organization
        made "own staff can't invite staff at the own domains" moot (found
        2026-12-04, verification round 16: the add form saved them)"""
        self.own.domains = ["team.example"]
        self.own.save()
        url = "/admin/organizations/organization/add/"
        data = {"domains": "", "kind": "client", "signin": "codes"}
        for name, domains, error in [
            ("Example Shop", "team.example", "team.example belongs to Example Team"),
            ("Example Shop", "gmail.com", "gmail.com is a free-mail domain"),
            ("example  agency", "", "There is an organization called"),
        ]:
            with self.subTest(domains=domains, name=name):
                response = self.client.post(
                    url, data | {"name": name, "domains": domains}
                )
                self.assertContains(response, error)
        self.assertFalse(Organization.objects.filter(name="Example Shop"))
        response = self.client.post(
            url, data | {"name": " Example  Shop ", "domains": "Shop.example"}
        )
        self.assertEqual(response.status_code, 302)
        shop = Organization.objects.get(name="Example Shop")
        self.assertEqual(shop.domains, ["shop.example"])

    def test_people_pick_theirs(self):
        ada = person("Ada")
        response = self.client.get(f"/admin/accounts/user/{ada.pk}/change/")
        self.assertContains(response, 'name="organization"')
        response = self.client.get(
            "/admin/autocomplete/",
            {
                "term": "agency",
                "app_label": "accounts",
                "model_name": "user",
                "field_name": "organization",
            },
        )
        self.assertEqual(
            [r["text"] for r in response.json()["results"]], ["Example Agency"]
        )

    def test_a_person_added_into_one_marked_own_meanwhile(self):
        """Added in the admin, somebody joins their organization as when
        moved (``lock_joined()``): marked the own one after the form was
        checked, it's "busy" (the projects locked were chosen by its
        kind), nobody is added (found 2026-11-29, verification round 11)"""
        real = UserAdmin.save_model

        def marked_meanwhile(admin, request, obj, form, change):
            with locks.meanwhile():
                Organization.objects.filter(pk=self.own.pk).update(kind="external")
                Organization.objects.filter(pk=self.other.pk).update(kind="own")
            return real(admin, request, obj, form, change)

        with mock.patch.object(UserAdmin, "save_model", marked_meanwhile):
            response = self.client.post(
                "/admin/accounts/user/add/",
                {
                    "email": "finn@example.org",
                    "full_name": "Finn Example",
                    "short_name": "",
                    "language": "",
                    "is_client": "on",
                    "organization": self.other.pk,
                    "is_active": "on",
                },
            )
        self.assertEqual(response.status_code, 503)
        self.assertFalse(User.objects.filter(email="finn@example.org").exists())


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class ChangedMeanwhileTest(TestCase):
    """The Django admin's organization form saves through the operations,
    deciding on the organization read again under its row's lock: changed
    after the form was built, nothing is saved (found 2026-12-04,
    verification round 15: checked before any lock, saved unlocked)"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.agency = organization("Example Agency", kind=Kind.EXTERNAL)
        self.client.force_login(self.root)
        self.url = f"/admin/organizations/organization/{self.agency.pk}/change/"

    def post(self, meanwhile, **changes):
        real = OrganizationAdmin.save_model

        def save_model(admin, request, obj, form, change):
            with locks.meanwhile():
                meanwhile()
            return real(admin, request, obj, form, change)

        data = {
            "name": "Example Agency",
            "domains": "",
            "kind": "external",
            "signin": "codes",
            "idp": "",
            "tenant_id": "",
        } | changes
        with mock.patch.object(OrganizationAdmin, "save_model", save_model):
            return self.client.post(self.url, data, follow=True)

    def test_converted_meanwhile(self):
        pia = person("Pia", organization=self.agency)

        def convert():
            plan = org_ops.conversion(self.agency, Kind.CLIENT)
            org_ops.update_organization(
                self.agency, actor=self.root, kind=Kind.CLIENT, confirm=plan.key()
            )

        response = self.post(convert, name="Example Agency Renamed")
        self.assertContains(response, "changed meanwhile: nothing was saved.")
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.name, "Example Agency")
        self.assertFalse(User.objects.get(pk=pia.pk).is_client)

    def test_single_sign_on_set_meanwhile(self):
        self.agency.domains = ["agency.example"]
        self.agency.save()
        response = self.post(
            lambda: org_ops.set_signin(
                self.agency, signin="sso_required", idp="google", actor=self.root
            ),
            name="Example Agency Renamed",
            domains="agency.example",
        )
        self.assertContains(response, "changed meanwhile: nothing was saved.")

    def test_a_client_joined_meanwhile(self):
        self.agency.kind = Kind.CLIENT
        self.agency.save()
        response = self.post(
            lambda: person("Cleo", client=True, organization=self.agency),
            kind="external",
        )
        self.assertContains(response, "an external organization has only staff")
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.kind, Kind.CLIENT)

    def test_saved_otherwise(self):
        response = self.post(lambda: None, name="Example Agency Renamed")
        self.assertEqual(response.status_code, 200)
        self.agency.refresh_from_db()
        self.assertEqual(self.agency.name, "Example Agency Renamed")

    def test_single_sign_on_off_and_domains_cleared(self):
        """The sign-in loosened before the domains are cleared, in one save
        (found 2026-12-04, the risks of verification round 15: refused,
        "… it needs its email domains.")"""
        self.agency.domains = ["agency.example"]
        self.agency.signin, self.agency.idp = "sso_required", "google"
        self.agency.save()
        response = self.post(lambda: None, signin="codes", idp="", domains="")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "it needs its email domains")
        self.agency.refresh_from_db()
        self.assertEqual(
            (self.agency.signin, self.agency.idp, self.agency.domains),
            ("codes", "", []),
        )

    def test_merged_meanwhile_names_the_stored_name(self):
        """Not the form's new one (found 2026-12-04, the risks of
        verification round 15)"""
        other = organization("Other Agency", kind=Kind.EXTERNAL)
        response = self.post(
            lambda: org_ops.merge(self.agency, other, actor=self.root),
            name="Example Agency Renamed",
        )
        self.assertContains(
            response,
            "Example Agency was merged into another one or deleted meanwhile.",
        )
        self.assertNotContains(response, "Example Agency Renamed")


@override_settings(SOCIALACCOUNT_PROVIDERS=SSO_PROVIDERS)
class MarkingOwnWhileAllowingSingleSignOnTest(TestCase):
    def test_saved(self):
        """Marking an organization requiring single sign-on as the own one
        while allowing it in the same save: the sign-in of its people is
        locked first, as the operation reads "required" from the database
        (found 2026-12-09, verification round 22: the form's new value
        skipped it, a ``LockOrderError`` in tests)"""
        root = person("Root", is_admin=True, organization=None)
        crew = organization(
            "Partner Crew",
            kind=Kind.EXTERNAL,
            domains=["partner.example"],
            signin="sso_required",
            idp="google",
        )
        ed = person("Ed", organization=crew)
        project("Website", members=[root, ed])
        self.client.force_login(root)
        response = self.client.post(
            f"/admin/organizations/organization/{crew.pk}/change/",
            {
                "name": "Partner Crew",
                "domains": "partner.example",
                "kind": "own",
                "signin": "sso_allowed",
                "idp": "google",
                "tenant_id": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        crew.refresh_from_db()
        self.assertEqual((crew.kind, crew.signin), (Kind.OWN, "sso_allowed"))
