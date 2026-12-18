import datetime as dt

import time_machine
from django.core import mail
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from biwak.accounts.models import MailDelivery, NotificationLevel
from biwak.activity.models import LevelOverride
from biwak.activity.operations import subscribe, unsubscribe
from biwak.checkins import operations as ops
from biwak.checkins.models import Mode, Occurrence
from biwak.checkins.support import CheckinTestCase, at
from biwak.items import operations as item_ops
from biwak.items.models import Item
from biwak.outbox import sending as outbox
from biwak.outbox.test_sending import failing
from biwak.test_utils import person


class SummaryTest(CheckinTestCase):
    """Asked on Monday 22 March 2027 at 09:00; the summary goes out on
    Tuesday at 07:00"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.occurrence = Occurrence.objects.get()
        self.sent()

    def summaries(self):
        return [m for m in self.sent() if ": answers of " in m.subject]

    def summarize(self, text="2027-03-23 07:00"):
        return self.run_at(text)["summarized"]

    def test_one_mail_the_morning_after_with_all_answers(self):
        ops.answer(self.item, user=self.ada, content="Busy with the **launch**")
        ops.answer(self.item, user=self.bob, content="Reading a book")
        self.assertEqual(self.summarize("2027-03-23 06:59"), 0)
        self.assertEqual(self.summaries(), [])
        self.assertEqual(self.summarize(), 1)
        messages = self.summaries()
        self.assertEqual(
            sorted(m.to[0] for m in messages), [self.ada.email, self.bob.email]
        )
        message = messages[0]
        self.assertEqual(
            message.subject, "[Website] How are you?: answers of 22 March 2027"
        )
        for text in [
            "Ada Example",
            "Busy with the **launch**",
            "Bob Example",
            "Reading a book",
        ]:
            self.assertIn(text, message.body)
        self.assertIn("<strong>launch</strong>", message.alternatives[0].content)
        self.assertIn(
            f"https://biwak.example.org/questions/{self.item.pk}/", message.body
        )
        self.assertEqual(
            message.extra_headers["In-Reply-To"],
            f"<question-{self.item.pk}-{self.occurrence.pk}-{self.ada.pk}@biwak.example.org>"
            if message.to == [self.ada.email]
            else f"<question-{self.item.pk}-{self.occurrence.pk}-{self.bob.pk}@biwak.example.org>",
        )

    def test_not_for_every_answer(self):
        ops.answer(self.item, user=self.ada, content="One")
        with self.captureOnCommitCallbacks(execute=True):
            from biwak.activity.mails import send_mails

            send_mails(now=at("2027-03-22 12:00"))
        self.assertEqual(mail.outbox, [], "the default is the summary")

    def test_only_once(self):
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.sent()
        ops.answer(self.item, user=self.bob, content="Late")
        self.assertEqual(self.summarize("2027-03-23 07:01"), 0)
        self.assertEqual(self.summarize("2027-03-24 07:00"), 0)
        self.assertEqual(self.summaries(), [])

    def test_none_without_answers(self):
        self.assertEqual(self.summarize(), 1, "done")
        self.assertEqual(self.summaries(), [])
        self.occurrence.refresh_from_db()
        self.assertEqual(self.occurrence.summarized_at, at("2027-03-23 07:00"))
        # Answers coming later don't bring it back
        ops.answer(self.item, user=self.ada, content="Late")
        self.assertEqual(self.summarize("2027-03-23 08:00"), 0)
        self.assertEqual(self.summaries(), [])

    def test_the_mode_of_each_person(self):
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        ops.set_mail_mode(self.item, user=self.ada, mode=Mode.NONE)
        dora = person("Dora")
        from biwak.projects import operations as project_ops

        project_ops.add_member(self.project, dora, actor=self.ada)
        # Subscribed (not asked): the subscribers get the answers
        subscribe(dora, self.item)
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertEqual([m.to for m in self.summaries()], [[dora.email]])

    def test_not_to_people_who_unsubscribed(self):
        unsubscribe(self.bob, self.item)
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertEqual([m.to for m in self.summaries()], [[self.ada.email]])

    def test_the_question_mails_unsubscribe_link(self):
        """Stops the summaries; the page says honestly that the person is
        still asked and who can take them off (decided 2026-11-28 by the
        user, verification round 2: it said "You won't get mails about …
        any more")"""
        from biwak.activity.mails import unsubscribe_token

        url = f"/unsubscribe/{unsubscribe_token(self.bob, self.item)}/"
        response = self.client.get(url)
        self.assertContains(response, "Stop getting the summaries of the answers")
        self.assertContains(response, "You're still asked")
        response = self.client.post(url)
        self.assertContains(response, "You won't get the summaries")
        self.assertContains(response, "You're still asked")
        self.assertContains(response, "staff member can take you off")
        self.assertNotContains(response, "You won't get mails about")
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertEqual([m.to for m in self.summaries()], [[self.ada.email]])
        # Still asked
        self.assertEqual(self.run_at("2027-03-29 09:00")["asked"], 1)
        self.assertIn([self.bob.email], [m.to for m in self.sent()])
        # Not asked: nothing about being asked
        dora = person("Dora")
        from biwak.projects import operations as project_ops

        project_ops.add_member(self.project, dora, actor=self.ada)
        subscribe(dora, self.item)
        url = f"/unsubscribe/{unsubscribe_token(dora, self.item)}/"
        response = self.client.post(url)
        self.assertContains(response, "You won't get the summaries")
        self.assertNotContains(response, "still asked")

    def test_the_unsubscribe_page_speaks_of_the_persons_mails(self):
        """A mail per answer: the page speaks of those, not of summaries
        (decided 2026-11-28 by the user, verification round 3)"""
        from biwak.activity.mails import unsubscribe_token

        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        url = f"/unsubscribe/{unsubscribe_token(self.bob, self.item)}/"
        response = self.client.get(url)
        self.assertContains(response, "Stop getting mails about the answers to")
        self.assertNotContains(response, "summaries")
        response = self.client.post(url)
        self.assertContains(response, "You won't get mails about the answers to")
        self.assertContains(response, "You're still asked")
        self.assertNotContains(response, "summaries")

    def test_not_with_no_mails(self):
        """ "No mails" stops the summary too (decided 2026-11-21)"""
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertEqual([m.to for m in self.summaries()], [[self.ada.email]])

    def test_whatever_the_level(self):
        """Subscribing is the switch (decided 2026-11-21): "only what concerns
        me", also for the project, doesn't hold the summary back"""
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        LevelOverride.objects.create(
            user=self.ada,
            project=self.item.project,
            level=NotificationLevel.CONCERNS_ME,
        )
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertEqual(
            sorted(m.to[0] for m in self.summaries()), [self.ada.email, self.bob.email]
        )

    def test_subscribers_not_asked_get_it_too(self):
        dora = person("Dora")
        from biwak.projects import operations as project_ops

        project_ops.add_member(self.project, dora, actor=self.ada)
        subscribe(dora, self.item)
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertIn([dora.email], [m.to for m in self.summaries()])

    def test_concerns_me_still_gets_the_summary(self):
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        ops.answer(self.item, user=self.ada, content="One")
        self.summarize()
        self.assertEqual(len(self.summaries()), 2)

    def test_trashed_answers_arent_in_it(self):
        answer = ops.answer(self.item, user=self.ada, content="Secret")
        ops.answer(self.item, user=self.bob, content="Fine")
        item_ops.trash(answer, actor=self.ada)
        self.summarize()
        for message in self.summaries():
            self.assertNotIn("Secret", message.body)
            self.assertIn("Fine", message.body)

    def test_waits_while_all_answers_are_trashed(self):
        """Until an answer is restored or purged, like a question in the
        trash (consistent, decided 2026-11-28 by the user, verification
        round 2: it was summarized with nothing and never sent)"""
        answer = ops.answer(self.item, user=self.ada, content="Oops")
        item_ops.trash(answer, actor=self.ada)
        self.assertEqual(self.summarize(), 0)
        self.assertEqual(self.summaries(), [])
        item_ops.restore(answer, actor=self.ada)
        self.assertEqual(self.summarize("2027-03-23 15:00"), 1)
        self.assertEqual(len(self.summaries()), 2)

    def test_none_once_the_trashed_answers_are_purged(self):
        answer = ops.answer(self.item, user=self.ada, content="Oops")
        item_ops.trash(answer, actor=self.ada)
        self.assertEqual(self.summarize(), 0)
        item_ops.purge_trash(now=at("2027-05-01 12:00"))
        self.assertEqual(self.summarize("2027-05-02 07:00"), 1)
        self.assertEqual(self.summaries(), [])

    def test_clients_only_on_visible_questions(self):
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-29 09:00")
        self.sent()
        ops.answer(visible, user=self.cleo, content="Hello from the client")
        ops.set_mail_mode(visible, user=self.cleo, mode=Mode.SUMMARY)
        ops.answer(self.item, user=self.ada, content="Internal")
        self.summarize("2027-03-30 07:00")
        by_subject = {}
        for message in self.summaries():
            by_subject.setdefault(message.subject.split(":")[0], []).append(message)
        self.assertEqual(
            sorted(m.to[0] for m in by_subject["[Website] Shared"]),
            sorted([self.ada.email, self.cleo.email]),
        )
        # The client never hears of the internal question
        self.assertNotIn(
            self.cleo.email, [m.to[0] for m in by_subject["[Website] How are you?"]]
        )

    def test_a_client_loses_it_when_the_question_turns_internal(self):
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-29 09:00")
        ops.set_mail_mode(visible, user=self.cleo, mode=Mode.SUMMARY)
        ops.answer(visible, user=self.ada, content="One")
        item_ops.set_visibility(
            Item.objects.get(pk=visible.pk), visible=False, actor=self.ada
        )
        self.sent()
        self.summarize("2027-03-30 07:00")
        self.assertNotIn(self.cleo.email, [m.to[0] for m in self.summaries()])

    def test_a_retry_goes_as_built(self):
        """Who sees the question is decided in the transaction which
        summarizes (``mails.queue()``, like notification mails); a retry
        after the question turned internal goes as built (decided
        2026-12-18 by the user, verification round 36)"""
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-29 09:00")
        ops.set_mail_mode(visible, user=self.cleo, mode=Mode.SUMMARY)
        ops.answer(visible, user=self.ada, content="One")
        self.sent()
        with (
            time_machine.travel(at("2027-03-30 07:00"), tick=False),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.run_at("2027-03-30 07:00")
        item_ops.set_visibility(
            Item.objects.get(pk=visible.pk), visible=False, actor=self.ada
        )
        with (
            time_machine.travel(at("2027-03-30 07:02"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            outbox.retry(now=at("2027-03-30 07:02"))
        recipients = [m.to[0] for m in self.summaries()]
        self.assertCountEqual(recipients, [self.ada.email, self.cleo.email])

    @override_settings(TIME_ZONE="Asia/Tokyo")
    def test_the_morning_is_in_the_installations_time_zone(self):
        tokyo = self.question("Tokyo", now=at("2027-03-19 12:00"))
        utc = dt.UTC
        # Monday 09:00 Tokyo is 00:00 UTC; Tuesday 07:00 Tokyo is Monday 22:00 UTC
        self.run_at("2027-03-22 00:00", utc)
        self.sent()
        ops.answer(tokyo, user=self.ada, content="Konnichiwa")
        self.run_at("2027-03-22 21:59", utc)
        self.assertEqual(self.summaries(), [])
        self.run_at("2027-03-22 22:00", utc)
        self.assertEqual(
            [m.subject for m in self.summaries()],
            ["[Website] Tokyo: answers of 22 March 2027"] * 2,
        )

    def test_across_the_change_to_summer_time(self):
        item = self.question(
            "Saturdays", rule="FREQ=WEEKLY;BYDAY=SA", starts_on=dt.date(2027, 3, 20),
            now=at("2027-03-26 12:00"),
        )  # fmt: skip
        self.run_at("2027-03-27 09:00")
        self.sent()
        ops.answer(item, user=self.ada, content="One")
        # Sunday 28 March, 07:00 is CEST (05:00 UTC): the clocks went
        # forward at 02:00
        self.run_at("2027-03-28 06:59")
        self.assertEqual(self.summaries(), [])
        self.run_at("2027-03-28 07:00")
        self.assertEqual(len(self.summaries()), 2)

    def test_a_paused_question_still_sends_what_was_asked(self):
        ops.answer(self.item, user=self.ada, content="One")
        ops.pause(self.item, actor=self.ada)
        self.summarize()
        self.assertEqual(len(self.summaries()), 2)

    def test_a_trashed_question_waits_until_restored(self):
        """Unsummarized until it's restored or purged (decided 2026-11-28
        by the user, verification round 2: it was marked summarized and
        never sent)"""
        ops.answer(self.item, user=self.ada, content="One")
        item_ops.trash(self.item, actor=self.ada)
        self.assertEqual(self.summarize(), 0)
        self.assertEqual(self.summaries(), [])
        self.occurrence.refresh_from_db()
        self.assertIsNone(self.occurrence.summarized_at)
        item_ops.restore(self.item, actor=self.ada)
        self.assertEqual(self.summarize("2027-03-24 10:00"), 1)
        self.assertEqual(len(self.summaries()), 2)

    def test_a_trashed_question_purged(self):
        ops.answer(self.item, user=self.ada, content="One")
        item_ops.trash(self.item, actor=self.ada)
        self.assertEqual(self.summarize(), 0)
        item_ops.purge_trash(now=at("2027-05-01 12:00"))
        self.assertFalse(Occurrence.objects.exists())

    def test_late_runs_send_it(self):
        ops.answer(self.item, user=self.ada, content="One")
        self.assertEqual(self.summarize("2027-03-25 12:00"), 1)
        self.assertEqual(len(self.summaries()), 2)


class SummaryAfterDowntimeTest(CheckinTestCase):
    def test_the_morning_after_it_was_really_asked(self):
        """Down from Monday 08:00 to Tuesday 08:00: Monday's question is
        asked on Tuesday, its summary goes out on Wednesday"""
        self.run_at("2027-03-23 08:00")
        self.sent()
        ops.answer(self.item, user=self.ada, content="Fine")
        self.assertEqual(self.run_at("2027-03-24 06:59")["summarized"], 0)
        self.assertEqual(self.run_at("2027-03-24 07:00")["summarized"], 1)
        self.assertEqual(
            len([m for m in self.sent() if ": answers of 22 March" in m.subject]), 2
        )


class QueriesTest(CheckinTestCase):
    """Who gets mail is found with the same number of queries for any
    number of people"""

    def queries(self, function):
        with CaptureQueriesContext(connection) as context:
            function()
        return len(context)

    def test_summary_recipients(self):
        question = self.item.question
        few = self.queries(lambda: ops.summary_recipients(question))
        more = [person(f"Staff {n}") for n in range(3)]
        for user in more:
            subscribe(user, self.item)
        ops.set_mail_mode(self.item, user=more[0], mode=Mode.EACH)
        self.assertEqual(len(ops.summary_recipients(question)), 4)
        self.assertEqual(self.queries(lambda: ops.summary_recipients(question)), few)

    def test_people_asked_and_missing(self):
        self.run_at("2027-03-22 09:00")
        occurrence = Occurrence.objects.select_related("question__item__project").get()
        few = self.queries(lambda: ops.missing(occurrence))
        more = [person(f"Staff {n}") for n in range(3)]
        occurrence.asked.add(*more)
        ops.set_people(self.item, [self.ada, self.bob, *more], actor=self.ada)
        self.assertEqual(len(ops.missing(occurrence)), 5)
        self.assertEqual(self.queries(lambda: ops.missing(occurrence)), few)
