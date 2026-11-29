"""Retries of notification mails to people who don't want them any more or
whose mails wait (specs/mail-sending.md, decided 2026-11-29 by the user,
verification round 9)"""

import datetime as dt
import zoneinfo

import time_machine
from django.core import mail
from django.utils import timezone

from biwak.activity import lantern
from biwak.activity.models import Notification
from biwak.activity.operations import unsubscribe
from biwak.activity.test_mails import MailsBase
from biwak.items import operations as ops
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.outbox.test_sending import failing


ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")


class RetryTest(MailsBase):
    def fail_first(self, at):
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(at), 1)
        mail.outbox.clear()

    def test_after_unsubscribing(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.fail_first(later)
        unsubscribe(self.bob, self.todo)
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])
        row = OutgoingMail.objects.get()
        self.assertTrue(row.last_error.startswith("Not sent: the recipient unsub"))

    def test_after_reading_it(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.fail_first(later)
        lantern.read(self.bob, item=self.todo)
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_still_wanted(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.fail_first(later)
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [[self.bob.email]])

    def test_in_quiet_hours(self):
        """Changed at 17:45, failing at 17:56, retried at 19:00: it waits
        for the working time and goes then with the mail after it"""
        self.bob.quiet_hours = True
        self.bob.working_days = list(range(7))
        self.bob.working_from = dt.time(8)
        self.bob.working_until = dt.time(18)
        self.bob.save()
        start = dt.datetime(2026, 12, 2, 17, 45, tzinfo=ZURICH)
        with time_machine.travel(start, tick=False):
            self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        sent = start + dt.timedelta(minutes=11)
        with (
            time_machine.travel(sent, tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.assertEqual(self.send(sent), 1)
        mail.outbox.clear()
        late = dt.datetime(2026, 12, 2, 19, 0, tzinfo=ZURICH)
        with time_machine.travel(late, tick=False):
            self.assertEqual(outbox.retry(now=late), {outbox.HELD: 1})
        self.assertEqual(mail.outbox, [])
        morning = dt.datetime(2026, 12, 3, 8, 0, tzinfo=ZURICH)
        with time_machine.travel(morning, tick=False):
            self.send(morning)
        self.assertEqual([m.to for m in mail.outbox], [[self.bob.email]])
        self.assertIn("One", mail.outbox[0].body)

    def test_while_away(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.fail_first(later)
        self.bob.away_until = timezone.localdate(later) + dt.timedelta(days=2)
        self.bob.save()
        self.assertEqual(
            outbox.retry(now=later + dt.timedelta(minutes=2)), {outbox.HELD: 1}
        )
        self.assertEqual(mail.outbox, [])
        self.assertTrue(
            Notification.objects.filter(
                user=self.bob, sent_at=None, held_at__isnull=False
            ).exists()
        )
