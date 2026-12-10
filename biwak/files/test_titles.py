from django.test import SimpleTestCase, TestCase

from biwak.activity import mentions
from biwak.files.titles import doc_title, with_heading
from biwak.test_utils import person


class DocTitleTest(SimpleTestCase):
    def test_a_heading_of_any_level(self):
        self.assertEqual(doc_title("# Minutes\n\ntext"), "Minutes")
        self.assertEqual(doc_title("### Minutes ##\n"), "Minutes")

    def test_else_the_first_line_as_plain_text(self):
        self.assertEqual(
            doc_title("Some **bold** [link](/x) words\nmore"), "Some bold link words"
        )
        self.assertEqual(doc_title("#tag is no heading"), "#tag is no heading")

    def test_leading_empty_lines_are_skipped(self):
        self.assertEqual(doc_title("\n  \n# Late"), "Late")

    def test_empty_is_untitled(self):
        for text in ["", "  \n\n", "# ", None]:
            # Shown as "Untitled" in the reader's language (Item.shown_title)
            self.assertEqual(doc_title(text), "")

    def test_a_long_line_is_cut_at_a_word(self):
        title = doc_title("# " + "word " * 200)
        self.assertLessEqual(len(title), 500)
        self.assertTrue(title.endswith("word…"))
        self.assertEqual(len(doc_title("x" * 700)), 500)

    def test_with_heading(self):
        self.assertEqual(with_heading("A  title", "Body"), "# A title\n\nBody")
        self.assertEqual(with_heading("T"), "# T\n\n")


class DocTitleMentionsTest(TestCase):
    """A real mention keeps its syntax, so each reader sees their own label
    as in other titles; the syntax that isn't a mention is escaped, as
    "Add from text" does (decided 2026-12-10 by the user, verification
    round 24: it became a mention and told, a real one was stored as the
    saver read the name)"""

    def test_a_real_mention_keeps_its_syntax(self):
        for text, title in [
            ("# Ask [@Bob](person:12)", "Ask [@Bob](person:12)"),
            ("Ask **[@Bob](person:12)** now", "Ask [@Bob](person:12) now"),
            # Its label safe, as saving makes it
            ("# Ask [@B`o`b](person:12)", "Ask [@Bob](person:12)"),
        ]:
            with self.subTest(text):
                self.assertEqual(doc_title(text), title)
                self.assertEqual(mentions.mentioned_ids(title, markdown=False), {12})

    def test_what_isnt_a_mention_is_escaped(self):
        for text, title in [
            ("# Ask \\[@Bob\\](person:12)", "Ask \\[@Bob](person:12)"),
            ("# Ask `[@Bob](person:12)`", "Ask \\[@Bob](person:12)"),
            ("    [@Bob](person:12)", "\\[@Bob](person:12)"),
        ]:
            with self.subTest(text):
                self.assertEqual(doc_title(text), title)
                self.assertEqual(mentions.mentioned_ids(title, markdown=False), set())

    def test_no_name_is_looked_up(self):
        """Stored as written, not as the saver reads the name"""
        quin = person("Quin")
        with self.assertNumQueries(0):
            self.assertEqual(
                doc_title(f"# For [@Quin](person:{quin.pk})"),
                f"For [@Quin](person:{quin.pk})",
            )

    def test_images_are_left_out(self):
        self.assertEqual(doc_title("# Plan ![sketch](attachment:abc) v2"), "Plan v2")

    def test_long_titles_arent_cut_in_a_mention(self):
        title = doc_title("# " + "x" * 490 + " [@Bob](person:12) and more")
        self.assertEqual(title, "x" * 490 + "…")
