"""Stale to-dos: warned, then marked obsolete (specs/stale-todos.md)"""

import copy
import datetime as dt
import json
import threading
import time
import zoneinfo
from unittest.mock import patch

import time_machine
from django.core import mail
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import APIToken, MailDelivery, NotificationLevel
from biwak.activity.mails import send_mails
from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import set_level_override, subscribe, unsubscribe
from biwak.audit.models import LoggedAction
from biwak.items import operations as ops, stale
from biwak.items.models import Item, StaleWarning, Todo
from biwak.organizations.operations import role_changed, sight
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.outbox.test_sending import failing
from biwak.palette.test_actions import palette_data
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership
from biwak.reactions.operations import add_reaction
from biwak.test_utils import external, person, project


ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")
# A Monday, the day of the run
NOW = dt.datetime(2026, 12, 7, 3, 0, tzinfo=ZURICH)


def days_ago(days, hour=10):
    return (NOW - dt.timedelta(days=days)).replace(hour=hour)


@override_settings(
    STALE_TODOS=True,
    BASE_URL="https://biwak.example.org",
    DEFAULT_FROM_EMAIL="biwak@example.org",
)
class StaleBase(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.pia = external("Pia")
        self.project = project(members=[self.ada, self.bob, self.cleo, self.pia])
        with time_machine.travel(days_ago(400), tick=False):
            self.list = ops.create_list(
                project=self.project, title="Shared", creator=self.ada, visible=True
            )

    def make(self, title="Old", *, age=100, todolist=None, **fields):
        """A to-do created ``age`` days ago, by Ada"""
        with time_machine.travel(days_ago(age), tick=False):
            return ops.create_todo(
                todolist=todolist or self.list, title=title, creator=self.ada, **fields
            )

    def stale(self, now=NOW):
        return set(stale.stale_todos(now).values_list("title", flat=True))

    def at(self, when, run):
        with time_machine.travel(when, tick=False):
            return run()

    def todo(self, item):
        return Todo.objects.get(item=item)


class BeingStaleTest(StaleBase):
    def test_no_activity(self):
        self.make("Old", age=91)
        self.make("Recent", age=89)
        self.assertEqual(self.stale(), {"Old"})

    def test_overdue_counts_from_the_due_date(self):
        self.make("Long overdue", age=200, due_on=days_ago(95).date())
        self.make("Overdue", age=200, due_on=days_ago(30).date())
        self.assertEqual(self.stale(), {"Long overdue"})

    def test_dates_at_local_midnight(self):
        """A due date counts from the start of its day in the installation's
        time zone, not midnight UTC (found 2026-11-28, verification)"""
        run_at = dt.datetime(2026, 12, 7, 0, 30, tzinfo=ZURICH)
        day = run_at.date() - dt.timedelta(days=90)
        self.make("Due", age=200, due_on=day)
        self.at(
            dt.datetime.combine(day, dt.time(0, 10), tzinfo=ZURICH),
            lambda: ops.create_todo(
                todolist=self.list, title="Touched", creator=self.ada
            ),
        )
        self.assertEqual(self.stale(run_at), {"Due", "Touched"})

    def test_days_are_local_across_a_clock_change(self):
        """The 90 days are local days: an hour off across the change to
        winter time (decided 2026-11-29 by the user, verification round 4)"""
        self.make("Due", age=200, due_on=dt.date(2026, 8, 1))
        self.assertEqual(
            self.stale(dt.datetime(2026, 10, 29, 23, 30, tzinfo=ZURICH)), set()
        )
        self.assertEqual(
            self.stale(dt.datetime(2026, 10, 30, 0, 0, 1, tzinfo=ZURICH)), {"Due"}
        )

    def test_starting_later(self):
        self.make(
            "Later",
            age=200,
            starts_on=(NOW + dt.timedelta(days=30)).date(),
            due_on=(NOW + dt.timedelta(days=40)).date(),
        )
        self.assertEqual(self.stale(), set())

    def test_reactions_dont_count(self):
        item = self.make("Old", age=100)
        self.at(days_ago(5), lambda: add_reaction(self.bob, "👍", item=item))
        self.assertEqual(self.stale(), {"Old"})

    def test_activity_counts(self):
        edited = self.make("Edited", age=100)
        commented = self.make("Commented", age=100)
        moved = self.make("Moved", age=100)
        other = ops.create_list(project=self.project, title="Other", creator=self.ada)
        self.at(
            days_ago(5),
            lambda: ops.update_todo(edited, actor=self.bob, title="Edited"),
        )
        self.at(days_ago(5), lambda: ops.update_todo(edited, actor=self.bob, notes="x"))
        self.at(
            days_ago(5),
            lambda: ops.add_comment(commented, author=self.cleo, content="Still?"),
        )
        self.at(
            days_ago(5),
            lambda: ops.move_todo(moved, todolist=other, actor=self.bob),
        )
        self.assertEqual(self.stale(), set())

    def test_a_list_merge_doesnt_count(self):
        """Its ``moved`` events aren't activity, as moving a list to another
        project isn't (decided 2026-12-02, verification round 12)"""
        other = self.at(
            days_ago(400),
            lambda: ops.create_list(
                project=self.project, title="Other", creator=self.ada, visible=True
            ),
        )
        self.make("Merged", age=100, todolist=other)
        self.at(
            days_ago(5),
            lambda: ops.merge_list(other, into=self.list, actor=self.ada),
        )
        self.assertEqual(self.stale(), {"Merged"})
        self.assertEqual(
            stale.touched(Item.objects.get(title="Merged")),
            (days_ago(100).date(), "activity"),
        )

    def test_a_merge_into_an_internal_list_doesnt_count(self):
        """Merged into an internal list, its clients are unassigned: those
        ``unassigned`` events are the merge's, not activity (decided
        2026-12-02 by the user, verification round 13)"""
        inner = self.at(
            days_ago(400),
            lambda: ops.create_list(
                project=self.project, title="Inner", creator=self.ada
            ),
        )
        self.make("Cleo's", age=100, assignees=[self.cleo])
        self.make("Nobody's", age=100)
        self.at(
            days_ago(5),
            lambda: ops.merge_list(self.list, into=inner, actor=self.ada),
        )
        self.assertFalse(self.todo(Item.objects.get(title="Cleo's")).assignees.exists())
        self.assertEqual(self.stale(), {"Cleo's", "Nobody's"})

    def test_unassigned_by_moving_the_list(self):
        """Moving the list to a project without the client unassigns her:
        not activity, as the move isn't (decided 2026-12-03, verification
        round 14)"""
        self.make("Cleo's", age=100, assignees=[self.cleo])
        elsewhere = project("Elsewhere", members=[self.ada])
        self.at(
            days_ago(5),
            lambda: ops.move_to_project(self.list, project=elsewhere, actor=self.ada),
        )
        self.assertFalse(self.todo(Item.objects.get(title="Cleo's")).assignees.exists())
        self.assertEqual(self.stale(), {"Cleo's"})

    def test_unassigned_by_hiding_the_list(self):
        """Hiding the list unassigns its clients: not activity (decided
        2026-12-03, verification round 14)"""
        self.make("Cleo's", age=100, assignees=[self.cleo])
        self.at(
            days_ago(5),
            lambda: ops.set_visibility(self.list, visible=False, actor=self.ada),
        )
        self.assertFalse(self.todo(Item.objects.get(title="Cleo's")).assignees.exists())
        self.assertEqual(self.stale(), {"Cleo's"})

    def test_unassigned_by_leaving_the_project(self):
        """Removing a client from the project unassigns her: not activity
        (decided 2026-12-03, verification round 14)"""
        self.make("Cleo's", age=100, assignees=[self.cleo])
        self.at(
            days_ago(5),
            lambda: project_ops.remove_member(self.project, self.cleo, actor=self.ada),
        )
        self.assertFalse(self.todo(Item.objects.get(title="Cleo's")).assignees.exists())
        self.assertEqual(self.stale(), {"Cleo's"})

    def test_unassigned_by_losing_access(self):
        """Staff made a client is unassigned from what clients don't see:
        the person's change, not the to-do's"""
        from biwak.organizations.operations import made_client

        inner = self.at(
            days_ago(400),
            lambda: ops.create_list(
                project=self.project, title="Inner", creator=self.ada
            ),
        )
        self.make("Bob's", age=100, todolist=inner, assignees=[self.bob])
        self.bob.is_client = True
        self.bob.save(update_fields=["is_client"])
        self.at(days_ago(5), lambda: made_client(self.bob, actor=self.ada))
        self.assertFalse(self.todo(Item.objects.get(title="Bob's")).assignees.exists())
        self.assertEqual(self.stale(), {"Bob's"})

    def test_a_merges_old_unassignments_dont_count(self):
        """Marked ``merged`` before 2026-12-03, still no activity"""
        item = self.make("Cleo's", age=100)
        Event.objects.create(
            action=Action.UNASSIGNED,
            project=self.project,
            item=item,
            actor=self.ada,
            data={"assignees": [self.cleo.pk], "merged": True},
            created_at=days_ago(5),
        )
        self.assertEqual(self.stale(), {"Cleo's"})

    def test_unassigned_by_hand_counts(self):
        """Taking somebody off the to-do itself is activity"""
        item = self.make("Cleo's", age=100, assignees=[self.cleo])
        self.at(days_ago(5), lambda: ops.unassign(item, [self.cleo], actor=self.ada))
        self.assertEqual(self.stale(), set())

    def test_added_from_text(self):
        self.at(
            days_ago(100),
            lambda: ops.add_from_text(self.list, "- From a text", actor=self.ada),
        )
        self.assertEqual(self.stale(), {"From a text"})

    def test_a_group_kept_for_a_year(self):
        backlog = ops.create_group(
            todolist=self.list.todolist, title="Backlog", stale_after=365
        )
        self.make("Idea", age=200, group=backlog)
        self.make("Old idea", age=400, group=backlog)
        self.assertEqual(self.stale(), {"Old idea"})

    def test_left_out(self):
        archived = ops.create_list(
            project=self.project, title="Archived", creator=self.ada
        )
        self.make("In an archived list", todolist=archived)
        ops.archive(archived, actor=self.ada)
        trashed = self.make("Trashed")
        ops.trash(trashed, actor=self.ada)
        done = self.make("Done")
        ops.complete(done, actor=self.ada)
        old_project = project("Old project", members=[self.ada])
        old_list = ops.create_list(project=old_project, title="L", creator=self.ada)
        self.make("In an archived project", todolist=old_list)
        project_ops.archive_project(old_project, actor=self.ada)
        template = project_ops.create_template(name="Template", actor=self.ada)
        template_list = ops.create_list(project=template, title="T", creator=self.ada)
        self.make("In a template", todolist=template_list)
        # The run happens now; these were changed today, so move "now"
        later = timezone.now() + dt.timedelta(days=200)
        self.assertEqual(self.stale(later), set())


class DailyRunTest(StaleBase):
    def setUp(self):
        super().setUp()
        self.item = self.make("Old", age=100)
        subscribe(self.bob, self.item)
        subscribe(self.cleo, self.item)
        subscribe(self.pia, self.item)

    def run_at(self, when):
        with self.captureOnCommitCallbacks(execute=True):
            return self.at(when, lambda: stale.run(when))

    def test_warning_once(self):
        self.assertEqual(self.run_at(NOW), (0, 0, 1))
        self.assertEqual(self.todo(self.item).stale_warned_at, NOW)
        # Staff and externals following it, never clients
        self.assertEqual(
            set(StaleWarning.objects.values_list("user", flat=True)),
            {self.ada.pk, self.bob.pk, self.pia.pk},
        )
        self.assertEqual(self.run_at(NOW + dt.timedelta(days=1)), (0, 0, 0))
        self.assertEqual(StaleWarning.objects.count(), 3)

    def test_at_most_20_per_project_the_oldest_first(self):
        for n in range(25):
            self.make(f"Todo {n:02}", age=200 - n)
        self.run_at(NOW)
        warned = Item.objects.filter(todo__stale_warned_at__isnull=False)
        self.assertEqual(warned.count(), 20)
        titles = set(warned.values_list("title", flat=True))
        self.assertIn("Todo 00", titles)
        self.assertNotIn("Old", titles)
        self.assertNotIn("Todo 24", titles)
        # The next day the rest
        self.run_at(NOW + dt.timedelta(days=1))
        self.assertEqual(warned.count(), 26)

    def test_activity_after_the_warning_clears_it(self):
        self.run_at(NOW)
        self.at(
            NOW + dt.timedelta(days=3),
            lambda: ops.add_comment(self.item, author=self.cleo, content="Wait!"),
        )
        self.assertEqual(self.run_at(NOW + dt.timedelta(days=4)), (1, 0, 0))
        self.assertIsNone(self.todo(self.item).stale_warned_at)
        self.run_at(NOW + dt.timedelta(days=20))
        self.assertFalse(self.todo(self.item).obsolete)

    def test_marked_obsolete_after_14_days(self):
        self.run_at(NOW)
        self.assertEqual(self.run_at(NOW + dt.timedelta(days=13)), (0, 0, 0))
        self.assertFalse(self.todo(self.item).obsolete)
        self.assertEqual(self.run_at(NOW + dt.timedelta(days=14)), (0, 1, 0))
        todo = self.todo(self.item)
        self.assertTrue(todo.obsolete)
        self.assertIsNone(todo.completed_by)
        self.assertIsNone(todo.stale_warned_at)
        event = Event.objects.filter(item=self.item).first()
        self.assertEqual(event.action, Action.MARKED_OBSOLETE)
        self.assertIsNone(event.actor)
        self.assertFalse(event.is_client_visible)
        # Staff following it are told, clients aren't
        told = set(
            Notification.objects.filter(event=event).values_list("user", flat=True)
        )
        self.assertEqual(told, {self.ada.pk, self.bob.pk, self.pia.pk})

    def test_touched_while_the_run_marks(self):
        """Selected as stale, then commented on (or edited, completed,
        moved) before its turn: it was still marked obsolete (found
        2026-11-29, after verification round 6)"""
        self.run_at(NOW)
        real = stale._mark

        def commented_first(item, *args):
            ops.add_comment(item, author=self.cleo, content="Still needed!")
            return real(item, *args)

        with patch.object(stale, "_mark", commented_first):
            self.assertEqual(self.run_at(NOW + dt.timedelta(days=14)), (0, 0, 0))
        todo = self.todo(self.item)
        self.assertFalse(todo.is_completed)
        self.assertFalse(
            Event.objects.filter(item=self.item, action=Action.MARKED_OBSOLETE).exists()
        )

    def test_moved_while_the_run_marks(self):
        """Moved to another project before its turn: skipped quietly,
        not logged as an error, the others marked (decided 2026-11-29 by
        the user, verification round 11)"""
        second = self.make("Second", age=100)
        other = project("Other", members=[self.ada])
        self.run_at(NOW)
        real = stale._mark

        def moved_first(item, *args):
            if item.pk == self.item.pk:
                with locks.meanwhile():
                    Item.objects.filter(pk=item.pk).update(project=other)
            return real(item, *args)

        with (
            patch.object(stale, "_mark", moved_first),
            self.assertNoLogs("biwak.items.stale"),
        ):
            self.assertEqual(self.run_at(NOW + dt.timedelta(days=14)), (0, 1, 0))
        self.assertFalse(self.todo(self.item).obsolete)
        self.assertTrue(self.todo(second).obsolete)

    def test_marked_on_the_promised_day(self):
        # A run a few seconds earlier than the warning's, two weeks later
        self.run_at(NOW + dt.timedelta(seconds=30))
        todo = self.todo(self.item)
        self.assertEqual(stale.obsolete_on(todo), dt.date(2026, 12, 21))
        late = dt.datetime(2026, 12, 20, 23, 59, tzinfo=ZURICH)
        self.assertEqual(self.run_at(late), (0, 0, 0))
        run = NOW + dt.timedelta(days=14, seconds=5)
        self.assertEqual(self.run_at(run), (0, 1, 0))

    def test_marked_on_the_promised_day_across_the_dst_change(self):
        self.run_at(dt.datetime(2027, 3, 20, 3, 0, tzinfo=ZURICH))
        todo = self.todo(self.item)
        self.assertEqual(stale.obsolete_on(todo), dt.date(2027, 4, 3))
        # In UTC, as ``timezone.now()`` is: 13 days and 23 hours later
        run = dt.datetime(2027, 4, 3, 3, 0, tzinfo=ZURICH).astimezone(dt.UTC)
        self.assertEqual(self.run_at(run), (0, 1, 0))

    def test_without_staff_subscribers(self):
        # The list's creator is warned instead (``FallbackTest``), not
        # subscribed; without anybody to warn it's marked all the same
        item = self.make("Nobody's", age=100)
        item.subscriptions.all().delete()
        self.run_at(NOW)
        self.assertEqual(
            list(StaleWarning.objects.filter(item=item).values_list("user", flat=True)),
            [self.ada.pk],
        )
        self.assertFalse(item.subscriptions.exists())
        lonely = project("Lonely", members=[self.cleo])
        with time_machine.travel(days_ago(400), tick=False):
            todolist = ops.create_list(
                project=lonely, title="Theirs", creator=self.cleo, visible=True
            )
        unwarned = self.make("Nobody's at all", age=100, todolist=todolist)
        unwarned.subscriptions.all().delete()
        self.run_at(NOW + dt.timedelta(days=1))
        self.assertFalse(StaleWarning.objects.filter(item=unwarned).exists())
        self.run_at(NOW + dt.timedelta(days=15))
        self.assertTrue(self.todo(item).obsolete)
        self.assertTrue(self.todo(unwarned).obsolete)

    def test_off(self):
        with self.settings(STALE_TODOS=False):
            self.assertEqual(self.run_at(NOW + dt.timedelta(days=30)), (0, 0, 0))

    def test_turned_off_withdraws_the_warnings(self):
        """On again, they're warned again before anything is marked
        obsolete (decided 2026-11-28 by the user, verification)"""
        self.run_at(NOW)
        with self.settings(STALE_TODOS=False):
            self.assertEqual(self.run_at(NOW + dt.timedelta(days=1)), (1, 0, 0))
        self.assertIsNone(self.todo(self.item).stale_warned_at)
        later = NOW + dt.timedelta(days=20)
        self.assertEqual(self.run_at(later), (0, 0, 1))
        self.assertEqual(self.todo(self.item).stale_warned_at, later)
        self.assertEqual(self.run_at(later + dt.timedelta(days=14)), (0, 1, 0))
        self.assertIsNone(self.todo(self.item).stale_warned_at)

    def test_report_changes_nothing(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        with time_machine.travel(NOW, tick=False):
            call_command("stale_todos", stdout=out)
        self.assertIn("Website (#", out.getvalue())
        self.assertIn("1 stale, 0 warned, 1 to warn", out.getvalue())
        self.assertIsNone(self.todo(self.item).stale_warned_at)

    def test_report_lists_the_todos(self):
        """Each stale to-do with why and what happens to it (warned, warned
        at the next run, or later: over the day's limit)"""
        from io import StringIO

        from django.core.management import call_command

        backlog = ops.create_group(todolist=self.list.todolist, title="Backlog")
        overdue = self.make(
            "Book the bus", age=200, due_on=days_ago(120).date(), group=backlog
        )
        self.run_at(NOW)
        for n in range(21):
            self.make(f"Later {n:02}", age=100)
        self.make("Recent", age=10)

        def report(*args):
            out = StringIO()
            with time_machine.travel(NOW + dt.timedelta(days=1), tick=False):
                call_command("stale_todos", *args, stdout=out)
            return out.getvalue()

        output = report()
        self.assertIn("23 stale, 2 warned, 20 to warn", output)
        self.assertIn(
            f"#{overdue.pk} Book the bus (Shared / Backlog): Due 9 August 2026;"
            " warned, marked obsolete on 21 December 2026",
            output,
        )
        self.assertIn(
            f"#{self.item.pk} Old (Shared): Nothing since 29 August 2026; warned,",
            output,
        )
        self.assertIn("Later 00 (Shared): Nothing since", output)
        self.assertIn("; to warn", output)
        self.assertEqual(output.count("; later (over 20 a day)"), 1)
        self.assertNotIn("Recent", output)
        # Only the counts
        output = report("--summary")
        self.assertIn("23 stale, 2 warned, 20 to warn", output)
        self.assertNotIn("Book the bus", output)
        # One project
        other = project("Other", members=[self.ada])
        self.assertNotIn("Website", report("--project", other.pk))
        self.assertIn("Book the bus", report("--project", self.project.pk))


class FallbackTest(StaleBase):
    """A stale to-do without a subscriber who is staff warns its list's
    watchers who are staff; else the list's creator; else the project's
    staff members; never clients, nobody subscribed (decided 2026-12-03 by
    the user, verification round 14)"""

    def setUp(self):
        super().setUp()
        self.item = self.make("Old", age=100)
        self.item.subscriptions.all().delete()
        subscribe(self.cleo, self.item)
        # Ada created the list and would watch it (people's level in tests
        # is "everything")
        self.list.subscriptions.all().delete()

    def recipients(self):
        return {user.pk for user in stale.recipients(self.item)}

    def watch(self, user, todolist=None):
        set_level_override(
            user, NotificationLevel.EVERYTHING, item=todolist or self.list
        )

    def test_staff_subscribers_only(self):
        subscribe(self.pia, self.item)
        self.watch(self.bob)
        self.assertEqual(self.recipients(), {self.pia.pk})

    def test_the_lists_staff_watchers(self):
        self.watch(self.bob)
        self.watch(self.cleo)
        self.assertEqual(self.recipients(), {self.bob.pk})
        self.assertFalse(self.item.subscriptions.filter(user=self.bob).exists())

    def test_watchers_not_seeing_it(self):
        dan = external("Dan")
        Membership.objects.create(project=self.project, user=dan)
        self.watch(dan)
        Membership.objects.filter(user=dan).delete()
        self.assertEqual(self.recipients(), {self.ada.pk})

    def test_the_lists_creator(self):
        self.assertEqual(self.recipients(), {self.ada.pk})

    def test_the_projects_staff_when_the_creator_is_inactive(self):
        self.ada.is_active = False
        self.ada.save()
        self.assertEqual(self.recipients(), {self.bob.pk, self.pia.pk})

    def test_the_projects_staff_when_the_creator_is_a_client(self):
        todolist = ops.create_list(
            project=self.project, title="Theirs", creator=self.cleo, visible=True
        )
        self.item = self.make("Theirs", todolist=todolist)
        self.item.subscriptions.all().delete()
        self.assertEqual(self.recipients(), {self.ada.pk, self.bob.pk, self.pia.pk})

    def test_the_projects_staff_when_the_creator_doesnt_see_it(self):
        todolist = ops.create_list(
            project=self.project, title="Pia's", creator=self.pia, visible=True
        )
        self.item = self.make("Pia's", todolist=todolist)
        self.item.subscriptions.all().delete()
        Membership.objects.filter(user=self.pia).delete()
        self.assertEqual(self.recipients(), {self.ada.pk, self.bob.pk})

    def test_not_who_unsubscribed_from_it(self):
        """The fallback leaves out who unsubscribed from the to-do before
        the warning, the next in the order coming in their place (decided
        2026-12-07 by the user, verification round 19)"""
        self.watch(self.bob)
        unsubscribe(self.bob, self.item)
        self.assertEqual(self.recipients(), {self.ada.pk})
        unsubscribe(self.ada, self.item)
        self.assertEqual(self.recipients(), {self.pia.pk})

    def test_never_clients(self):
        lonely = project("Lonely", members=[self.cleo])
        todolist = ops.create_list(
            project=lonely, title="Theirs", creator=self.cleo, visible=True
        )
        self.item = self.make("Theirs", todolist=todolist)
        self.item.subscriptions.exclude(user=self.cleo).delete()
        self.watch(self.cleo, todolist)
        self.assertEqual(self.recipients(), set())


class WarnedWatcherBase(StaleBase):
    """Bob warned as the watcher of the list"""

    def setUp(self):
        super().setUp()
        self.item = self.make("Old", age=100)
        self.item.subscriptions.all().delete()
        self.list.subscriptions.all().delete()
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=self.list)
        self.at(NOW, lambda: stale.run(NOW))

    def send(self, when):
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return send_mails(now=when)

    def to_bob(self):
        return [m for m in mail.outbox if m.to == [self.bob.email]]


class StoppedWatchingTest(WarnedWatcherBase):
    """A list's watcher warned as such who stops watching the list after
    the warning isn't named in its mail, nor told when it's marked
    obsolete (decided 2026-12-07 by the user, verification round 19)"""

    def test_still_watching(self):
        self.send(NOW.replace(hour=8))
        self.assertEqual(len(self.to_bob()), 1)

    def test_unsubscribed_from_the_list(self):
        self.at(NOW.replace(hour=5), lambda: unsubscribe(self.bob, self.list))
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.to_bob(), [])

    def test_level_lowered(self):
        self.at(
            NOW.replace(hour=5),
            lambda: set_level_override(
                self.bob, NotificationLevel.CONCERNS_ME, item=self.list
            ),
        )
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.to_bob(), [])

    def test_subscribed_to_the_todo_since(self):
        """Following the to-do itself now, they're named"""
        self.at(NOW.replace(hour=4), lambda: subscribe(self.bob, self.item))
        self.at(NOW.replace(hour=5), lambda: unsubscribe(self.bob, self.list))
        self.send(NOW.replace(hour=8))
        self.assertEqual(len(self.to_bob()), 1)

    def test_not_told_when_marked(self):
        self.send(NOW.replace(hour=8))
        unsubscribe(self.bob, self.list)
        later = NOW + dt.timedelta(days=14)
        with self.captureOnCommitCallbacks(execute=True):
            self.at(later, lambda: stale.run(later))
        event = Event.objects.get(item=self.item, action=Action.MARKED_OBSOLETE)
        self.assertFalse(Notification.objects.filter(event=event).exists())


class MovedAfterTheWarningTest(WarnedWatcherBase):
    """A watcher warned for the list the to-do was in when it's moved
    afterwards (a risk of verification round 20)"""

    def other_list(self):
        with time_machine.travel(days_ago(400), tick=False):
            return ops.create_list(
                project=self.project, title="Other", creator=self.ada, visible=True
            )

    def test_moved(self):
        """A move is activity: not stale any more, nobody is warned"""
        other = self.other_list()
        self.at(
            NOW.replace(hour=5),
            lambda: ops.move_todos([self.item], todolist=other, actor=self.ada),
        )
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.to_bob(), [])
        self.assertIsNone(self.todo(self.item).stale_warned_at)

    def test_merged_into_a_list_not_watched(self):
        """A merge isn't activity: still warned, as the watcher of the list
        warned for"""
        other = self.other_list()
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=other)
        self.at(
            NOW.replace(hour=5),
            lambda: ops.merge_list(self.list, into=other, actor=self.ada),
        )
        self.item.refresh_from_db()
        self.assertEqual(self.item.parent, other)
        self.send(NOW.replace(hour=8))
        self.assertEqual(len(self.to_bob()), 1)
        # And told when it's marked obsolete
        later = NOW + dt.timedelta(days=14)
        with self.captureOnCommitCallbacks(execute=True):
            self.at(later, lambda: stale.run(later))
        event = Event.objects.get(item=self.item, action=Action.MARKED_OBSOLETE)
        self.assertTrue(
            Notification.objects.filter(event=event, user=self.bob).exists()
        )


class ToldWhenMarkedTest(StaleBase):
    """Those warned are told when it's marked obsolete, as its subscribers
    are, without being subscribed: active staff who see it, once (decided
    2026-12-03 by the user, verification round 14)"""

    def setUp(self):
        super().setUp()
        self.item = self.make("Old", age=100)
        self.item.subscriptions.all().delete()
        subscribe(self.cleo, self.item)
        self.list.subscriptions.all().delete()

    def watch(self, user):
        set_level_override(user, NotificationLevel.EVERYTHING, item=self.list)

    def run_at(self, when):
        with self.captureOnCommitCallbacks(execute=True):
            return self.at(when, lambda: stale.run(when))

    def warn_and_mark(self, meanwhile=None):
        self.run_at(NOW)
        if meanwhile:
            meanwhile()
        self.assertEqual(self.run_at(NOW + dt.timedelta(days=14)), (0, 1, 0))
        event = Event.objects.get(item=self.item, action=Action.MARKED_OBSOLETE)
        return list(
            Notification.objects.filter(event=event).values_list("user", flat=True)
        )

    def test_the_fallback_is_told(self):
        # The list's creator, warned instead of the client following it
        told = self.warn_and_mark()
        self.assertEqual(told, [self.ada.pk])
        self.assertFalse(self.item.subscriptions.filter(user=self.ada).exists())

    def test_once(self):
        self.watch(self.bob)
        told = self.warn_and_mark(lambda: subscribe(self.bob, self.item))
        self.assertEqual(told, [self.bob.pk])

    def test_a_subscriber_once(self):
        subscribe(self.bob, self.item)
        self.assertEqual(self.warn_and_mark(), [self.bob.pk])

    def test_not_after_unsubscribing(self):
        # As a list's watchers who unsubscribed from a to-do aren't told
        subscribe(self.bob, self.item)
        told = self.warn_and_mark(lambda: unsubscribe(self.bob, self.item))
        self.assertEqual(told, [])

    def test_not_after_losing_sight_or_leaving(self):
        self.watch(self.bob)
        self.watch(self.pia)

        def meanwhile():
            Membership.objects.filter(user=self.pia).delete()
            self.bob.is_active = False
            self.bob.save()

        self.assertEqual(self.warn_and_mark(meanwhile), [])


class WarningMailTest(StaleBase):
    def setUp(self):
        super().setUp()
        self.first = self.make("Order the tent", age=100)
        self.second = self.make("Book the bus", age=200, due_on=days_ago(120).date())
        for item in [self.first, self.second]:
            subscribe(self.bob, item)
            subscribe(self.cleo, item)
        self.at(NOW, lambda: stale.run(NOW))
        mail.outbox = []

    def send(self, when):
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return send_mails(now=when)

    def mails_to(self, user):
        return [m for m in mail.outbox if m.to == [user.email]]

    def test_one_mail_per_person(self):
        # Not before 07:00
        self.send(NOW.replace(hour=6))
        self.assertEqual(self.mails_to(self.bob), [])
        self.send(NOW.replace(hour=7))
        [message] = self.mails_to(self.bob)
        self.assertEqual(message.subject, "[Biwak] 2 to-dos will be marked as obsolete")
        self.assertIn(
            "2 to-dos will be marked as obsolete on 21 December 2026", message.body
        )
        self.assertIn("Website / Shared", message.body)
        self.assertIn("Order the tent (Nothing since 29 August 2026)", message.body)
        self.assertIn("Book the bus (Due 9 August 2026)", message.body)
        self.assertIn("https://biwak.example.org/keep/", message.body)
        self.assertIn("Comment on one or change it to keep it too.", message.body)
        self.assertIn("List-Unsubscribe", message.extra_headers)
        self.assertEqual(self.mails_to(self.cleo), [])
        self.assertEqual(len(self.mails_to(self.ada)), 1)
        # Once
        self.send(NOW.replace(hour=8))
        self.assertEqual(len(self.mails_to(self.bob)), 1)

    def test_who_gets_none(self):
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        self.ada.mail_undeliverable_at = timezone.now()
        self.ada.save()
        self.send(NOW.replace(hour=8))
        self.assertEqual(mail.outbox, [])
        # Dropped, not waiting
        self.assertFalse(StaleWarning.objects.filter(sent_at__isnull=True).exists())

    def test_away(self):
        self.bob.away_until = NOW.date() + dt.timedelta(days=3)
        self.bob.save()
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.mails_to(self.bob), [])
        self.assertEqual(len(self.mails_to(self.ada)), 1)

    def test_inactive(self):
        self.bob.is_active = False
        self.bob.save()
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.mails_to(self.bob), [])

    def test_quiet_hours(self):
        self.bob.quiet_hours = True
        self.bob.working_from = dt.time(9)
        self.bob.save()
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.mails_to(self.bob), [])
        self.send(NOW.replace(hour=9))
        self.assertEqual(len(self.mails_to(self.bob)), 1)

    def test_kept_meanwhile(self):
        stale.keep(self.first, actor=self.ada)
        self.send(NOW.replace(hour=8))
        [message] = self.mails_to(self.bob)
        self.assertEqual(message.subject, "[Biwak] 1 to-do will be marked as obsolete")
        self.assertNotIn("Order the tent", message.body)

    def test_not_stale_any_more(self):
        """Commented on (or its list archived) since the run: left out
        like a kept one (verification round 1, consistent)"""
        with time_machine.travel(NOW.replace(hour=5), tick=False):
            ops.add_comment(self.first, author=self.ada, content="Still needed")
        self.send(NOW.replace(hour=8))
        [message] = self.mails_to(self.bob)
        self.assertEqual(message.subject, "[Biwak] 1 to-do will be marked as obsolete")
        self.assertNotIn("Order the tent", message.body)
        self.assertIn("Book the bus", message.body)

    def test_unsubscribed_since(self):
        """Left out (decided 2026-12-05 by the user, verification round
        18)"""
        self.at(NOW.replace(hour=5), lambda: unsubscribe(self.bob, self.first))
        self.send(NOW.replace(hour=8))
        [message] = self.mails_to(self.bob)
        self.assertNotIn("Order the tent", message.body)
        self.assertIn("Book the bus", message.body)

    def test_list_archived_since(self):
        ops.archive(self.list, actor=self.ada)
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.mails_to(self.bob), [])

    def test_german(self):
        self.bob.language = "de"
        self.bob.save()
        self.send(NOW.replace(hour=8))
        [message] = self.mails_to(self.bob)
        self.assertEqual(
            message.subject, "[Biwak] 2 To-dos werden als hinfällig markiert"
        )
        self.assertIn("Kommentiere eines oder ändere es", message.body)

    def test_keep_link(self):
        url = stale.keep_url(self.bob, self.first).removeprefix(
            "https://biwak.example.org"
        )
        response = self.client.get(url)
        self.assertContains(response, "Keep open?")
        self.assertIsNotNone(self.todo(self.first).stale_warned_at)
        response = self.client.post(url)
        self.assertContains(response, "Kept open")
        self.assertIsNone(self.todo(self.first).stale_warned_at)
        event = Event.objects.filter(item=self.first).first()
        self.assertEqual((event.action, event.actor), (Action.KEPT, self.bob))
        self.assertFalse(event.is_client_visible)
        # Telling nobody
        self.assertFalse(Notification.objects.filter(event=event).exists())

    def test_keep_link_logged_as_the_recipient(self):
        # Not who's signed in in that browser, if anybody (specs/auditing.md)
        url = stale.keep_url(self.bob, self.first).removeprefix(
            "https://biwak.example.org"
        )
        self.client.force_login(self.ada)
        LoggedAction.objects.all().delete()
        self.client.post(url)
        self.assertEqual(
            list(
                LoggedAction.objects.filter(table_name="items_todo").values_list(
                    "user_name", flat=True
                )
            ),
            [f"user-{self.bob.pk}-Bob"],
        )

    def test_bad_and_foreign_tokens(self):
        self.assertEqual(self.client.get("/keep/nonsense/").status_code, 404)
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        secret = self.make("Secret", todolist=internal)
        url = stale.keep_url(self.cleo, secret).removeprefix(
            "https://biwak.example.org"
        )
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 404)


class WarningRetryTest(StaleBase):
    """A stale to-dos mail's retry: built again without the to-dos its
    person can't see any more or that aren't stale any more, held while
    their mails wait (decided 2026-12-04 by the user, verification round
    16)"""

    def setUp(self):
        super().setUp()
        self.first = self.make("Order the tent", age=100)
        self.second = self.make("Book the bus", age=200)
        for item in [self.first, self.second]:
            subscribe(self.bob, item)
        self.at(NOW, lambda: stale.run(NOW))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(NOW.replace(hour=8))
        mail.outbox = []

    def send(self, when):
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return send_mails(now=when)

    def retry(self, when):
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return outbox.retry(now=when)

    def to_bob(self):
        return [m for m in mail.outbox if m.to == [self.bob.email]]

    def bobs(self):
        return OutgoingMail.objects.filter(recipients=[self.bob.email])

    def test_as_it_was(self):
        self.assertEqual(self.retry(NOW.replace(hour=8, minute=2)), {outbox.SENT: 2})

    def test_one_trashed(self):
        self.at(
            NOW.replace(hour=8, minute=1), lambda: ops.trash(self.first, actor=self.ada)
        )
        self.assertEqual(self.retry(NOW.replace(hour=8, minute=2)), {outbox.REBUILT: 2})
        self.assertTrue(
            self
            .bobs()
            .earliest("pk")
            .last_error.startswith(
                "Not sent: a to-do it names isn't seen or stale any more, the mail"
                " is built again."
            )
        )
        [message] = self.to_bob()
        self.assertEqual(message.subject, "[Biwak] 1 to-do will be marked as obsolete")
        self.assertNotIn("Order the tent", message.body)
        self.assertEqual(self.bobs().latest("pk").source, {"todos": [self.second.pk]})

    def test_kept(self):
        """Left out like a kept one when it was built"""
        self.at(
            NOW.replace(hour=8, minute=1),
            lambda: stale.keep(self.first, actor=self.ada),
        )
        self.retry(NOW.replace(hour=8, minute=2))
        [message] = self.to_bob()
        self.assertNotIn("Order the tent", message.body)

    def test_unsubscribed(self):
        """Left out (decided 2026-12-05 by the user, verification round
        18)"""
        self.at(
            NOW.replace(hour=8, minute=1), lambda: unsubscribe(self.bob, self.first)
        )
        self.retry(NOW.replace(hour=8, minute=2))
        [message] = self.to_bob()
        self.assertNotIn("Order the tent", message.body)
        self.assertIn("Book the bus", message.body)

    def test_none_left(self):
        for item in [self.first, self.second]:
            self.at(
                NOW.replace(hour=8, minute=1),
                lambda item=item: ops.trash(item, actor=self.ada),
            )
        self.assertEqual(self.retry(NOW.replace(hour=8, minute=2)), {outbox.REBUILT: 2})
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self.bobs().count(), 1)

    def test_in_quiet_hours(self):
        self.bob.quiet_hours = True
        self.bob.working_until = dt.time(8, 1)
        self.bob.save()
        self.assertEqual(
            self.retry(NOW.replace(hour=8, minute=2)), {outbox.HELD: 1, outbox.SENT: 1}
        )
        self.assertEqual(self.to_bob(), [])
        held = self.bobs().get(given_up_at=None)
        self.assertEqual(held.created_at, NOW.replace(day=8, hour=8))
        self.assertEqual(self.retry(NOW.replace(day=8, hour=8)), {outbox.SENT: 1})
        self.assertEqual(len(self.to_bob()), 1)

    def test_away(self):
        self.bob.away_until = NOW.date() + dt.timedelta(days=2)
        self.bob.save()
        self.assertEqual(
            self.retry(NOW.replace(hour=8, minute=2)), {outbox.HELD: 1, outbox.SENT: 1}
        )
        self.assertEqual(self.retry(NOW.replace(day=9, hour=23)), {})
        self.assertEqual(self.retry(NOW.replace(day=10, hour=0)), {outbox.SENT: 1})
        self.assertEqual(len(self.to_bob()), 1)


class DroppedWarningTest(StaleBase):
    """A warning whose mail was dropped because of the to-do (not stale at
    mail time: its list or project archived, trashed) is cleared, the
    to-do warned again at the next run (decided 2026-12-07 by the user,
    verification round 19: marked obsolete without the warning ever
    mailed)"""

    def setUp(self):
        super().setUp()
        self.item = self.make("Order the tent", age=100)
        subscribe(self.bob, self.item)
        self.at(NOW, lambda: stale.run(NOW))

    def send(self, when):
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return send_mails(now=when)

    def run_at(self, when):
        with self.captureOnCommitCallbacks(execute=True):
            return self.at(when, lambda: stale.run(when))

    def to_bob(self):
        return [m for m in mail.outbox if m.to == [self.bob.email]]

    def warned_again(self):
        """Warned again the next day, mailed, the date 14 days from then"""
        tomorrow = NOW + dt.timedelta(days=1)
        self.run_at(tomorrow)
        self.send(tomorrow.replace(hour=8))
        [message] = self.to_bob()
        self.assertIn("on 22 December 2026", message.body)
        self.run_at(NOW + dt.timedelta(days=14))
        self.assertFalse(self.todo(self.item).obsolete)

    def test_list_archived_at_mail_time(self):
        self.at(NOW.replace(hour=5), lambda: ops.archive(self.list, actor=self.ada))
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.to_bob(), [])
        self.at(NOW.replace(hour=9), lambda: ops.unarchive(self.list, actor=self.ada))
        self.warned_again()

    def test_project_archived_at_retry_time(self):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(NOW.replace(hour=8))
        mail.outbox = []
        self.at(
            NOW.replace(hour=8, minute=1),
            lambda: project_ops.archive_project(self.project, actor=self.ada),
        )
        with (
            time_machine.travel(NOW.replace(hour=8, minute=2), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            outbox.retry(now=NOW.replace(hour=8, minute=2))
        self.assertEqual(self.to_bob(), [])
        self.at(
            NOW.replace(hour=9),
            lambda: project_ops.unarchive_project(self.project, actor=self.ada),
        )
        self.warned_again()

    def test_not_for_the_person(self):
        """Dropped because of the person (away): the warning stays, the
        to-do is marked obsolete on the day promised"""
        self.bob.away_until = NOW.date()
        self.bob.save()
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.to_bob(), [])
        self.assertIsNotNone(self.todo(self.item).stale_warned_at)
        self.run_at(NOW + dt.timedelta(days=14))
        self.assertTrue(self.todo(self.item).obsolete)


def make_client(user, *, actor):
    """Staff made a client, as the Django admin's save does"""
    user.refresh_from_db()
    before = copy.copy(user)
    seen = sight([user.pk])
    user.is_client = True
    user.save(update_fields=["is_client"])
    role_changed(user, before, seen=seen, actor=actor)


class MadeClientTest(StaleBase):
    """Stale to-dos mails go only to staff, checked when it's sent and at a
    retry; a client can't keep a to-do open through the mail's link (found
    2026-12-04, verification round 17: Pia, made a client after the run,
    got the mail and its links)"""

    def setUp(self):
        super().setUp()
        self.first = self.make("Order the tent", age=100)
        subscribe(self.pia, self.first)
        self.at(NOW, lambda: stale.run(NOW))
        mail.outbox = []

    def send(self, when):
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return send_mails(now=when)

    def to_pia(self):
        return [m for m in mail.outbox if m.to == [self.pia.email]]

    def test_before_the_mail(self):
        make_client(self.pia, actor=self.ada)
        self.send(NOW.replace(hour=8))
        self.assertEqual(self.to_pia(), [])

    def test_before_the_retry(self):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(NOW.replace(hour=8))
        make_client(self.pia, actor=self.ada)
        when = NOW.replace(hour=8, minute=2)
        with (
            time_machine.travel(when, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            # Ada's goes
            self.assertEqual(
                outbox.retry(now=when), {outbox.DROPPED: 1, outbox.SENT: 1}
            )
        self.assertEqual(self.to_pia(), [])
        row = OutgoingMail.objects.get(recipients=[self.pia.email])
        self.assertTrue(
            row.last_error.startswith("Not sent: the recipient isn't staff any more.")
        )
        self.assertEqual(stale.still_warned(self.pia, [self.first.pk], when), [])

    def test_keep_link(self):
        """A 404, as for a to-do they don't see: keeping is staff's"""
        url = stale.keep_url(self.pia, self.first).removeprefix(
            "https://biwak.example.org"
        )
        make_client(self.pia, actor=self.ada)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertIsNotNone(self.todo(self.first).stale_warned_at)
        # Nor one made for a client seeing it
        url = stale.keep_url(self.cleo, self.first).removeprefix(
            "https://biwak.example.org"
        )
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertIsNotNone(self.todo(self.first).stale_warned_at)


class KeepingTest(StaleBase):
    def setUp(self):
        super().setUp()
        self.item = self.make("Old", age=100)
        self.at(NOW, lambda: stale.run(NOW))

    def test_no_banner_once_touched(self):
        """Before the daily run clears the warning: the banner's promise
        isn't true any more (found 2026-11-28, verification round 2)"""
        with time_machine.travel(NOW + dt.timedelta(days=1), tick=False):
            ops.add_comment(self.item, author=self.ada, content="Still needed")
            self.client.force_login(self.ada)
            response = self.client.get(self.item.get_absolute_url())
            self.assertNotContains(response, "It will be marked as obsolete")
            self.assertNotIn(
                "Keep open",
                {a["label"] for a in palette_data(response)["actions"]},
            )

    def test_no_banner_while_off(self):
        with (
            time_machine.travel(NOW + dt.timedelta(days=1), tick=False),
            override_settings(STALE_TODOS=False),
        ):
            self.client.force_login(self.ada)
            response = self.client.get(self.item.get_absolute_url())
            self.assertNotContains(response, "It will be marked as obsolete")

    def test_banner_and_palette(self):
        with time_machine.travel(NOW + dt.timedelta(days=1), tick=False):
            self.client.force_login(self.ada)
            response = self.client.get(self.item.get_absolute_url())
            self.assertContains(response, "Nothing happened since 29 August 2026.")
            self.assertContains(
                response, "It will be marked as obsolete on 21 December 2026."
            )
            actions = {a["label"]: a for a in palette_data(response)["actions"]}
            self.assertEqual(
                actions["Keep open"]["url"], f"/todos/{self.item.pk}/keep/"
            )
            # Not for clients
            self.client.force_login(self.cleo)
            response = self.client.get(self.item.get_absolute_url())
            self.assertNotContains(response, "It will be marked as obsolete")
            self.assertNotIn(
                "Keep open",
                {a["label"] for a in palette_data(response)["actions"]},
            )
            # Keeping from the page
            self.client.force_login(self.ada)
            self.client.post(f"/todos/{self.item.pk}/keep/")
            self.assertIsNone(self.todo(self.item).stale_warned_at)
            response = self.client.get(self.item.get_absolute_url())
            self.assertNotContains(response, "It will be marked as obsolete")
            self.assertContains(response, "kept this open")
        # Kept restarts the clock
        self.assertEqual(self.stale(NOW + dt.timedelta(days=80)), set())

    def call(self, user, path):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return self.client.post(
            f"/api/v1/{path}", headers={"authorization": f"Bearer {secret}"}
        )

    def test_api(self):
        response = self.client.get(
            f"/api/v1/todos/{self.item.pk}/",
            headers={
                "authorization": "Bearer "
                + APIToken.create_for(user=self.ada, title="T", access="read")[1]
            },
        )
        self.assertIsNotNone(response.json()["stale_warned_at"])
        response = self.call(self.ada, f"todos/{self.item.pk}/keep/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["stale_warned_at"])
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        secret = self.make("Secret", todolist=internal)
        # Clients are refused before looking: the same 403 for every ID,
        # an internal one too (decided 2026-12-04 by the user)
        response = self.call(self.cleo, f"todos/{secret.pk}/keep/")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content).get("stale_warned_at"), None)

    def get(self, user, path):
        _token, secret = APIToken.create_for(user=user, title="T", access="read")
        return self.client.get(
            f"/api/v1/{path}", headers={"authorization": f"Bearer {secret}"}
        ).json()

    def test_api_like_the_banner(self):
        """``stale_warned_at`` and a group's ``stale_after`` are staff
        only, the warning only while the banner shows (verification round
        4, 2026-11-29)"""
        ops.create_group(todolist=self.list.todolist, title="Later")
        with time_machine.travel(NOW + dt.timedelta(days=1), tick=False):
            self.assertIsNotNone(
                self.get(self.ada, f"todos/{self.item.pk}/")["stale_warned_at"]
            )
            self.assertEqual(
                self.get(self.ada, f"lists/{self.list.pk}/")["groups"][0][
                    "stale_after"
                ],
                90,
            )
            # Not for clients
            self.assertIsNone(
                self.get(self.cleo, f"todos/{self.item.pk}/")["stale_warned_at"]
            )
            self.assertIsNone(
                self.get(self.cleo, f"lists/{self.list.pk}/")["groups"][0][
                    "stale_after"
                ]
            )
            # Touched since: no warning any more, as on the page
            ops.add_comment(self.item, author=self.ada, content="Still needed")
            self.assertIsNone(
                self.get(self.ada, f"todos/{self.item.pk}/")["stale_warned_at"]
            )

    def test_clients_dont_keep(self):
        """Keeping is staff's, like the warning (decided 2026-12-04 by the
        user): Cleo sees the to-do, but neither the page, the API nor the
        operation keeps it; the palette doesn't offer it"""
        with time_machine.travel(NOW + dt.timedelta(days=1), tick=False):
            self.client.force_login(self.cleo)
            response = self.client.get(self.item.get_absolute_url())
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(
                "Keep open", {a["label"] for a in palette_data(response)["actions"]}
            )
            response = self.client.post(f"/todos/{self.item.pk}/keep/")
            self.assertEqual(response.status_code, 403)
            response = self.call(self.cleo, f"todos/{self.item.pk}/keep/")
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["detail"], "Only staff keep to-dos open.")
            _token, secret = APIToken.create_for(
                user=self.cleo, title="T", access="write"
            )
            response = self.client.post(
                "/api/v1/todos/keep/",
                {"ids": [self.item.pk]},
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["detail"], "Only staff keep to-dos open.")
            with self.assertRaises(PermissionError):
                stale.keep(self.item, actor=self.cleo)
            with self.assertRaises(PermissionError):
                stale.keep_todos([self.item], actor=self.cleo)
            self.assertIsNotNone(self.todo(self.item).stale_warned_at)
            self.assertFalse(
                Event.objects.filter(item=self.item, action=Action.KEPT).exists()
            )
            # Externals are staff: they keep it
            response = self.call(self.pia, f"todos/{self.item.pk}/keep/")
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(self.todo(self.item).stale_warned_at)

    def test_completed_ones_arent_kept(self):
        """Like the mail's link (verification round 1, consistent): keeping
        a completed or obsolete to-do records nothing"""
        done = self.make("Done")
        ops.complete(done, actor=self.ada)
        obsolete = self.make("Obsolete")
        ops.mark_obsolete(obsolete, actor=self.ada)
        self.client.force_login(self.ada)
        for item in [done, obsolete]:
            with self.subTest(item=item.title):
                response = self.client.post(f"/todos/{item.pk}/keep/")
                self.assertEqual(response.status_code, 404)
                response = self.call(self.ada, f"todos/{item.pk}/keep/")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["detail"], "Completed to-dos can't be kept open."
                )
                self.assertFalse(
                    Event.objects.filter(item=item, action=Action.KEPT).exists()
                )


class TwoRunsTest(TransactionTestCase):
    def test_a_failing_run_leaves_the_warning_for_the_next(self):
        """The first run claims the warning and fails building the mail
        (rolled back); the second, waiting meanwhile, didn't claim it and
        leaves it alone (found 2026-11-29, verification: marked sent,
        never mailed)"""
        ada = person("Ada")
        p = project(members=[ada])
        todolist = ops.create_list(project=p, title="Chores", creator=ada)
        item = ops.create_todo(todolist=todolist, title="Water", creator=ada)
        warning = StaleWarning.objects.create(user=ada, item=item)
        now = timezone.now()
        claimed, fail = threading.Event(), threading.Event()
        original = stale.still_warned
        results = {}

        def still_warned(user, items, now):
            if threading.current_thread().name == "first":
                claimed.set()
                fail.wait(10)
                raise RuntimeError("building failed")
            return original(user, items, now)

        def run(name):
            try:
                with transaction.atomic():
                    results[name] = stale._send(
                        ada, [warning.pk], now, timezone.localtime(now)
                    )
            except Exception as exc:  # noqa: BLE001
                results[name] = type(exc).__name__
            finally:
                close_old_connections()
                connection.close()

        with patch.object(stale, "still_warned", still_warned):
            first = threading.Thread(target=run, args=["first"], name="first")
            first.start()
            self.assertTrue(claimed.wait(10))
            second = threading.Thread(target=run, args=["second"], name="second")
            second.start()
            time.sleep(0.3)  # the second waits for the first's rows
            fail.set()
            first.join(10)
            second.join(10)
        self.assertEqual(results, {"first": "RuntimeError", "second": 0})
        warning.refresh_from_db()
        self.assertIsNone(warning.sent_at)
