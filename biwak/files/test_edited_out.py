"""Files edited out of an item's own text are dropped like a comment's,
unless another text of the item still uses them (decided 2026-12-02 by
the user, verification of the risks; specs/files.md, "Attachments in
texts")"""

import datetime as dt

import time_machine
from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from biwak.activity.operations import importing
from biwak.checkins import operations as checkin_ops
from biwak.checkins.models import Answer
from biwak.collab import live
from biwak.files import attachments, operations as file_ops
from biwak.files.models import Attachment
from biwak.files.test_attachments import PNG, upload
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_utils import check_in_answers, person, project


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
        self.assertEqual(self.names(item), ["commented.png"])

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
        self.assertEqual(self.names(self.todolist), [])

    def test_the_import_too(self):
        """The import changes texts through the same operations (without an
        actor)"""
        todo = ops.create_todo(
            todolist=self.todolist, title="Tent", creator=self.ada, notes=self.text
        )
        with importing():
            ops.update_todo(todo, actor=None, notes=self.commented.markdown)
        self.assertEqual(self.names(todo), ["commented.png"])


class DocTest(TestCase):
    """A doc keeps its files while any version, the typing or a comment
    uses them: dropped only when a version starts, older than a version's
    window, so undo and moving an image (cut, a pause, paste) don't lose
    it"""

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
        # The older version still has the other one: restoring it shows it
        self.assertEqual(self.names(), ["fresh.png", "versioned.png"])

    def test_comments_keep_them(self):
        commented = upload(self.project, self.ada, "commented.png")
        ops.add_comment(self.doc, author=self.ada, content=commented.markdown)
        later = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        with time_machine.travel(later):
            self.type("Nothing")
        self.assertEqual(self.names(), ["commented.png"])
