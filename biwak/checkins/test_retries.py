"""Retries of check-in mails (specs/mail-sending.md, decided 2026-12-04 by
the user, verification round 16): they wait for the person's working
time and return like notification mails', and a summary whose answers
were edited since is built again"""

import datetime as dt

import time_machine
from django.utils import timezone

from biwak.accounts.operations import end_away, set_away
from biwak.activity import mentions
from biwak.activity.mails import send_mails
from biwak.activity.models import Notification
from biwak.activity.operations import set_notification_settings, unsubscribe
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, HeldSummary, Mode
from biwak.checkins.support import CheckinTestCase, at
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind, OutgoingMail
from biwak.outbox.test_sending import failing


class RetryBase(CheckinTestCase):
    def run_at(self, text):
        with time_machine.travel(at(text), tick=False):
            return super().run_at(text)

    def retry(self, text):
        with (
            time_machine.travel(at(text), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return outbox.retry(now=at(text))

    def fail_at(self, text):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.run_at(text)
        self.sent()

    def summary_failing(self):
        self.run_at("2027-03-22 09:00")
        self.sent()
        ops.answer(self.item, user=self.ada, content="Fine")
        self.fail_at("2027-03-23 07:00")


class CheckinRetryTest(RetryBase):
    def test_a_question_in_quiet_hours(self):
        self.bob.quiet_hours = True
        self.bob.working_from = dt.time(10)
        self.bob.save()
        self.fail_at("2027-03-22 09:00")
        self.assertEqual(
            self.retry("2027-03-22 09:02"), {outbox.HELD: 1, outbox.SENT: 1}
        )
        self.assertEqual(self.recipients(), [self.ada.email])
        row = OutgoingMail.objects.get(recipients=[self.bob.email], given_up_at=None)
        self.assertEqual(row.created_at, at("2027-03-22 10:00"))
        self.assertEqual(self.retry("2027-03-22 09:59"), {})
        self.assertEqual(self.retry("2027-03-22 10:00"), {outbox.SENT: 1})
        (message,) = self.sent(self.bob)
        self.assertEqual(message.subject, "[Website] How are you?")

    def test_a_summary_while_away(self):
        """Waits with the summaries held, goes after the return"""
        self.summary_failing()
        self.bob.away_until = dt.date(2027, 3, 24)
        self.bob.save()
        self.assertEqual(
            self.retry("2027-03-23 07:02"), {outbox.HELD: 1, outbox.SENT: 1}
        )
        self.assertEqual(self.recipients(), [self.ada.email])
        self.assertTrue(HeldSummary.objects.filter(user=self.bob).exists())
        self.run_at("2027-03-24 23:59")
        self.assertEqual(self.sent(), [])
        self.run_at("2027-03-25 00:00")
        (message,) = self.sent(self.bob)
        self.assertIn("answers of 22 March 2027", message.subject)

    def test_a_summary_with_an_answer_edited(self):
        self.summary_failing()
        with time_machine.travel(at("2027-03-23 07:01"), tick=False):
            ops.answer(self.item, user=self.ada, content="Great")
        self.assertEqual(self.retry("2027-03-23 07:02"), {outbox.REBUILT: 2})
        self.assertEqual(self.sent(), [])
        self.assertTrue(
            OutgoingMail.objects
            .filter(recipients=[self.bob.email], given_up_at__isnull=False)
            .get()
            .last_error.startswith(
                "Not sent: an answer was edited or deleted since, the mail is built"
                " again."
            )
        )
        self.run_at("2027-03-23 07:03")
        (message,) = self.sent(self.bob)
        self.assertIn("Great", message.body)
        self.assertNotIn("Fine", message.body)

    def test_a_summary_with_its_answer_trashed(self):
        """Waits, like a held one, until it's restored"""
        self.summary_failing()
        answer = Answer.objects.get()
        with time_machine.travel(at("2027-03-23 07:01"), tick=False):
            self.trash(answer)
        self.assertEqual(self.retry("2027-03-23 07:02"), {outbox.REBUILT: 2})
        self.run_at("2027-03-23 07:03")
        self.assertEqual(self.sent(), [])

    def trash(self, answer):
        from biwak.items import operations as items_ops

        items_ops.trash(answer.item, actor=self.ada)

    def question_trashed(self):
        """The question trashed between the failure and the retry: waits
        like a trashed answer (found 2026-12-07, verification round 19:
        dropped for good)"""
        from biwak.items import operations as items_ops

        self.summary_failing()
        with time_machine.travel(at("2027-03-23 07:01"), tick=False):
            items_ops.trash(self.item, actor=self.ada)
        self.assertEqual(self.retry("2027-03-23 07:02"), {outbox.REBUILT: 2})
        self.run_at("2027-03-23 07:03")
        self.assertEqual(self.sent(), [])

    def test_a_summary_with_its_question_trashed(self):
        from biwak.items import operations as items_ops

        self.question_trashed()
        with time_machine.travel(at("2027-03-23 08:00"), tick=False):
            items_ops.restore(self.item, actor=self.ada)
        self.run_at("2027-03-23 08:01")
        self.retry("2027-03-23 08:02")
        self.run_at("2027-03-23 08:03")
        self.assertEqual(len(self.sent(self.bob)), 1)

    def test_a_summary_with_its_question_trashed_and_bob_removed(self):
        """Who lost access meanwhile gets nothing once it's restored"""
        from biwak.items import operations as items_ops
        from biwak.projects.operations import remove_member

        self.project.is_all_access = False
        self.project.save()
        self.question_trashed()
        with time_machine.travel(at("2027-03-23 07:30"), tick=False):
            remove_member(self.project, self.bob, actor=self.ada)
        with time_machine.travel(at("2027-03-23 08:00"), tick=False):
            items_ops.restore(self.item, actor=self.ada)
        self.run_at("2027-03-23 08:01")
        self.retry("2027-03-23 08:02")
        self.run_at("2027-03-23 08:03")
        self.assertEqual(self.recipients(), [self.ada.email])

    def test_a_summary_as_it_was(self):
        self.summary_failing()
        self.assertEqual(self.retry("2027-03-23 07:02"), {outbox.SENT: 2})


class SummaryNotWantedTest(RetryBase):
    """A summary's retry is dropped once its person doesn't want the
    question's summaries any more, as ``send_held_summaries()`` decides
    (found 2026-12-04, verification round 17: it went after unsubscribing
    or choosing no mails)"""

    def assert_dropped(self, dropped=1):
        self.assertEqual(
            self.retry("2027-03-23 07:02"),
            {outbox.DROPPED: dropped, outbox.SENT: 1} if dropped else {outbox.SENT: 1},
        )
        self.assertEqual(self.sent(self.bob), [])
        self.assertTrue(
            OutgoingMail.objects
            .filter(recipients=[self.bob.email])
            .latest("pk")
            .last_error.startswith(
                "Not sent: the recipient doesn't get the question's summaries any more."
            )
        )

    def test_unsubscribed(self):
        self.summary_failing()
        with time_machine.travel(at("2027-03-23 07:01"), tick=False):
            unsubscribe(self.bob, self.item)
        self.assert_dropped()

    def test_no_mails(self):
        self.summary_failing()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.NONE)
        self.assert_dropped()

    def test_a_mail_per_answer(self):
        """Given up at the switch already (found 2026-12-09, verification
        round 22)"""
        self.summary_failing()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        self.assert_dropped(dropped=0)


class SwitchedWhileRetriedTest(RetryBase):
    """Switched to a mail each while the summary waits for its retry: the
    retry is dropped, its answers go as their own mails (decided
    2026-12-08 by the user, verification round 20: lost)"""

    def switch(self):
        with (
            time_machine.travel(at("2027-03-23 07:05"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)

    def send(self, text):
        with (
            time_machine.travel(at(text), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=at(text))

    def test_the_answers_go_as_their_mails(self):
        self.summary_failing()
        self.switch()
        self.retry("2027-03-23 07:10")
        self.assertEqual(self.sent(self.bob), [])
        self.send("2027-03-23 07:30")
        self.send("2027-03-23 08:00")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)

    def test_switched_back_after_the_answers_mails_went(self):
        """The retry was given up at the switch: not sent after switching
        back (found 2026-12-09, verification round 22: the switch only read
        it, back on the summary it went too)"""
        self.summary_failing()
        self.switch()
        self.send("2027-03-23 07:30")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)
        with (
            time_machine.travel(at("2027-03-23 07:35"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.set_mail_mode(self.item, user=self.bob, mode=Mode.SUMMARY)
        self.retry("2027-03-23 08:00")
        self.assertEqual(self.sent(self.bob), [])

    def test_switched_between_the_summarys_commit_and_its_send(self):
        """Once (found 2026-12-09, verification round 22: the fresh
        attempt doesn't ask ``_not_theirs()``, both went)"""
        self.run_at("2027-03-22 09:00")
        self.sent()
        ops.answer(self.item, user=self.ada, content="Fine")
        with (
            time_machine.travel(at("2027-03-23 07:00"), tick=False),
            self.captureOnCommitCallbacks(execute=False) as callbacks,
        ):
            ops.run(now=at("2027-03-23 07:00"))
        with (
            time_machine.travel(at("2027-03-23 07:00"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        with time_machine.travel(at("2027-03-23 07:00"), tick=False):
            for callback in callbacks:
                callback()
        self.send("2027-03-23 07:30")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)


class FollowingTheReleaseTest(RetryBase):
    """A held question's retry follows "I'm back" and changed working
    times, like notifications (found 2026-12-04, verification round 17:
    held for the old return, the daily question was then dropped as not
    due, never mailed)"""

    def hold(self):
        self.fail_at("2027-03-22 09:00")
        self.bob.away_until = dt.date(2027, 3, 26)
        self.bob.save()
        self.assertEqual(
            self.retry("2027-03-22 09:02"), {outbox.HELD: 1, outbox.SENT: 1}
        )
        self.sent()

    def held(self):
        return OutgoingMail.objects.get(recipients=[self.bob.email], given_up_at=None)

    def test_back_early(self):
        self.hold()
        with time_machine.travel(at("2027-03-22 09:10"), tick=False):
            end_away(self.bob, actor=self.bob)
        self.assertEqual(self.held().created_at, at("2027-03-22 09:10"))
        self.assertEqual(self.retry("2027-03-22 09:10"), {outbox.SENT: 1})
        (message,) = self.sent(self.bob)
        self.assertEqual(message.subject, "[Website] How are you?")

    def test_away_shorter(self):
        self.hold()
        with time_machine.travel(at("2027-03-22 09:10"), tick=False):
            set_away(self.bob, until=dt.date(2027, 3, 22), actor=self.bob)
        self.assertEqual(self.held().created_at, at("2027-03-23 00:00"))

    def test_working_times_changed(self):
        """Quiet hours on: back on Saturday, the start of the working time
        on Monday"""
        self.hold()
        self.assertEqual(self.held().created_at, at("2027-03-27 00:00"))
        with time_machine.travel(at("2027-03-22 09:10"), tick=False):
            set_notification_settings(
                self.bob,
                quiet_hours=True,
                working_days=[0, 1, 2, 3, 4],
                working_from=dt.time(10),
            )
        self.assertEqual(self.held().created_at, at("2027-03-29 10:00"))


class AnswerMailRetryTest(CheckinTestCase):
    def test_edited(self):
        """A mail per answer quoting it edited since: built again"""
        self.run_at("2027-03-22 09:00")
        self.sent()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        later = timezone.now() + dt.timedelta(minutes=11)
        with self.captureOnCommitCallbacks(execute=True):
            ops.answer(self.item, user=self.ada, content="Fine")
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=later)
        with (
            time_machine.travel(later + dt.timedelta(minutes=1), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.answer(self.item, user=self.ada, content="Great")
        self.assertEqual(
            outbox.retry(now=later + dt.timedelta(minutes=2)), {outbox.REBUILT: 1}
        )
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=later + dt.timedelta(minutes=12))
        (message,) = self.sent(self.bob)
        self.assertIn("Great", message.body)
        self.assertNotIn("Fine", message.body)


class AnswerMailNotWantedTest(CheckinTestCase):
    """A mail per answer whose person switched the question to the summary
    or to none since isn't sent, retried, held or not mailed yet, unless
    it mentions them (decided 2026-12-05 by the user, verification round
    18: it went, with the summary too), like summaries' retries"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        self.sent()

    def answer(self, content="Fine"):
        with (
            time_machine.travel(at("2027-03-22 10:00"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.answer(self.item, user=self.ada, content=content)
        self.sent()

    def send(self, text):
        with (
            time_machine.travel(at(text), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=at(text))

    def mail_failing(self):
        self.answer()
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2027-03-22 10:11")

    def retry(self, text="2027-03-22 10:13"):
        with (
            time_machine.travel(at(text), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return outbox.retry(now=at(text))

    def assert_dropped(self):
        self.assertEqual(self.retry(), {outbox.DROPPED: 1})
        self.assertEqual(self.sent(self.bob), [])
        row = OutgoingMail.objects.get(
            recipients=[self.bob.email], kind=MailKind.NOTIFICATION
        )
        self.assertTrue(
            row.last_error.startswith(
                "Not sent: the recipient doesn't get a mail for each answer any more."
            )
        )

    def test_switched_to_the_summary(self):
        self.mail_failing()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.SUMMARY)
        self.assert_dropped()

    def test_switched_to_none(self):
        self.mail_failing()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.NONE)
        self.assert_dropped()

    def test_still_each(self):
        self.mail_failing()
        self.assertEqual(self.retry(), {outbox.SENT: 1})
        self.assertEqual(len(self.sent(self.bob)), 1)

    def test_mentioned(self):
        self.answer(f"Ask {mentions.syntax(self.bob)}")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2027-03-22 10:11")
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.SUMMARY)
        self.assertEqual(self.retry(), {outbox.SENT: 1})
        self.assertEqual(len(self.sent(self.bob)), 1)

    def test_with_a_comment(self):
        """Built again without the answer"""
        from biwak.items import operations as item_ops

        self.answer()
        answer = Answer.objects.get().item
        with (
            time_machine.travel(at("2027-03-22 10:01"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            item_ops.add_comment(
                answer, author=self.ada, content=f"And {mentions.syntax(self.bob)}?"
            )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2027-03-22 10:12")
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.SUMMARY)
        self.assertEqual(self.retry(), {outbox.REBUILT: 1})
        self.send("2027-03-22 10:14")
        (message,) = self.sent(self.bob)
        self.assertIn("Ada Example commented", message.body)
        # The answer is still in the lantern, marked sent without a mail
        self.assertTrue(
            Notification.objects.get(user=self.bob, event__action="created").skipped
        )

    def test_not_mailed_yet(self):
        self.answer()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.SUMMARY)
        self.send("2027-03-22 10:11")
        self.assertEqual(self.sent(self.bob), [])

    def test_held(self):
        """Put back while the person's mails wait, then switched"""
        self.mail_failing()
        self.bob.quiet_hours = True
        self.bob.working_until = dt.time(10, 12)
        self.bob.save()
        self.assertEqual(self.retry(), {outbox.HELD: 1})
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.SUMMARY)
        self.send("2027-03-23 08:00")
        self.assertEqual(self.sent(self.bob), [])


class SwitchingModesTest(CheckinTestCase):
    """Switching between the summary and a mail each loses no answer
    (decided 2026-12-07 by the user, verification round 19)"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.sent()

    def at(self, text, change):
        with (
            time_machine.travel(at(text), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return change()

    def send(self, text):
        self.at(text, lambda: send_mails(now=at(text)))

    def answer(self, text, user=None, content="Fine"):
        self.at(
            text,
            lambda: ops.answer(self.item, user=user or self.ada, content=content),
        )

    def switch(self, text, mode):
        self.at(text, lambda: ops.set_mail_mode(self.item, user=self.bob, mode=mode))

    def test_to_each_before_the_summary(self):
        """The answers before the switch go as their mails"""
        self.answer("2027-03-22 10:00")
        self.answer("2027-03-22 10:01", user=self.bob, content="Busy")
        self.switch("2027-03-22 11:00", Mode.EACH)
        self.send("2027-03-22 11:11")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)
        self.assertNotIn("Busy", message.body)
        self.run_at("2027-03-23 07:00")
        self.assertEqual(self.sent(self.bob), [])

    def test_to_each_after_the_summary(self):
        """They went with the summary"""
        self.answer("2027-03-22 10:00")
        self.run_at("2027-03-23 07:00")
        self.assertEqual(len(self.sent(self.bob)), 1)
        self.switch("2027-03-23 08:00", Mode.EACH)
        self.send("2027-03-23 08:11")
        self.assertEqual(self.sent(self.bob), [])

    def test_to_each_with_the_summary_held(self):
        """Away at 07:00, the summary waited for them: its answers go as
        their mails"""
        self.answer("2027-03-22 10:00")
        self.bob.away_until = dt.date(2027, 3, 23)
        self.bob.save()
        self.run_at("2027-03-23 07:00")
        self.assertTrue(HeldSummary.objects.filter(user=self.bob).exists())
        self.switch("2027-03-23 08:00", Mode.EACH)
        self.run_at("2027-03-24 07:00")
        self.send("2027-03-24 07:11")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)

    def test_to_each_with_the_answer_in_the_trash(self):
        """The held summary's answer in the trash at the switch: restored
        later, it goes as its mail (a risk of verification round 20)"""
        from biwak.items import operations as items_ops

        self.answer("2027-03-22 10:00")
        self.bob.away_until = dt.date(2027, 3, 23)
        self.bob.save()
        self.run_at("2027-03-23 07:00")
        answer = Answer.objects.get().item
        self.at("2027-03-23 07:30", lambda: items_ops.trash(answer, actor=self.ada))
        self.switch("2027-03-23 08:00", Mode.EACH)
        self.at("2027-03-23 08:30", lambda: items_ops.restore(answer, actor=self.ada))
        self.run_at("2027-03-24 07:00")
        self.send("2027-03-24 07:11")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)

    def test_from_none(self):
        """Who chose no mails didn't get the summary either"""
        self.switch("2027-03-22 09:30", Mode.NONE)
        self.answer("2027-03-22 10:00")
        self.switch("2027-03-22 11:00", Mode.EACH)
        self.send("2027-03-22 11:11")
        self.assertEqual(self.sent(self.bob), [])

    def test_to_the_summary_after_it(self):
        """A late answer's mail is kept: the summary went before it"""
        self.switch("2027-03-22 09:30", Mode.EACH)
        self.run_at("2027-03-23 07:00")
        self.answer("2027-03-23 08:00")
        self.switch("2027-03-23 08:01", Mode.SUMMARY)
        self.send("2027-03-23 08:11")
        (message,) = self.sent(self.bob)
        self.assertIn("Fine", message.body)

    def test_to_the_summary_before_it(self):
        """An answer's mail retried after the summary carried it: dropped
        (decided 2026-12-05, verification round 18)"""
        self.switch("2027-03-22 09:30", Mode.EACH)
        self.answer("2027-03-22 10:00")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send("2027-03-22 10:11")
        self.switch("2027-03-22 10:12", Mode.SUMMARY)
        self.run_at("2027-03-23 07:00")
        self.assertEqual(len(self.sent(self.bob)), 1)
        self.at("2027-03-23 07:05", lambda: outbox.retry(now=at("2027-03-23 07:05")))
        self.assertEqual(self.sent(self.bob), [])


class QuestionNotDueTest(CheckinTestCase):
    """A question mail's retry is dropped once the person isn't due for it
    any more, as ``due()`` decides (decided 2026-12-04 by the user, the
    risks of verification round 16)"""

    def setUp(self):
        super().setUp()
        with (
            time_machine.travel(at("2027-03-22 09:00"), tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.run_at("2027-03-22 09:00")
        self.sent()

    def retry(self):
        with time_machine.travel(at("2027-03-22 09:05"), tick=False):
            return outbox.retry(now=at("2027-03-22 09:05"))

    def assert_dropped(self):
        self.assertEqual(self.retry(), {outbox.DROPPED: 1, outbox.SENT: 1})
        self.assertEqual(self.recipients(), [self.ada.email])
        row = OutgoingMail.objects.get(recipients=[self.bob.email])
        self.assertTrue(
            row.last_error.startswith(
                "Not sent: the question isn't due for them any more."
            )
        )

    def test_removed_from_people_asked(self):
        ops.set_people(self.item, [self.ada], actor=self.ada)
        self.assert_dropped()

    def test_paused(self):
        ops.pause(self.item, actor=self.ada)
        self.assertEqual(self.retry(), {outbox.DROPPED: 2})

    def test_project_archived(self):
        from biwak.projects import operations as project_ops

        project_ops.archive_project(self.project, actor=self.ada)
        self.assertEqual(self.retry(), {outbox.DROPPED: 2})

    def test_answered(self):
        ops.answer(self.item, user=self.bob, content="Fine")
        self.assert_dropped()

    def test_still_due(self):
        self.assertEqual(self.retry(), {outbox.SENT: 2})
