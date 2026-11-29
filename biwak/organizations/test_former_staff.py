"""A former staff member made a client changes only what clients may create
(to-dos, comments, messages), not the lists, folders, docs and files they
created as staff (decided 2026-11-28 by the user, verification round 2;
specs/access.md)"""

import datetime as dt
import importlib

from django.db import connection
from django.test import TestCase
from django.utils import timezone

from biwak.items import operations as ops
from biwak.organizations import operations as org_ops
from biwak.test_utils import organization, person, project


def made_client(user, actor):
    """What the Django admin does (``UserAdmin.save_model()``)"""
    user.is_client = True
    user.organization = organization("Example Client Ltd")
    user.save()
    org_ops.made_client(user, actor=actor)


def made_staff(user):
    """What the Django admin does (``UserAdmin.save_model()``)"""
    from biwak.organizations.models import Organization

    user.is_client = False
    user.organization = Organization.objects.own()
    user.save()
    org_ops.made_staff(user)


class FormerStaffTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.gil = person("Gil")
        self.website = project("Website", members=[self.gil])
        gil = self.gil
        self.todolist = ops.create_list(
            project=self.website, title="Launch", creator=gil, visible=True
        )
        self.folder = ops.create_folder(
            project=self.website, title="Designs", creator=gil, visible=True
        )
        self.doc = ops.create_doc(
            project=self.website, title="Brief", creator=gil, visible=True
        )
        self.message = ops.create_message(
            project=self.website, title="Hello", creator=gil, visible=True
        )
        self.todo = ops.create_todo(todolist=self.todolist, title="Copy", creator=gil)

    def test_only_what_clients_create(self):
        made_client(self.gil, self.root)
        self.gil.refresh_from_db()
        for item in [self.todolist, self.folder, self.doc]:
            with self.subTest(item=item):
                self.assertFalse(ops.can_change(self.gil, item))
        for item in [self.message, self.todo]:
            with self.subTest(item=item):
                self.assertTrue(ops.can_change(self.gil, item))

    def test_the_pages(self):
        made_client(self.gil, self.root)
        self.client.force_login(self.gil)
        response = self.client.post(
            f"/lists/{self.todolist.pk}/edit/", {"title": "Renamed"}
        )
        self.assertEqual(response.status_code, 403)
        self.todolist.refresh_from_db()
        self.assertEqual(self.todolist.title, "Launch")

    def test_what_a_client_created_as_one_stays_theirs(self):
        # Imported from Basecamp, where clients create docs (specs/access.md:
        # "also what they created before that rule")
        cleo = person("Cleo", client=True)
        doc = ops.create_doc(
            project=self.website, title="Notes", creator=cleo, visible=True
        )
        self.assertTrue(ops.can_change(cleo, doc))
        # Gil's doc made after becoming a client (an import's)
        made_client(self.gil, self.root)
        later = ops.create_doc(
            project=self.website, title="Later", creator=self.gil, visible=True
        )
        self.gil.refresh_from_db()
        self.assertTrue(ops.can_change(self.gil, later))

    def test_files_of_the_organization(self):
        """A file the former staff member uploaded as staff isn't a client's
        upload their organization's clients change"""
        made_client(self.gil, self.root)
        cleo = person("Cleo", client=True)
        self.assertEqual(cleo.organization_id, self.gil.organization_id)
        upload = ops.create_doc(
            project=self.website, title="Old", creator=self.gil, visible=True
        )
        upload.kind = "file"
        upload.created_at = timezone.now() - dt.timedelta(days=1)
        upload.save()
        self.assertFalse(ops.can_change(cleo, upload))

    def test_a_client_made_staff_and_client_again(self):
        """Keeps what they created as a client: only what they created as
        staff is staff's (decided 2026-11-28 by the user, verification
        round 2; round 4: it all was)"""
        made_client(self.gil, self.root)
        as_client = ops.create_doc(
            project=self.website, title="As a client", creator=self.gil, visible=True
        )
        made_staff(self.gil)
        as_staff = ops.create_doc(
            project=self.website, title="As staff", creator=self.gil, visible=True
        )
        made_client(self.gil, self.root)
        self.gil.refresh_from_db()
        self.assertTrue(ops.can_change(self.gil, as_client))
        self.assertFalse(ops.can_change(self.gil, as_staff))
        self.assertFalse(ops.can_change(self.gil, self.doc))

    def test_backfill(self):
        """From the audit log: the periods between unticking and ticking
        ``is_client``"""
        made_client(self.gil, self.root)
        made_staff(self.gil)
        made_client(self.gil, self.root)
        migration = importlib.import_module(
            "biwak.accounts.migrations.0032_staff_periods"
        )
        periods = migration.audited_periods(connection)
        # One transaction: the audit log's times are all the same
        self.assertEqual(
            [[start is None, end is None] for start, end in periods[self.gil.pk]],
            [[True, False], [False, False]],
        )
        # Clients from the start have none
        cleo = person("Cleo", client=True)
        self.assertNotIn(cleo.pk, periods)

    def test_periods(self):
        periods_of = importlib.import_module(
            "biwak.accounts.migrations.0032_staff_periods"
        ).periods_of
        t1, t2, t3 = (dt.datetime(2026, 11, day, tzinfo=dt.UTC) for day in (1, 2, 3))
        self.assertEqual(
            periods_of([(t1, True), (t2, False), (t3, True)]),
            [[None, t1.isoformat()], [t2.isoformat(), t3.isoformat()]],
        )
        self.assertEqual(periods_of([(t1, False)]), [[t1.isoformat(), None]])
