"""Adding people while another admin changes their access (found
2026-12-07, verification round 19)"""

from django.test import TransactionTestCase, override_settings

from biwak.accounts.models import User
from biwak.items.test_lock_order import Race
from biwak.organizations import activation
from biwak.organizations.models import Organization
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.test_utils import person, project


def fresh(user):
    return User.objects.get(pk=user.pk)


@override_settings(CHECK_LOCK_ORDER=False)
class AddedWhileDeactivatedTest(TransactionTestCase):
    """The invitation locks the person's row, then the actor's (``FOR KEY
    SHARE``, the foreign keys of the membership and the event, checked at
    the commit); deactivating locked every active admin's row ``FOR
    UPDATE`` before the person's: a deadlock. The admins' rows are locked
    ``FOR NO KEY UPDATE`` now, which a foreign key doesn't wait for."""

    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        self.bea = person("Bea", is_admin=True)
        self.cleo = person("Cleo", client=True)

    def test_new_project_with_the_person(self):
        race = Race(
            lambda: project_ops.create_project(
                name="Camp", actor=fresh(self.ada), members=[fresh(self.cleo)]
            ),
            lambda: activation.deactivate([fresh(self.cleo)], actor=fresh(self.bea)),
            pause="biwak.projects.locks.lock_created",
        )
        self.assertEqual(race.errors, {})
        camp = Project.objects.get(name="Camp")
        self.assertTrue(Membership.objects.filter(project=camp, user=self.cleo))
        self.assertFalse(fresh(self.cleo).is_active)

    def test_inviting_the_person(self):
        website = project("Website", members=[self.ada])
        race = Race(
            lambda: project_ops.invite_people(
                [website],
                [{"email": self.cleo.email, "full_name": ""}],
                actor=fresh(self.ada),
            ),
            lambda: activation.deactivate([fresh(self.cleo)], actor=fresh(self.bea)),
            pause="biwak.projects.operations._invitee",
        )
        self.assertEqual(race.errors, {})
        self.assertTrue(Membership.objects.filter(project=website, user=self.cleo))
        self.assertFalse(fresh(self.cleo).is_active)


class OwnStaffWaitingTest(TransactionTestCase):
    """Inviting own staff waiting to be activated while an all-access
    project is created: ``activate()``'s own ``lock_access()`` found the
    new project and locked it after the invitation's rows and writes (a
    ``LockOrderError``; found 2026-12-07, verification round 19)"""

    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        self.bea = person("Bea", is_admin=True)
        self.wim = User.objects.create_user(
            "wim@own.example",
            full_name="Wim Example",
            is_client=False,
            organization=Organization.objects.own(),
            is_active=False,
        )

    def race(self, first):
        race = Race(
            first,
            lambda: project_ops.create_project(name="Other", actor=fresh(self.bea)),
            pause="biwak.organizations.activation.activate",
            # The new project is meant to be there before activating: it
            # takes nothing the invitation holds so far
            waits=False,
        )
        self.assertEqual(race.errors, {})
        self.assertTrue(fresh(self.wim).is_active)
        self.assertTrue(Project.objects.filter(name="Other").exists())

    def test_inviting(self):
        website = project("Website", members=[self.ada])
        self.race(
            lambda: project_ops.invite_people(
                [website],
                [{"email": self.wim.email, "full_name": ""}],
                actor=fresh(self.ada),
            )
        )
        self.assertTrue(Membership.objects.filter(project=website, user=self.wim))

    def test_new_project_rows(self):
        self.race(
            lambda: project_ops.create_project(
                name="Camp",
                actor=fresh(self.ada),
                invite=[{"email": self.wim.email, "full_name": ""}],
            )
        )
        camp = Project.objects.get(name="Camp")
        self.assertTrue(Membership.objects.filter(project=camp, user=self.wim))
