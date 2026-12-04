"""Invitations meeting other changes of the same people and organizations
(found 2026-12-04, verification round 16)"""

from django.test import TransactionTestCase, override_settings

from biwak.accounts.models import User
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import operations as project_ops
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
