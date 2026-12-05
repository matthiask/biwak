import datetime as dt

from django.utils import timezone

from biwak.files.models import Attachment
from biwak.forwarding import operations
from biwak.forwarding.test_operations import FilingTestCase
from biwak.items import operations as ops


class AttachedInCodeTest(FilingTestCase):
    """A file ``attach()`` linked in code goes once its key is in no text
    at all, in code or not, and stays while it's still in code (decided
    2026-12-05 by the user, verification round 18: never marked unused,
    it stayed for good)"""

    def filed(self):
        forwarded = self.forwarded()
        forwarded.text = "```\n" + forwarded.text
        forwarded.save()
        item = operations.file_as_todo(
            forwarded, todolist=self.internal, title="Quote", actor=self.ada
        )
        self.assertEqual(Attachment.objects.filter(item=item).count(), 2)
        return item

    def delete_unused(self):
        ops.delete_unused(now=timezone.now() + dt.timedelta(days=2))

    def test_files_in_code_edited_out_go(self):
        item = self.filed()
        ops.update_todo(item, actor=self.ada, notes="Nothing left")
        self.delete_unused()
        self.assertEqual(Attachment.objects.filter(item=item).count(), 0)

    def test_files_still_in_code_stay(self):
        item = self.filed()
        ops.update_todo(item, actor=self.ada, notes=item.todo.notes + "\nMore")
        self.delete_unused()
        self.assertEqual(Attachment.objects.filter(item=item).count(), 2)
        self.assertFalse(
            Attachment.objects.filter(item=item, unused_since__isnull=False).exists()
        )

    def test_put_back_in_code_before_the_night(self):
        item = self.filed()
        notes = item.todo.notes
        ops.update_todo(item, actor=self.ada, notes="Nothing left")
        self.assertEqual(
            Attachment.objects.filter(item=item, unused_since__isnull=False).count(),
            2,
        )
        ops.update_todo(item, actor=self.ada, notes=notes)
        self.delete_unused()
        self.assertEqual(Attachment.objects.filter(item=item).count(), 2)

    def test_kept_by_a_comment_in_code(self):
        item = self.filed()
        keys = list(Attachment.objects.filter(item=item).values_list("key", flat=True))
        comment = ops.add_comment(
            item,
            author=self.ada,
            content="`" + " ".join(f"attachment:{key}" for key in keys) + "`",
        )
        ops.update_todo(item, actor=self.ada, notes="Nothing left")
        self.delete_unused()
        self.assertEqual(Attachment.objects.filter(item=item).count(), 2)
        ops.edit_comment(comment, actor=self.ada, content="Gone too")
        self.delete_unused()
        self.assertEqual(Attachment.objects.filter(item=item).count(), 0)

    def test_files_typed_into_code_still_go(self):
        """Round 16's rule for the others: in code isn't used"""
        from biwak.files.test_attachments import upload

        item = ops.create_todo(todolist=self.internal, title="Plan", creator=self.ada)
        file = upload(self.project, self.ada, name="plan.pdf")
        ops.update_todo(item, actor=self.ada, notes=file.markdown)
        ops.update_todo(item, actor=self.ada, notes=f"`{file.markdown}`")
        self.delete_unused()
        self.assertFalse(Attachment.objects.filter(pk=file.pk).exists())


class MovedMeanwhileTest(FilingTestCase):
    """Filing into a list moved to another project after the form read it
    (its files stored in the old one, outside the lock) is refused, so no
    file linked in code stays in the old project (verification round 18's
    risks: ``attach()`` sets no project)"""

    def test_refused(self):
        from biwak.forwarding.models import ForwardedMail
        from biwak.test_utils import project

        forwarded = self.forwarded()
        forwarded.text = "```\n" + forwarded.text
        forwarded.save()
        elsewhere = project(members=[self.ada])
        stale = ops.Item.objects.get(pk=self.internal.pk)
        ops.move_to_project(self.internal, project=elsewhere, actor=self.ada)
        with (
            self.captureOnCommitCallbacks(execute=True),
            self.assertRaises(ops.MovedAway),
        ):
            operations.file_as_todo(
                forwarded, todolist=stale, title="Quote", actor=self.ada
            )
        self.assertFalse(Attachment.objects.exists())
        self.assertTrue(ForwardedMail.objects.filter(pk=forwarded.pk).exists())
