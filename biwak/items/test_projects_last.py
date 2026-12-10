"""One lock order: items first, project rows last (decided 2026-11-29,
verification round 8, specs/access.md "Decided under the locks"). Every
change locks its items and then updates its project's row with its event
(``record()``, ``_touch_project()``); round 7's moves, copies and
messages locked the projects first, and deadlocked with them."""

import datetime as dt

from django.test import TransactionTestCase

from biwak.files import operations as file_ops
from biwak.items import operations as ops
from biwak.items.models import Item, Status
from biwak.items.test_lock_order import Race
from biwak.projects import operations as project_ops
from biwak.public_links import operations as link_ops
from biwak.public_links.models import PublicLink
from biwak.test_utils import person, project


# Where the first one pauses: holding its items, about to lock a project
# (a share, a move) or to update it with its event. Since one lock per
# project (decided 2026-11-29) a move takes its projects' locks first: it
# pauses before them (a share runs to its end, holding its project's
# lock)
LOCKING_PROJECTS = "biwak.items.operations.lock_projects"
RECORDING = "biwak.items.operations.record"


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


def typed(doc, user, text):
    from biwak.collab import live, ytext

    live.prepare(doc.pk)
    live.append(doc.pk, ytext.edit(live.load(doc.pk), text), user)


class Base(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.p = project(members=[self.ada])
        self.other = project("Other", members=[self.ada])

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v)[:200] for k, v in race.errors.items()}, {})

    def share(self, item):
        return lambda: link_ops.create_public_link(fresh(item), days=7, actor=self.ada)

    def move(self, item, to=None):
        return lambda: ops.move_to_project(
            fresh(item), project=to or self.other, actor=self.ada
        )


class TodosTest(Base):
    def setUp(self):
        super().setUp()
        self.one = ops.create_list(project=self.p, title="One", creator=self.ada)
        self.two = ops.create_list(project=self.p, title="Two", creator=self.ada)
        self.water = ops.create_todo(todolist=self.one, title="Water", creator=self.ada)
        self.tent = ops.create_todo(todolist=self.one, title="Tent", creator=self.ada)

    def complete(self, item):
        return lambda: ops.complete(fresh(item), actor=self.ada)

    def test_completing_while_its_list_moves_to_another_project(self):
        race = Race(self.complete(self.water), self.move(self.one), pause=RECORDING)
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.water).project_id, self.other.pk)
        self.assertTrue(fresh(self.water).todo.is_completed)

    def test_completing_while_it_moves_into_a_list_of_another_project(self):
        target = ops.create_list(project=self.other, title="There", creator=self.ada)
        race = Race(
            self.complete(self.water),
            lambda: ops.move_todos_to(
                [fresh(self.water)], todolist=fresh(target), actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.water).parent_id, target.pk)

    def test_completing_while_the_selection_moves_another_to_do(self):
        race = Race(
            self.complete(self.water),
            lambda: ops.move_todos_to(
                [fresh(self.tent)], todolist=fresh(self.two), actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)

    def test_creating_a_to_do_while_its_list_moves_to_another_project(self):
        race = Race(
            lambda: ops.create_todo(
                todolist=fresh(self.one), title="Pegs", creator=self.ada
            ),
            self.move(self.one),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        pegs = Item.objects.get(title="Pegs")
        self.assertEqual(pegs.project_id, self.other.pk)

    def test_sharing_while_the_selection_moves_it_within_the_project(self):
        race = Race(
            self.share(self.water),
            lambda: ops.move_todos_to(
                [fresh(self.water)], todolist=fresh(self.two), actor=self.ada
            ),
            pause=LOCKING_PROJECTS,
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.water).parent_id, self.two.pk)
        self.assertEqual(PublicLink.objects.count(), 1)

    def test_sharing_while_its_list_moves_to_another_project(self):
        race = Race(self.share(self.water), self.move(self.one), pause=LOCKING_PROJECTS)
        self.assertNoErrors(race)
        # Moving ends its links (specs/public-links.md)
        self.assertEqual(PublicLink.objects.count(), 0)

    def test_due_dates_for_two_lists_while_dragging_between_them(self):
        # The selection's first to-do is in the list with the higher pk
        tent = ops.create_todo(todolist=self.two, title="Pitch", creator=self.ada)
        race = Race(
            lambda: ops.date_todos(
                [fresh(tent), fresh(self.water)],
                actor=self.ada,
                dates=ops.Dates.KEEP,
                due_on=dt.date(2030, 1, 1),
            ),
            lambda: ops.move_todos(
                [fresh(self.tent)], todolist=fresh(self.two), actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)

    def test_shifting_dates_reads_them_under_the_lock(self):
        ops.update_todo(fresh(self.water), actor=self.ada, due_on=dt.date(2030, 1, 1))
        # Changed after "Due date…" read the selection
        items = [fresh(self.water)]
        ops.update_todo(fresh(self.water), actor=self.ada, due_on=dt.date(2030, 2, 1))
        ops.date_todos(items, actor=self.ada, dates=ops.Dates.SHIFT, days=1)
        self.assertEqual(fresh(self.water).todo.due_on, dt.date(2030, 2, 2))

    def test_assigning_locks_the_list_a_to_do_moved_to(self):
        bo = person("Bo")
        project_ops.add_member(self.p, bo, actor=self.ada)
        stale = fresh(self.water)
        ops.move_todos([fresh(self.water)], todolist=fresh(self.two), actor=self.ada)
        locked = []
        original = ops.lock_lists

        def lock_lists(*pks):
            locked.append(sorted(set(pks)))
            return original(*pks)

        from unittest.mock import patch

        with patch("biwak.items.operations.lock_lists", lock_lists):
            ops.assign_todos([stale], [bo], actor=self.ada)
        # The list it's in now, locked with the others before anything else
        self.assertIn(self.two.pk, {pk for pks in locked[:2] for pk in pks})
        self.assertIn(bo, fresh(self.water).todo.assignees.all())

    def test_ticking_while_it_is_completed(self):
        """``tick()`` locked the ``Todo`` row, then ``update_todo()`` its
        list's: the other way round from ``complete()``"""
        from biwak.richtext import checklists

        notes = "- [ ] poles\n- [ ] pegs"
        tent = ops.create_todo(
            todolist=self.one, title="Tent", creator=self.ada, notes=notes
        )
        race = Race(
            lambda: ops.tick(
                fresh(tent),
                actor=self.ada,
                index=0,
                version=checklists.text_hash(notes),
            ),
            self.complete(tent),
            pause="biwak.items.operations.update_todo",
        )
        self.assertNoErrors(race)
        self.assertIn("[x] poles", fresh(tent).todo.notes)


class DocsTest(Base):
    def setUp(self):
        super().setUp()
        self.folder = ops.create_folder(project=self.p, title="Plans", creator=self.ada)
        self.doc = ops.create_doc(
            project=self.p, title="Plan", content="Text", creator=self.ada
        )
        self.inside = ops.create_doc(
            project=self.p,
            parent=self.folder,
            title="Inside",
            content="Text",
            creator=self.ada,
        )

    def test_sharing_while_it_moves_to_another_project(self):
        race = Race(self.share(self.doc), self.move(self.doc), pause=LOCKING_PROJECTS)
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.doc).project_id, self.other.pk)

    def test_sharing_while_its_folder_moves_to_another_project(self):
        race = Race(
            self.share(self.inside), self.move(self.folder), pause=LOCKING_PROJECTS
        )
        self.assertNoErrors(race)

    def test_editing_while_it_moves_to_another_project(self):
        race = Race(
            lambda: file_ops.update_doc(
                fresh(self.doc), actor=self.ada, content="# Plan\n\nMore text"
            ),
            self.move(self.doc),
            pause="biwak.files.operations.record",
        )
        self.assertNoErrors(race)
        self.assertIn("More text", fresh(self.doc).doc.content)

    def test_creating_in_a_folder_while_it_moves_to_another_project(self):
        race = Race(
            lambda: ops.create_doc(
                project=self.p,
                title="Notes",
                creator=self.ada,
                parent=fresh(self.folder),
            ),
            self.move(self.folder),
            pause="biwak.items.operations.created",
        )
        self.assertNoErrors(race)
        self.assertEqual(Item.objects.get(title="Notes").project_id, self.other.pk)

    def test_restoring_in_a_folder_while_it_moves_to_another_project(self):
        ops.trash(fresh(self.inside), actor=self.ada)
        race = Race(
            lambda: ops.restore(fresh(self.inside), actor=self.ada),
            self.move(self.folder),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.inside).status, Status.ACTIVE)
        self.assertEqual(fresh(self.inside).project_id, self.other.pk)

    def test_two_moves_in_opposite_directions_one_with_typing(self):
        first, second = sorted([self.p, self.other], key=lambda p: p.pk)
        typed_doc = ops.create_doc(
            project=second, title="Typed", content="Text", creator=self.ada
        )
        moved = ops.create_doc(
            project=first, title="Other", content="Text", creator=self.ada
        )
        typed(typed_doc, self.ada, "# Typed\n\nText and more")
        race = Race(
            self.move(typed_doc, first),
            self.move(moved, second),
            # With both projects' locks, saving the typing: paused before
            # taking them, the second simply went first (found 2026-12-10,
            # verification round 24)
            pause="biwak.items.operations._save_typing",
        )
        self.assertNoErrors(race)
        self.assertIn("and more", fresh(typed_doc).doc.content)

    def test_switching_a_folder_with_typing_while_a_doc_is_created_in_it(self):
        typed(self.inside, self.ada, "# Inside\n\nText and more")
        race = Race(
            lambda: ops.create_doc(
                project=self.p,
                title="Notes",
                creator=self.ada,
                parent=fresh(self.folder),
            ),
            lambda: ops.set_visibility(
                fresh(self.folder), visible=True, actor=self.ada
            ),
            pause="biwak.items.operations.created",
        )
        self.assertNoErrors(race)

    def test_moving_a_folder_with_typing_while_a_doc_is_created_in_it(self):
        typed(self.inside, self.ada, "# Inside\n\nText and more")
        target = ops.create_folder(project=self.p, title="Archive", creator=self.ada)
        race = Race(
            lambda: ops.create_doc(
                project=self.p,
                title="Notes",
                creator=self.ada,
                parent=fresh(self.folder),
            ),
            lambda: ops.move_item(
                fresh(self.folder), parent=fresh(target), actor=self.ada
            ),
            pause="biwak.items.operations.created",
        )
        self.assertNoErrors(race)


class ArchivingTest(Base):
    def setUp(self):
        super().setUp()
        self.doc = ops.create_doc(
            project=self.p, title="Plan", content="Text", creator=self.ada
        )

    def archive(self, p):
        return lambda: project_ops.archive_project(
            type(p).objects.get(pk=p.pk), actor=self.ada
        )

    def test_archiving_while_moving_into_it(self):
        race = Race(
            self.move(self.doc),
            self.archive(self.other),
            pause=LOCKING_PROJECTS,
            # Paused before its locks: archiving goes first, as meant
            waits=False,
        )
        # The move took the projects after archiving: refused, no deadlock
        self.assertEqual(list(race.errors), ["first"])
        self.assertIsInstance(race.errors["first"], ValueError)
        self.assertEqual(fresh(self.doc).project_id, self.p.pk)

    def test_moving_into_it_while_it_is_archived(self):
        race = Race(
            self.archive(self.other),
            self.move(self.doc),
            pause="biwak.public_links.operations.end_links",
        )
        self.assertEqual(list(race.errors), ["second"])
        self.assertIsInstance(race.errors["second"], ValueError)
        self.assertEqual(fresh(self.doc).project_id, self.p.pk)

    def test_archiving_while_a_shared_doc_is_trashed(self):
        link_ops.create_public_link(fresh(self.doc), days=7, actor=self.ada)
        race = Race(
            lambda: ops.trash(fresh(self.doc), actor=self.ada),
            self.archive(self.p),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertEqual(PublicLink.objects.count(), 0)
