from biwak.files import references
from biwak.files.models import Attachment
from biwak.forwarding import operations
from biwak.forwarding.support import sample
from biwak.forwarding.test_operations import FilingTestCase


class BacktickNamesTest(FilingTestCase):
    """Forwarded files' names escape backticks like attachments' (found
    2026-12-05, verification round 18: two made a code span)"""

    def test_files_named_with_backticks_show_as_files(self):
        forwarded = operations.store(
            self.ada,
            sample(
                "outlook_en.eml",
                replace=[
                    ('src=3D"cid:image001', 'src=3D"cid:elsewhere'),
                    ("[cid:image001", "[cid:elsewhere"),
                    ("image/png", "application/octet-stream"),
                    ('"image001.png"', '"notes`001.bin"'),
                    ('"Quote 2026-117.pdf"', '"Quote `2026-117.pdf"'),
                ],
            ),
        )
        item = operations.file_as_todo(
            forwarded, todolist=self.internal, title="Quote", actor=self.ada
        )
        files = Attachment.objects.filter(item=item)
        self.assertEqual(files.count(), 2)
        self.assertEqual(set(references.keys(item.todo.notes)), {f.key for f in files})
