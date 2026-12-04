"""Files edited out of an item's own text are dropped like a comment's,
unless another text of the item still uses them (decided 2026-12-02 by
the user, verification of the risks; specs/files.md, "Attachments in
texts"), once none has for a day (decided 2026-12-03 by the user,
verification round 14: deleted at once, a form open meanwhile saved a dead
reference)"""

import datetime as dt
import io

import time_machine
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from biwak.activity.operations import importing
from biwak.checkins import operations as checkin_ops
from biwak.checkins.models import Answer
from biwak.collab import live
from biwak.files import attachments, operations as file_ops
from biwak.files.models import Attachment
from biwak.files.test_attachments import PNG, upload
from biwak.items import editing, operations as ops
from biwak.items.models import DocVersion, Item
from biwak.test_utils import check_in_answers, person, project


def night(after=None):
    """``fairy_tasks``' deleting a day and a minute after ``after`` (now)"""
    now = (after or timezone.now()) + dt.timedelta(days=1, minutes=1)
    return ops.delete_unused(now=now)


class EditedOutTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.todolist = ops.create_list(
            project=self.project, title="Camp", creator=self.ada
        )
        self.gone = upload(self.project, self.ada, "gone.png")
        self.commented = upload(self.project, self.ada, "commented.png")
        self.text = f"{self.gone.markdown} {self.commented.markdown}"

    def names(self, item):
        return sorted(
            Attachment.objects.filter(item=item).values_list("name", flat=True)
        )

    def check(self, item, edit):
        """``item``'s text has both files; a comment uses one of them; the
        edit takes both out"""
        ops.add_comment(item, author=self.ada, content=self.commented.markdown)
        self.assertEqual(self.names(item), ["commented.png", "gone.png"])
        edit("Nothing")
        # Unused now, still there for a day
        self.assertEqual(self.unused(item), ["gone.png"])
        self.assertEqual(ops.delete_unused(), 0)
        self.assertEqual(night(), 1)
        self.assertEqual(self.names(item), ["commented.png"])

    def unused(self, item):
        return sorted(
            Attachment.objects.filter(
                item=item, unused_since__isnull=False
            ).values_list("name", flat=True)
        )

    def test_todo_notes(self):
        todo = ops.create_todo(
            todolist=self.todolist, title="Tent", creator=self.ada, notes=self.text
        )
        self.check(todo, lambda text: ops.update_todo(todo, actor=self.ada, notes=text))

    def test_message(self):
        message = ops.create_message(
            project=self.project, title="News", creator=self.ada, content=self.text
        )
        self.check(
            message,
            lambda text: file_ops.update_message(message, actor=self.ada, content=text),
        )

    def test_file_description(self):
        item = ops.create_upload(
            project=self.project,
            file=ContentFile(PNG, name="map.png"),
            creator=self.ada,
            description=self.text,
        )
        self.check(
            item,
            lambda text: file_ops.update_upload(item, actor=self.ada, description=text),
        )

    def test_answer(self):
        [item] = check_in_answers(self.project, [self.ada], content=self.text)
        self.check(
            item,
            lambda text: checkin_ops.update_answer(
                Answer.objects.get(item=item), text, actor=self.ada
            ),
        )

    def test_list_description(self):
        """Lists have no comments: the description is its only text"""
        ops.update_list(self.todolist, actor=self.ada, description=self.text)
        self.assertEqual(self.names(self.todolist), ["commented.png", "gone.png"])
        ops.update_list(
            self.todolist, actor=self.ada, description=self.commented.markdown
        )
        night()
        self.assertEqual(self.names(self.todolist), ["commented.png"])

    def test_list_description_saved_meanwhile(self):
        """The old description is read again under the lock, not taken from
        the request's list (found 2026-12-03, verification round 14: a file
        saved meanwhile and edited out stayed linked)"""
        bob = person("Bob")
        stale = Item.objects.get(pk=self.todolist.pk)
        self.assertEqual(stale.todolist.description, "")
        photo = upload(self.project, bob, "photo.png")
        ops.update_list(
            Item.objects.get(pk=self.todolist.pk),
            actor=bob,
            description=f"See {photo.markdown}",
        )
        ops.update_list(stale, actor=self.ada, description="Nothing")
        self.assertEqual(self.unused(self.todolist), ["photo.png"])
        night()
        self.assertEqual(self.names(self.todolist), [])

    def test_the_import_too(self):
        """The import changes texts through the same operations (without an
        actor)"""
        todo = ops.create_todo(
            todolist=self.todolist, title="Tent", creator=self.ada, notes=self.text
        )
        with importing():
            ops.update_todo(todo, actor=None, notes=self.commented.markdown)
        night()
        self.assertEqual(self.names(todo), ["commented.png"])


class UsedAgainTest(TestCase):
    """A text saved within the day that uses the file again keeps it
    (decided 2026-12-03 by the user, verification round 14)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada, self.bob])
        self.todolist = ops.create_list(
            project=self.project, title="Camp", creator=self.ada
        )
        self.photo = upload(self.project, self.ada, "photo.png")
        self.todo = ops.create_todo(
            todolist=self.todolist,
            title="Tent",
            creator=self.ada,
            notes=f"See {self.photo.markdown}",
        )

    def kept(self):
        return Attachment.objects.filter(item=self.todo, key=self.photo.key).exists()

    def test_saved_again_after_a_stale_edit(self):
        """Ada's form was open while Bob took the file out: refused, she
        saves her text with the file again"""
        base = editing.version(self.todo)
        ops.update_todo(self.todo, actor=self.bob, notes="Nothing")
        mine = f"See {self.photo.markdown}, mine"
        with self.assertRaises(editing.StaleEdit):
            ops.update_todo(self.todo, actor=self.ada, notes=mine, base=base)
        ops.update_todo(
            self.todo, actor=self.ada, notes=mine, base=editing.version(self.todo)
        )
        self.assertEqual(night(), 0)
        self.assertTrue(self.kept())
        self.assertIsNone(Attachment.objects.get(key=self.photo.key).unused_since)

    def test_a_comment_quoting_it(self):
        """Bob comments, quoting the file Ada took out of the notes
        meanwhile"""
        ops.update_todo(self.todo, actor=self.ada, notes="Nothing")
        ops.add_comment(
            self.todo, author=self.bob, content=f"> {self.photo.markdown}\n\nThis?"
        )
        self.assertEqual(night(), 0)
        self.assertTrue(self.kept())

    def test_taken_out_again(self):
        """Used again and taken out again: a day from the second time"""
        ops.update_todo(self.todo, actor=self.ada, notes="Nothing")
        first = timezone.now()
        later = first + dt.timedelta(hours=12)
        with time_machine.travel(later):
            ops.update_todo(self.todo, actor=self.ada, notes=self.photo.markdown)
            ops.update_todo(self.todo, actor=self.ada, notes="Nothing")
        self.assertEqual(night(first), 0)
        self.assertTrue(self.kept())
        self.assertEqual(night(later), 1)
        self.assertFalse(self.kept())

    def test_fairy_tasks(self):
        ops.update_todo(self.todo, actor=self.ada, notes="Nothing")
        call_command("fairy_tasks", stdout=io.StringIO())
        self.assertTrue(self.kept())
        later = timezone.now() + dt.timedelta(days=1, minutes=1)
        with time_machine.travel(later):
            call_command("fairy_tasks", stdout=io.StringIO())
        self.assertFalse(self.kept())

    def test_shared_meanwhile(self):
        """Pasted into another item's text while unused: that one has its
        own row, so the file stays when this one's goes"""
        ops.update_todo(self.todo, actor=self.ada, notes="Nothing")
        other = ops.create_todo(
            todolist=self.todolist,
            title="Tarp",
            creator=self.bob,
            notes=f"Like {self.photo.markdown}",
        )
        night()
        self.assertFalse(self.kept())
        [shared] = Attachment.objects.filter(item=other)
        self.assertEqual(shared.file.name, self.photo.file.name)
        self.assertTrue(shared.file.storage.exists(shared.file.name))


class DocMixin:
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.doc = ops.create_doc(project=self.project, title="Plan", creator=self.ada)

    def upload(self, name):
        """In the live editor: linked at once"""
        return attachments.upload(
            project=self.project,
            file=ContentFile(PNG, name=name),
            uploaded_by=self.ada,
            item=self.doc,
        )

    def type(self, text):
        live.apply_text(self.doc.doc, f"# Plan\n\n{text}", user=self.ada)
        file_ops.save_live(self.doc.pk)

    def names(self):
        return sorted(
            Attachment.objects.filter(item=self.doc).values_list("name", flat=True)
        )


class DocTest(DocMixin, TestCase):
    """A doc keeps its files while any version, the typing or a comment
    uses them: marked unused only when a version starts, older than a
    version's window, so undo and moving an image (cut, a pause, paste)
    don't lose it; deleted a day later"""

    def test_dropped_once_a_version_starts(self):
        gone = self.upload("gone.png")
        versioned = self.upload("versioned.png")
        self.type(f"{gone.markdown} {versioned.markdown}")
        self.type(versioned.markdown)
        # Within the version's window: undo may bring it back
        self.assertEqual(self.names(), ["gone.png", "versioned.png"])
        later = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        with time_machine.travel(later):
            # Uploaded, the typing inserting it not stored yet
            self.upload("fresh.png")
            self.type("Nothing")
        self.assertEqual(night(later), 1)
        # The older version still has the other one: restoring it shows it
        self.assertEqual(self.names(), ["fresh.png", "versioned.png"])

    def test_typed_again_meanwhile(self):
        """The typing using it again keeps it, saved or not"""
        gone = self.upload("gone.png")
        self.type(gone.markdown)
        # The window's version replaced: none has it
        self.type("Nothing")
        later = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        with time_machine.travel(later):
            self.type("Other")
        self.assertTrue(Attachment.objects.get(pk=gone.pk).unused_since)
        live.apply_text(self.doc.doc, f"# Plan\n\n{gone.markdown}", user=self.ada)
        self.assertEqual(night(later), 0)
        self.assertEqual(self.names(), ["gone.png"])
        self.assertIsNone(Attachment.objects.get(pk=gone.pk).unused_since)

    def test_comments_keep_them(self):
        commented = upload(self.project, self.ada, "commented.png")
        ops.add_comment(self.doc, author=self.ada, content=commented.markdown)
        later = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        with time_machine.travel(later):
            self.type("Nothing")
        night(later)
        self.assertEqual(self.names(), ["commented.png"])

    def test_marked_at_night(self):
        """A file added and taken out within one editing session of a doc
        nobody edits again: no version starts, so the nightly job marks
        it once the window is over, and deletes it a day later (decided
        2026-12-03 by the user, the risks after verification round 14)"""
        photo = self.upload("photo.png")
        self.type(photo.markdown)
        self.type("Nothing")
        tonight = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        with time_machine.travel(tonight):
            call_command("fairy_tasks", stdout=io.StringIO())
        self.assertEqual(self.names(), ["photo.png"])
        self.assertTrue(Attachment.objects.get(pk=photo.pk).unused_since)
        with time_machine.travel(tonight + dt.timedelta(days=1, minutes=1)):
            call_command("fairy_tasks", stdout=io.StringIO())
        self.assertEqual(self.names(), [])

    def test_checked_once_its_window_is_over(self):
        """Not within the window (undo may bring it back), not an upload
        younger than it (its typing may not be stored yet), and a doc read
        once after it changed, not every night"""
        photo = self.upload("photo.png")
        kept = self.upload("kept.png")
        self.type(f"{photo.markdown} {kept.markdown}")
        self.type(kept.markdown)
        self.assertEqual(file_ops.mark_unused_docs(), 0)
        later = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        with time_machine.travel(later):
            self.upload("never typed.png")
            self.assertEqual(file_ops.mark_unused_docs(), 0)
            self.assertTrue(DocVersion.objects.filter(files_checked=False).exists())
        tonight = later + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        self.assertEqual(file_ops.mark_unused_docs(now=tonight), 2)
        # The version held the other one: it stays as long as the version
        self.assertEqual(night(tonight), 2)
        self.assertEqual(self.names(), ["kept.png"])
        self.assertFalse(DocVersion.objects.filter(files_checked=False).exists())
        with self.assertNumQueries(1):
            self.assertEqual(file_ops.mark_unused_docs(now=tonight), 0)

    def test_typing_and_comments_keep_them_at_night(self):
        typed = self.upload("typed.png")
        commented = self.upload("commented.png")
        self.type("Nothing")
        ops.add_comment(self.doc, author=self.ada, content=commented.markdown)
        # Typed, not saved yet
        live.apply_text(self.doc.doc, f"# Plan\n\n{typed.markdown}", user=self.ada)
        tonight = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        self.assertEqual(file_ops.mark_unused_docs(now=tonight), 0)
        self.assertEqual(night(tonight), 0)
        self.assertEqual(self.names(), ["commented.png", "typed.png"])


class CheckedDocTest(DocMixin, TestCase):
    """A doc whose versions were all checked: an upload into it, never
    typed or typed and undone, starts no version (the content stays the
    same), so it marks the newest version unchecked again (found
    2026-12-04, verification round 15: kept for good)"""

    def setUp(self):
        super().setUp()
        self.type("Text")
        checked = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        file_ops.mark_unused_docs(now=checked)
        self.assertFalse(DocVersion.objects.filter(files_checked=False).exists())
        self.later = checked + dt.timedelta(days=3)

    def test_never_typed(self):
        with time_machine.travel(self.later):
            orphan = self.upload("orphan.png")
        tonight = self.later + dt.timedelta(hours=8)
        self.assertEqual(file_ops.mark_unused_docs(now=tonight), 1)
        self.assertTrue(Attachment.objects.get(pk=orphan.pk).unused_since)
        self.assertEqual(night(tonight), 1)
        self.assertEqual(self.names(), [])

    def test_typed_and_undone(self):
        with time_machine.travel(self.later):
            photo = self.upload("photo.png")
            live.apply_text(
                self.doc.doc, f"# Plan\n\nText {photo.markdown}", user=self.ada
            )
            # Undone: the text as it was
            live.apply_live_text(self.doc.doc, "# Plan\n\nText", user=self.ada)
            file_ops.save_live(self.doc.pk)
            self.assertEqual(DocVersion.objects.count(), 1)
        tonight = self.later + dt.timedelta(hours=8)
        self.assertEqual(file_ops.mark_unused_docs(now=tonight), 1)
        self.assertEqual(night(tonight), 1)
        self.assertEqual(self.names(), [])

    def test_linked_any_other_way(self):
        """A file pasted from another item into a comment: its row joins
        the doc the same way (``attachments.added()``)"""
        photo = upload(self.project, self.ada, "photo.png")
        ops.create_message(
            project=self.project,
            title="Kickoff",
            creator=self.ada,
            content=photo.markdown,
        )
        ops.add_comment(self.doc, author=self.ada, content=photo.markdown)
        self.assertTrue(DocVersion.objects.filter(files_checked=False).exists())
