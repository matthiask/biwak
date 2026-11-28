"""A former staff member made a client changes only what clients may create
(to-dos, comments, messages), not the lists, folders, docs and files they
created as staff (decided 2026-11-28 by the user, verification round 2;
specs/access.md)"""

import datetime as dt
import importlib

from django.db import connection
from django.test import TestCase
from django.utils import timezone

from biwak.accounts.models import User
from biwak.items import operations as ops
from biwak.organizations import operations as org_ops
from biwak.test_utils import organization, person, project


def made_client(user, actor):
    """What the Django admin does (``UserAdmin.save_model()``)"""
    user.is_client = True
    user.organization = organization("Example Client Ltd")
    user.save()
    org_ops.made_client(user, actor=actor)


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

    def test_backfill(self):
        """From the audit log: when ``is_client`` was last ticked"""
        made_client(self.gil, self.root)
        User.objects.update(client_since=None)
        backfill = importlib.import_module(
            "biwak.accounts.migrations.0031_client_since"
        ).backfill
        with connection.schema_editor() as schema_editor:
            backfill(None, schema_editor)
        self.gil.refresh_from_db()
        self.assertIsNotNone(self.gil.client_since)
        self.assertFalse(ops.can_change(self.gil, self.doc))
        # Clients from the start have none
        cleo = person("Cleo", client=True)
        cleo.refresh_from_db()
        self.assertIsNone(cleo.client_since)
