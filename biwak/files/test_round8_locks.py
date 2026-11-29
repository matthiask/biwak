"""Files and docs under the locks, verification round 8 (2026-11-29):
a new version of a file trashed meanwhile, the typing saved before
taking access away in the one lock order (specs/files.md,
specs/access.md)"""

from django.core.files.base import ContentFile
from django.test import TestCase, TransactionTestCase

from biwak.files import operations
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("project", "parent").get(pk=item.pk)


class ReplaceTrashedMeanwhileTest(TestCase):
    """``replace_upload`` didn't check the file's status under the lock: a
    new version on a trashed file"""

    def setUp(self):
        self.ada = person("Ada")
        p = project(members=[self.ada])
        self.item = ops.create_upload(
            project=p, file=ContentFile(b"x", name="plan.txt"), creator=self.ada
        )

    def test_the_operation(self):
        stale = fresh(self.item)
        ops.trash(fresh(self.item), actor=self.ada)
        with self.assertRaises(ops.Gone):
            operations.replace_upload(
                stale, ContentFile(b"y", name="plan.txt"), actor=self.ada
            )
        self.assertEqual(self.item.upload.versions.count(), 1)

    def test_the_page(self):
        from biwak.items.test_checked_under_locks import meanwhile

        self.client.force_login(self.ada)
        with meanwhile(
            operations,
            "replace_upload",
            lambda: ops.trash(fresh(self.item), actor=self.ada),
        ):
            response = self.client.post(
                f"/files/{self.item.pk}/replace/",
                {"file": ContentFile(b"y", name="plan.txt")},
            )
        self.assertRedirects(response, self.item.get_absolute_url(), 302, 404)
        self.assertEqual(self.item.upload.versions.count(), 1)


class SaveTypingLockOrderTest(TransactionTestCase):
    def test_typing_in_two_projects_while_a_doc_moves(self):
        """``save_typing(people=)`` saved each doc in turn, locking a
        project's row with its event before the next doc's rows: a doc
        moving between the two projects deadlocked with it"""
        from biwak.collab import live, ytext

        ada = person("Ada")
        first = project("First", members=[ada])
        second = project("Second", members=[ada])
        typed = ops.create_doc(
            project=second, title="Typed", content="Text", creator=ada
        )
        moving = ops.create_doc(
            project=first, title="Moving", content="Text", creator=ada
        )
        for doc in [typed, moving]:
            live.prepare(doc.pk)
            live.append(
                doc.pk, ytext.edit(live.load(doc.pk), "# Doc\n\nText and more"), ada
            )
        race = Race(
            lambda: ops.move_to_project(fresh(moving), project=second, actor=ada),
            lambda: operations.save_typing(people=[ada]),
            # Holding both projects' locks (one lock per project)
            pause="biwak.items.operations._save_typing",
        )
        self.assertEqual({k: repr(e)[:200] for k, e in race.errors.items()}, {})
