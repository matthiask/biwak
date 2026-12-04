"""Mails built again while their recipient's mails wait are given up 24
hours after the first attempt of the mail they continue, and the admins
told, like any other (found 2026-12-04, the risks of verification round
16: each new row restarted the 24 hours, so while the mailer was down a
mail was never given up)"""

import datetime as dt
import zoneinfo
from unittest.mock import patch

import time_machine
from django.core import mail
from django.test import override_settings

from biwak.activity.test_mails import MailsBase
from biwak.checkins import operations as checkins
from biwak.checkins.support import CheckinTestCase, at
from biwak.items import operations as ops
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.outbox.test_sending import failing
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
    down; what the outbox did, summed"""

    def __init__(self, test, start, step):
        self.results = {}
        now = start
        with (
            failing(),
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


class NotificationsTest(MailsBase):
    def test_given_up(self):
        quiet(self.bob)
        start = dt.datetime(2026, 12, 2, 9, 0, tzinfo=ZURICH)
        with time_machine.travel(start, tick=False):
            self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))

        def step(now):
            self.send(now)
            return outbox.retry(now=now)

        down = Down(self, start, step)
        self.assertTrue(down.told.called)
        self.assertIn(outbox.GIVEN_UP, down.results)
        self.assertFalse(OutgoingMail.objects.pending().exists())
        # At the first attempt due after 24 hours (hourly by then)
        bobs = OutgoingMail.objects.filter(recipients=[self.bob.email])
        self.assertLessEqual(
            bobs.latest("pk").given_up_at,
            start
            + dt.timedelta(minutes=10)
            + outbox.GIVE_UP_AFTER
            + outbox.BACKOFF[-1],
        )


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
        down = Down(self, start, lambda now: outbox.retry(now=now))
        self.assertTrue(down.told.called)
        self.assertIn(outbox.GIVEN_UP, down.results)
        self.assertFalse(OutgoingMail.objects.pending().exists())


class CheckinsTest(CheckinTestCase):
    def test_a_question(self):
        quiet(self.bob)
        start = at("2027-03-22 09:00")
        with (
            time_machine.travel(start, tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.run_at("2027-03-22 09:00")
        down = Down(self, start, lambda now: outbox.retry(now=now))
        self.assertTrue(down.told.called)
        self.assertFalse(OutgoingMail.objects.pending().exists())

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
            down = Down(self, start, step)
        self.assertTrue(down.told.called)
        self.assertFalse(OutgoingMail.objects.pending().exists())
