"""The risks of verification round 10, checked (2026-11-29)"""

from django.test import TransactionTestCase

from biwak.activity.models import Subscription
from biwak.checkins import operations as checkins
from biwak.checkins.support import MONDAY_9, at
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import operations as project_ops
from biwak.test_utils import organization, person, project


class OpenedWhileAccessChangesTest(TransactionTestCase):
    """A limited project made all-access again while somebody asked on its
    check-in changes their access: the access change didn't lock the
    project (not all-access when it read the set, nor under the people's
    rows: not committed yet), and making it all-access read them as they
    were before"""

    def test_opened_while_moved_to_an_external_organization(self):
        """Opening subscribed them again (own staff when it read them), and
        the external ended up subscribed to a project they can't open"""
        ada = person("Ada", is_admin=True)
        bob = person("Bob")
        agency = organization("Agency", kind="external")
        p = project("Website", members=[ada])
        question = checkins.create_question(
            project=p, title="How are you?", creator=ada,
            people=[ada, bob], now=at("2027-03-19 12:00"), **MONDAY_9,
        )  # fmt: skip
        project_ops.update_project(p, actor=ada, is_all_access=False)
        self.assertFalse(Subscription.objects.filter(user=bob, item=question))
        race = Race(
            lambda: org_ops.set_organization(bob, agency, actor=ada),
            lambda: project_ops.update_project(
                type(p).objects.get(pk=p.pk), actor=ada, is_all_access=True
            ),
            pause="biwak.organizations.operations.access_changed",
        )
        self.assertEqual(race.errors, {})
        bob.refresh_from_db()
        self.assertTrue(bob.is_external)
        self.assertFalse(Subscription.objects.filter(user=bob, item=question))

    def test_opened_while_becoming_own_staff(self):
        """The other way round: both read the other's change before it
        committed, and the person, own staff again, wasn't subscribed
        again to the question they see again"""
        ada = person("Ada", is_admin=True)
        bob = person("Bob")
        agency = organization("Agency", kind="external")
        p = project("Website", members=[ada])
        question = checkins.create_question(
            project=p, title="How are you?", creator=ada,
            people=[ada, bob], now=at("2027-03-19 12:00"), **MONDAY_9,
        )  # fmt: skip
        project_ops.update_project(p, actor=ada, is_all_access=False)
        org_ops.set_organization(bob, agency, actor=ada)
        self.assertFalse(Subscription.objects.filter(user=bob, item=question))
        own = Organization.objects.own()
        race = Race(
            lambda: project_ops.update_project(
                type(p).objects.get(pk=p.pk), actor=ada, is_all_access=True
            ),
            lambda: org_ops.set_organization(
                type(bob).objects.get(pk=bob.pk), own, actor=ada
            ),
            pause="biwak.projects.operations.record",
        )
        self.assertEqual(race.errors, {})
        bob.refresh_from_db()
        self.assertTrue(bob.sees_all_access)
        self.assertTrue(Subscription.objects.filter(user=bob, item=question))
