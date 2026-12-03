"""Files edited out before 2026-12-03 were never marked unused: a data
migration marks every attachment no text of its item uses, docs left to
the nightly job (decided 2026-12-03 by the user, the risks after
verification round 14)"""

import datetime as dt
import importlib

import time_machine
from django.apps import apps
from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from biwak.checkins.models import Answer
from biwak.collab import live
from biwak.files import attachments, operations as file_ops
from biwak.files.models import Attachment
from biwak.files.test_attachments import PNG, upload
from biwak.items import operations as ops
from biwak.items.models import DocVersion, Message, Todo, TodoList, Upload
from biwak.test_utils import check_in_answers, person, project


migration = importlib.import_module("biwak.files.migrations.0008_unused_marked")


def mark():
    migration.mark(apps, None)


def night(after=None):
    """``fairy_tasks``' deleting a day and a minute after ``after`` (now)"""
    now = (after or timezone.now()) + dt.timedelta(days=1, minutes=1)
    return ops.delete_unused(now=now)


class MarkedTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.todolist = ops.create_list(
            project=self.project, title="Camp", creator=self.ada
        )
        self.gone = upload(self.project, self.ada, "gone.png")
        self.commented = upload(self.project, self.ada, "commented.png")
        self.kept = upload(self.project, self.ada, "kept.png")
        self.text = (
            f"{self.gone.markdown} {self.commented.markdown} {self.kept.markdown}"
        )

    def names(self, item):
        return sorted(
            Attachment.objects.filter(item=item).values_list("name", flat=True)
        )

    def unused(self):
        return sorted(
            Attachment.objects.filter(unused_since__isnull=False).values_list(
                "name", flat=True
            )
        )

    def check(self, item, model, field):
        """``item``'s text has the three files, a comment one of them;
        the old code took two out without marking them"""
        if item.kind != "list":
            ops.add_comment(item, author=self.ada, content=self.commented.markdown)
        model.objects.filter(item=item).update(**{field: self.kept.markdown})
        self.assertEqual(self.unused(), [])
        mark()
        expected = (
            ["gone.png"] if item.kind != "list" else ["commented.png", "gone.png"]
        )
        self.assertEqual(self.unused(), expected)
        self.assertEqual(ops.delete_unused(), 0)
        night()
        self.assertEqual(
            self.names(item),
            ["commented.png", "kept.png"] if item.kind != "list" else ["kept.png"],
        )

    def test_todo_notes(self):
        todo = ops.create_todo(
            todolist=self.todolist, title="Tent", creator=self.ada, notes=self.text
        )
        self.check(todo, Todo, "notes")

    def test_message(self):
        message = ops.create_message(
            project=self.project, title="News", creator=self.ada, content=self.text
        )
        self.check(message, Message, "content")

    def test_file_description(self):
        item = ops.create_upload(
            project=self.project,
            file=ContentFile(PNG, name="map.png"),
            creator=self.ada,
            description=self.text,
        )
        self.check(item, Upload, "description")

    def test_answer(self):
        [item] = check_in_answers(self.project, [self.ada], content=self.text)
        self.check(item, Answer, "content")

    def test_list_description(self):
        ops.update_list(self.todolist, actor=self.ada, description=self.text)
        self.check(self.todolist, TodoList, "description")

    def test_comment(self):
        todo = ops.create_todo(todolist=self.todolist, title="Tent", creator=self.ada)
        comment = ops.add_comment(todo, author=self.ada, content=self.text)
        type(comment).objects.filter(pk=comment.pk).update(content="Nothing")
        mark()
        self.assertEqual(self.unused(), ["commented.png", "gone.png", "kept.png"])

    def test_marked_before_keeps_its_time(self):
        todo = ops.create_todo(
            todolist=self.todolist, title="Tent", creator=self.ada, notes=self.text
        )
        ops.update_todo(todo, actor=self.ada, notes="Nothing")
        before = Attachment.objects.get(pk=self.gone.pk).unused_since
        later = timezone.now() + dt.timedelta(hours=1)
        with time_machine.travel(later):
            mark()
        self.assertEqual(Attachment.objects.get(pk=self.gone.pk).unused_since, before)

    def test_unlinked_left_to_their_own_cleanup(self):
        upload(self.project, self.ada, "unlinked.png")
        mark()
        self.assertEqual(self.unused(), [])


class DocTest(TestCase):
    """Docs aren't the migration's: their typing not saved yet is a Yjs
    state only the app reads. Their versions from before are unchecked,
    so the nightly job reads each doc once (``mark_unused_docs()``)"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.doc = ops.create_doc(project=self.project, title="Plan", creator=self.ada)

    def test_docs(self):
        photo = attachments.upload(
            project=self.project,
            file=ContentFile(PNG, name="photo.png"),
            uploaded_by=self.ada,
            item=self.doc,
        )
        typed = attachments.upload(
            project=self.project,
            file=ContentFile(PNG, name="typed.png"),
            uploaded_by=self.ada,
            item=self.doc,
        )
        live.apply_text(self.doc.doc, f"# Plan\n\n{photo.markdown}", user=self.ada)
        file_ops.save_live(self.doc.pk)
        live.apply_text(self.doc.doc, "# Plan\n\nNothing", user=self.ada)
        file_ops.save_live(self.doc.pk)
        # Typed, not saved yet
        live.apply_text(self.doc.doc, f"# Plan\n\n{typed.markdown}", user=self.ada)
        mark()
        self.assertFalse(Attachment.objects.filter(unused_since__isnull=False))
        self.assertTrue(DocVersion.objects.filter(files_checked=False))
        tonight = timezone.now() + file_ops.VERSION_WINDOW + dt.timedelta(minutes=1)
        self.assertEqual(file_ops.mark_unused_docs(now=tonight), 1)
        night(tonight)
        self.assertEqual(
            list(
                Attachment.objects.filter(item=self.doc).values_list("name", flat=True)
            ),
            ["typed.png"],
        )
