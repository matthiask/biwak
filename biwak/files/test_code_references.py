"""References and code (specs/files.md): found as the pages find code
(found 2026-12-04, verification round 17)"""

import datetime as dt

from django.test import TestCase
from django.utils import timezone

from biwak.files.models import Attachment
from biwak.files.test_attachments import Fixture, upload
from biwak.items import operations as ops
from biwak.templatetags.biwak import render_markdown


class ShownAsTheFileTest(Fixture, TestCase):
    def test_backtick_in_a_links_title_isnt_code(self):
        """A backtick in a link's title doesn't start code: the file after
        it is shown, so it isn't deleted as unused"""
        sketch = upload(self.project, self.ada)
        ops.update_todo(self.todo, actor=self.ada, notes=sketch.markdown)
        notes = f'[Docs](https://example.org "Don`t") {sketch.markdown} and `npm`'
        ops.update_todo(self.todo, actor=self.ada, notes=notes)
        self.assertIn(sketch.key, str(render_markdown(notes, self.todo)))
        ops.delete_unused(now=timezone.now() + dt.timedelta(days=2))
        self.assertTrue(Attachment.objects.filter(pk=sketch.pk).exists())


class LeavingCodeTest(Fixture, TestCase):
    """A reference leaving code by an edit that doesn't type it is credited
    to nobody (decided 2026-12-04 by the user, verification round 17: staff
    closing a client's fence shared the internal file)"""

    def setUp(self):
        super().setUp()
        self.secret_file = upload(self.project, self.ada, name="secret.png")
        ops.update_todo(self.secret, actor=self.ada, notes=self.secret_file.markdown)

    def copies(self, item):
        return Attachment.objects.filter(item=item, file=self.secret_file.file.name)

    def test_closing_a_fence(self):
        ops.update_todo(
            self.todo,
            actor=self.cleo,
            notes=f"```\nnpm install\n{self.secret_file.markdown}",
        )
        self.todo.todo.refresh_from_db()
        notes = self.todo.todo.notes.replace("install\n", "install\n```\n")
        ops.update_todo(self.todo, actor=self.ada, notes=notes)
        self.assertFalse(self.copies(self.todo).exists())
        self.todo.todo.refresh_from_db()
        self.assertIn(self.secret_file.key, self.todo.todo.notes)

    def test_typed_outside_code_is_still_shared(self):
        ops.update_todo(self.todo, actor=self.cleo, notes="`npm install`")
        ops.update_todo(
            self.todo, actor=self.ada, notes=f"`npm` {self.secret_file.markdown}"
        )
        self.assertTrue(self.copies(self.todo).exists())

    def type_(self, doc, user, text):
        from biwak.collab import live, ytext

        live.prepare(doc.pk)
        live.append(doc.pk, ytext.edit(live.load(doc.pk), text), user)

    def doc(self):
        return ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )

    def test_doc_removing_a_backtick(self):
        from biwak.files import operations

        doc = self.doc()
        ref = self.secret_file.markdown
        self.type_(doc, self.cleo, f"# Minutes\n\nRun `x {ref}`")
        operations.save_live(doc.pk)
        self.type_(doc, self.ada, f"# Minutes\n\nRun x {ref}`")
        operations.save_live(doc.pk)
        self.assertFalse(self.copies(doc).exists())

    def test_doc_removing_a_backtick_in_the_same_save(self):
        from biwak.files import operations

        doc = self.doc()
        ref = self.secret_file.markdown
        self.type_(doc, self.cleo, f"# Minutes\n\nRun `x {ref}`")
        self.type_(doc, self.ada, f"# Minutes\n\nRun x {ref}`")
        operations.save_live(doc.pk)
        self.assertFalse(self.copies(doc).exists())

    def test_doc_typed_outside_code_is_still_shared(self):
        from biwak.files import operations

        doc = self.doc()
        self.type_(doc, self.cleo, "# Minutes\n\nRun `x`")
        self.type_(doc, self.ada, f"# Minutes\n\nRun `x` {self.secret_file.markdown}")
        operations.save_live(doc.pk)
        self.assertTrue(self.copies(doc).exists())


class MailsPlainTextTest(Fixture, TestCase):
    """Mails' plain text leaves code as written, also where a labelled
    reference starts outside it and its key is in code (verification round
    18's risks)"""

    def test_key_in_code(self):
        from biwak.activity.mails import absolute, plain_text

        sketch = upload(self.project, self.ada)
        ops.update_todo(self.secret, actor=self.ada, notes=sketch.markdown)
        own = upload(self.project, self.ada, name="own.png")
        ops.update_todo(self.todo, actor=self.ada, notes=own.markdown)
        text = f"See [notes `x](attachment:{sketch.key})` and {own.markdown}"
        self.assertEqual(
            plain_text(text, self.todo),
            f"See [notes `x](attachment:{sketch.key})` and "
            f"![{own.name}]({absolute(own.get_absolute_url())})",
        )


class BacktickInANameTest(Fixture, TestCase):
    """Mention labels strip backticks like brackets, so a name with one
    makes no code of the rest of the paragraph (decided 2026-12-07 by the
    user, verification round 19: its files were never linked and deleted)"""

    def setUp(self):
        super().setUp()
        self.bob.short_name = "Bo`b"
        self.bob.save()
        self.sketch = upload(self.project, self.ada)

    def test_label(self):
        from biwak.activity import mentions

        self.assertEqual(
            mentions.syntax(self.bob, self.ada), f"[@Bob](person:{self.bob.pk})"
        )
        self.bob.short_name = "Bo\\`b]"
        self.assertEqual(
            mentions.syntax(self.bob, self.ada), f"[@Bob](person:{self.bob.pk})"
        )

    def test_linked(self):
        from biwak.activity import mentions

        m = mentions.syntax(self.bob, self.ada)
        notes = f"{m} the plan: {self.sketch.markdown} thanks {m}"
        ops.update_todo(self.todo, actor=self.ada, notes=notes)
        self.assertEqual(
            Attachment.objects.get(pk=self.sketch.pk).item_id, self.todo.pk
        )

    def test_mails_plain_text(self):
        """Mails' plain text finds code before showing the current names
        (verification round 19's risks)"""
        from biwak.accounts.readers import reading_as
        from biwak.activity.mails import absolute, plain_text

        m = f"[@Bob](person:{self.bob.pk})"
        notes = f"{m} the plan: {self.sketch.markdown} thanks {m}"
        ops.update_todo(self.todo, actor=self.ada, notes=notes)
        url = absolute(self.sketch.get_absolute_url())
        with reading_as(self.ada):
            text = plain_text(notes, self.todo)
        self.assertEqual(
            text,
            f"@Bo`b the plan: ![{self.sketch.name}]({url}) thanks @Bo`b",
        )


class LiveDocLabelTest(TestCase):
    """The server's serializer of live docs strips backticks and
    backslashes from labels as the browser's does (verification round 20:
    an old label with a backtick and inline code typed later made the
    file's reference code, the file deleted)"""

    def test_serializer(self):
        from biwak.richtext.parse import parse
        from biwak.richtext.serialize import serialize

        doc = parse("[@Bob](person:2)")
        paragraph = doc.children[0]
        paragraph.children[0].attrs["label"] = "Bo`b\\ [x]"
        self.assertEqual(serialize(doc), "[@Bob \\[x\\]](person:2)")

    def test_file_after_an_old_label(self):
        from django.core.files.base import ContentFile

        from biwak.collab import live, ytext
        from biwak.files import attachments, operations
        from biwak.items.models import Item
        from biwak.test_utils import bare_doc, person, project

        ada, bob = person("Ada"), person("Bob")
        site = project(members=[ada, bob])
        # Stored before verification round 19 stripped backticks
        item = bare_doc(
            project=site,
            title="Minutes",
            content=f"Plan [@Bo`b](person:{bob.pk})",
            creator=ada,
        )
        photo = attachments.upload(
            project=site,
            file=ContentFile(b"x", name="photo.png"),
            uploaded_by=ada,
            item=item,
        )
        live.prepare(item.pk)
        y = live.load(item.pk)
        # The label's backtick escaped only to build the same node
        text = f"Plan [@Bo\\`b](person:{bob.pk}) see {photo.markdown} and `x`"
        live.append(item.pk, ytext.edit(y, text), ada)
        operations.save_live(item.pk)
        content = Item.objects.get(pk=item.pk).doc.content
        self.assertEqual(
            content, f"Plan [@Bob](person:{bob.pk}) see {photo.markdown} and `x`"
        )
        later = timezone.now() + dt.timedelta(hours=2)
        operations._mark_unused(item, now=later)
        self.assertIsNone(Attachment.objects.get(pk=photo.pk).unused_since)
