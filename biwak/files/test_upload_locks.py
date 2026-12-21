"""Files are stored outside the project's lock (decided 2026-11-29 by the
user, specs/access.md "One lock per project", specs/files.md): storing a
large file mustn't hold up everybody else's changes in the project. The
lock is taken to create the item or version; a file stored for a refused
upload is deleted again."""

from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase

from biwak.files import attachments, operations as file_ops
from biwak.files.models import Attachment
from biwak.files.test_attachments import PNG
from biwak.forwarding import operations as forwarding
from biwak.forwarding.models import ForwardedFile
from biwak.forwarding.support import sample
from biwak.items import operations as ops
from biwak.items.models import Item, Kind, Status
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


class LiveDocUploadMovedMeanwhileTest(TestCase):
    """The editor's attachment is saved in the project the doc is in under
    the lock, not the one the request read (verification round 10)"""

    def setUp(self):
        self.ada = person("Ada")
        self.p = project(members=[self.ada])
        self.other = project("Other", members=[self.ada])
        self.doc = ops.create_doc(project=self.p, title="Minutes", creator=self.ada)

    def test_attachment_row_in_the_docs_project_under_its_lock(self):
        real_stored, real_save = attachments.stored, Attachment.save
        seen = {}

        def stored(**kwargs):
            # Another request moves the doc while the file is uploaded
            with locks.meanwhile():
                ops.move_to_project(
                    Item.objects.get(pk=self.doc.pk), project=self.other, actor=self.ada
                )
            return real_stored(**kwargs)

        def save(self_, *args, **kwargs):
            seen["taken"] = locks.taken()
            return real_save(self_, *args, **kwargs)

        self.client.force_login(self.ada)
        with (
            mock.patch.object(attachments, "stored", stored),
            mock.patch.object(Attachment, "save", save),
        ):
            response = self.client.post(
                f"/projects/{self.p.pk}/attachments/?item={self.doc.pk}",
                {"file": SimpleUploadedFile("photo.png", PNG)},
            )
        self.assertEqual(response.status_code, 201)
        attachment = Attachment.objects.get(key=response.json()["key"])
        self.assertEqual(Item.objects.get(pk=self.doc.pk).project_id, self.other.pk)
        self.assertEqual(
            (attachment.item_id, attachment.project_id, self.other.pk in seen["taken"]),
            (self.doc.pk, self.other.pk, True),
        )


class LiveDocUploadTrashedMeanwhileTest(TestCase):
    """The editor's attachment into a doc trashed while the file was
    stored is refused under the lock, as the doc's other writes
    (``_refuse_unwritable()``; found 2026-12-18, verification round 36:
    linked to the trashed doc), and its file deleted again"""

    def test_refused(self):
        ada = person("Ada")
        p = project(members=[ada])
        doc = ops.create_doc(project=p, title="Minutes", creator=ada)
        real_stored = attachments.stored
        files = []

        def stored(**kwargs):
            with locks.meanwhile():
                ops.trash(Item.objects.get(pk=doc.pk), actor=ada)
            attachment = real_stored(**kwargs)
            files.append((attachment.file.storage, attachment.file.name))
            return attachment

        self.client.force_login(ada)
        with mock.patch.object(attachments, "stored", stored):
            response = self.client.post(
                f"/projects/{p.pk}/attachments/?item={doc.pk}",
                {"file": SimpleUploadedFile("photo.png", PNG)},
            )
        self.assertEqual(response.status_code, 410)
        self.assertFalse(Attachment.objects.filter(item=doc).exists())
        storage, name = files[0]
        self.assertFalse(storage.exists(name))


class SeveralFilesOnTheUploadPageTest(TestCase):
    """The upload page (without JavaScript) takes several files: all are
    stored before the first takes the lock, which the request holds until
    its end (found 2026-11-29, verification round 11: the second and
    later were stored holding it)"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.client.force_login(self.ada)
        self.stored = []

    def post(self, folder=None):
        real = attachments.store

        def store(fieldfile, name, file):
            held = self.project.pk in locks.held()
            real(fieldfile, name, file)
            self.stored.append((held, fieldfile.storage, fieldfile.name))

        with mock.patch.object(attachments, "store", store):
            return self.client.post(
                f"/projects/{self.project.pk}/files/new/"
                + (f"?folder={folder.pk}" if folder else ""),
                {
                    "files": [
                        SimpleUploadedFile("one.txt", b"1"),
                        SimpleUploadedFile("two.txt", b"2"),
                        SimpleUploadedFile("three.txt", b"3"),
                    ]
                },
            )

    def test_stored_outside_the_lock(self):
        response = self.post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual([held for held, _s, _n in self.stored], [False] * 3)
        self.assertEqual(
            sorted(Item.objects.filter(kind=Kind.FILE).values_list("title", flat=True)),
            ["one.txt", "three.txt", "two.txt"],
        )
        self.assertTrue(all(storage.exists(name) for _h, storage, name in self.stored))

    def test_refused_the_files_are_deleted(self):
        """Into a folder trashed after the request read it: each refused,
        the files stored for them go again"""
        folder = ops.create_folder(
            project=self.project, title="Plans", creator=self.ada
        )
        real = ops.create_upload

        def trashed_meanwhile(**kwargs):
            if not Item.objects.filter(pk=folder.pk, status=Status.TRASHED).exists():
                with locks.meanwhile():
                    ops.trash(Item.objects.get(pk=folder.pk), actor=self.ada)
            return real(**kwargs)

        with mock.patch.object(ops, "create_upload", trashed_meanwhile):
            response = self.post(folder)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Item.objects.filter(kind=Kind.FILE).exists())
        self.assertEqual(len(self.stored), 3)
        self.assertFalse(any(storage.exists(name) for _h, storage, name in self.stored))
