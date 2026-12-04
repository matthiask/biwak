"""References outside code only (decided 2026-12-04 by the user,
verification round 16)"""

from django.test import SimpleTestCase

from biwak.files import references


A = "a" * 16
B = "b" * 16


class ReferencesTest(SimpleTestCase):
    def assertKeys(self, text, expected):
        self.assertEqual(references.keys(text), expected, text)

    def test_links_and_images(self):
        self.assertKeys(f"![x](attachment:{A}) and [y](attachment:{B})", [A, B])
        self.assertKeys(f"Raw attachment:{A}", [A])
        self.assertKeys("", [])
        self.assertKeys(None, [])

    def test_code_spans(self):
        self.assertKeys(f"See `attachment:{A}` and [y](attachment:{B})", [B])
        self.assertKeys(f"See ``a ` attachment:{A}`` ok", [])
        self.assertKeys(f"See `[x](attachment:{A})`", [])
        # Not closed: text
        self.assertKeys(f"See ` [x](attachment:{A})", [A])
        # Escaped: text
        self.assertKeys(f"See \\`[x](attachment:{A})\\`", [A])
        # Not across paragraphs
        self.assertKeys(f"One `\n\n[x](attachment:{A})\n\nTwo `", [A])
        # Across lines of a paragraph
        self.assertKeys(f"One `a\nattachment:{A}` two", [])

    def test_code_blocks(self):
        self.assertKeys(f"Text\n\n```\n[x](attachment:{A})\n```\n\nattachment:{B}", [B])
        self.assertKeys(f"~~~md\nattachment:{A}\n~~~", [])
        self.assertKeys(f"Text\n\n    attachment:{A}\n\nattachment:{B}", [B])
        # Not closed: up to the end
        self.assertKeys(f"```\nattachment:{A}", [])
        self.assertKeys(f"> ```\n> attachment:{A}\n> ```\n\nattachment:{B}", [B])
        self.assertKeys(f"- a\n\n      attachment:{A}\n- `attachment:{B}`", [])
        self.assertKeys(
            f"Text\r\n\r\n```\r\nattachment:{A}\r\n```\r\nattachment:{B}", [B]
        )

    def test_tables(self):
        self.assertKeys(
            f"| a | b |\n|---|---|\n| `attachment:{A}` | [x](attachment:{B}) |",
            [B],
        )

    def test_replace_outside_code_only(self):
        self.assertEqual(
            references.replace(
                f"[x](attachment:{A}) `attachment:{A}` [y](attachment:{B})", A, B
            ),
            f"[x](attachment:{B}) `attachment:{A}` [y](attachment:{B})",
        )
