"""The to-do's edit form left open while others change it: it applies only
what changed from what it showed (decided 2026-11-29 by the user,
verification round 5, specs/todos.md)"""

import datetime as dt

import time_machine
from django.test import TestCase

from biwak.items import editing, operations as ops
from biwak.items.models import Item, Todo
from biwak.test_utils import person, project, rule_post


def d(text):
    return dt.date.fromisoformat(text)


class OpenFormTest(TestCase):
    def setUp(self):
        # Before the series' dates: completing skips the dates gone by, after
        # 24 December none was left for a third to-do before the series' end
        traveller = time_machine.travel(dt.datetime(2026, 11, 29, 12, tzinfo=dt.UTC))
        traveller.start()
        self.addCleanup(traveller.stop)
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo")
        self.camp = project(members=[self.ada, self.bob, self.cleo])
        self.chores = ops.create_list(
            project=self.camp, title="Chores", creator=self.ada
        )
        self.item = ops.create_todo(
            todolist=self.chores,
            title="Water the plants",
            creator=self.ada,
            starts_on=d("2026-12-01"),
            due_on=d("2026-12-03"),
            assignees=[self.ada],
            recurrence="FREQ=WEEKLY;BYDAY=TH",
            recurrence_ends_on=d("2026-12-31"),
        )
        self.url = self.item.get_absolute_url()
        self.client.force_login(self.ada)
        self.posted = self.opened()

    def opened(self):
        """What the browser posts for the form as it opens: every field,
        hidden ones too, the widget's rule and the version"""
        form = self.client.get(self.url + "edit/").context["form"]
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
        todo = Todo.objects.get(item=self.item)
        posted |= rule_post(todo.recurrence) if todo.recurrence else {}
        posted["base"] = editing.version(Item.objects.get(pk=self.item.pk))
        return posted

    def save(self, **changes):
        response = self.client.post(self.url, self.posted | changes)
        self.assertEqual(response.status_code, 302, response.content[:3000])
        return Todo.objects.get(item=self.item)

    def test_assigned_meanwhile_stays(self):
        ops.assign_todos([self.item], [self.cleo], actor=self.bob)
        todo = self.save(title="Water the cactus")
        self.assertEqual(Item.objects.get(pk=self.item.pk).title, "Water the cactus")
        self.assertEqual(set(todo.assignees.all()), {self.ada, self.cleo})

    def test_assignees_changed_in_the_form_change_only_those(self):
        ops.assign_todos([self.item], [self.cleo], actor=self.bob)
        # Ada takes herself out and adds Bob: Cleo, added meanwhile, stays
        todo = self.save(assignees=[str(self.bob.pk)])
        self.assertEqual(set(todo.assignees.all()), {self.bob, self.cleo})

    def test_postponed_meanwhile_stays(self):
        ops.date_todos(
            [self.item], actor=self.bob, dates=ops.Dates.KEEP, due_on=d("2026-12-10")
        )
        todo = self.save(title="Water the cactus")
        self.assertEqual(
            (todo.starts_on, todo.due_on), (d("2026-12-01"), d("2026-12-10"))
        )

    def test_the_rule_changed_meanwhile_stays(self):
        ops.update_todo(
            self.item, actor=self.bob, recurrence="FREQ=DAILY", recurrence_count=3
        )
        todo = self.save(title="Water the cactus")
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on, todo.recurrence_count),
            ("FREQ=DAILY", d("2026-12-31"), 3),
        )

    def test_what_the_form_changed_is_saved(self):
        ops.assign_todos([self.item], [self.cleo], actor=self.bob)
        todo = self.save(
            starts_on="2026-12-02", due_on="2026-12-04", recurrence_count="5"
        )
        self.assertEqual(
            (todo.starts_on, todo.due_on), (d("2026-12-02"), d("2026-12-04"))
        )
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on, todo.recurrence_count),
            ("FREQ=WEEKLY;BYDAY=TH", d("2026-12-31"), 5),
        )
        self.assertEqual(set(todo.assignees.all()), {self.ada, self.cleo})

    def test_repeats_left_on_one_postponed_past_its_end(self):
        """Postponing past "repeats until" is allowed; changing only the
        count doesn't check the end it didn't change"""
        ops.update_todo(self.item, actor=self.bob, due_on=d("2027-01-07"))
        self.posted = self.opened()
        todo = self.save(recurrence_count="2")
        self.assertEqual(todo.recurrence_count, 2)
        # Giving the end is still checked
        response = self.client.post(
            self.url, self.posted | {"recurrence_ends_on": "2027-01-06"}
        )
        self.assertContains(response, "The repeats can&#x27;t end before the due date.")

    def test_a_form_without_what_it_showed_saves_everything(self):
        """As before: what the API's clients or old pages post"""
        ops.assign_todos([self.item], [self.cleo], actor=self.bob)
        del self.posted["shown"]
        todo = self.save()
        self.assertEqual(set(todo.assignees.all()), {self.ada})

    def test_completed_meanwhile_the_rule_goes_to_the_next_one(self):
        """Decided 2026-11-29 by the user, verification round 5: the
        other edits on the completed one, the rule on the next one, which
        carries the series; the page says so"""
        ops.complete(self.item, actor=self.bob)
        following = Item.objects.get(todo__previous=self.item)
        response = self.client.post(
            self.url,
            self.posted | {"title": "Water the cactus", "recurrence_count": "4"},
            follow=True,
        )
        self.assertContains(response, "was completed meanwhile")
        self.assertEqual(Item.objects.get(pk=self.item.pk).title, "Water the cactus")
        done = Todo.objects.get(item=self.item)
        self.assertEqual((done.recurrence, done.recurrence_count), ("", None))
        nxt = Todo.objects.get(item=following)
        self.assertEqual(
            (nxt.recurrence, nxt.recurrence_ends_on, nxt.recurrence_count),
            ("FREQ=WEEKLY;BYDAY=TH", d("2026-12-31"), 4),
        )
        self.assertEqual(Item.objects.get(pk=following.pk).title, "Water the plants")
        # One series: reopening and completing again makes no other
        ops.reopen(self.item, actor=self.ada)
        ops.complete(self.item, actor=self.ada)
        self.assertEqual(Todo.objects.filter(previous=self.item).count(), 1)

    def test_completed_meanwhile_the_rule_removed_on_the_next_one(self):
        ops.complete(self.item, actor=self.bob)
        following = Item.objects.get(todo__previous=self.item)
        self.save(recurrence_frequency="")
        nxt = Todo.objects.get(item=following)
        self.assertEqual((nxt.recurrence, nxt.recurrence_ends_on), ("", None))

    def test_completed_meanwhile_twice_the_newest_carries_it(self):
        ops.complete(self.item, actor=self.bob)
        second = Item.objects.get(todo__previous=self.item)
        ops.complete(second, actor=self.bob)
        third = Item.objects.get(todo__previous=second)
        self.save(recurrence_count="4")
        self.assertEqual(Todo.objects.get(item=second).recurrence, "")
        self.assertEqual(Todo.objects.get(item=third).recurrence_count, 4)

    def test_completed_meanwhile_unchanged_rule_stays_moved(self):
        ops.complete(self.item, actor=self.bob)
        following = Item.objects.get(todo__previous=self.item)
        todo = self.save(title="Water the cactus")
        self.assertEqual(todo.recurrence, "")
        self.assertEqual(
            Todo.objects.get(item=following).recurrence, "FREQ=WEEKLY;BYDAY=TH"
        )

    def test_completed_and_reopened_meanwhile_the_rule_goes_to_the_next_one(self):
        """Decided 2026-11-29 by the user, verification round 6: open
        again, the rule moved on all the same; a changed repeat on it made
        a second series"""
        ops.complete(self.item, actor=self.bob)
        following = Item.objects.get(todo__previous=self.item)
        ops.reopen(Item.objects.get(pk=self.item.pk), actor=self.bob)
        response = self.client.post(
            self.url, self.posted | {"recurrence_count": "4"}, follow=True
        )
        self.assertContains(response, "was completed meanwhile")
        self.assertEqual(Todo.objects.get(item=self.item).recurrence, "")
        self.assertEqual(Todo.objects.get(item=following).recurrence_count, 4)
        # One series: completing the reopened one again makes no other
        ops.complete(Item.objects.get(pk=self.item.pk), actor=self.ada)
        self.assertEqual(Todo.objects.filter(previous=self.item).count(), 1)
