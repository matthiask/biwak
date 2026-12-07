"""Invitations meeting other changes of the same people and organizations
(found 2026-12-04, verification round 16)"""

from unittest import mock

from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from biwak.accounts.models import User
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import invitations, locks, operations as project_ops
from biwak.test_utils import invite_data, organization, person, project


@override_settings(CHECK_LOCK_ORDER=False)
class LockOrderTest(TransactionTestCase):
    def test_new_and_existing_people_while_their_organization_is_merged(self):
        """A new person into an organization took its row (``FOR KEY
        SHARE``) before an existing person's row in the same round; the
        merge locks its people's rows first, then the organization's: a
        deadlock. The invitation locks the existing people's rows before
        any organization's, as ``lock_access()`` does."""
        ada = person("Ada", is_admin=True)
        ltd = organization("Example Ltd", domains=["ltd.example"])
        ag = organization("Example AG")
        person("Cleo", client=True, organization=ltd)
        invited = project("Invited", all_access=False, members=[ada])
        race = Race(
            lambda: project_ops.invite_people(
                [invited],
                [
                    {
                        "email": "dora@ltd.example",
                        "full_name": "Dora Example",
                        "organization": ltd,
                    },
                    {"email": "cleo@example.org", "full_name": "Cleo Example"},
                ],
                actor=ada,
            ),
            lambda: org_ops.merge(Organization.objects.get(pk=ltd.pk), ag, actor=ada),
            pause="biwak.projects.operations._read_again",
        )
        self.assertEqual(race.errors, {})
        dora = User.objects.get(email="dora@ltd.example")
        self.assertEqual(dora.organization, ag)
        self.assertTrue(invited.memberships.filter(user=dora))


class GoneMeanwhileTest(TestCase):
    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        self.ltd = organization("Example Ltd")
        self.ag = organization("Example AG")
        self.website = project("Website", members=[self.ada])
        self.client.force_login(self.ada)

    def merged_meanwhile(self):
        real = project_ops.invite_people

        def invite_people(*args, **kwargs):
            with locks.meanwhile():
                org_ops.merge(
                    Organization.objects.get(pk=self.ltd.pk), self.ag, actor=self.ada
                )
            return real(*args, **kwargs)

        return mock.patch.object(project_ops, "invite_people", invite_people)

    def test_invited_into_an_organization_merged_meanwhile(self):
        """``lock_joined()``'s refusal is a ``ValidationError``, which the
        invitation didn't catch: a 500. Now that row's error."""
        with self.merged_meanwhile():
            response = self.client.post(
                reverse("invite_people"),
                {
                    "projects": [self.website.pk],
                    "notify": "default",
                    "person-TOTAL_FORMS": "1",
                    "person-INITIAL_FORMS": "0",
                    "person-MIN_NUM_FORMS": "1",
                    "person-MAX_NUM_FORMS": "50",
                    "person-0-email": "dora@example.net",
                    "person-0-full_name": "Dora Example",
                    "person-0-organization": "Example Ltd",
                    "person-0-is_client": "1",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Example Ltd was merged into another one or deleted meanwhile."
        )
        self.assertFalse(User.objects.filter(email="dora@example.net"))

    def test_the_operation(self):
        with (
            self.merged_meanwhile(),
            self.assertRaises(project_ops.InvitationErrors) as caught,
        ):
            project_ops.invite_people(
                [self.website],
                [
                    {
                        "email": "dora@example.net",
                        "full_name": "Dora Example",
                        "organization": self.ltd,
                    }
                ],
                actor=self.ada,
            )
        self.assertEqual(
            caught.exception.errors,
            {0: "Example Ltd was merged into another one or deleted meanwhile."},
        )


class SameAddressTwiceTest(TransactionTestCase):
    def test_the_same_new_address_invited_twice_at_once(self):
        """Both found no account; the second's creation failed at the
        index (``accounts_user_email_ci``): a 500. The second adds the
        person the first made, as somebody who has an account (decided
        2026-12-04 by the user, verification round 16)."""
        ada = person("Ada", is_admin=True)
        one = project("One", members=[ada])
        two = project("Two", members=[ada])
        row = {"email": "dora@example.net", "full_name": "Dora Example"}
        results = {}

        def second():
            results["second"] = project_ops.invite_people(
                [two], [{**row, "email": "Dora@example.net"}], actor=ada
            )

        race = Race(
            lambda: project_ops.invite_people([one], [row], actor=ada),
            second,
            pause="biwak.projects.operations.add_member",
        )
        self.assertEqual(race.errors, {})
        dora = User.objects.get(email__iexact="dora@example.net")
        self.assertEqual(
            set(dora.memberships.values_list("project__name", flat=True)),
            {"One", "Two"},
        )
        [invited] = results["second"]
        self.assertEqual(invited.user, dora)
        self.assertFalse(invited.created)
        self.assertEqual(invited.added_to, [two])


class TwoNewAddressesTest(TransactionTestCase):
    def test_in_opposite_orders_at_once(self):
        """Two invitations of the same two new addresses in opposite row
        orders: each waited at the email index for the other's insert, a
        deadlock, a 500 (found 2026-12-04, verification round 17). An
        invitation locks its new addresses first, sorted (decided
        2026-12-04 by the user): the second waits, then adds them."""
        ada = person("Ada", is_admin=True)
        one = project("One", members=[ada])
        two = project("Two", members=[ada])
        dora = {"email": "dora@example.net", "full_name": "Dora Example"}
        eve = {"email": "Eve@example.net", "full_name": "Eve Example"}
        race = Race(
            lambda: project_ops.invite_people([one], [dora, eve], actor=ada),
            lambda: project_ops.invite_people(
                [two], [{**eve, "email": "eve@example.net"}, dora], actor=ada
            ),
            pause="biwak.projects.operations.add_member",
        )
        self.assertEqual(race.errors, {})
        for email in ["dora@example.net", "eve@example.net"]:
            user = User.objects.get(email__iexact=email)
            self.assertEqual(
                set(user.memberships.values_list("project__name", flat=True)),
                {"One", "Two"},
            )


class CreatedMeanwhileTest(TestCase):
    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        self.website = project("Website", members=[self.ada])
        self.client.force_login(self.ada)

    def meanwhile(self, change):
        """``change`` committed by somebody else before the invite page
        takes its locks"""
        real = invitations.lock_addresses

        def lock_addresses(emails):
            with locks.meanwhile():
                change()
            return real(emails)

        return mock.patch.object(invitations, "lock_addresses", lock_addresses)

    def test_a_new_organization(self):
        """The form saw no "Beta Ltd" and the row ticked "Create"; created
        meanwhile, ``create_organization()``'s ``ValidationError`` was a
        500 (found 2026-12-04, verification round 17). The row's error, to
        pick it (decided 2026-12-04 by the user)."""
        with self.meanwhile(lambda: organization("beta ltd")):
            response = self.client.post(
                reverse("invite_people"),
                invite_data(
                    [self.website],
                    {
                        "email": "dora@example.net",
                        "organization": "Beta Ltd",
                        "create_organization": "on",
                    },
                ),
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Beta Ltd was created meanwhile: pick it.")
        self.assertFalse(User.objects.filter(email="dora@example.net"))

    def test_the_person(self):
        """Invited meanwhile by somebody else into another organization:
        the row created its new one for nobody and said nothing, the
        person stayed as the first invitation made them (found
        2026-12-04, the risks of verification round 17). Now as for
        anybody with an account: no organization created, and a message
        naming theirs."""
        ag = organization("Example AG")
        other = project("Other", members=[self.ada])
        with self.meanwhile(
            lambda: project_ops.invite_people(
                [other],
                [
                    {
                        "email": "dora@example.net",
                        "full_name": "Dora Example",
                        "organization": ag,
                    }
                ],
                actor=self.ada,
            )
        ):
            response = self.client.post(
                reverse("invite_people"),
                invite_data(
                    [self.website],
                    {
                        "email": "dora@example.net",
                        "full_name": "Dora Example",
                        "organization": "Beta Ltd",
                        "create_organization": "on",
                    },
                ),
                follow=True,
            )
        self.assertContains(
            response, "Dora Example has an account already and stays with Example AG."
        )
        self.assertFalse(Organization.objects.filter(name="Beta Ltd"))
        dora = User.objects.get(email="dora@example.net")
        self.assertEqual(dora.organization, ag)
        self.assertTrue(self.website.memberships.filter(user=dora))


class AdminAddingTest(TransactionTestCase):
    def test_an_address_an_invitation_creates_at_once(self):
        """The Django admin's form found the address free, the insert
        failed at the index (``accounts_user_email_ci``): an
        ``IntegrityError``, a 500 (found 2026-12-04, verification round
        17). It takes the address's lock first and checks again: the
        address is taken."""
        root = person("Root", is_admin=True)
        website = project("Website", members=[root])
        self.client.force_login(root)
        responses = []
        race = Race(
            lambda: project_ops.invite_people(
                [website],
                [{"email": "finn@example.net", "full_name": "Finn Example"}],
                actor=root,
            ),
            lambda: responses.append(
                self.client.post(
                    reverse("admin:accounts_user_add"),
                    {
                        "email": "Finn@example.net",
                        "full_name": "Finn Twin",
                        "short_name": "",
                        "language": "",
                        "is_client": "on",
                        "is_active": "on",
                    },
                    follow=True,
                )
            ),
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(
            User.objects.filter(email__iexact="finn@example.net").count(), 1
        )
        self.assertContains(
            responses[0],
            "Another account has this address already (capitals don&#x27;t count).",
        )


class WithdrawnMeanwhileTest(TransactionTestCase):
    def test_withdrawn_between_the_read_and_the_invitation(self):
        """The invite page reads who has an account under the addresses'
        locks: their rows create no organization. A withdrawal in between
        deleted the person, and the invitation created them anew without
        the organization the row named (found 2026-12-05, the risks of
        verification round 18). Withdrawing takes the address's lock
        first: it waits for the invitation, and withdraws it as made."""
        ada = person("Ada", is_admin=True)
        other = project("Other", members=[ada])
        website = project("Website", members=[ada])
        [invited] = project_ops.invite_people(
            [other],
            [{"email": "dora@example.net", "full_name": "Dora Example"}],
            actor=ada,
        )
        client = Client()
        client.force_login(ada)
        responses = []
        race = Race(
            lambda: responses.append(
                client.post(
                    reverse("invite_people"),
                    invite_data(
                        [website],
                        {
                            "email": "dora@example.net",
                            "full_name": "Dora Example",
                            "organization": "Beta Ltd",
                            "create_organization": "on",
                        },
                    ),
                )
            ),
            lambda: project_ops.withdraw_invitation(
                User.objects.get(pk=invited.user.pk), actor=ada
            ),
            # After the page's read of who has an account
            pause="biwak.projects.operations.invite_people",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 302)
        self.assertFalse(
            User.objects.filter(email="dora@example.net", organization=None)
        )


class AddressChangedMeanwhileTest(TransactionTestCase):
    def test_changed_in_the_admin_between_the_read_and_the_invitation(self):
        """The invite page reads who has an account under the addresses'
        locks: their rows create no organization. The Django admin
        changing that person's address locked only the new one: the
        invitation created a person at the old address without the
        organization the row named (found 2026-12-07, the risks of
        verification round 19). It locks the old address too: it waits
        for the invitation, which adds the person as they were."""
        ada = person("Ada", is_admin=True)
        website = project("Website", members=[ada])
        dora = person("Dora", client=True)
        client, admin = Client(), Client()
        client.force_login(ada)
        admin.force_login(ada)
        responses = []
        race = Race(
            lambda: responses.append(
                client.post(
                    reverse("invite_people"),
                    invite_data(
                        [website],
                        {
                            "email": "dora@example.org",
                            "full_name": "Dora Example",
                            "organization": "Beta Ltd",
                            "create_organization": "on",
                        },
                    ),
                )
            ),
            lambda: responses.append(
                admin.post(
                    f"/admin/accounts/user/{dora.pk}/change/",
                    {
                        "email": "dora@example.net",
                        "full_name": dora.full_name,
                        "short_name": "",
                        "language": "",
                        "is_client": "on",
                        "organization": dora.organization_id,
                        "is_active": "on",
                        "mail_undeliverable_at_0": "",
                        "mail_undeliverable_at_1": "",
                    },
                )
            ),
            # After the page's read of who has an account
            pause="biwak.projects.operations.invite_people",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual([r.status_code for r in responses], [302, 302])
        self.assertFalse(User.objects.filter(email="dora@example.org"))
        dora.refresh_from_db()
        self.assertEqual(dora.email, "dora@example.net")
        self.assertTrue(website.memberships.filter(user=dora))
