"""Mails built again while their recipient's mails wait are given up after
24 hours of trying in all, the mails they continue's included, and the
admins told, like any other (found 2026-12-04, the risks of verification
round 16: each new row restarted the 24 hours, so while the mailer was
down a mail was never given up); the time they wait for their recipient
doesn't count (decided 2026-12-04 by the user: a mail failing once on
Friday evening for somebody away until Monday was given up on Monday
without another attempt)"""

import datetime as dt
import zoneinfo
from unittest.mock import patch

import time_machine
from django.core import mail
from django.test import override_settings

from biwak.accounts.operations import end_away
from biwak.activity import lantern, mentions
from biwak.activity.models import Notification
from biwak.activity.operations import unsubscribe
from biwak.activity.test_mails import MailsBase
from biwak.activity.test_quiet_hours import QuietBase, at as at_zurich
from biwak.checkins import operations as checkins
from biwak.checkins.support import CheckinTestCase, at
from biwak.items import operations as ops
from biwak.items.models import Comment
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind, OutgoingMail
from biwak.outbox.test_sending import RateLimited, failing, message
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")


def quiet(user):
    user.quiet_hours = True
    user.working_days = list(range(7))
    user.working_from = dt.time(8)
    user.working_until = dt.time(18)
    user.save()


class Down:
    """Runs ``step(now)`` every 10 minutes for four days with the mailer
    down; what the outbox did, summed, and when it first gave up"""

    def __init__(self, test, start, step, exc=None):
        self.results = {}
        self.given_up_at = None
        now = start
        with (
            failing(exc),
            patch.object(outbox, "tell_admins") as self.told,
            test.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            while now < start + dt.timedelta(days=4):
                now += dt.timedelta(minutes=10)
                with (
                    time_machine.travel(now, tick=False),
                    test.captureOnCommitCallbacks(execute=True),
                ):
                    for result, count in step(now).items():
                        self.results[result] = self.results.get(result, 0) + count
                    if outbox.GIVEN_UP in self.results and not self.given_up_at:
                        self.given_up_at = now

    def check(self, test, start):
        """Given up and the admins told after 24 hours of trying: with
        working time from 8 to 18, on the third day (the nights don't
        count)"""
        test.assertTrue(self.told.called)
        test.assertIn(outbox.GIVEN_UP, self.results)
        test.assertFalse(OutgoingMail.objects.pending().exists())
        test.assertGreater(self.given_up_at, start + dt.timedelta(days=2))
        test.assertLess(self.given_up_at, start + dt.timedelta(days=2, hours=7))


class NotificationsTest(MailsBase):
    def test_given_up(self):
        quiet(self.bob)
        start = dt.datetime(2026, 12, 2, 9, 0, tzinfo=ZURICH)
        with time_machine.travel(start, tick=False):
            self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))

        def step(now):
            self.send(now)
            return outbox.retry(now=now)

        Down(self, start, step).check(self, start)

    def test_given_up_getting_only_429s(self):
        """A lasting quota block: the time getting 429s is trying too
        (decided 2026-12-04 by the user, the risks of verification round
        17: it wasn't carried on, never given up)"""
        quiet(self.bob)
        start = dt.datetime(2026, 12, 2, 9, 0, tzinfo=ZURICH)
        with time_machine.travel(start, tick=False):
            self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))

        def step(now):
            self.send(now)
            return outbox.retry(now=now)

        Down(self, start, step, RateLimited()).check(self, start)


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class AddedTest(MailsBase):
    def test_given_up(self):
        dora = person("Dora")
        quiet(dora)
        garden = project("Garden", members=[self.ada], all_access=False)
        start = dt.datetime(2026, 12, 7, 9, 0, tzinfo=ZURICH)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            time_machine.travel(start, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            project_ops.add_member(garden, dora, actor=self.ada)
        Down(self, start, lambda now: outbox.retry(now=now)).check(self, start)


class CheckinsTest(CheckinTestCase):
    def setUp(self):
        super().setUp()
        quiet(self.ada)

    def test_a_question(self):
        quiet(self.bob)
        start = at("2027-03-22 09:00")
        with (
            time_machine.travel(start, tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.run_at("2027-03-22 09:00")
        Down(self, start, lambda now: outbox.retry(now=now)).check(self, start)

    def test_a_summary(self):
        quiet(self.bob)
        self.run_at("2027-03-22 09:00")
        mail.outbox.clear()
        checkins.answer(self.item, user=self.ada, content="Fine")
        start = at("2027-03-23 09:00")

        def step(now):
            checkins.run(now=now)
            return outbox.retry(now=now)

        with time_machine.travel(start, tick=False):
            Down(self, start, step).check(self, start)


# Friday 4 December 2026, 17:00
FRIDAY = dt.datetime(2026, 12, 4, 17, 0, tzinfo=ZURICH)
MONDAY = dt.datetime(2026, 12, 7, 0, 0, tzinfo=ZURICH)


def away_for_the_weekend(user):
    user.away_until = dt.date(2026, 12, 6)
    user.save()


class AwayMixin:
    """The first attempt fails on Friday evening, the retry finds the
    recipient away until Monday: it goes on Monday, not given up"""

    def retry(self, now):
        with (
            time_machine.travel(now, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return outbox.retry(now=now)

    def assert_held_then_sent(self, to):
        held = self.retry(FRIDAY + dt.timedelta(minutes=30))
        self.assertIn(outbox.HELD, held)
        mail.outbox.clear()
        self.assertEqual(self.retry(MONDAY), {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [[to.email]])
        self.assertFalse(OutgoingMail.objects.pending().exists())


class AwayNotificationsTest(AwayMixin, MailsBase):
    def test_sent_after_the_weekend(self):
        with time_machine.travel(FRIDAY, tick=False):
            self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            time_machine.travel(FRIDAY + dt.timedelta(minutes=10), tick=False),
        ):
            self.send(FRIDAY + dt.timedelta(minutes=10))
        away_for_the_weekend(self.bob)
        self.assertEqual(
            self.retry(FRIDAY + dt.timedelta(minutes=30)), {outbox.HELD: 1}
        )
        with time_machine.travel(MONDAY, tick=False):
            self.send(MONDAY)
        (message,) = mail.outbox
        self.assertEqual(message.to, [self.bob.email])
        self.assertFalse(OutgoingMail.objects.pending().exists())


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class AwayAddedTest(AwayMixin, MailsBase):
    def test_sent_after_the_weekend(self):
        dora = person("Dora")
        garden = project("Garden", members=[self.ada], all_access=False)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            time_machine.travel(FRIDAY, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            project_ops.add_member(garden, dora, actor=self.ada)
        away_for_the_weekend(dora)
        self.assert_held_then_sent(dora)


class AwayCheckinsTest(AwayMixin, CheckinTestCase):
    """The question on Monday 22 March 2027 at 09:00, Bob away from the
    first retry until Wednesday"""

    def away(self):
        self.bob.away_until = dt.date(2027, 3, 24)
        self.bob.save()

    def test_a_question(self):
        start = at("2027-03-22 09:00")
        with (
            time_machine.travel(start, tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.run_at("2027-03-22 09:00")
        self.away()
        self.assertEqual(
            self.retry(at("2027-03-22 09:02")), {outbox.HELD: 1, outbox.SENT: 1}
        )
        mail.outbox.clear()
        self.assertEqual(self.retry(at("2027-03-25 00:00")), {outbox.SENT: 1})
        (message,) = self.sent(self.bob)
        self.assertEqual(message.subject, "[Website] How are you?")
        self.assertFalse(OutgoingMail.objects.pending().exists())

    def test_a_summary(self):
        self.run_at("2027-03-22 09:00")
        mail.outbox.clear()
        checkins.answer(self.item, user=self.ada, content="Fine")
        with (
            time_machine.travel(at("2027-03-23 07:00"), tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.run_at("2027-03-23 07:00")
        self.away()
        self.assertEqual(
            self.retry(at("2027-03-23 07:02")), {outbox.HELD: 1, outbox.SENT: 1}
        )
        mail.outbox.clear()
        with time_machine.travel(at("2027-03-25 00:00"), tick=False):
            self.run_at("2027-03-25 00:00")
        (message,) = self.sent(self.bob)
        self.assertIn("answers of 22 March 2027", message.subject)
        self.assertFalse(OutgoingMail.objects.pending().exists())


class AwayLongerThanAYearTest(MailsBase):
    """A held mail for somebody away more than a year waits for their
    return, as notifications do (found 2026-12-04, verification round 17:
    ``next_release()`` looked a year ahead, and the mail was given up
    with "it goes again then", never sent)"""

    def setUp(self):
        super().setUp()
        self.dora = person("Dora")
        self.back = MONDAY.date() + dt.timedelta(days=730)

    def away(self):
        self.dora.away_until = self.back - dt.timedelta(days=1)
        self.dora.save()

    def test_a_stale_mail(self):
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            time_machine.travel(MONDAY, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            outbox.send(
                message(to=self.dora.email), Kind.STALE, person=self.dora, now=MONDAY
            )
        self.away()
        later = MONDAY + dt.timedelta(minutes=2)
        with time_machine.travel(later, tick=False):
            self.assertEqual(outbox.retry(now=later), {outbox.HELD: 1})
        row = OutgoingMail.objects.pending().get()
        self.assertEqual(
            row.created_at, dt.datetime.combine(self.back, dt.time(0), tzinfo=ZURICH)
        )

    @override_settings(
        BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
    )
    def test_added(self):
        self.away()
        garden = project("Garden", members=[self.ada], all_access=False)
        with time_machine.travel(MONDAY, tick=False):
            project_ops.add_member(garden, self.dora, actor=self.ada)
        row = OutgoingMail.objects.pending().get()
        self.assertEqual(
            row.created_at, dt.datetime.combine(self.back, dt.time(0), tzinfo=ZURICH)
        )


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class BackEarlyAddedTest(AwayMixin, MailsBase):
    """Held for Monday, "I'm back" on Saturday: it goes then (found
    2026-12-04, verification round 17)"""

    def test_back_on_saturday(self):
        dora = person("Dora")
        garden = project("Garden", members=[self.ada], all_access=False)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            time_machine.travel(FRIDAY, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            project_ops.add_member(garden, dora, actor=self.ada)
        away_for_the_weekend(dora)
        self.assertIn(outbox.HELD, self.retry(FRIDAY + dt.timedelta(minutes=30)))
        saturday = FRIDAY + dt.timedelta(hours=18)
        with time_machine.travel(saturday, tick=False):
            end_away(dora, actor=dora)
        mail.outbox.clear()
        self.assertEqual(self.retry(saturday), {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [[dora.email]])


class RevivedTest(QuietBase):
    """A skipped notification told again (a mention) is a new mail: its
    own 24 hours of trying, as its push gets its own (found 2026-12-05,
    verification round 18: it kept how long the mail before was tried,
    given up after the rest of that mail's 24 hours)"""

    def test_its_own_day_of_trying(self):
        self.bob.working_days = list(range(7))
        self.bob.save()
        self.comment("2026-11-23 09:00", content="Tent poles")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2026-11-23 09:10")
        with time_machine.travel(at_zurich("2026-11-23 18:05"), tick=False):
            self.assertEqual(
                outbox.retry(now=at_zurich("2026-11-23 18:05")), {outbox.HELD: 1}
            )
        with time_machine.travel(at_zurich("2026-11-23 19:00"), tick=False):
            unsubscribe(self.bob, self.todo)
        self.assertTrue(
            Notification.objects.get(user=self.bob, event__item=self.todo).skipped
        )
        comment = Comment.objects.get()
        with time_machine.travel(at_zurich("2026-11-24 08:30"), tick=False):
            self.act(
                lambda: ops.edit_comment(
                    comment,
                    actor=self.ada,
                    content=f"Tent poles, {mentions.syntax(self.bob)}",
                )
            )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2026-11-24 08:45")
        row = OutgoingMail.objects.filter(given_up_at=None).get()
        self.assertEqual(row.tried_for, dt.timedelta())

    def mention_after(self, step):
        """The comment's mail fails and is put back held, ``step`` runs at
        19:00, Ada mentions Bob the next morning, that mail fails too: the
        row waiting"""
        self.bob.working_days = list(range(7))
        self.bob.save()
        self.comment("2026-11-23 09:00", content="Tent poles")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2026-11-23 09:10")
        with time_machine.travel(at_zurich("2026-11-23 18:05"), tick=False):
            self.assertEqual(
                outbox.retry(now=at_zurich("2026-11-23 18:05")), {outbox.HELD: 1}
            )
        with time_machine.travel(at_zurich("2026-11-23 19:00"), tick=False):
            step()
        comment = Comment.objects.get()
        with time_machine.travel(at_zurich("2026-11-24 08:30"), tick=False):
            self.act(
                lambda: ops.edit_comment(
                    comment,
                    actor=self.ada,
                    content=f"Tent poles, {mentions.syntax(self.bob)}",
                )
            )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2026-11-24 08:45")
        return OutgoingMail.objects.filter(given_up_at=None).get()

    def test_read_then_mentioned(self):
        """Read and then told again: a new mail too (found 2026-12-07,
        verification round 19: the put-back one kept its ``tried_for``)"""
        row = self.mention_after(lambda: lantern.read(self.bob, item=self.todo))
        self.assertEqual(row.tried_for, dt.timedelta())

    def test_marked_unread_then_mentioned(self):
        """Marked unread by hand, then mentioned: a new mail (the risks of
        verification round 19)"""

        def step():
            lantern.read(self.bob, item=self.todo)
            lantern.unread(self.bob, item=self.todo)

        row = self.mention_after(step)
        self.assertEqual(row.tried_for, dt.timedelta())
