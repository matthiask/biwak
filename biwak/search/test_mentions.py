"""Search matches mentions as the pages show them, never their syntax
(decided 2026-12-11 by the user, verification round 26): not "person",
not a person's ID; the current name for those who read it, the label for
the others (clients reading people who aren't members)"""

from django.test import TestCase

from biwak.accounts.readers import reading_as
from biwak.items import operations as ops
from biwak.palette import queries as palette
from biwak.projects.operations import add_member
from biwak.search.queries import hits, search
from biwak.test_utils import person, project


class MentionSearchTest(TestCase):
    """Bob is staff, not a member of Camp: Ada may know him, Cleo (a
    client) may not and reads the label. Eve, without a name, is a member
    of another organization: Cleo reads "Someone at …" for her."""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.eve = person("Eve", client=True, organization="Example Shop Ltd")
        self.eve.full_name = ""
        self.eve.save()
        self.camp = project("Camp", members=[self.ada, self.cleo])
        bob = f"[@Bob](person:{self.bob.pk})"
        self.list = ops.create_list(
            project=self.camp,
            title=f"Ask {bob}",
            description=f"Tents with {bob}",
            creator=self.ada,
            visible=True,
        )
        self.described = ops.create_list(
            project=self.camp,
            title="Poles",
            description=f"Call {bob}",
            creator=self.ada,
            visible=True,
        )
        self.todo = ops.create_todo(
            todolist=self.described, title="Pegs", creator=self.ada
        )
        ops.add_comment(self.todo, author=self.ada, content=f"Thanks {bob}")
        self.message = ops.create_message(
            project=self.camp,
            title="Weather",
            content=f"Sunny, says {bob}",
            creator=self.ada,
            visible=True,
        )
        self.everybody = {self.list, self.described, self.todo, self.message}

    def rename(self):
        self.bob.full_name = "Robert Example"
        self.bob.save()

    def found(self, user, terms):
        return set(search(user, terms))

    def test_never_the_syntax(self):
        for user in [self.ada, self.cleo]:
            for terms in ["person", str(self.bob.pk), f"person {self.bob.pk}"]:
                with self.subTest(user=user, terms=terms):
                    self.assertEqual(self.found(user, terms), set())
                    self.assertEqual(palette.jumps(user, terms), [])

    def test_the_current_name(self):
        self.rename()
        self.assertEqual(self.found(self.ada, "robert"), self.everybody)
        self.assertEqual(self.found(self.ada, "rob tents"), {self.list})
        self.assertEqual(self.found(self.ada, "rob ask"), {self.list})
        # Clients read the label for somebody who isn't a member
        self.assertEqual(self.found(self.cleo, "robert"), set())
        self.assertEqual(self.found(self.cleo, "bob"), self.everybody)

    def test_the_excerpt_shows_the_current_name(self):
        self.rename()
        with reading_as(self.ada):
            hit = hits([self.message], "robert")[self.message.pk]
        self.assertEqual(hit.text, "Sunny, says @Robert")

    def test_a_comments_excerpt_by_the_current_name(self):
        """The comment is picked as it's read (found 2026-12-13,
        verification round 27: by its syntax, no excerpt)"""
        self.rename()
        self.assertEqual(self.found(self.ada, "robert"), self.everybody)
        with reading_as(self.ada):
            hit = hits([self.todo], "robert")[self.todo.pk]
        self.assertTrue(hit.in_comment)
        self.assertEqual(hit.text, "Thanks @Robert")
        self.assertIn("<mark>Robert</mark>", hit.excerpt_html)

    def test_a_comment_matching_only_the_syntax_isnt_picked(self):
        """The older comment has "person" in its syntax only"""
        ops.add_comment(self.todo, author=self.ada, content="Ask a person")
        with reading_as(self.ada):
            hit = hits([self.todo], "person")[self.todo.pk]
        self.assertEqual(hit.text, "Ask a person")

    def test_a_member_by_name_for_clients(self):
        add_member(self.camp, self.bob, actor=self.ada)
        self.rename()
        self.assertEqual(self.found(self.cleo, "robert"), self.everybody)

    def test_not_where_the_person_doesnt_see_it(self):
        """A client mentioned in an item hidden from clients since doesn't
        see it: readers read the label there"""
        add_member(self.camp, self.eve, actor=self.ada)
        message = ops.create_message(
            project=self.camp,
            title="Shop",
            content=f"Ask [@Example](person:{self.eve.pk})",
            creator=self.ada,
            visible=True,
        )
        self.eve.full_name = "Evelyn Example"
        self.eve.save()
        self.assertEqual(self.found(self.ada, "evelyn"), {message})
        ops.set_visibility(message, visible=False, actor=self.ada)
        self.assertEqual(self.found(self.ada, "evelyn"), set())

    def test_the_palette_by_title(self):
        self.rename()
        with reading_as(self.ada):
            titles = [r["title"] for r in palette.jumps(self.ada, "robert")]
        # Not "Poles", whose description mentions him
        self.assertEqual(titles, ["Ask @Robert"])
        self.assertEqual(palette.jumps(self.cleo, "robert"), [])
        self.assertEqual(
            [r["title"] for r in palette.jumps(self.cleo, "bob")], ["Ask @Bob"]
        )

    def test_the_palette_not_by_an_escaped_title(self):
        """An escaped mention in the title is text; the description's
        mention doesn't make it one (found 2026-12-13, verification round
        27)"""
        bob = f"[@Bob](person:{self.bob.pk})"
        ops.create_list(
            project=self.camp,
            title=f"Ask \\{bob}",
            description=f"Ask {bob}",
            creator=self.ada,
        )
        ops.create_list(
            project=self.camp,
            title=f"Two \\\\{bob}",
            description=f"Ask {bob}",
            creator=self.ada,
        )
        self.rename()
        with reading_as(self.ada):
            titles = [r["title"] for r in palette.jumps(self.ada, "robert")]
        self.assertEqual(sorted(titles), ["Ask @Robert", "Two \\\\@Robert"])

    def test_someone_at_not_by_id(self):
        """Clients read a person without a name as "Someone at …": never
        found by the ID"""
        label = f"[@Someone at Example Shop Ltd](person:{self.eve.pk})"
        message = ops.create_message(
            project=self.camp,
            title="Shop",
            content=f"Ask {label}",
            creator=self.ada,
            visible=True,
        )
        self.assertEqual(self.found(self.cleo, str(self.eve.pk)), set())
        self.assertEqual(self.found(self.cleo, "someone shop"), {message})

    def test_a_copy_by_the_current_name(self):
        """Copies store their mentions (decided 2026-12-13 by the user,
        verification round 27: found by the stored label only)"""
        copy = ops.copy_list(
            self.list, project=self.camp, title="Shelter", actor=self.ada, visible=True
        )
        self.rename()
        self.assertIn(copy, self.found(self.ada, "robert tents"))


class IndexExpressionTest(TestCase):
    def test_the_migration_has_the_same_pattern(self):
        from importlib import import_module

        from biwak.search.queries import MENTION_SQL

        migration = import_module(
            "biwak.search.migrations.0002_texts_without_mention_syntax"
        )
        self.assertEqual(migration.MENTION_SQL, MENTION_SQL)
