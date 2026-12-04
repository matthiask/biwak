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

    def test_code_as_the_renderer_finds_it(self):
        """Backticks in a link's title or destination, an autolink or a
        linkified URL aren't code: the renderer links the file after them
        (found 2026-12-04, verification round 17: deleted as unused)"""
        self.assertKeys(f'[Docs](https://x "Don`t") [f](attachment:{A}) `npm`', [A])
        self.assertKeys(f"[a](https://x/`) [f](attachment:{A}) `b`", [A])
        self.assertKeys(f"<https://x.example/a`> [f](attachment:{A}) `code`", [A])
        self.assertKeys(f"https://x.example/a`b [f](attachment:{A}) `c`", [A])

    def test_every_key_the_renderer_links(self):
        """Every key the pages link is a reference; one in code isn't"""
        for text, outside in RENDERED:
            with self.subTest(text=text):
                linked = _linked(text)
                self.assertLessEqual(set(linked), set(references.keys(text)))
                self.assertEqual(set(references.keys(text)), outside)


def _linked(text):
    """The keys the pages render as links or images"""
    from biwak.templatetags.biwak import _attachment_reference, _markdown

    env = {"people": {}, "others": {}, "reader": None, "links": False}
    env |= {"tickable": False, "glyphs": False}
    return [
        reference[1]
        for token in _markdown.parse(text, env)
        for child in token.children or ()
        if (reference := _attachment_reference(child))
    ]


# Texts and the keys outside code in them
RENDERED = [
    (f"<https://x.example/a`> [f](attachment:{A}) and `code`", {A}),
    (f"[a](https://x/`) [f](attachment:{A}) `b`", {A}),
    (f'[a](https://x "it`s") [f](attachment:{A}) `b`', {A}),
    (f"https://x.example/a`b [f](attachment:{A}) `c`", {A}),
    (f"www.example.com/a`b [f](attachment:{A}) `c`", set()),
    (f"- `a\n- [f](attachment:{A})` b", {A}),
    (f"> `a\n[f](attachment:{A})` b", set()),
    (f"`a\n> [f](attachment:{A})` b", {A}),
    (f"| a | b |\n|---|---|\n| `x | [f](attachment:{A}) ` |", {A}),
    (f"| a | b |\n|---|---|\n| `x \\| [f](attachment:{A})` | c |", set()),
    (f"| a | b |\n|---|---|\n| `x \\| y` | [f](attachment:{A}) |", {A}),
    (f"| a | b |\n|---|---|\n| `x` | `x` [f](attachment:{A}) |", {A}),
    (f"Title\n=====\n`x\n[f](attachment:{A})`", set()),
    (f"`x\n[f](attachment:{A})`\n===", set()),
    (f"# `x [f](attachment:{A})` #", set()),
    (f"# `x` [f](attachment:{A}) #", {A}),
    (f"[f]: attachment:{A}\n\n[file][f] `x`", {A}),
    (f"`[f]`: attachment:{A}\n\n[f]", {A}),
    (f"[`f`]: attachment:{A}\n\n[`f`] and `x`", {A}),
    (f"[f]: attachment:{A} 'a`b'\n\n[f] and `x`", {A}),
    (f"\\\\`x [f](attachment:{A})`", set()),
    (f"&#96;x [f](attachment:{A})`", {A}),
    (f"`` ` `` [f](attachment:{A}) `", {A}),
    (f"x\t`a [f](attachment:{A})`", set()),
    (f"- [ ] `x\n  [f](attachment:{A})`", set()),
    (f"- a\n\n\t`x\n\t[f](attachment:{A})`", set()),
    (f"1. a\n\n   ```\n   [f](attachment:{A})\n2. b [g](attachment:{B})", {B}),
    (f"> ```\n[f](attachment:{A})", {A}),
    (f"- ```\n[f](attachment:{A})", {A}),
    (f"```\n```x\n[f](attachment:{A})", set()),
    (f"````\n```\n````\n[f](attachment:{A})", {A}),
    (f"  ```\n[f](attachment:{A})\n  ```", set()),
    (f"<pre>\n[f](attachment:{A})\n</pre>", {A}),
    (f"<attachment:{A}> `x`", {A}),
    (f"`x <attachment:{A}>`", set()),
    (f"[f](<attachment:{A}>) `x`", {A}),
    (f"![a`b](attachment:{A}) `c`", set()),
    (f"![a `b` c](attachment:{A}) `c`", {A}),
    (f"[a`b](attachment:{A}) `c`", set()),
    (f"[a\\`b](attachment:{A}) `c`", {A}),
    (f"[f](attachment:{A}) `x`", {A}),
    (f"*`x* [f](attachment:{A})`", set()),
    (f"\xa0`x [f](attachment:{A})`", set()),
    (f"a\r`b\r[f](attachment:{A})`", set()),
    (f"a\r\n`b\r\n[f](attachment:{A})`", set()),
    (f"a\x00`b [f](attachment:{A})`", set()),
    (f"`x` `attachment:{A}` [f](attachment:{A})", {A}),
]


class ClosedTest(SimpleTestCase):
    def test_closes_a_fence_left_open(self):
        for text, expected in [
            ("```\nnpm i", "```\nnpm i\n```"),
            (
                "Config:\n\n~~~~ yaml\nkey: value\n",
                "Config:\n\n~~~~ yaml\nkey: value\n\n~~~~",
            ),
            ("  ```\nx", "  ```\nx\n```"),
            ("```\nx\n```", "```\nx\n```"),
            ("    indented", "    indented"),
            ("- ```\n  x", "- ```\n  x"),
            ("`open", "`open"),
            ("", ""),
        ]:
            with self.subTest(text=text):
                self.assertEqual(references.closed(text), expected)
                self.assertEqual(
                    references.keys(f"{expected}\n\n[f](attachment:{A})"), [A]
                )
