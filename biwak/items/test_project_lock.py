"""One lock per project (decided 2026-11-29 by the user, specs/access.md,
"One lock per project"): races of the families that deadlocked under the
row locks' order (verification rounds 6 to 9), with what the project lock
adds: the project an item moved to meanwhile, the global lock of people's
access changes, a new project from a template"""

import datetime as dt

from django.test import TransactionTestCase

from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.projects import operations as project_ops
from biwak.test_utils import organization, person, project


RECORDING = "biwak.items.operations.record"


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


class Base(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        # The lower id second: a move into it takes its lock after the
        # other one's for an item that waited for the old one
        self.low = project("Low", members=[self.ada])
        self.high = project("High", members=[self.ada])
        self.chores = ops.create_list(
            project=self.high, title="Chores", creator=self.ada
        )
        self.water = ops.create_todo(
            todolist=self.chores, title="Water", creator=self.ada
        )

    def assertNoErrors(self, race):
        self.assertEqual({k: repr(v)[:300] for k, v in race.errors.items()}, {})


class MovedMeanwhileTest(Base):
    def test_completing_while_its_list_moves_to_a_lower_project(self):
        """Read in the old project, its lock waited for the move: refused,
        instead of the new one's lock out of order (decided 2026-11-29 by
        the user, verification round 10)"""
        ops.update_todo(
            fresh(self.water),
            actor=self.ada,
            due_on=dt.date(2026, 11, 20),
            recurrence="FREQ=DAILY",
        )
        stale = fresh(self.water)
        race = Race(
            lambda: ops.move_to_project(
                fresh(self.chores), project=self.low, actor=self.ada
            ),
            lambda: ops.complete(stale, actor=self.ada),
            pause=RECORDING,
        )
        self.assertEqual(set(race.errors), {"second"})
        self.assertIsInstance(race.errors["second"], ops.MovedAway)
        self.assertFalse(fresh(self.water).todo.is_completed)
        self.assertEqual(
            set(
                Item.objects.filter(parent=self.chores).values_list(
                    "project_id", flat=True
                )
            ),
            {self.low.pk},
        )

    def test_two_moves_between_the_same_projects(self):
        """Both take the two locks in id order"""
        other = ops.create_list(project=self.low, title="Other", creator=self.ada)
        race = Race(
            lambda: ops.move_to_project(
                fresh(self.chores), project=self.low, actor=self.ada
            ),
            lambda: ops.move_to_project(
                fresh(other), project=self.high, actor=self.ada
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertEqual(fresh(self.chores).project_id, self.low.pk)
        self.assertEqual(fresh(other).project_id, self.high.pk)


class AccessChangeTest(Base):
    """People's access changes lock the projects they see
    (``locks.lock_access()``): they wait for the projects' operations, and
    those wait for them"""

    def setUp(self):
        super().setUp()
        self.bob = person("Bob")
        project_ops.add_member(self.high, self.bob, actor=self.ada)
        ops.assign(fresh(self.water), [self.bob], actor=self.ada)
        self.agency = organization("Agency", kind="external")

    def test_moving_bob_while_his_to_do_is_completed(self):
        race = Race(
            lambda: ops.complete(fresh(self.water), actor=self.ada),
            lambda: org_ops.set_organization(self.bob, self.agency, actor=self.ada),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertTrue(fresh(self.water).todo.is_completed)

    def test_completing_while_bob_is_moved(self):
        race = Race(
            lambda: org_ops.set_organization(self.bob, self.agency, actor=self.ada),
            lambda: ops.complete(fresh(self.water), actor=self.ada),
            pause="biwak.items.operations.unassign_unseen",
        )
        self.assertNoErrors(race)
        self.assertTrue(fresh(self.water).todo.is_completed)


class TemplateTest(Base):
    def test_a_project_from_a_template_while_its_to_do_is_completed(self):
        """The template's lock before the new project's"""
        template = project_ops.create_template(name="Camp", actor=self.ada)
        chores = ops.create_list(project=template, title="Chores", creator=self.ada)
        water = ops.create_todo(todolist=chores, title="Water", creator=self.ada)
        race = Race(
            lambda: ops.complete(fresh(water), actor=self.ada),
            lambda: project_ops.create_from_template(
                template, actor=self.ada, name="Camp 2026"
            ),
            pause=RECORDING,
        )
        self.assertNoErrors(race)
        self.assertTrue(fresh(water).todo.is_completed)
