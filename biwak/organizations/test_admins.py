"""Admins are always own staff (decided 2026-11-21):
every change that would make an admin an external is refused, with what to
do first"""

from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from biwak.accounts.admin import UserAdmin
from biwak.accounts.models import APIToken
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import locks
from biwak.test_utils import external, organization, person


class AdminsTest(TestCase):
    def setUp(self):
        self.own = organization("Example Team", is_own=True)
        self.root = person("Root", is_admin=True, organization=self.own)
        self.other_admin = person("Ora", is_admin=True)  # the own one too
        self.agency = organization("Example Agency", kind="external")

    def test_no_admin_externals(self):
        pia = external("Pia")
        pia.is_admin = True
        with self.assertRaisesMessage(ValidationError, "external"):
            pia.full_clean()

    def test_the_django_admin_refuses_ticking_admin_on_an_external(self):
        pia = external("Pia")
        self.client.force_login(self.root)
        response = self.client.post(
            f"/admin/accounts/user/{pia.pk}/change/",
            {
                "email": pia.email,
                "full_name": pia.full_name,
                "short_name": "",
                "language": "",
                "organization": pia.organization_id,
                "is_active": "on",
                "is_admin": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        pia.refresh_from_db()
        self.assertFalse(pia.is_admin)

    def test_no_admin_clients(self):
        """Neither way, in the Django admin either (found 2026-11-28,
        verification round 2: a client who was admin saw all projects)"""
        cleo = person("Cleo", client=True)
        self.client.force_login(self.root)
        for user, changes in [
            (cleo, {"is_client": "on", "is_admin": "on"}),
            (self.other_admin, {"is_client": "on", "is_admin": "on"}),
        ]:
            response = self.client.post(
                f"/admin/accounts/user/{user.pk}/change/",
                {
                    "email": user.email,
                    "full_name": user.full_name,
                    "short_name": "",
                    "language": "",
                    "organization": user.organization_id or "",
                    "is_active": "on",
                }
                | changes,
            )
            with self.subTest(user=user):
                self.assertContains(response, "client can&#x27;t be an admin")
                user.refresh_from_db()
                self.assertFalse(user.is_admin and user.is_client)

    def test_moving_an_admin_into_another_organization(self):
        with self.assertRaisesMessage(ValidationError, "no admin"):
            org_ops.set_organization(self.root, self.agency, actor=self.root)
        with self.assertRaisesMessage(ValidationError, "no admin"):
            org_ops.set_organization(self.other_admin, self.agency, actor=self.root)
        self.root.refresh_from_db()
        self.assertEqual(self.root.organization, self.own)
        # Into the own one is fine
        org_ops.set_organization(self.other_admin, self.own, actor=self.root)

    def test_the_django_admin_checks_again_under_the_locks(self):
        """The form's check (``User.clean()``) ran before the locks, on
        the organization as the request read it: with the own mark moved
        meanwhile, ticking "is admin" saved an external admin (found
        2026-12-04, verification round 16)"""
        bob = person("Bob", organization=self.own)
        real = UserAdmin.save_model

        def save_model(*args, **kwargs):
            with locks.meanwhile():
                Organization.objects.filter(pk=self.own.pk).update(kind="external")
                Organization.objects.filter(pk=self.agency.pk).update(kind="own")
            return real(*args, **kwargs)

        self.client.force_login(self.root)
        with mock.patch.object(UserAdmin, "save_model", save_model):
            response = self.client.post(
                f"/admin/accounts/user/{bob.pk}/change/",
                {
                    "email": bob.email,
                    "full_name": bob.full_name,
                    "short_name": "",
                    "language": "",
                    "organization": self.own.pk,
                    "is_active": "on",
                    "is_admin": "on",
                },
                follow=True,
            )
        self.assertContains(response, "an external can&#x27;t be an admin")
        # Rolled back, the moved mark with it (one transaction in a test)
        bob.refresh_from_db()
        self.assertFalse(bob.is_admin)

    def test_through_the_api_and_the_page(self):
        _token, secret = APIToken.create_for(user=self.root, title="T", access="write")
        response = self.client.put(
            f"/api/v1/people/{self.other_admin.pk}/organization/",
            {"organization_id": self.agency.pk},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("no admin", response.json()["detail"])
        self.client.force_login(self.root)
        response = self.client.post(
            f"/people/{self.other_admin.pk}/organization/",
            {"organization": "Example Agency"},
        )
        self.assertContains(response, "no admin")

    def test_merging_the_own_one_away(self):
        """It always exists, and with it the admins' place"""
        with self.assertRaisesMessage(ValidationError, "always exists"):
            org_ops.merge(self.own, self.agency, actor=self.root)
        self.assertTrue(Organization.objects.filter(pk=self.own.pk).exists())
        self.client.force_login(self.root)
        response = self.client.post(
            f"/organizations/{self.own.pk}/merge/", {"into": self.agency.pk}
        )
        self.assertContains(response, "always exists")

    def test_moving_or_removing_the_mark(self):
        with self.assertRaisesMessage(ValidationError, "no admin"):
            org_ops.mark_own(self.agency, actor=self.root)
        with self.assertRaisesMessage(ValidationError, "always"):
            org_ops.mark_own(None, actor=self.root)
        self.own.refresh_from_db()
        self.assertTrue(self.own.is_own)
        # In the Django admin too
        self.client.force_login(self.root)
        response = self.client.post(
            f"/admin/organizations/organization/{self.own.pk}/change/",
            {"name": "Example Team", "domains": "", "kind": "client"},
        )
        self.assertEqual(response.status_code, 200)
        self.own.refresh_from_db()
        self.assertTrue(self.own.is_own)
        response = self.client.post(
            f"/admin/organizations/organization/{self.agency.pk}/change/",
            {"name": "Example Agency", "domains": "", "kind": "own"},
        )
        self.assertContains(response, "no admin")
        self.assertEqual(Organization.objects.get(kind="own"), self.own)


class IndividualsTest(TestCase):
    """Staff without an organization are individuals, externals (decided
    2026-11-21); the own organization always exists"""

    def test_staff_without_an_organization_are_externals(self):
        gus = person("Gus", organization=None)
        self.assertTrue(gus.is_external)
        self.assertFalse(gus.sees_all_access)
        cleo = person("Cleo", client=True, organization=None)
        self.assertFalse(cleo.is_external)

    def test_superusers_are_the_own_staff(self):
        from biwak.accounts.models import User

        root = User.objects.create_superuser("root@example.org")
        self.assertTrue(root.organization.is_own)
        self.assertEqual(Organization.objects.get(kind="own").name, "Our organization")

    def test_inviting_staff_without_a_choice(self):
        from biwak.projects import operations as project_ops
        from biwak.test_utils import project

        root = person("Root", is_admin=True)
        camp = project("Camp", members=[root])
        gus, _created = project_ops.invite(
            camp, email="gus@example.net", is_client=False, actor=root
        )
        self.assertIsNone(gus.organization)
        self.assertTrue(gus.is_external)
        own = Organization.objects.own()
        hal, _created = project_ops.invite(
            camp, email="hal@example.net", is_client=False, organization=own, actor=root
        )
        self.assertFalse(hal.is_external)
