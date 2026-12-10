"""The risks of verification round 10, checked (2026-11-29)"""

import datetime as dt

from django.core.files.base import ContentFile
from django.test import TransactionTestCase
from django.utils import timezone

from biwak.activity.models import Subscription
from biwak.checkins import operations as checkins
from biwak.checkins.support import MONDAY_9, at
from biwak.files import attachments
from biwak.files.models import Attachment
from biwak.items import operations as item_ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import locks, operations as project_ops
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


class MovedInMeanwhileTest(TransactionTestCase):
    """Somebody moved into an organization while it's merged, marked the
    own one or changes its kind: what read its people did so without them
    (their foreign key is checked only at the commit), now they wait for
    each other (``org_ops.lock_joined()``)"""

    def test_merged_while_moving_in(self):
        ada = person("Ada", is_admin=True)
        bob = person("Bob", organization="Bob's Agency")
        source = organization("Agency", kind="external")
        target = organization("Agency AG", kind="external")
        race = Race(
            lambda: org_ops.set_organization(bob, source, actor=ada),
            lambda: org_ops.merge(
                Organization.objects.get(pk=source.pk), target, actor=ada
            ),
            pause="biwak.organizations.operations.access_changed",
        )
        self.assertEqual(race.errors, {})
        bob.refresh_from_db()
        self.assertEqual(bob.organization, target)
        self.assertFalse(Organization.objects.filter(pk=source.pk))

    def test_moving_in_while_merged(self):
        """The other way round: the person moved in after the merge read
        the people, without their projects' locks, and the merge's delete
        failed at the commit (the foreign key)"""
        ada = person("Ada", is_admin=True)
        bob = person("Bob", organization="Bob's Agency")
        source = organization("Agency", kind="external")
        target = organization("Agency AG", kind="external")
        race = Race(
            lambda: org_ops.merge(source, target, actor=ada),
            lambda: org_ops.set_organization(bob, source, actor=ada),
            # After its locks
            pause="biwak.organizations.operations._check_touch",
        )
        self.assertEqual(set(race.errors), {"second"})
        self.assertIn("merged into another one", str(race.errors["second"]))
        bob.refresh_from_db()
        self.assertEqual(bob.organization.name, "Bob's Agency")

    def test_made_external_while_a_client_moves_in(self):
        """Nobody fit the other kind when it was checked: a client in an
        external organization"""
        ada = person("Ada", is_admin=True)
        cleo = person("Cleo", client=True, organization="Cleo's Shop")
        org = organization("Agency")
        race = Race(
            lambda: org_ops.set_organization(cleo, org, actor=ada),
            lambda: org_ops.update_organization(
                Organization.objects.get(pk=org.pk), actor=ada, kind="external"
            ),
        )
        self.assertEqual(set(race.errors), {"second"})
        org.refresh_from_db()
        self.assertEqual(org.kind, "client")

    def test_moving_in_while_marked_the_own_one(self):
        """Marking it read its people without them, and a staff member
        moved a client into what became the own organization, which only
        admins may (and somebody moving in as staff would be own staff
        without the all-access projects' locks)"""
        org = organization("Shop")
        # Admins are always own staff: in the one about to be
        ada = person("Ada", is_admin=True, organization=org)
        max_ = person("Max")
        bob = person("Bob", client=True, organization="Bob's Shop")
        as_read = Organization.objects.get(pk=org.pk)
        race = Race(
            lambda: org_ops.mark_own(org, actor=ada),
            lambda: org_ops.set_organization(bob, as_read, actor=max_),
            # After its locks
            pause="biwak.organizations.operations.unmarked_kind",
        )
        self.assertEqual(set(race.errors), {"second"})
        self.assertIsInstance(race.errors["second"], locks.Busy)
        bob.refresh_from_db()
        self.assertEqual(bob.organization.name, "Bob's Shop")


class LinkedWhileDeletedTest(TransactionTestCase):
    """An attachment left unlinked for a day, linked by a save at the moment
    the daily job deletes the unlinked ones: deleted by its id, linked or
    not"""

    def test_linked_while_deleting_the_unlinked(self):
        ada = person("Ada")
        p = project(members=[ada])
        todolist = item_ops.create_list(project=p, title="Plans", creator=ada)
        todo = item_ops.create_todo(todolist=todolist, title="Draw", creator=ada)
        sketch = attachments.upload(
            project=p, file=ContentFile(b"sketch", name="sketch.txt"), uploaded_by=ada
        )
        Attachment.objects.filter(pk=sketch.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        race = Race(
            lambda: item_ops.update_todo(
                Item.objects.get(pk=todo.pk), actor=ada, notes=sketch.markdown
            ),
            attachments.delete_unlinked,
            # Skips the row being linked (``SKIP LOCKED``): no waiting, the
            # attachment staying shows the lock
            waits=False,
        )
        self.assertEqual(race.errors, {})
        self.assertTrue(Attachment.objects.filter(pk=sketch.pk, item=todo))
