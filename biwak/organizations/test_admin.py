from unittest import mock

from django.test import TestCase

from biwak.accounts.admin import UserAdmin
from biwak.accounts.models import User
from biwak.organizations.models import Organization
from biwak.projects import locks
from biwak.test_utils import organization, person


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
