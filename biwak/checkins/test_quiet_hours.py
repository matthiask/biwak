"""Check-ins and people away or in quiet hours (specs/quiet-hours.md,
decided 2026-11-22): people away aren't asked; summaries wait like other
mails"""

import datetime as dt

from biwak.activity.operations import unsubscribe
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, HeldSummary, Mode, Occurrence
from biwak.checkins.support import CheckinTestCase, at
from biwak.items import operations as items_ops


class AwayAskingTest(CheckinTestCase):
    def test_people_away_arent_asked(self):
        self.bob.away_until = dt.date(2027, 3, 22)
        self.bob.save()
        self.run_at("2027-03-22 09:00")
        occurrence = Occurrence.objects.get()
        self.assertEqual(list(occurrence.asked.all()), [self.ada])
        self.assertEqual(self.recipients(), [self.ada.email])
        # Not missing either
        self.assertEqual(ops.missing(occurrence), [self.ada])
        # Back the next week: asked again
        self.run_at("2027-03-29 09:00")
        self.assertEqual(self.recipients(), [self.ada.email, self.bob.email])

    def test_away_on_the_occurrences_date_not_the_runs(self):
        """Asked after midnight for the day before (a late run): away is
        judged by the occurrence's date (specs/checkins.md)"""
        self.item.question.time_of_day = dt.time(23, 30)
        self.item.question.save()
        self.bob.away_until = dt.date(2027, 3, 22)
        self.bob.save()
        self.run_at("2027-03-23 00:10")
        occurrence = Occurrence.objects.get()
        self.assertEqual(occurrence.date, dt.date(2027, 3, 22))
        self.assertEqual(list(occurrence.asked.all()), [self.ada])
        self.assertEqual(self.recipients(), [self.ada.email])

    def test_quiet_hours_dont_keep_questions_back(self):
        self.bob.quiet_hours = True
        self.bob.working_from = dt.time(10)
        self.bob.save()
        self.run_at("2027-03-22 09:00")
        self.assertEqual(self.recipients(), [self.ada.email, self.bob.email])


class HeldSummaryTest(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.sent()
        ops.answer(self.item, user=self.ada, content="Fine")

    def test_waiting_for_the_working_time(self):
        self.bob.quiet_hours = True
        self.bob.working_from = dt.time(10)
        self.bob.save()
        self.run_at("2027-03-23 07:00")
        self.assertEqual(self.recipients(), [self.ada.email])
        self.assertTrue(HeldSummary.objects.filter(user=self.bob).exists())
        self.run_at("2027-03-23 09:59")
        self.assertEqual(self.sent(), [])
        self.run_at("2027-03-23 10:00")
        (message,) = self.sent(self.bob)
        self.assertIn("answers of 22 March 2027", message.subject)
        self.assertFalse(HeldSummary.objects.exists())
        self.run_at("2027-03-23 10:01")
        self.assertEqual(self.sent(), [])

    def test_waiting_while_away(self):
        self.bob.away_until = dt.date(2027, 3, 24)
        self.bob.save()
        self.run_at("2027-03-23 07:00")
        self.assertEqual(self.recipients(), [self.ada.email])
        self.run_at("2027-03-24 23:59")
        self.assertEqual(self.sent(), [])
        self.run_at("2027-03-25 00:00")
        self.assertEqual(self.recipients(), [self.bob.email])


class HeldSummariesOfAQuestionTest(CheckinTestCase):
    """Summaries held while somebody was away go as one mail per question,
    the occurrences one after the other (decided 2026-11-28 by the user,
    verification round 2: a mail per occurrence)"""

    def test_one_mail_per_question(self):
        other = self.question("What did you read?")
        self.bob.away_until = dt.date(2027, 4, 7)
        self.bob.save()
        for day in ["2027-03-22", "2027-03-29", "2027-04-05"]:
            self.run_at(f"{day} 09:00")
            for item in [self.item, other]:
                ops.answer(item, user=self.ada, content=f"Fine on {day}")
            self.run_at(f"{day[:-2]}{int(day[-2:]) + 1:02} 07:00")
        self.sent()
        self.assertEqual(HeldSummary.objects.filter(user=self.bob).count(), 6)
        self.run_at("2027-04-08 00:00")
        messages = self.sent(self.bob)
        self.assertEqual(
            sorted(m.subject for m in messages),
            [
                "[Website] How are you?: answers from 22 March 2027 to 5 April 2027",
                (
                    "[Website] What did you read?: answers from 22 March 2027"
                    " to 5 April 2027"
                ),
            ],
        )
        body = next(m.body for m in messages if "How are you" in m.subject)
        days = ["22 March 2027", "29 March 2027", "5 April 2027"]
        self.assertEqual(
            [body.index(day) for day in days], sorted(body.index(day) for day in days)
        )
        for day in ["2027-03-22", "2027-03-29", "2027-04-05"]:
            self.assertIn(f"Fine on {day}", body)
        self.assertFalse(HeldSummary.objects.exists())

    def test_only_the_occurrences_with_answers(self):
        self.bob.away_until = dt.date(2027, 4, 7)
        self.bob.save()
        self.run_at("2027-03-22 09:00")
        ops.answer(self.item, user=self.ada, content="Fine")
        self.run_at("2027-03-23 07:00")
        self.run_at("2027-03-29 09:00")
        answer = ops.answer(self.item, user=self.ada, content="Busy")
        self.run_at("2027-03-30 07:00")
        items_ops.trash(answer, actor=self.ada)
        self.sent()
        self.run_at("2027-04-08 00:00")
        (message,) = self.sent(self.bob)
        self.assertEqual(
            message.subject, "[Website] How are you?: answers of 22 March 2027"
        )


class HeldSummaryCheckedWhenSentTest(CheckinTestCase):
    """What waited is checked again when it goes, like ``summarize_due()``
    (decided 2026-11-28)"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.sent()
        ops.answer(self.item, user=self.ada, content="Fine")
        self.bob.away_until = dt.date(2027, 3, 24)
        self.bob.save()
        self.run_at("2027-03-23 07:00")
        self.assertTrue(HeldSummary.objects.filter(user=self.bob).exists())
        self.sent()

    def back(self):
        self.run_at("2027-03-25 00:00")
        self.assertFalse(HeldSummary.objects.exists())
        return self.recipients()

    def test_sent(self):
        self.assertEqual(self.back(), [self.bob.email])

    def test_no_mails_chosen_meanwhile(self):
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.NONE)
        self.assertEqual(self.back(), [])

    def test_unsubscribed_meanwhile(self):
        unsubscribe(self.bob, self.item)
        self.assertEqual(self.back(), [])

    def test_every_answer_trashed_meanwhile(self):
        """Waits until an answer is restored or purged (consistent with a
        question in the trash, decided 2026-11-28 by the user,
        verification round 2)"""
        answer = Answer.objects.get().item
        items_ops.trash(answer, actor=self.ada)
        self.run_at("2027-03-25 00:00")
        self.assertEqual(self.recipients(), [])
        self.assertTrue(HeldSummary.objects.filter(user=self.bob).exists())
        items_ops.restore(answer, actor=self.ada)
        self.assertEqual(self.back(), [self.bob.email])

    def test_the_question_trashed_meanwhile(self):
        """Waits until it's restored (or purged with it)"""
        items_ops.trash(self.item, actor=self.ada)
        self.run_at("2027-03-25 00:00")
        self.assertEqual(self.recipients(), [])
        self.assertTrue(HeldSummary.objects.filter(user=self.bob).exists())
        items_ops.restore(self.item, actor=self.ada)
        self.assertEqual(self.back(), [self.bob.email])

    def test_the_question_purged_meanwhile(self):
        items_ops.trash(self.item, actor=self.ada)
        items_ops.purge_trash(now=at("2027-05-01 12:00"))
        self.assertFalse(HeldSummary.objects.exists())
