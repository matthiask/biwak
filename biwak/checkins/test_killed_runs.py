"""A run killed while it mails a check-in (found 2026-12-05, verification
round 18: the CronJob's 300 s deadline during a slow first attempt left
everybody after that person without an outbox row, never mailed, though
the occurrence was asked or summarized): every row is committed with
what marks them asked or summarized, before any attempt"""

from unittest.mock import patch

import time_machine
from django.core import mail
from django.test import TransactionTestCase, override_settings

from biwak.checkins import operations as checkins
from biwak.checkins.support import MONDAY_9, at
from biwak.outbox import sending as outbox
from biwak.test_utils import person, project


def killed(self, messages):
    raise SystemExit


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class KilledWhileMailingTest(TransactionTestCase):
    def setUp(self):
        self.ada, self.bob = person("Ada"), person("Bob")
        site = project(members=[self.ada, self.bob])
        with time_machine.travel(at("2027-03-19 12:00"), tick=False):
            self.item = checkins.create_question(
                project=site,
                title="How are you?",
                creator=self.ada,
                people=[self.ada, self.bob],
                now=at("2027-03-19 12:00"),
                **MONDAY_9,
            )

    def kill_at(self, moment):
        with (
            time_machine.travel(at(moment), tick=False),
            patch.object(mail.mailers.default.__class__, "send_messages", killed),
            self.assertRaises(SystemExit),
        ):
            checkins.run(now=at(moment))
        mail.outbox.clear()

    def go_on(self, *moments):
        for moment in moments:
            with time_machine.travel(at(moment), tick=False):
                checkins.run(now=at(moment))
                outbox.retry(now=at(moment))

    def mailed(self):
        return sorted(address for m in mail.outbox for address in m.to)

    def test_asking(self):
        self.kill_at("2027-03-22 09:00")
        self.go_on("2027-03-22 09:01", "2027-03-22 09:05", "2027-03-22 10:00")
        self.assertEqual(self.mailed(), [self.ada.email, self.bob.email])

    def test_summarizing(self):
        self.go_on("2027-03-22 09:00")
        checkins.answer(self.item, user=self.ada, content="Fine")
        mail.outbox.clear()
        self.kill_at("2027-03-23 07:00")
        self.go_on("2027-03-23 07:01", "2027-03-23 07:05", "2027-03-23 08:00")
        self.assertEqual(self.mailed(), [self.ada.email, self.bob.email])
