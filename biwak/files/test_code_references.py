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
