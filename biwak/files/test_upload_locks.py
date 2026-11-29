"""Files are stored outside the project's lock (decided 2026-11-29 by the
user, specs/access.md "One lock per project", specs/files.md): storing a
large file mustn't hold up everybody else's changes in the project. The
lock is taken to create the item or version; a file stored for a refused
upload is deleted again."""

from unittest import mock

from django.core.files.base import ContentFile
from django.test import TransactionTestCase

from biwak.files import attachments, operations as file_ops
from biwak.forwarding import operations as forwarding
from biwak.forwarding.models import ForwardedFile
from biwak.forwarding.support import sample
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects import locks
from biwak.test_utils import person, project


def upload(name="plan.pdf"):
    return ContentFile(b"%PDF-1.4 plan", name=name)


class StoredOutsideTheLockTest(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.stored = []

    def spying(self):
        """Notes for every file stored whether the project's lock was held
        then, and its storage and name"""
        real = attachments.store

        def store(fieldfile, name, file):
            held = self.project.pk in locks.held()
            real(fieldfile, name, file)
            self.stored.append((held, fieldfile.storage, fieldfile.name))

        return mock.patch.object(attachments, "store", store)

    def assertStoredOutside(self):
        self.assertTrue(self.stored)
        self.assertEqual(
            [held for held, _s, _n in self.stored], [False] * len(self.stored)
        )

    def test_a_new_file(self):
        with self.spying():
            item = ops.create_upload(
                project=self.project, file=upload(), creator=self.ada
            )
        self.assertStoredOutside()
        version = item.upload.versions.get()
        self.assertTrue(version.file.storage.exists(version.file.name))

    def test_a_new_file_in_a_folder(self):
        folder = ops.create_folder(
            project=self.project, title="Plans", creator=self.ada
        )
        with self.spying():
            item = ops.create_upload(
                project=self.project, file=upload(), creator=self.ada, parent=folder
            )
        self.assertStoredOutside()
        self.assertEqual(item.parent_id, folder.pk)

    def test_a_new_version(self):
        item = ops.create_upload(project=self.project, file=upload(), creator=self.ada)
        with self.spying():
            file_ops.replace_upload(
                Item.objects.get(pk=item.pk), upload("plan-2.pdf"), actor=self.ada
            )
        self.assertStoredOutside()
        self.assertEqual(item.upload.versions.count(), 2)

    def test_a_forwarded_mails_files(self):
        mail = forwarding.store(self.ada, sample("outlook_en.eml"))
        self.assertTrue(ForwardedFile.objects.filter(mail=mail).exists())
        with self.spying():
            forwarding.file_as_message(
                mail, project=self.project, title="Quote", actor=self.ada
            )
        self.assertStoredOutside()

    def test_refused_the_file_is_deleted(self):
        """Into a folder trashed after the request read it: ``Gone``, and
        the file stored for it goes again"""
        folder = ops.create_folder(
            project=self.project, title="Plans", creator=self.ada
        )
        stale = Item.objects.get(pk=folder.pk)
        ops.trash(Item.objects.get(pk=folder.pk), actor=self.ada)
        with self.spying(), self.assertRaises(ops.Gone):
            ops.create_upload(
                project=self.project, file=upload(), creator=self.ada, parent=stale
            )
        self.assertEqual(len(self.stored), 1)
        _held, storage, name = self.stored[0]
        self.assertFalse(storage.exists(name))
