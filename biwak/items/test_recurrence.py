import datetime as dt
import re
from zoneinfo import ZoneInfo

import time_machine
from django.test import TestCase
from django.utils.html import strip_tags

from biwak import schedules
from biwak.accounts.models import APIToken, NotificationLevel
from biwak.activity.models import Action, Event, Mention, Subscription
from biwak.activity.operations import importing, set_level_override, subscribe
from biwak.bookmarks.models import Bookmark
from biwak.bookmarks.operations import add_bookmark
from biwak.items import operations as ops
from biwak.items.models import Item, Todo
from biwak.organizations import activation
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project, rule_post, watching_unseen


ZURICH = ZoneInfo("Europe/Zurich")


def d(text):
    return dt.date.fromisoformat(text)


def at(text, tz=ZURICH):
    return time_machine.travel(
        dt.datetime.fromisoformat(text).replace(tzinfo=tz), tick=False
    )


class RecurrenceTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = person("Ada")
        cls.bob = person("Bob")
        cls.cleo = person("Cleo", client=True)
        cls.project = project(members=[cls.ada, cls.bob, cls.cleo])
        cls.list = ops.create_list(
            project=cls.project, title="Chores", creator=cls.ada, visible=True
        )
        cls.internal = ops.create_list(
            project=cls.project, title="Internal", creator=cls.ada
        )

    def todo(self, rule, due=None, **kwargs):
        return ops.create_todo(
            todolist=kwargs.pop("todolist", self.list),
            title="Water the plants",
            creator=self.ada,
            due_on=d(due) if due else None,
            recurrence=rule,
            **kwargs,
        )

    def following(self, item):
        return Item.objects.filter(todo__previous=item).first()


class OperationsTest(RecurrenceTestCase):
    def test_completing_creates_the_next_one(self):
        group = ops.create_group(todolist=self.list.todolist, title="Weekly")
        item = self.todo(
            "FREQ=WEEKLY;BYDAY=MO",
            "2026-11-16",
            group=group,
            notes="With *care*",
            assignees=[self.ada, self.cleo],
        )
        other = self.todo("", group=group)
        Event.objects.all().delete()
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.bob)
        new = self.following(item)
        self.assertEqual(new.title, "Water the plants")
        self.assertEqual(new.parent, self.list)
        self.assertEqual(new.todo.group, group)
        self.assertEqual(new.todo.notes, "With *care*")
        self.assertEqual(new.todo.due_on, d("2026-11-23"))
        self.assertEqual(new.todo.recurrence, "FREQ=WEEKLY;BYDAY=MO")
        self.assertIsNone(new.todo.completed_at)
        self.assertEqual(new.todo.previous, item)
        self.assertEqual(new.creator, self.ada)
        self.assertTrue(new.is_client_visible)
        # At the end of its group, the old one stays completed
        self.assertGreater(new.position, other.position)
        # The rule moves (decided 2026-11-23): only the new one repeats, so
        # changing the old one's due date can't touch the schedule
        item.todo.refresh_from_db()
        self.assertEqual(
            (
                item.todo.recurrence,
                item.todo.recurrence_ends_on,
                item.todo.recurrence_count,
            ),
            ("", None, None),
        )
        self.assertEqual(Item.objects.filter(todo__recurrence__gt="").count(), 1)
        self.assertEqual(set(new.todo.assignees.all()), {self.ada, self.cleo})
        self.assertEqual(
            set(Subscription.objects.filter(item=new).values_list("user", flat=True)),
            set(Subscription.objects.filter(item=item).values_list("user", flat=True)),
        )
        self.assertEqual(
            list(
                Event.objects.filter(item=new, action=Action.CREATED).values_list(
                    "actor", flat=True
                )
            ),
            [self.bob.pk],
        )
        self.assertTrue(
            Event.objects.filter(item=item, action=Action.COMPLETED).exists()
        )

    def test_a_stored_rule_which_isnt_valid_makes_no_next(self):
        """INTERVAL=0 hung completing (dateutil looped forever), -1 was an
        error; rules stored before they were refused just stop"""
        for rule in ["FREQ=DAILY;INTERVAL=0", "FREQ=DAILY;INTERVAL=-1"]:
            with self.subTest(rule=rule):
                item = self.todo("FREQ=DAILY", "2026-11-20")
                Todo.objects.filter(item=item).update(recurrence=rule)
                ops.complete(item, actor=self.ada)
                item.todo.refresh_from_db()
                self.assertTrue(item.todo.is_completed)
                self.assertIsNone(self.following(item))

    def test_a_stored_rule_which_isnt_valid_stays_when_saving_else(self):
        """Such a rule gives no date, never an error (found 2026-11-28,
        verification round 3): only a changed rule is validated, as for
        check-ins"""
        item = self.todo("FREQ=DAILY", "2026-11-20")
        Todo.objects.filter(item=item).update(recurrence="FREQ=DAILY;INTERVAL=0")
        ops.update_todo(item, actor=self.ada, recurrence_ends_on=d("2027-01-01"))
        ops.date_todos([item], actor=self.ada, dates=ops.Dates.SHIFT, days=7)
        todo = Todo.objects.get(item=item)
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on, todo.due_on),
            ("FREQ=DAILY;INTERVAL=0", d("2027-01-08"), d("2026-11-27")),
        )
        # Given again, it's refused
        with self.assertRaises(schedules.InvalidRule):
            ops.update_todo(item, actor=self.ada, recurrence="FREQ=DAILY;INTERVAL=-1")

    def test_without_a_rule_nothing_happens(self):
        item = self.todo("")
        ops.complete(item, actor=self.ada)
        self.assertEqual(Item.objects.filter(kind="todo").count(), 1)

    def test_next_date_after_today_not_after_the_due_date(self):
        item = self.todo("FREQ=WEEKLY;BYDAY=MO", "2026-10-05")
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(self.following(item).todo.due_on, d("2026-11-23"))

    def test_completed_early_is_next_due_after_the_due_date(self):
        # Due Friday, done on Wednesday: next due the Friday after
        item = self.todo("FREQ=WEEKLY;BYDAY=FR", "2026-11-27")
        with at("2026-11-25 10:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(self.following(item).todo.due_on, d("2026-12-04"))

    def test_moved_earlier_and_completed_early_makes_no_second_in_the_month(self):
        """Counted from the later of the due date and the series' own date
        (decided 2026-11-28 by the user, verification round 3): a monthly
        one moved from the 1st of December to the 25th of November and
        completed then is next due on the 1st of January, also further on
        in a series"""
        first = self.todo("FREQ=MONTHLY;BYMONTHDAY=1", "2026-12-01")
        ops.update_todo(first, actor=self.ada, due_on=d("2026-11-25"))
        with at("2026-11-25 10:00"):
            ops.complete(first, actor=self.ada)
        second = self.following(first)
        self.assertEqual(second.todo.due_on, d("2027-01-01"))
        ops.update_todo(second, actor=self.ada, due_on=d("2026-12-28"))
        with at("2026-12-28 10:00"):
            ops.complete(second, actor=self.ada)
        self.assertEqual(self.following(second).todo.due_on, d("2027-02-01"))

    def test_without_due_date_counts_from_today(self):
        item = self.todo("FREQ=DAILY")
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(self.following(item).todo.due_on, d("2026-11-21"))

    def test_end_of_month(self):
        rule = schedules.from_preset("monthly", d("2026-01-31"))
        item = self.todo(rule, "2026-01-31")
        due = []
        for today in ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]:
            with at(f"{today} 12:00"):
                ops.complete(item, actor=self.ada)
            item = self.following(item)
            due.append(item.todo.due_on.isoformat())
        self.assertEqual(due, ["2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"])

    def test_leap_day(self):
        item = self.todo(schedules.from_preset("yearly", d("2028-02-29")), "2028-02-29")
        with at("2028-02-29 12:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(self.following(item).todo.due_on, d("2029-02-28"))

    def test_last_weekday_of_the_month(self):
        item = self.todo("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", "2026-10-30")
        with at("2026-10-30 12:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(self.following(item).todo.due_on, d("2026-11-30"))

    def test_time_zone_around_midnight(self):
        # 23:30 UTC is already the next day in Zurich, summer and winter
        for utc, due in [
            ("2026-07-10 22:30", "2026-07-12"),  # 11 July, 00:30 CEST
            ("2026-07-10 21:30", "2026-07-11"),  # 10 July, 23:30 CEST
            ("2026-12-10 23:30", "2026-12-12"),  # 11 December, 00:30 CET
            ("2026-12-10 22:30", "2026-12-11"),  # 10 December, 23:30 CET
            ("2026-03-28 23:30", "2026-03-30"),  # the night of the change
            ("2026-10-24 22:30", "2026-10-26"),  # the night of the change back
        ]:
            with self.subTest(utc=utc):
                item = self.todo("FREQ=DAILY")
                with at(utc, ZoneInfo("UTC")):
                    ops.complete(item, actor=self.ada)
                self.assertEqual(self.following(item).todo.due_on, d(due))

    def test_count(self):
        item = self.todo("FREQ=DAILY", "2026-11-20", recurrence_count=2)
        counts = []
        with at("2026-11-20 12:00"):
            while item:
                ops.complete(item, actor=self.ada)
                item = self.following(item)
                counts.append(item and item.todo.recurrence_count)
        self.assertEqual(counts, [1, 0, None])

    def test_end_date(self):
        item = self.todo("FREQ=DAILY", "2026-11-20", recurrence_ends_on=d("2026-11-21"))
        with at("2026-11-20 12:00"):
            ops.complete(item, actor=self.ada)
            second = self.following(item)
            self.assertEqual(second.todo.due_on, d("2026-11-21"))
            self.assertEqual(second.todo.recurrence_ends_on, d("2026-11-21"))
        with at("2026-11-21 12:00"):
            ops.complete(second, actor=self.ada)
        self.assertIsNone(self.following(second))

    def test_the_count_and_the_end_date_move_along(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        ops.update_todo(
            item, actor=self.ada, recurrence_count=2, recurrence_ends_on=d("2026-12-31")
        )
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.ada)
        new = self.following(item)
        self.assertEqual(
            (new.todo.recurrence_count, new.todo.recurrence_ends_on),
            (1, d("2026-12-31")),
        )
        item.todo.refresh_from_db()
        self.assertEqual(
            (item.todo.recurrence_count, item.todo.recurrence_ends_on), (None, None)
        )

    def test_a_used_up_rule_stays_where_it_is(self):
        # Nothing new: nothing to move to
        item = self.todo("FREQ=DAILY", "2026-11-20")
        ops.update_todo(item, actor=self.ada, recurrence_count=0)
        ops.complete(item, actor=self.ada)
        self.assertFalse(Item.objects.filter(todo__previous=item).exists())
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "FREQ=DAILY")

    def test_reopening_keeps_the_next_and_makes_no_second(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        ops.reopen(item, actor=self.ada)
        self.assertTrue(Item.objects.filter(pk=new.pk).exists())
        ops.complete(item, actor=self.ada)
        self.assertEqual(Item.objects.filter(todo__previous=item).count(), 1)
        # Not even once the next one is done: one series, no branches
        ops.complete(new, actor=self.ada)
        ops.reopen(item, actor=self.ada)
        ops.complete(item, actor=self.ada)
        self.assertEqual(Item.objects.filter(todo__previous=item).count(), 1)

    def test_trashing_the_next_one_ends_the_series(self):
        """Decided 2026-11-28 (verification round 1): the trash too, so
        completing the previous one again never starts a second series"""
        item = self.todo("FREQ=DAILY", "2026-11-20")
        ops.complete(item, actor=self.ada)
        ops.trash(self.following(item), actor=self.ada)
        ops.reopen(item, actor=self.ada)
        ops.complete(item, actor=self.ada)
        self.assertEqual(Item.objects.filter(todo__previous=item).count(), 1)
        # A rule given again by hand starts a new series (decided
        # 2026-11-28 by the user, verification round 3)
        ops.reopen(item, actor=self.ada)
        ops.update_todo(item, actor=self.ada, recurrence="FREQ=DAILY")
        ops.complete(item, actor=self.ada)
        self.assertEqual(Item.objects.filter(todo__previous=item).count(), 2)

    def test_a_rule_given_again_starts_a_new_series(self):
        """Decided 2026-11-28 by the user (verification round 3): the rule
        moved on, so one there again was set by hand"""
        item = self.todo("FREQ=WEEKLY;BYDAY=FR", "2026-11-20")
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.ada)
        ops.reopen(item, actor=self.ada)
        ops.update_todo(
            item,
            actor=self.ada,
            due_on=d("2026-12-01"),
            recurrence="FREQ=MONTHLY;BYMONTHDAY=1",
        )
        with at("2026-12-01 10:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(
            sorted(Todo.objects.filter(previous=item).values_list("due_on", flat=True)),
            [d("2026-11-27"), d("2027-01-01")],
        )
        # And its rule moved on to the new one
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "")

    def test_assignees_who_cant_follow_are_left_out(self):
        item = self.todo("FREQ=DAILY", assignees=[self.ada, self.cleo])
        # Hidden from clients since: Cleo can't see the next to-do
        ops.set_visibility(self.list, visible=False, actor=self.ada)
        ops.complete(item, actor=self.ada)
        self.assertEqual(list(self.following(item).todo.assignees.all()), [self.ada])

    def test_deactivated_assignees_stay(self):
        """Assigned, not subscribed (decided 2026-11-28, specs/handover.md)"""
        item = self.todo("FREQ=DAILY", assignees=[self.ada, self.bob])
        activation.deactivate([self.bob], actor=person("Root", is_admin=True))
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        self.assertEqual(set(new.todo.assignees.all()), {self.ada, self.bob})
        assignment = new.todo.assignment_set.get(user=self.bob)
        self.assertEqual(assignment.assigned_by, self.ada)
        self.assertFalse(Subscription.objects.filter(item=new, user=self.bob).exists())

    def test_the_lists_watchers_are_subscribed(self):
        """Like a new to-do (decided 2026-11-28, specs/notifications.md,
        "Watching a list"): those who see it"""
        item = self.todo("FREQ=DAILY", todolist=self.internal)
        dan = person("Dan")
        set_level_override(dan, NotificationLevel.EVERYTHING, item=self.internal)
        # Set while Cleo still saw it
        watching_unseen(self.cleo, self.internal)
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        self.assertTrue(Subscription.objects.filter(item=new, user=dan).exists())
        self.assertFalse(Subscription.objects.filter(item=new, user=self.cleo).exists())

    def test_only_who_sees_it_stays_subscribed(self):
        """A client subscribed to a to-do moved into an internal list isn't
        subscribed to its next one (decided 2026-11-29 by the user,
        verification round 5)"""
        item = self.todo("FREQ=WEEKLY")
        subscribe(self.cleo, item)
        ops.move_todos([item], todolist=self.internal, actor=self.ada)
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        self.assertFalse(new.is_client_visible)
        self.assertTrue(Subscription.objects.filter(item=new, user=self.ada).exists())
        self.assertFalse(Subscription.objects.filter(item=new, user=self.cleo).exists())

    def test_bookmarks_move_to_the_next_one(self):
        """As they were, so their place in "newest first" stays; reopening
        the completed one leaves them, as the rule (decided 2026-12-22 by
        the user, verification round 39)"""
        item = self.todo("FREQ=WEEKLY")
        for user in [self.ada, self.cleo]:
            add_bookmark(user, item=item)
        before = set(Bookmark.objects.values_list("pk", "user", "created_at"))
        ops.complete(item, actor=self.bob)
        new = self.following(item)
        self.assertEqual(
            set(
                Bookmark.objects.filter(item=new).values_list(
                    "pk", "user", "created_at"
                )
            ),
            before,
        )
        ops.reopen(item, actor=self.bob)
        ops.complete(item, actor=self.bob)
        self.assertEqual(Bookmark.objects.filter(item=new).count(), 2)
        self.assertFalse(Bookmark.objects.filter(item=item).exists())

    def test_bookmarks_of_who_doesnt_see_the_next_one_stay(self):
        item = self.todo("FREQ=WEEKLY")
        for user in [self.ada, self.cleo]:
            add_bookmark(user, item=item)
        ops.move_todos([item], todolist=self.internal, actor=self.ada)
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        self.assertEqual(Bookmark.objects.get(item=new).user, self.ada)
        self.assertEqual(Bookmark.objects.get(item=item).user, self.cleo)

    def test_bookmarks_stay_when_the_series_ends(self):
        item = self.todo("FREQ=WEEKLY")
        ops.update_todo(item, actor=self.ada, recurrence_count=0)
        add_bookmark(self.ada, item=item)
        ops.complete(item, actor=self.ada)
        self.assertIsNone(self.following(item))
        self.assertTrue(Bookmark.objects.filter(item=item).exists())

    def test_assignees_removed_from_the_project_arent_brought_back(self):
        """Assigning makes members; the next to-do doesn't make somebody
        removed since a member again"""
        dan = person("Dan")
        item = self.todo("FREQ=DAILY", assignees=[self.ada, dan])
        self.assertTrue(self.project.is_member(dan))
        project_ops.remove_member(self.project, dan, actor=self.ada)
        ops.complete(item, actor=self.ada)
        self.assertEqual(list(self.following(item).todo.assignees.all()), [self.ada])
        self.assertFalse(self.project.is_member(dan))

    def test_a_client_completes_a_visible_recurring_todo(self):
        item = self.todo("FREQ=DAILY", "2026-11-20", assignees=[self.cleo])
        with at("2026-11-20 12:00"):
            ops.complete(item, actor=self.cleo)
        new = self.following(item)
        self.assertEqual(new.todo.due_on, d("2026-11-21"))
        self.assertTrue(new.is_client_visible)
        self.assertEqual(list(new.todo.assignees.all()), [self.cleo])

    def test_the_next_one_starts_unticked(self):
        """Its checklist starts again (decided 2026-11-28 by the user,
        verification round 2), the stored counts too"""
        item = self.todo(
            "FREQ=DAILY", "2026-11-20", notes="Steps\n\n- [x] water\n- [ ] feed"
        )
        ops.complete(item, actor=self.ada)
        new = self.following(item).todo
        self.assertEqual(new.notes, "Steps\n\n- [ ] water\n- [ ] feed")
        self.assertEqual((new.checklist_done, new.checklist_total), (0, 2))
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.notes, "Steps\n\n- [x] water\n- [ ] feed")

    def test_postponing_one_keeps_the_rhythm(self):
        """The series keeps its own anchor (decided 2026-11-28 by the user,
        verification round 2): postponing one doesn't shift the rest"""
        quarterly = self.todo("FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=1", "2027-01-01")
        ops.update_todo(quarterly, actor=self.ada, due_on=d("2027-02-02"))
        with at("2027-02-02 12:00"):
            ops.complete(quarterly, actor=self.ada)
        self.assertEqual(self.following(quarterly).todo.due_on, d("2027-04-01"))
        biweekly = self.todo("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO", "2027-01-04")
        ops.update_todo(biweekly, actor=self.ada, due_on=d("2027-01-11"))
        due = []
        for today in ["2027-01-11", "2027-01-18"]:
            with at(f"{today} 12:00"):
                ops.complete(biweekly, actor=self.ada)
            biweekly = self.following(biweekly)
            due.append(biweekly.todo.due_on.isoformat())
            # Its own date in the series (verification round 3)
            self.assertEqual(biweekly.todo.recurrence_anchor, biweekly.todo.due_on)
        self.assertEqual(due, ["2027-01-18", "2027-02-01"])

    def test_a_new_rule_counts_from_the_due_date(self):
        item = self.todo("", "2027-01-04")
        ops.update_todo(
            item, actor=self.ada, recurrence="FREQ=WEEKLY;INTERVAL=2;BYDAY=MO"
        )
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence_anchor, d("2027-01-04"))
        ops.update_todo(item, actor=self.ada, due_on=d("2027-01-11"))
        # Its end alone keeps the anchor, another rule doesn't
        ops.update_todo(item, actor=self.ada, recurrence_count=5)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence_anchor, d("2027-01-04"))
        ops.update_todo(
            item, actor=self.ada, recurrence="FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TU"
        )
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence_anchor, d("2027-01-11"))
        with at("2027-01-11 12:00"):
            ops.complete(item, actor=self.ada)
        self.assertEqual(self.following(item).todo.due_on, d("2027-01-12"))
        # Removing the rule removes the anchor
        other = self.todo("FREQ=DAILY", "2027-01-04")
        ops.update_todo(other, actor=self.ada, recurrence="")
        other.todo.refresh_from_db()
        self.assertIsNone(other.todo.recurrence_anchor)

    def test_without_a_due_date_the_first_due_date_is_the_anchor(self):
        item = self.todo("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO")
        self.assertIsNone(item.todo.recurrence_anchor)
        ops.update_todo(item, actor=self.ada, due_on=d("2027-01-04"))
        ops.update_todo(item, actor=self.ada, due_on=d("2027-01-11"))
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence_anchor, d("2027-01-04"))
        # Without any, the first next one's due date
        dateless = self.todo("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO")
        with at("2027-01-06 12:00"):
            ops.complete(dateless, actor=self.ada)
        new = self.following(dateless)
        self.assertEqual(new.todo.due_on, d("2027-01-18"))
        self.assertEqual(new.todo.recurrence_anchor, d("2027-01-18"))

    def test_shifting_the_dates_shifts_the_anchor(self):
        """ "Due date…" shifting and copying with shifted dates move the
        whole series, "repeats until" too"""
        item = self.todo("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO", "2027-01-04")
        ops.date_todos([item], actor=self.ada, dates=ops.Dates.SHIFT, days=7)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence_anchor, d("2027-01-11"))
        ops.date_todos(
            [item], actor=self.ada, dates=ops.Dates.KEEP, due_on=d("2027-01-18")
        )
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence_anchor, d("2027-01-11"))
        for dates, anchor in [
            (ops.Dates.KEEP, d("2027-01-11")),
            (ops.Dates.SHIFT, d("2027-01-18")),
            (ops.Dates.REMOVE, None),
        ]:
            with self.subTest(dates=dates):
                copy = ops.copy_list(
                    self.list,
                    project=self.project,
                    title="Chores",
                    actor=self.ada,
                    dates=dates,
                    days=7,
                )
                todo = Todo.objects.get(item__parent=copy)
                self.assertEqual(todo.recurrence_anchor, anchor)

    def test_shifting_one_postponed_past_its_end(self):
        """Postponing past "repeats until" is allowed; moving it on with
        the end doesn't check the end (decided 2026-11-29 by the user,
        verification round 5: "Move by" refused the selection)"""
        item = self.todo(
            "FREQ=WEEKLY;BYDAY=TH", "2026-12-03", recurrence_ends_on=d("2026-12-10")
        )
        ops.update_todo(item, actor=self.ada, due_on=d("2026-12-14"))
        ops.date_todos([item], actor=self.ada, dates=ops.Dates.SHIFT, days=7)
        todo = Todo.objects.get(item=item)
        self.assertEqual(
            (todo.due_on, todo.recurrence_ends_on), (d("2026-12-21"), d("2026-12-17"))
        )

    def test_update_and_validation(self):
        item = self.todo("")
        ops.update_todo(
            item,
            actor=self.ada,
            recurrence=" rrule:freq=daily ",
            recurrence_ends_on=d("2027-01-01"),
            recurrence_count=3,
        )
        todo = item.todo
        todo.refresh_from_db()
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on, todo.recurrence_count),
            ("FREQ=DAILY", d("2027-01-01"), 3),
        )
        # The end alone keeps the rule
        ops.update_todo(item, actor=self.ada, recurrence_count=None)
        todo.refresh_from_db()
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on), ("FREQ=DAILY", d("2027-01-01"))
        )
        with self.assertRaises(schedules.InvalidRule):
            ops.update_todo(item, actor=self.ada, recurrence="FREQ=HOURLY")
        with self.assertRaises(schedules.InvalidRule):
            self.todo("sometimes")
        # Removing the rule removes its end and count
        ops.update_todo(item, actor=self.ada, recurrence="")
        todo.refresh_from_db()
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on, todo.recurrence_count),
            ("", None, None),
        )

    def test_the_next_ones_mentions_as_a_copys(self):
        """Stored silently as copied rows, so search finds it by the
        current names and typing a person again tells them (decided
        2026-12-13 by the user, verification round 29)"""
        item = ops.create_todo(
            todolist=self.internal,
            title=f"Water the plants with {mention(self.bob)}",
            notes=f"Ask {mention(self.cleo)}",
            creator=self.ada,
            due_on=d("2026-11-16"),
            recurrence="FREQ=WEEKLY;BYDAY=MO",
        )
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.ada)
        new = self.following(item)
        # Cleo doesn't see the internal list
        self.assertEqual(
            dict(Mention.objects.filter(item=new).values_list("user", "copied")),
            {self.bob.pk: True},
        )
        self.assertFalse(
            Event.objects.get(item=new, action=Action.CREATED).data.get("mentioned")
        )
        ops.update_todo(
            new,
            actor=self.ada,
            notes=f"Ask {mention(self.cleo)} and {mention(self.bob)}",
        )
        event = Event.objects.filter(item=new, action=Action.EDITED).latest("pk")
        self.assertEqual(event.data.get("mentioned"), [self.bob.pk])


def mention(user):
    return f"[@{user.get_short_name()}](person:{user.pk})"


class PagesTest(RecurrenceTestCase):
    def test_the_todo_page_sets_the_repeat(self):
        item = self.todo("", "2026-11-20")
        self.client.force_login(self.ada)
        url = item.get_absolute_url()
        # The page shows a repeat only when there is one (decided 2026-12-13
        # by the user, UI review); its edit form offers it
        self.assertNotContains(self.client.get(url), "Repeats")
        self.assertContains(self.client.get(f"{url}edit/"), "Repeat")
        data = {
            "form": "todo",
            "title": "Water",
            "due_on": "2026-11-20",
            "recurrence_frequency": "weekly",
            "recurrence_interval": "1",
            "recurrence_weekdays": ["FR"],
            "recurrence_count": "3",
        }
        self.assertRedirects(self.client.post(url, data), url)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "FREQ=WEEKLY;BYDAY=FR")
        self.assertEqual(item.todo.recurrence_count, 3)
        self.assertContains(self.client.get(url), "Every Friday.")
        response = self.client.get(url + "edit/")
        self.assertContains(response, '<option value="weekly" selected>')
        # Another rule
        data |= {"recurrence_weekdays": ["MO", "TH"]}
        self.client.post(url, data)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "FREQ=WEEKLY;BYDAY=MO,TH")
        self.assertContains(self.client.get(url), "Every Monday, Thursday")
        # Invalid: no day, no number
        for bad in [{"recurrence_weekdays": []}, {"recurrence_interval": "0"}]:
            response = self.client.post(url, data | bad)
            self.assertEqual(response.status_code, 200)
            item.todo.refresh_from_db()
            self.assertEqual(item.todo.recurrence, "FREQ=WEEKLY;BYDAY=MO,TH")
        # Removing it
        self.client.post(url, data | {"recurrence_frequency": ""})
        item.todo.refresh_from_db()
        self.assertEqual((item.todo.recurrence, item.todo.recurrence_count), ("", None))

    def test_a_form_opened_before_completing_keeps_the_rule_moved_on(self):
        """The form re-sent the rule it showed: the completed to-do got its
        rule back, two series once reopened and completed (decided
        2026-11-29 by the user, verification round 4); a rule given by hand
        still starts one (round 3)"""
        item = self.todo("FREQ=WEEKLY;BYDAY=FR", "2026-11-20")
        url = item.get_absolute_url()
        self.client.force_login(self.ada)
        form = self.client.get(url + "edit/").context["form"]
        shown = {f.name: f.value() for f in form.hidden_fields()}
        with at("2026-11-20 10:00"):
            ops.complete(item, actor=self.bob)
        data = rule_post("FREQ=WEEKLY;BYDAY=FR") | shown
        data |= {"form": "todo", "title": "Water the cactus", "due_on": "2026-11-20"}
        self.assertRedirects(self.client.post(url, data), url)
        item.refresh_from_db()
        item.todo.refresh_from_db()
        self.assertEqual(item.title, "Water the cactus")
        self.assertEqual(item.todo.recurrence, "")
        self.assertEqual(self.following(item).todo.recurrence, "FREQ=WEEKLY;BYDAY=FR")
        # Given in a form opened after completing: a new series
        form = self.client.get(url + "edit/").context["form"]
        shown = {f.name: f.value() for f in form.hidden_fields()}
        data = rule_post("FREQ=WEEKLY;BYDAY=FR") | shown
        data |= {"form": "todo", "title": "Water the cactus", "due_on": "2026-11-20"}
        self.assertRedirects(self.client.post(url, data), url)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "FREQ=WEEKLY;BYDAY=FR")

    def test_repeats_until_before_the_due_date_refused(self):
        """Decided 2026-11-29 by the user (verification round 4)"""
        item = self.todo("", "2026-11-20")
        self.client.force_login(self.ada)
        url = item.get_absolute_url()
        data = rule_post("FREQ=WEEKLY;BYDAY=FR") | {
            "form": "todo",
            "title": "Water",
            "due_on": "2026-11-20",
            "recurrence_ends_on": "2026-11-13",
        }
        response = self.client.post(url, data)
        self.assertContains(response, "The repeats can&#x27;t end before the due date.")
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "")
        with self.assertRaisesMessage(
            ops.InvalidDates, "The repeats can't end before the due date."
        ):
            self.todo("FREQ=DAILY", "2026-11-20", recurrence_ends_on=d("2026-11-19"))

    def test_saving_keeps_a_stored_rule_which_isnt_valid(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        Todo.objects.filter(item=item).update(recurrence="FREQ=DAILY;INTERVAL=0")
        self.client.force_login(self.ada)
        url = item.get_absolute_url()
        data = {"form": "todo", "title": "Other", "recurrence_keep": "1"}
        self.assertRedirects(self.client.post(url, data), url)
        item.refresh_from_db()
        self.assertEqual(item.title, "Other")
        self.assertEqual(item.todo.recurrence, "FREQ=DAILY;INTERVAL=0")

    def test_saving_keeps_rules_the_widget_cant_show(self):
        """Rules from the API or the CLI: saving the form with a new title
        keeps them, whether the widget shows them or not"""
        self.client.force_login(self.ada)
        for rule in [
            "FREQ=WEEKLY;BYDAY=MO",
            "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO",
            "FREQ=MONTHLY;BYMONTHDAY=1",
            "FREQ=YEARLY;BYMONTH=1;BYMONTHDAY=1",
            # The widget can't show these
            "FREQ=MONTHLY;BYMONTHDAY=1,15",
            "FREQ=MONTHLY;BYMONTHDAY=-1",
            "FREQ=WEEKLY",
            "FREQ=MONTHLY;BYDAY=MO,WE;BYSETPOS=1",
            "FREQ=YEARLY;BYMONTH=1,7;BYMONTHDAY=1",
            "FREQ=WEEKLY;WKST=SU;BYDAY=MO",
        ]:
            item = self.todo(rule, "2026-11-20")
            url = item.get_absolute_url()
            page = self.client.get(url + "edit/")
            shown = schedules.rule_fields(rule) is not None
            self.assertEqual(
                "can't be edited here" in page.content.decode(), not shown, rule
            )
            data = rule_post(rule) | {"form": "todo", "title": "Renamed"}
            data["assignees"] = []
            self.assertRedirects(self.client.post(url, data), url)
            item.todo.refresh_from_db()
            self.assertEqual(item.todo.recurrence, schedules.validate(rule))
            self.assertEqual(Item.objects.get(pk=item.pk).title, "Renamed")

    def test_the_last_of_a_counted_series_stays_the_last(self):
        """It has 0 left: the form shows and takes that, the API takes
        back what it gave (found 2026-11-28, verification round 2: shown
        empty, saved as no limit, the series went on for ever)"""
        first = self.todo("FREQ=DAILY", "2026-11-20")
        ops.update_todo(first, actor=self.ada, recurrence_count=1)
        ops.complete(first, actor=self.ada)
        last = Item.objects.get(todo__previous=first)
        self.assertEqual(last.todo.recurrence_count, 0)
        self.client.force_login(self.ada)
        url = last.get_absolute_url()
        page = self.client.get(url + "edit/").content.decode()
        shown = re.search(
            r'name="recurrence_count"[^>]*?value="([^"]*)"', page, re.DOTALL
        )
        self.assertEqual(shown.group(1), "0")
        data = rule_post("FREQ=DAILY") | {
            "form": "todo",
            "title": "Renamed",
            "due_on": last.todo.due_on.isoformat(),
            "assignees": [],
            "recurrence_count": shown.group(1),
        }
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(Todo.objects.get(item=last).recurrence_count, 0)
        # Elsewhere 0 isn't a count to ask for
        other = self.todo("FREQ=DAILY", "2026-11-20")
        response = self.client.post(
            other.get_absolute_url(), data | {"due_on": "2026-11-20"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(Todo.objects.get(item=other).recurrence_count)

    def test_saving_an_unchanged_form_changes_nothing(self):
        """Rules written differently (order of days, the default interval
        and week start) are stored in their canonical form, which the
        widget shows (decided 2026-11-21): saving changes nothing"""
        self.client.force_login(self.ada)
        for written, rule in [
            ("FREQ=WEEKLY;BYDAY=TH,MO", "FREQ=WEEKLY;BYDAY=MO,TH"),
            ("FREQ=WEEKLY;INTERVAL=1;BYDAY=MO", "FREQ=WEEKLY;BYDAY=MO"),
            ("FREQ=WEEKLY;BYDAY=MO;WKST=MO", "FREQ=WEEKLY;BYDAY=MO"),
        ]:
            item = self.todo(written, "2026-11-20")
            self.assertEqual(item.todo.recurrence, rule)
            url = item.get_absolute_url()
            page = self.client.get(url + "edit/").content.decode()
            self.assertNotIn("can't be edited here", page)
            self.assertIn(schedules.describe(rule), page)
            data = rule_post(rule) | {
                "form": "todo",
                "title": item.title,
                "due_on": "2026-11-20",
                "assignees": [],
            }
            events = item.events.count()
            self.assertRedirects(self.client.post(url, data), url)
            item.todo.refresh_from_db()
            self.assertEqual(item.todo.recurrence, rule)
            self.assertEqual(item.events.count(), events, rule)

    def test_replacing_a_rule_the_widget_cant_show(self):
        self.client.force_login(self.ada)
        rule = "FREQ=MONTHLY;BYMONTHDAY=1,15"
        item = self.todo(rule, "2026-11-20")
        url = item.get_absolute_url()
        data = {"form": "todo", "title": "Water", "recurrence_replace": "1"}
        data |= rule_post(rule) | {
            "recurrence_frequency": "daily",
            "recurrence_interval": "3",
        }
        self.assertRedirects(self.client.post(url, data), url)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "FREQ=DAILY;INTERVAL=3")
        # Replacing with nothing removes it
        item = self.todo(rule, "2026-11-20")
        data |= {"recurrence_frequency": ""}
        self.client.post(item.get_absolute_url(), data)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "")

    def test_keeping_is_only_for_the_rule_there_is(self):
        """The hidden field on a to-do without a rule, or on the inline form,
        keeps nothing: no rule"""
        self.client.force_login(self.ada)
        item = self.todo("", "2026-11-20")
        url = item.get_absolute_url()
        data = {"form": "todo", "title": "Water", "recurrence_keep": "1"}
        self.assertRedirects(self.client.post(url, data), url)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "")

    def test_the_inline_form(self):
        self.client.force_login(self.ada)
        url = self.list.get_absolute_url()
        self.assertContains(self.client.get(url), 'name="recurrence_frequency"')
        response = self.client.post(
            url,
            {
                "title": "Pay rent",
                "due_on": "2026-01-31",
                "recurrence_frequency": "monthly",
                "recurrence_interval": "1",
                "recurrence_monthly": "day",
                "recurrence_month_day": "31",
                "recurrence_ends_on": "2027-01-31",
            },
            headers={"X-Biwak-Fragment": "1"},
        )
        self.assertEqual(response.status_code, 201)
        todo = Item.objects.get(title="Pay rent").todo
        self.assertEqual(
            (todo.recurrence, todo.recurrence_ends_on),
            ("FREQ=MONTHLY;BYMONTHDAY=28,29,30,31;BYSETPOS=-1", d("2027-01-31")),
        )
        response = self.client.post(
            url,
            {
                "title": "Bad",
                "recurrence_frequency": "yearly",
                "recurrence_interval": "1",
                "recurrence_year_month": "2",
                "recurrence_year_day": "30",
            },
            headers={"X-Biwak-Fragment": "1"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("doesn't exist", response.content.decode())
        self.assertFalse(Item.objects.filter(title="Bad").exists())
        # Without JavaScript: no fragment, the form comes back with the error
        response = self.client.post(
            url,
            {
                "title": "Bad",
                "recurrence_frequency": "weekly",
                "recurrence_interval": "1",
            },
        )
        self.assertContains(response, "Choose at least one weekday.")
        self.assertFalse(Item.objects.filter(title="Bad").exists())

    def test_a_failed_post_without_javascript_keeps_what_was_typed(self):
        """The form of the group it was sent from comes back open, filled in,
        with its errors; the other forms stay as they were"""
        group = ops.create_group(todolist=self.list.todolist, title="Soon")
        self.client.force_login(self.ada)
        response = self.client.post(
            self.list.get_absolute_url(),
            {
                "title": "Bad title",
                "notes": "Some <notes>",
                "due_on": "not a date",
                "assignees": [str(self.ada.pk)],
                "group": str(group.pk),
                "recurrence_frequency": "weekly",
                "recurrence_interval": "1",
            },
        )
        html = response.content.decode()
        self.assertEqual(html.count("data-add-todo open"), 1)
        self.assertEqual(html.count('value="Bad title"'), 1)
        self.assertEqual(html.count("Some &lt;notes&gt;"), 1)
        self.assertEqual(html.count('value="not a date"'), 1)
        self.assertEqual(html.count("Enter a valid date."), 1)
        self.assertEqual(html.count("Choose at least one weekday."), 1)
        self.assertEqual(
            len(
                re.findall(
                    r'<option\s+value="\d+"\s+data-member="[a-z]+"\s+selected', html
                )
            ),
            1,
        )
        # The open form is the group's
        open_form = html[html.index("data-add-todo open") :]
        self.assertLess(
            open_form.index('value="Bad title"'), open_form.index("</form>")
        )
        self.assertEqual(html.count('value="weekly" selected'), 1)
        self.assertFalse(Item.objects.filter(title="Bad title").exists())

    def test_clients_use_the_widget_on_what_they_created(self):
        self.client.force_login(self.cleo)
        url = self.list.get_absolute_url()
        response = self.client.post(
            url,
            {
                "title": "Client's chore",
                "recurrence_frequency": "daily",
                "recurrence_interval": "2",
            },
            headers={"X-Biwak-Fragment": "1"},
        )
        self.assertEqual(response.status_code, 201)
        item = Item.objects.get(title="Client's chore")
        self.assertEqual(item.todo.recurrence, "FREQ=DAILY;INTERVAL=2")
        page = item.get_absolute_url()
        self.assertContains(self.client.get(page), "Every 2 days")
        data = {
            "form": "todo",
            "title": "Client's chore",
            "recurrence_frequency": "monthly",
            "recurrence_interval": "1",
            "recurrence_monthly": "nth",
            "recurrence_ordinal": "2",
            "recurrence_weekday": "TU",
        }
        self.assertRedirects(self.client.post(page, data), page)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "FREQ=MONTHLY;BYDAY=TU;BYSETPOS=2")
        # Internal ones are not there
        internal = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        self.assertEqual(self.client.get(internal.get_absolute_url()).status_code, 404)

    def test_the_inline_forms_of_groups_dont_share_ids(self):
        group = ops.create_group(todolist=self.list.todolist, title="Later")
        self.client.force_login(self.ada)
        html = self.client.get(self.list.get_absolute_url()).content.decode()
        ids = re.findall(r'id="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(f"id_recurrence_{group.pk}_frequency", ids)
        self.assertIn("id_recurrence_ungrouped_frequency", ids)

    def test_completing_from_the_page_and_the_link_to_the_previous(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        self.client.force_login(self.ada)
        with at("2026-11-20 12:00"):
            self.client.post(f"/todos/{item.pk}/toggle/", {"done": "1"})
        new = self.following(item)
        with at("2026-12-01 12:00"):
            response = self.client.get(new.get_absolute_url())
        self.assertContains(response, "Previous:")
        self.assertIn(
            "completed on 20 Nov 2026 by Ada", strip_tags(response.content.decode())
        )
        self.assertContains(response, item.get_absolute_url())

    def test_the_previous_completed_by_nobody(self):
        """Found 2026-11-28 (verification round 3): a 500, the page named
        the completer of the previous to-do without checking there was
        one; "Biwak", like the feed"""
        item = self.todo("FREQ=WEEKLY;BYDAY=MO", "2026-11-16")
        ops.complete(item, actor=self.ada)
        ops.reopen(item, actor=self.ada)
        with importing(noted="basecamp"):
            ops.complete(item, actor=None)
        new = Item.objects.get(todo__previous=item)
        self.client.force_login(self.ada)
        response = self.client.get(new.get_absolute_url())
        self.assertContains(response, "Previous:")
        self.assertIn(" by Biwak", strip_tags(response.content.decode()))

    def test_an_obsolete_previous_isnt_completed(self):
        """Found 2026-12-20 (verification round 37): a previous to-do
        reopened and marked obsolete read "completed … by"; its title"""
        item = self.todo("FREQ=DAILY", "2026-11-20")
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        ops.reopen(item, actor=self.ada)
        ops.mark_obsolete(item, actor=self.ada)
        self.client.force_login(self.ada)
        html = self.client.get(new.get_absolute_url()).content.decode()
        link = re.search(
            rf'href="{item.get_absolute_url()}"\s*>(.*?)</a>', html, re.DOTALL
        )
        self.assertEqual(strip_tags(link[1]), item.title)

    def test_a_client_doesnt_see_an_internal_previous(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        ops.complete(item, actor=self.ada)
        new = self.following(item)
        # Moved to an internal list since
        ops.move_todo(item, todolist=self.internal, actor=self.ada)
        self.client.force_login(self.cleo)
        response = self.client.get(new.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Previous:")
        self.client.force_login(self.ada)
        self.assertContains(self.client.get(new.get_absolute_url()), "Previous:")


class APITest(RecurrenceTestCase):
    def api(self, user):
        _token, secret = APIToken.create_for(user=user, title="Test", access="write")
        return {"authorization": f"Bearer {secret}"}

    def send(self, method, path, user, data=None):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers=self.api(user),
        )

    def test_the_last_one_takes_back_its_0(self):
        first = self.todo("FREQ=DAILY", "2026-11-20", recurrence_count=1)
        ops.complete(first, actor=self.ada)
        last = Item.objects.get(todo__previous=first)
        data = {"title": "Renamed", "recurrence_count": 0}
        response = self.send("patch", f"todos/{last.pk}/", self.ada, data)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["recurrence_count"], 0)
        other = self.todo("FREQ=DAILY", "2026-11-20")
        response = self.send("patch", f"todos/{other.pk}/", self.ada, data)
        self.assertEqual(response.status_code, 400)

    def test_create_patch_and_complete(self):
        response = self.send(
            "post",
            f"lists/{self.list.pk}/todos/",
            self.ada,
            {
                "title": "Pay rent",
                "due_on": "2026-11-20",
                "recurrence": "monthly",
                "recurrence_count": 2,
                "recurrence_ends_on": "2027-12-31",
            },
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(data["recurrence"], "FREQ=MONTHLY;BYMONTHDAY=20")
        self.assertEqual(data["recurrence_description"], "the 20th of every month")
        self.assertEqual(data["recurrence_count"], 2)
        self.assertEqual(data["recurrence_ends_on"], "2027-12-31")
        self.assertIsNone(data["previous_id"])
        response = self.send(
            "patch", f"todos/{data['id']}/", self.ada, {"recurrence": "FREQ=DAILY"}
        )
        self.assertEqual(response.json()["recurrence"], "FREQ=DAILY")
        self.assertEqual(response.json()["recurrence_count"], 2)
        with at("2026-11-20 12:00"):
            response = self.send("post", f"todos/{data['id']}/complete/", self.ada)
        new = self.following(Item.objects.get(pk=data["id"]))
        # The rule moved to the new one
        self.assertEqual(response.json()["recurrence"], "")
        self.assertIsNone(response.json()["recurrence_count"])
        response = self.send("get", f"todos/{new.pk}/", self.ada)
        self.assertEqual(response.json()["previous_id"], data["id"])
        self.assertEqual(response.json()["recurrence_count"], 1)
        # null removes it with its end and count
        response = self.send(
            "patch", f"todos/{new.pk}/", self.ada, {"recurrence": None}
        )
        self.assertEqual(response.json()["recurrence"], "")
        self.assertIsNone(response.json()["recurrence_count"])

    def test_repeats_until_before_the_due_date_refused(self):
        """Decided 2026-11-29 by the user (verification round 4)"""
        data = {
            "title": "Pay rent",
            "due_on": "2026-11-20",
            "recurrence": "monthly",
            "recurrence_ends_on": "2026-11-19",
        }
        response = self.send("post", f"lists/{self.list.pk}/todos/", self.ada, data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"], "The repeats can't end before the due date."
        )
        item = self.todo("FREQ=DAILY", "2026-11-20")
        response = self.send(
            "patch",
            f"todos/{item.pk}/",
            self.ada,
            {"recurrence_ends_on": "2026-11-19"},
        )
        self.assertEqual(response.status_code, 400)
        item.todo.refresh_from_db()
        self.assertIsNone(item.todo.recurrence_ends_on)
        # The due date itself is fine
        response = self.send(
            "patch",
            f"todos/{item.pk}/",
            self.ada,
            {"recurrence_ends_on": "2026-11-20"},
        )
        self.assertEqual(response.status_code, 200)

    def test_rules_are_stored_canonical(self):
        """However they're written, rules are stored and returned in their
        canonical form (decided 2026-11-21)"""
        response = self.send(
            "post",
            f"lists/{self.list.pk}/todos/",
            self.ada,
            {"title": "Water", "recurrence": "rrule:byday=th,mo;freq=weekly;wkst=mo"},
        )
        self.assertEqual(response.json()["recurrence"], "FREQ=WEEKLY;BYDAY=MO,TH")
        item = Item.objects.get(pk=response.json()["id"])
        self.assertEqual(item.todo.recurrence, "FREQ=WEEKLY;BYDAY=MO,TH")
        response = self.send(
            "patch",
            f"todos/{item.pk}/",
            self.ada,
            {"recurrence": "FREQ=MONTHLY;BYSETPOS=-1;BYMONTHDAY=30,28,29;INTERVAL=1"},
        )
        self.assertEqual(
            response.json()["recurrence"],
            "FREQ=MONTHLY;BYMONTHDAY=28,29,30;BYSETPOS=-1",
        )

    def test_a_stored_rule_which_isnt_valid_stays(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        Todo.objects.filter(item=item).update(recurrence="FREQ=DAILY;INTERVAL=0")
        data = {"recurrence_ends_on": "2027-01-01"}
        response = self.send("patch", f"todos/{item.pk}/", self.ada, data)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["recurrence"], "FREQ=DAILY;INTERVAL=0")
        self.assertEqual(response.json()["recurrence_ends_on"], "2027-01-01")

    def test_postponing_through_the_api_keeps_the_rhythm(self):
        response = self.send(
            "post",
            f"lists/{self.list.pk}/todos/",
            self.ada,
            {"title": "Report", "due_on": "2027-01-01", "recurrence": "quarterly"},
        )
        pk = response.json()["id"]
        self.send("patch", f"todos/{pk}/", self.ada, {"due_on": "2027-02-02"})
        with at("2027-02-02 12:00"):
            self.send("post", f"todos/{pk}/complete/", self.ada)
        new = self.following(Item.objects.get(pk=pk))
        self.assertEqual(new.todo.due_on, d("2027-04-01"))

    def test_preset_follows_the_new_due_date(self):
        item = self.todo("")
        response = self.send(
            "patch",
            f"todos/{item.pk}/",
            self.ada,
            {"due_on": "2026-11-21", "recurrence": "weekly"},
        )
        self.assertEqual(response.json()["recurrence"], "FREQ=WEEKLY;BYDAY=SA")

    def test_errors(self):
        for body in [
            {"recurrence": "sometimes"},
            {"recurrence": "FREQ=WEEKLY;COUNT=3"},
            {"recurrence_count": 0, "recurrence": "daily"},
            {"recurrence": "FREQ=DAILY;INTERVAL=0"},
            {"recurrence": "FREQ=DAILY;INTERVAL=-1"},
            {"recurrence": "FREQ=MONTHLY;BYMONTHDAY=0"},
        ]:
            with self.subTest(body=body):
                response = self.send(
                    "post",
                    f"lists/{self.list.pk}/todos/",
                    self.ada,
                    {"title": "x"} | body,
                )
                self.assertEqual(response.status_code, 400)
        item = self.todo("")
        response = self.send(
            "patch", f"todos/{item.pk}/", self.ada, {"recurrence": "x"}
        )
        self.assertEqual(response.status_code, 400)

    def test_a_client_cant_store_a_rule_which_hangs(self):
        response = self.send(
            "post",
            f"lists/{self.list.pk}/todos/",
            self.cleo,
            {"title": "Water", "recurrence": "FREQ=DAILY;INTERVAL=0"},
        )
        self.assertEqual(response.status_code, 400)
        item = self.todo("")
        response = self.send(
            "patch",
            f"todos/{item.pk}/",
            self.cleo,
            {"recurrence": "FREQ=DAILY;INTERVAL=0"},
        )
        self.assertEqual(response.status_code, 400)
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.recurrence, "")

    def test_client_completes_and_doesnt_learn_internal_ids(self):
        item = self.todo("FREQ=DAILY", "2026-11-20")
        response = self.send("post", f"todos/{item.pk}/complete/", self.cleo)
        self.assertEqual(response.status_code, 200)
        new = self.following(item)
        ops.move_todo(item, todolist=self.internal, actor=self.ada)
        self.assertIsNone(
            self.send("get", f"todos/{new.pk}/", self.cleo).json()["previous_id"]
        )
        self.assertEqual(
            self.send("get", f"todos/{item.pk}/", self.cleo).status_code, 404
        )
        # Whoever sees it gets it, like the page's link (verification
        # round 1, consistent), also in lists
        self.assertEqual(
            self.send("get", f"todos/{new.pk}/", self.ada).json()["previous_id"],
            item.pk,
        )
        listed = self.send("get", f"lists/{self.list.pk}/todos/", self.ada).json()
        self.assertEqual({t["id"]: t["previous_id"] for t in listed}[new.pk], item.pk)
        # Not once it's in the trash
        ops.trash(item, actor=self.ada)
        self.assertIsNone(
            self.send("get", f"todos/{new.pk}/", self.ada).json()["previous_id"]
        )


class RuleMovesMigrationTest(RecurrenceTestCase):
    def test_done_ones_with_a_next_one_lose_their_rule(self):
        """specs/todos.md: the rule moves; series from before had it on
        every to-do"""
        from importlib import import_module

        from django.apps import apps

        migration = import_module("biwak.items.migrations.0021_recurrence_moves")
        old = self.todo("FREQ=DAILY", "2026-11-20")
        ops.complete(old, actor=self.ada)
        new = self.following(old)
        trashed_next = self.todo("FREQ=DAILY", "2026-11-20")
        ops.complete(trashed_next, actor=self.ada)
        ops.trash(self.following(trashed_next), actor=self.ada)
        alone = self.todo("FREQ=DAILY", "2026-11-20")
        ops.update_todo(alone, actor=self.ada, recurrence_count=0)
        ops.complete(alone, actor=self.ada)
        # As before the rule moved: on every to-do of the series
        Todo.objects.filter(item__in=[old, trashed_next]).update(
            recurrence="FREQ=DAILY", recurrence_count=3
        )
        migration.forwards(apps, None)
        rules = dict(
            Todo.objects.filter(item__in=[old, new, trashed_next, alone]).values_list(
                "item", "recurrence"
            )
        )
        self.assertEqual(
            rules,
            {
                old.pk: "",
                new.pk: "FREQ=DAILY",
                # Its next one is in the trash: as when completing
                trashed_next.pk: "FREQ=DAILY",
                # Used up, no next one
                alone.pk: "FREQ=DAILY",
            },
        )
        self.assertIsNone(Todo.objects.get(item=old).recurrence_count)


class AnchorMigrationTest(RecurrenceTestCase):
    def test_repeating_todos_count_from_their_due_date(self):
        """The series keeps its own anchor (decided 2026-11-28): those from
        before count from their due date, as they did"""
        from importlib import import_module

        from django.apps import apps

        migration = import_module("biwak.items.migrations.0027_recurrence_anchor")
        dated = self.todo("FREQ=DAILY", "2026-11-20")
        dateless = self.todo("FREQ=DAILY")
        plain = self.todo("", "2026-11-20")
        Todo.objects.update(recurrence_anchor=None)
        migration.forwards(apps, None)
        anchors = dict(
            Todo.objects.filter(item__in=[dated, dateless, plain]).values_list(
                "item", "recurrence_anchor"
            )
        )
        self.assertEqual(
            anchors, {dated.pk: d("2026-11-20"), dateless.pk: None, plain.pk: None}
        )
