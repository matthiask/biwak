"""Invitations meeting other changes of the same people and organizations
(found 2026-12-04, verification round 16)"""

from unittest import mock

from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from biwak.accounts.models import User
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import locks, operations as project_ops
from biwak.test_utils import organization, person, project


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
