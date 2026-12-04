"""Filing, deleting and the 30-day cleanup (specs/forwarding.md)"""

import datetime as dt
import io

from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from biwak.activity.models import Event, Mention, Notification
from biwak.files import attachments, references
from biwak.files.models import Attachment
from biwak.files.test_attachments import upload
from biwak.forwarding import operations
from biwak.forwarding.models import ForwardedFile, ForwardedMail
from biwak.forwarding.support import IMAGE, sample
from biwak.inbound.support import replying
from biwak.items import operations as ops
from biwak.items.models import MessageCategory
from biwak.items.operations import text_of
from biwak.test_utils import person, project


@replying
class FilingTestCase(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bea = person("Bea")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bea, self.cleo])
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.bea
        )
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.bea, visible=True
        )

    def forwarded(self, name="outlook_en.eml", user=None):
        return operations.store(user or self.ada, sample(name))

    def internal_file(self):
        """A file of an internal to-do, and a forwarded mail referencing it"""
        secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        file = upload(self.project, self.ada, name="secret.png")
        ops.update_todo(secret, actor=self.ada, notes=file.markdown)
        forwarded = self.forwarded("gmail_en.eml")
        forwarded.text = f"See {file.markdown} and <attachment:{file.key}>."
        forwarded.save()
        return file, forwarded

    def assertNotShared(self, item, file):
        """Text from outside shares nothing: the sender's references aren't
        the filer's (found 2026-12-04, verification round 16)"""
        self.assertFalse(
            Attachment.objects.filter(item=item, file=file.file.name).exists()
        )
        self.assertIn(f"attachment:{file.key}", text_of(item))


class FileAsMessageTest(FilingTestCase):
    def test_an_internal_message_with_everything(self):
        forwarded = self.forwarded()
        category = MessageCategory.objects.create(name="Quotes")
        with self.captureOnCommitCallbacks(execute=True):
            item = operations.file_as_message(
                forwarded,
                project=self.project,
                title=forwarded.subject,
                category=category,
                actor=self.ada,
            )
        self.assertEqual(item.kind, "message")
        self.assertEqual(item.title, "Revised quote for the landing page")
        self.assertEqual(item.creator, self.ada)
        self.assertFalse(item.is_client_visible)
        self.assertEqual(item.message.category, category)
        content = item.message.content
        self.assertTrue(
            content.startswith(
                "Forwarded from Dora Example <dora@example.com>, 20 Nov 2026\n"
                "To: Ada Example \\<ada@example.org\\>, Bea Example"
                " \\<bea@example.org\\>\n"
                "Cc: Finn Example \\<finn@example.com\\>\n\n"
                "For the website project."
            ),
            content,
        )
        image, pdf = Attachment.objects.filter(item=item).order_by("pk")
        self.assertIn(f"![image001.png](attachment:{image.key})", content)
        self.assertIn(f"[Quote 2026-117.pdf](attachment:{pdf.key})", content)
        self.assertNotIn("forwarded:", content)
        with image.file.open("rb") as handle:
            self.assertEqual(handle.read(), IMAGE)
        self.assertEqual(image.uploaded_by, self.ada)
        # Gone from the list, files too
        self.assertFalse(ForwardedMail.objects.exists())
        self.assertFalse(ForwardedFile.objects.exists())
        # Posting tells people as posting a message does: staff, no clients
        self.assertEqual(
            set(Notification.objects.values_list("user", flat=True)), {self.bea.pk}
        )

    def test_in_the_forwarders_language(self):
        self.ada.language = "de"
        self.ada.save()
        item = operations.file_as_message(
            self.forwarded("apple_mail_en.eml"),
            project=self.project,
            title="Broken link",
            actor=self.ada,
        )
        self.assertTrue(
            item.message.content.startswith(
                "Weitergeleitet von Dora Example <dora@example.com>, 20. Nov. 2026\n"
                "An: Ada Example \\<ada@example.org\\>\n\n"
            ),
            item.message.content,
        )

    def test_references_from_outside_share_nothing(self):
        file, forwarded = self.internal_file()
        item = operations.file_as_message(
            forwarded, project=self.project, title="Quote", actor=self.ada
        )
        self.assertNotShared(item, file)

    def test_only_by_the_forwarder(self):
        forwarded = self.forwarded()
        with self.assertRaises(PermissionDenied):
            operations.file_as_message(
                forwarded, project=self.project, title="Quote", actor=self.bea
            )
        self.assertTrue(ForwardedMail.objects.exists())


class FileAsTodoTest(FilingTestCase):
    def test_a_todo_with_notes_and_attachments(self):
        group = ops.create_group(todolist=self.internal.todolist, title="Bugs")
        forwarded = self.forwarded("gmail_en.eml")
        item = operations.file_as_todo(
            forwarded,
            todolist=self.internal,
            group=group,
            title=forwarded.subject,
            actor=self.ada,
        )
        self.assertEqual(item.parent, self.internal)
        self.assertEqual(item.todo.group, group)
        self.assertEqual(item.title, "Analytics export")
        self.assertFalse(item.is_client_visible)
        notes = item.todo.notes
        self.assertTrue(notes.startswith("Forwarded from Dora Example"))
        self.assertIn("Numbers are **up 12%** in November.", notes)
        [csv] = Attachment.objects.filter(item=item)
        self.assertIn(f"[analytics-2026-11.csv](attachment:{csv.key})", notes)
        self.assertFalse(ForwardedMail.objects.exists())

    def test_mentions_from_outside_are_text(self):
        """Mention syntax in a forwarded mail (and its subject) isn't a
        mention when staff file it, it shows as text (consistent,
        2026-11-28)"""
        from biwak.templatetags.biwak import render_markdown

        pk = self.bea.pk
        forwarded = self.forwarded("gmail_en.eml")
        forwarded.text = (
            f"Ask [@Bea](person:{pk}) and [Bea]( <person:{pk}>).\n\n"
            f"Or [her][b].\n\n[b]: person:{pk}"
        )
        forwarded.save()
        with self.captureOnCommitCallbacks(execute=True):
            item = operations.file_as_todo(
                forwarded,
                todolist=self.internal,
                title=f"For [@Bea](person:{pk})",
                actor=self.ada,
            )
        self.assertFalse(Mention.objects.exists())
        self.assertFalse(Event.objects.filter(data__has_key="mentioned").exists())
        self.assertEqual(item.title, "For @Bea")
        html = render_markdown(item.todo.notes, item)
        self.assertNotIn("wb-mention", html)
        self.assertIn(f"Ask [@Bea](person:{pk}) and [Bea]( &lt;person:{pk}&gt;).", html)
        self.assertIn(f"[b]: person:{pk}", html)

    def test_references_from_outside_share_nothing(self):
        file, forwarded = self.internal_file()
        item = operations.file_as_todo(
            forwarded, todolist=self.shared, title="Export", actor=self.ada
        )
        self.assertNotShared(item, file)
        # Saved again later, they aren't new: still nobody's
        ops.update_todo(item, actor=self.ada, title="Export again")
        self.assertNotShared(item, file)

    def test_into_a_list_clients_see_the_todo_follows_it(self):
        item = operations.file_as_todo(
            self.forwarded("gmail_en.eml"),
            todolist=self.shared,
            title="Export",
            actor=self.ada,
        )
        self.assertTrue(item.is_client_visible)
        self.assertTrue(
            Attachment.objects.visible_to(self.cleo).filter(item=item).exists()
        )
        self.assertFalse(ForwardedMail.objects.exists())


class DeleteTest(FilingTestCase):
    def test_delete(self):
        forwarded = self.forwarded()
        with self.assertRaises(PermissionDenied):
            operations.delete(forwarded, actor=self.bea)
        operations.delete(forwarded, actor=self.ada)
        self.assertFalse(ForwardedMail.objects.exists())
        self.assertFalse(ForwardedFile.objects.exists())

    def test_unfiled_mails_go_after_30_days(self):
        old = self.forwarded()
        ForwardedMail.objects.filter(pk=old.pk).update(
            received_at=timezone.now() - dt.timedelta(days=31)
        )
        recent = self.forwarded("gmail_en.eml")
        ForwardedMail.objects.filter(pk=recent.pk).update(
            received_at=timezone.now() - dt.timedelta(days=29)
        )
        call_command("fairy_tasks", stdout=io.StringIO())
        self.assertEqual(list(ForwardedMail.objects.all()), [recent])
        self.assertEqual(ForwardedFile.objects.get().mail, recent)

    def test_waiting(self):
        self.forwarded()
        self.forwarded(user=self.bea)
        self.assertEqual(operations.waiting(self.ada), 1)
        self.assertEqual(operations.waiting(self.cleo), 0)
        self.assertEqual(list(operations.forwarded_for(self.cleo)), [])


class CodeTest(FilingTestCase):
    """The mail's files are linked whatever the text around them does, and
    the files below an open fence show as files (decided 2026-12-04 by the
    user, verification round 17: in code, never linked, deleted the next
    day)"""

    def test_files_below_a_fence_left_open(self):
        forwarded = operations.store(
            self.ada,
            sample(
                "outlook_en.eml",
                replace=[("Two changes:", "Our config:\n\n```\nkey: value\n\n")],
            ),
        )
        item = operations.file_as_todo(
            forwarded, todolist=self.internal, title="Quote", actor=self.ada
        )
        files = Attachment.objects.filter(item=item)
        self.assertEqual(files.count(), 2)
        self.assertEqual(
            set(references.keys(item.todo.notes)), {file.key for file in files}
        )

    def test_files_in_code_are_linked(self):
        forwarded = self.forwarded()
        forwarded.text = "Our config:\n\n```\nkey: value\n\n" + forwarded.text
        forwarded.save()
        item = operations.file_as_todo(
            forwarded, todolist=self.internal, title="Quote", actor=self.ada
        )
        self.assertEqual(references.keys(item.todo.notes), [])
        attachments.delete_unlinked(now=timezone.now() + dt.timedelta(days=2))
        self.assertEqual(Attachment.objects.filter(item=item).count(), 2)

    def test_message_files_in_code_are_linked(self):
        forwarded = self.forwarded()
        forwarded.text = "```\n" + forwarded.text
        forwarded.save()
        item = operations.file_as_message(
            forwarded, project=self.project, title="Quote", actor=self.ada
        )
        self.assertEqual(Attachment.objects.filter(item=item).count(), 2)
