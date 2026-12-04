"""Organizations changed at the same moment (specs/organizations.md,
specs/access.md): names and domains checked under their locks, deleting
one merged meanwhile refused"""

from django.core.exceptions import ValidationError
from django.test import TransactionTestCase

from biwak.accounts.models import APIToken
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.test_utils import invite_data, organization, person, project


class NamesAndDomainsTest(TransactionTestCase):
    """Found 2026-12-04, the risks of verification round 16: checked
    without a lock, one name twice was a 500 (the constraint), one domain
    went to both organizations"""

    def setUp(self):
        self.ada = person("Ada")

    def test_one_name_created_twice(self):
        race = Race(
            lambda: org_ops.create_organization(name="Acme", actor=self.ada),
            lambda: org_ops.create_organization(name="acme ", actor=self.ada),
        )
        self.assertNotIn("first", race.errors)
        self.assertIsInstance(race.errors["second"], ValidationError)
        self.assertIn("is an organization called", race.errors["second"].messages[0])
        self.assertEqual(Organization.objects.filter(name__iexact="acme").count(), 1)

    def test_one_name_renamed_to(self):
        other = organization("Other")
        race = Race(
            lambda: org_ops.create_organization(name="Acme", actor=self.ada),
            lambda: org_ops.update_organization(
                Organization.objects.get(pk=other.pk), name="ACME", actor=self.ada
            ),
        )
        self.assertNotIn("first", race.errors)
        self.assertIsInstance(race.errors["second"], ValidationError)
        other.refresh_from_db()
        self.assertEqual(other.name, "Other")

    def test_one_domain_twice(self):
        other = organization("Other")
        race = Race(
            lambda: org_ops.create_organization(
                name="Acme", domains=["acme.example"], actor=self.ada
            ),
            lambda: org_ops.update_organization(
                Organization.objects.get(pk=other.pk),
                domains=["Acme.example"],
                actor=self.ada,
            ),
        )
        self.assertNotIn("first", race.errors)
        self.assertIsInstance(race.errors["second"], ValidationError)
        self.assertIn("belongs to Acme already", race.errors["second"].messages[0])
        self.assertEqual(
            Organization.objects.filter(domains__contains=["acme.example"]).count(), 1
        )

    def test_the_admin_adding_one(self):
        """The Django admin's add form checks again under the locks"""
        root = person("Root", is_admin=True)
        self.client.force_login(root)
        responses = []
        race = Race(
            lambda: org_ops.create_organization(
                name="Acme", domains=["acme.example"], actor=self.ada
            ),
            lambda: responses.append(
                self.client.post(
                    "/admin/organizations/organization/add/",
                    {
                        "name": "Acme Two",
                        "domains": "acme.example",
                        "kind": "client",
                        "signin": "codes",
                    },
                    follow=True,
                )
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertContains(responses[0], "example belongs to Acme already")
        self.assertFalse(Organization.objects.filter(name="Acme Two").exists())

    def test_an_invitation_creating_two(self):
        """Their names locked at once, before the first is created: one by
        one, two invitations naming them in opposite orders deadlock"""
        website = project("Website", members=[self.ada])
        self.client.force_login(self.ada)
        responses = []
        row = {"create_organization": "on"}
        race = Race(
            lambda: responses.append(
                self.client.post(
                    f"/projects/{website.pk}/people/invite/",
                    invite_data(
                        [website],
                        {
                            "email": "dora@example.org",
                            "organization": "Alpha Ltd",
                            **row,
                        },
                        {"email": "eve@example.org", "organization": "Beta Ltd", **row},
                    ),
                )
            ),
            lambda: org_ops.create_organization(name="beta ltd", actor=self.ada),
            pause="biwak.organizations.operations.create_organization",
        )
        self.assertNotIn("first", race.errors)
        self.assertEqual(responses[0].status_code, 302)
        self.assertIsInstance(race.errors["second"], ValidationError)
        beta = Organization.objects.get(name__iexact="beta ltd")
        self.assertEqual(beta.name, "Beta Ltd")
        self.assertEqual(
            list(beta.people.values_list("email", flat=True)), ["eve@example.org"]
        )


class DeletingMergedMeanwhileTest(TransactionTestCase):
    """Found 2026-12-04, the risks of verification round 16: deleting one
    merged meanwhile "succeeded" and deleted nothing"""

    def setUp(self):
        self.ada = person("Ada")
        self.source = organization("Acme Typo", domains=["acme.example"])
        self.target = organization("Acme")
        self.cleo = person("Cleo", client=True, organization=self.source)

    def race(self, second):
        return Race(
            lambda: org_ops.merge(
                Organization.objects.get(pk=self.source.pk), self.target, actor=self.ada
            ),
            second,
        )

    def assertMerged(self):
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.organization, self.target)
        self.target.refresh_from_db()
        self.assertEqual(self.target.domains, ["acme.example"])

    def test_the_operation(self):
        stale = Organization.objects.get(pk=self.source.pk)
        race = self.race(lambda: org_ops.delete_organization(stale, actor=self.ada))
        self.assertNotIn("first", race.errors)
        self.assertEqual(
            race.errors["second"].messages,
            ["Acme Typo was merged into another one or deleted meanwhile."],
        )
        self.assertMerged()

    def test_the_page(self):
        self.client.force_login(self.ada)
        responses = []
        race = self.race(
            lambda: responses.append(
                self.client.post(
                    f"/organizations/{self.source.pk}/delete/", follow=True
                )
            )
        )
        self.assertEqual(race.errors, {})
        self.assertContains(
            responses[0], "Acme Typo was merged into another one or deleted meanwhile."
        )
        self.assertNotContains(responses[0], "has been deleted")
        self.assertMerged()

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        responses = []
        race = self.race(
            lambda: responses.append(
                self.client.delete(
                    f"/api/v1/organizations/{self.source.pk}/",
                    headers={"authorization": f"Bearer {secret}"},
                )
            )
        )
        self.assertEqual(race.errors, {})
        self.assertContains(
            responses[0],
            "Acme Typo was merged into another one or deleted meanwhile.",
            status_code=400,
        )
        self.assertMerged()
