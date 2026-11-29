"""Bulk actions lock everything first (decided 2026-11-29, verification
round 9, specs/access.md "Decided under the locks"): an operation run per
selected thing records an event for the first one, which holds its
project's row, and then locked the next one's rows, against the one lock
order (after a project's row, nothing locks an item). Who held those and
waited for the project's row deadlocked with it."""

from django.test import TestCase, TransactionTestCase

from biwak.collab import live, ytext
from biwak.files import operations as file_ops
from biwak.items import editing, operations as ops, stale
from biwak.items.models import Item, Status
from biwak.items.test_lock_order import Race
from biwak.projects import operations as project_ops
from biwak.projects.models import Project
from biwak.test_utils import person, project, rule_post


RECORDING = "biwak.items.operations.record"


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


def typed(doc, user, text):
    live.prepare(doc.pk)
    live.append(doc.pk, ytext.edit(live.load(doc.pk), text), user)


class Base(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.p = project("Pitch", members=[self.ada])
        self.other = project("Website", members=[self.ada])

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v)[:200] for k, v in race.errors.items()}, {})


class SelectionTest(Base):
    """The selection's "Move to…" and "Move to trash" while a doc of it
    saves (Doc, item, then the project's row)"""

    def setUp(self):
        super().setUp()
        self.folder = ops.create_folder(project=self.p, title="F", creator=self.ada)
        self.a = ops.create_doc(
            project=self.p, title="A", content="Text", creator=self.ada
        )
        self.b = ops.create_doc(
            project=self.p, title="B", content="Text", creator=self.ada
        )
        typed(self.b, self.ada, "# B\n\nText and more")

    def test_moving_them_into_a_folder(self):
        race = Race(
            lambda: file_ops.save_live(self.b.pk),
            lambda: file_ops.move_items(
                [fresh(self.a), fresh(self.b)],
                parent=fresh(self.folder),
                actor=self.ada,
            ),
            pause="biwak.collab.live.merge",
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.b).parent_id, self.folder.pk)
        self.assertEqual(fresh(self.b).doc.content, "# B\n\nText and more")

    def test_trashing_them(self):
        race = Race(
            lambda: file_ops.save_live(self.b.pk),
            lambda: file_ops.trash_items(
                [fresh(self.a), fresh(self.b)], actor=self.ada
            ),
            pause="biwak.files.operations.record",
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.a).status, Status.TRASHED)
        self.assertEqual(fresh(self.b).status, Status.TRASHED)


class TodosTest(Base):
    def setUp(self):
        super().setUp()
        self.list = ops.create_list(project=self.p, title="Tent", creator=self.ada)
        self.two = ops.create_list(project=self.p, title="Other", creator=self.ada)
        self.water = ops.create_todo(
            todolist=self.list, title="Water", creator=self.ada
        )
        self.fire = ops.create_todo(todolist=self.list, title="Fire", creator=self.ada)

    def obsolete(self):
        ops.mark_obsolete(fresh(self.water), actor=self.ada)

    def drag(self, item):
        return lambda: ops.move_todos(
            [fresh(item)], todolist=fresh(self.two), actor=self.ada
        )

    # Marking one obsolete locked only its Todo row, then its event's key
    # share waited for the to-do's item, which these hold waiting for the
    # Todo row

    def test_obsolete_while_dragged_to_another_list(self):
        self.assertNoErrors(Race(self.obsolete, self.drag(self.water), pause=RECORDING))
        self.assertTrue(fresh(self.water).todo.obsolete)

    def test_obsolete_while_its_list_moves_to_another_project(self):
        race = Race(
            self.obsolete,
            lambda: ops.move_to_project(
                fresh(self.list), project=self.other, actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.water).project_id, self.other.pk)

    def test_obsolete_while_its_project_is_merged(self):
        race = Race(
            self.obsolete,
            lambda: project_ops.merge_project(
                Project.objects.get(pk=self.p.pk),
                into=Project.objects.get(pk=self.other.pk),
                actor=self.ada,
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)

    def test_obsolete_one_then_another_being_completed(self):
        race = Race(
            self.obsolete,
            lambda: ops.complete(fresh(self.fire), actor=self.ada),
            then=lambda: ops.mark_obsolete(fresh(self.fire), actor=self.ada),
        )
        self.assertNoErrors(race)

    # The API's todos/keep/ and todos/obsolete/: the first one's event held
    # the project's row, the next one waited for a dragged one's rows

    def test_keeping_several_while_one_is_dragged(self):
        race = Race(
            self.drag(self.fire),
            lambda: stale.keep_todos(
                [fresh(self.water), fresh(self.fire)], actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)

    def test_obsolete_several_while_one_is_dragged(self):
        race = Race(
            self.drag(self.fire),
            lambda: ops.mark_obsolete_todos(
                [fresh(self.water), fresh(self.fire)], actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertTrue(fresh(self.fire).todo.obsolete)


class CarrierTest(Base):
    """The to-do's form completed meanwhile: the changed repeat goes to the
    next one, which is in another list, edited at the same moment"""

    def test_saving_the_form(self):
        import datetime as dt

        from django.test import Client

        chores = ops.create_list(project=self.p, title="Chores", creator=self.ada)
        later = ops.create_list(project=self.p, title="Later", creator=self.ada)
        item = ops.create_todo(
            todolist=chores,
            title="Water the plants",
            creator=self.ada,
            due_on=dt.date(2026, 12, 3),
            recurrence="FREQ=WEEKLY;BYDAY=TH",
        )
        client = Client()
        client.force_login(self.ada)
        form = client.get(item.get_absolute_url() + "edit/").context["form"]
        posted = {"form": "todo"}
        for field in form:
            value = field.value()
            if value is None or field.name == "recurrence":
                continue
            if hasattr(value, "isoformat"):
                value = value.isoformat()
            if field.name == "assignees":
                value = [str(getattr(v, "pk", v)) for v in value]
            posted[field.name] = value
        posted |= rule_post("FREQ=WEEKLY;BYDAY=TH")
        posted["base"] = editing.version(fresh(item))
        ops.complete(fresh(item), actor=self.ada)
        following = Item.objects.get(todo__previous=item)
        ops.move_todos([fresh(following)], todolist=fresh(later), actor=self.ada)
        responses = []
        race = Race(
            lambda: ops.update_todo(fresh(following), actor=self.ada, title="Water"),
            lambda: responses.append(
                client.post(
                    item.get_absolute_url(),
                    posted | {"title": "Water the cactus", "recurrence_count": "4"},
                )
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertEqual(responses[0].status_code, 302)
        self.assertEqual(fresh(following).todo.recurrence_count, 4)


class TemplateTest(Base):
    """A new project from a template saved the template's typing (its
    project's row) before locking its lists"""

    def test_while_a_to_do_of_it_is_completed(self):
        template = project_ops.create_template(name="Web project", actor=self.ada)
        todolist = ops.create_list(
            project=template, title="Onboarding", creator=self.ada
        )
        kickoff = ops.create_todo(todolist=todolist, title="Kick-off", creator=self.ada)
        doc = ops.create_doc(
            project=template, title="Brief", content="Text", creator=self.ada
        )
        typed(doc, self.ada, "# Brief\n\nText and more")
        new = project("New", members=[self.ada])
        race = Race(
            lambda: ops.complete(fresh(kickoff), actor=self.ada),
            lambda: project_ops.fill_from_template(
                Project.objects.get(pk=new.pk),
                Project.objects.get(pk=template.pk),
                actor=self.ada,
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertTrue(Item.objects.filter(project=new, title="Onboarding").exists())


class CopyListTest(TestCase):
    """Copying reads the list again under its lock"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.p = project("Pitch", members=[self.ada, self.bob])
        self.target = project("Website", members=[self.ada])
        self.list = ops.create_list(project=self.p, title="Plan", creator=self.ada)
        self.stale = fresh(self.list)

    def copy(self):
        return ops.copy_list(
            self.stale, project=self.target, title="Plan", actor=self.ada
        )

    def test_trashed_meanwhile(self):
        ops.trash(fresh(self.list), actor=self.bob)
        with self.assertRaises(ops.Gone):
            self.copy()

    def test_moved_meanwhile_to_a_project_the_copier_cant_open(self):
        hidden = project("Hidden", members=[self.bob], all_access=False)
        ops.move_to_project(fresh(self.list), project=hidden, actor=self.bob)
        with self.assertRaises(ops.Gone):
            self.copy()

    def test_moved_meanwhile_to_a_project_the_copier_sees(self):
        """Refused too (decided 2026-11-29 by the user, verification round
        10: copied from where it is before)"""
        seen = project("Seen", members=[self.ada, self.bob])
        ops.move_to_project(fresh(self.list), project=seen, actor=self.bob)
        with self.assertRaises(ops.MovedAway):
            self.copy()
