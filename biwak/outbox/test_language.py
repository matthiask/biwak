"""Every retry is built in its person's language then: a retry after they
switched it is built again (decided 2026-12-05 by the user, verification
round 18: one-change mails, summaries and held question or stale mails
went in the old one)"""

import datetime as dt

import time_machine
from django.core import mail
from django.utils import timezone

from biwak.activity.mails import send_mails
from biwak.activity.operations import subscribe
from biwak.activity.test_mails import ZURICH, MailsBase
from biwak.checkins.test_retries import RetryBase
from biwak.items import operations as ops, stale
from biwak.items.test_stale import NOW, StaleBase
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.outbox.test_sending import failing
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


REASON = "Not sent: the recipient's language changed, the mail is built again."


def german(user):
    user.language = "de"
    user.save()


class NotificationTest(MailsBase):
    def test_one_change(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(later)
        mail.outbox.clear()
        german(self.bob)
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertTrue(OutgoingMail.objects.get().last_error.startswith(REASON))
        self.send(later + dt.timedelta(minutes=3))
        (message,) = mail.outbox
        self.assertIn("Deine Benachrichtigungseinstellungen", message.body)

    def test_the_same_language(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(later)
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.SENT: 1})


class AddedTest(MailsBase):
    def test_held(self):
        dora = person("Dora")
        dora.quiet_hours = True
        dora.working_days = [0, 1, 2, 3, 4]
        dora.save()
        garden = project("Garden", members=[self.ada], all_access=False)
        friday = dt.datetime(2026, 12, 4, 19, 0, tzinfo=ZURICH)
        with (
            time_machine.travel(friday, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            project_ops.add_member(garden, dora, actor=self.ada)
        self.assertEqual(mail.outbox, [])
        german(dora)
        monday = dt.datetime(2026, 12, 7, 8, 0, tzinfo=ZURICH)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(outbox.retry(now=monday), {outbox.REBUILT: 1})
        (message,) = mail.outbox
        self.assertEqual(message.subject, "[Garden] Ada Example hat dich hinzugefügt")


class StaleTest(StaleBase):
    def setUp(self):
        super().setUp()
        self.first = self.make("Order the tent", age=100)
        subscribe(self.bob, self.first)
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

    def test_retried(self):
        german(self.bob)
        self.retry(NOW.replace(hour=8, minute=2))
        [message] = self.to_bob()
        self.assertEqual(message.subject, "[Biwak] 1 To-do wird als hinfällig markiert")

    def test_held(self):
        """Held in the old language, built again when it goes"""
        self.bob.quiet_hours = True
        self.bob.working_until = dt.time(8, 1)
        self.bob.save()
        self.retry(NOW.replace(hour=8, minute=2))
        self.assertEqual(self.to_bob(), [])
        german(self.bob)
        self.assertEqual(self.retry(NOW.replace(day=8, hour=8)), {outbox.REBUILT: 1})
        [message] = self.to_bob()
        self.assertEqual(message.subject, "[Biwak] 1 To-do wird als hinfällig markiert")


class CheckinTest(RetryBase):
    def test_a_question(self):
        self.fail_at("2027-03-22 09:00")
        german(self.bob)
        self.assertEqual(
            self.retry("2027-03-22 09:02"), {outbox.REBUILT: 1, outbox.SENT: 1}
        )
        (message,) = self.sent(self.bob)
        self.assertIn("Antworten", message.body)
        row = OutgoingMail.objects.get(recipients=[self.bob.email], given_up_at=None)
        self.assertEqual(row.language, "de")

    def test_a_summary(self):
        self.summary_failing()
        german(self.bob)
        self.assertEqual(
            self.retry("2027-03-23 07:02"), {outbox.REBUILT: 1, outbox.SENT: 1}
        )
        self.run_at("2027-03-23 07:03")
        (message,) = self.sent(self.bob)
        self.assertIn("Antworten vom 22. März 2027", message.subject)
