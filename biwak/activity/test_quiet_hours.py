"""Mails waiting for the working time or the return (specs/quiet-hours.md),
with frozen time in the installation's time zone (Europe/Zurich), the days
the clocks change included"""

import datetime as dt

import time_machine
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile

from biwak.accounts.models import MailDelivery
from biwak.activity import lantern, mentions
from biwak.activity.mails import send_mails
from biwak.activity.models import Notification
from biwak.activity.operations import subscribe
from biwak.activity.test_mails import ZURICH, MailsBase
from biwak.checkins import operations as checkins
from biwak.checkins.support import MONDAY_9
from biwak.items import operations as ops


def at(text):
    """A moment from the wall clock time in Zurich"""
    return dt.datetime.fromisoformat(text).replace(tzinfo=ZURICH)


# Friday 20 November 2026, a working day; the 21st and 22nd are the weekend
FRIDAY_EVENING = "2026-11-20 18:30"
MONDAY = "2026-11-23"


class QuietBase(MailsBase):
    def setUp(self):
        super().setUp()
        self.other = ops.create_todo(
            todolist=self.internal, title="Pack", creator=self.ada
        )
        subscribe(self.bob, self.other)
        self.bob.quiet_hours = True
        self.bob.save()

    def comment(self, when, item=None, content="Hi"):
        with time_machine.travel(at(when), tick=False):
            self.act(
                lambda: ops.add_comment(
                    item or self.todo, author=self.ada, content=content
                )
            )

    def send(self, when):
        return self.send_at(at(when))

    def send_at(self, moment):
        with (
            time_machine.travel(moment, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return send_mails(now=moment)

    def to_bob(self):
        messages = [m for m in mail.outbox if m.to == [self.bob.email]]
        mail.outbox.clear()
        return messages


class QuietHoursTest(QuietBase):
    def test_off_by_default(self):
        self.assertFalse(self.ada.quiet_hours)
        self.assertEqual(self.ada.working_days, [0, 1, 2, 3, 4])
        self.assertEqual(
            (self.ada.working_from, self.ada.working_until),
            (dt.time(8), dt.time(18)),
        )

    def test_waiting_changes_go_as_one_mail_at_the_next_working_time(self):
        self.comment(FRIDAY_EVENING, content="One")
        self.comment(FRIDAY_EVENING, self.other, content="Two")
        for when in [
            "2026-11-20 18:45",
            "2026-11-21 10:00",
            "2026-11-22 12:00",
            f"{MONDAY} 07:59",
        ]:
            self.send(when)
            self.assertEqual(self.to_bob(), [], when)
        # The lantern has them meanwhile
        self.assertEqual(lantern.unread_count(self.bob), 2)
        self.assertEqual(
            Notification.objects.filter(user=self.bob, held_at__isnull=False).count(),
            2,
        )
        self.send(f"{MONDAY} 08:00")
        (message,) = self.to_bob()
        # The digest's form: everything, grouped by project
        self.assertEqual(message.subject, "[Biwak] What happened on 20 November 2026")
        self.assertIn("## Website", message.body)
        self.assertIn("One", message.body)
        self.assertIn("Two", message.body)
        self.assertFalse(
            Notification.objects.filter(user=self.bob, sent_at__isnull=True).exists()
        )
        self.send(f"{MONDAY} 08:30")
        self.assertEqual(self.to_bob(), [])

    def test_one_waiting_goes_as_usual(self):
        self.comment(FRIDAY_EVENING, content="One")
        self.comment("2026-11-21 09:00", content="Two")
        self.send("2026-11-21 10:00")
        self.send(f"{MONDAY} 08:00")
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Website] Order the tent")
        self.assertIn("One", message.body)
        self.assertIn("Two", message.body)

    def test_mails_as_usual_in_the_working_time(self):
        self.comment(f"{MONDAY} 09:00")
        self.send(f"{MONDAY} 09:05")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 09:10")
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Website] Order the tent")

    def test_a_change_late_in_the_working_time_waits(self):
        """Not due before the working time ends: it waits for the next"""
        self.comment(f"{MONDAY} 17:55")
        self.send(f"{MONDAY} 18:00")
        self.send(f"{MONDAY} 18:10")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-24 08:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_others_get_theirs(self):
        """Quiet hours are per person"""
        self.comment(FRIDAY_EVENING)
        with time_machine.travel(at(FRIDAY_EVENING), tick=False):
            self.act(lambda: ops.add_comment(self.todo, author=self.bob, content="Hey"))
        self.send("2026-11-20 18:45")
        self.assertEqual([m.to for m in mail.outbox], [[self.ada.email]])

    def test_mentions_wait_too(self):
        """Nothing bypasses (decided 2026-11-22)"""
        with time_machine.travel(at(FRIDAY_EVENING), tick=False):
            self.act(
                lambda: ops.add_comment(
                    self.other,
                    author=self.ada,
                    content=f"Look, {mentions.syntax(self.bob)}",
                )
            )
        self.send("2026-11-20 19:00")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 08:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_read_meanwhile_isnt_mailed(self):
        self.comment(FRIDAY_EVENING)
        self.send("2026-11-20 19:00")
        lantern.read(self.bob, item=self.todo)
        self.send(f"{MONDAY} 08:00")
        self.assertEqual(self.to_bob(), [])
        # Kept for the lantern
        self.assertTrue(Notification.objects.filter(user=self.bob).exists())

    def test_turning_them_off_sends_what_waited(self):
        self.comment(FRIDAY_EVENING)
        self.comment(FRIDAY_EVENING, self.other)
        self.send("2026-11-20 19:00")
        self.bob.quiet_hours = False
        self.bob.save()
        self.send("2026-11-21 10:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_no_mails_keeps_them(self):
        """Switching to no mails while they wait: nothing lost, they go
        when mails are switched on again"""
        self.comment(FRIDAY_EVENING)
        self.send("2026-11-20 19:00")
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        self.send(f"{MONDAY} 08:00")
        self.assertEqual(self.to_bob(), [])
        self.bob.mail_delivery = MailDelivery.EACH
        self.bob.save()
        self.send(f"{MONDAY} 08:01")
        self.assertEqual(len(self.to_bob()), 1)

    def test_working_days(self):
        self.bob.working_days = [5]  # Saturdays only
        self.bob.save()
        self.comment(f"{MONDAY} 09:00")
        for when in [f"{MONDAY} 10:00", "2026-11-27 12:00", "2026-11-28 07:59"]:
            self.send(when)
            self.assertEqual(self.to_bob(), [], when)
        self.send("2026-11-28 08:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_the_days_the_clocks_change(self):
        """08:00 is the wall clock's in the installation's time zone: an
        hour apart in UTC before and after the change"""
        self.bob.working_days = list(range(7))
        self.bob.save()
        utc = dt.UTC
        for night, before, after in [
            # Summer time from Sunday 29 March 2026, 02:00
            (
                "2026-03-28 20:00",
                dt.datetime(2026, 3, 29, 5, 59, tzinfo=utc),
                dt.datetime(2026, 3, 29, 6, 0, tzinfo=utc),
            ),
            # Winter time from Sunday 25 October 2026, 03:00
            (
                "2026-10-24 20:00",
                dt.datetime(2026, 10, 25, 6, 59, tzinfo=utc),
                dt.datetime(2026, 10, 25, 7, 0, tzinfo=utc),
            ),
        ]:
            self.comment(night)
            self.comment(night, self.other)
            for moment in [before, after]:
                self.send_at(moment)
                self.assertEqual(
                    len(self.to_bob()), 0 if moment == before else 1, moment
                )

    def test_the_end_of_the_working_time_on_the_days_the_clocks_change(self):
        self.bob.working_days = list(range(7))
        self.bob.save()
        utc = dt.UTC
        # 18:00 in Zurich: 16:00 UTC in summer, 17:00 in winter
        for day, last, first_quiet in [
            ("2026-03-29", (15, 59), (16, 0)),
            ("2026-10-25", (16, 59), (17, 0)),
        ]:
            date = dt.date.fromisoformat(day)
            self.comment(f"{day} 17:40")
            moment = dt.datetime.combine(date, dt.time(*last), tzinfo=utc)
            self.send_at(moment)
            self.assertEqual(len(self.to_bob()), 1, day)
            self.comment(f"{day} 17:45")
            moment = dt.datetime.combine(date, dt.time(*first_quiet), tzinfo=utc)
            self.send_at(moment)
            self.assertEqual(self.to_bob(), [], day)
            # Waiting for the next day
            self.assertTrue(
                Notification.objects.filter(user=self.bob, held_at__isnull=False)
            )
            Notification.objects.filter(user=self.bob).delete()


class Uploading:
    def upload(self, when, name, *, more):
        with time_machine.travel(at(when), tick=False):
            self.act(
                lambda: ops.create_upload(
                    project=self.project,
                    file=SimpleUploadedFile(name, b"x"),
                    creator=self.ada,
                    parent=self.folder,
                    batch="a" * 32,
                    more=more,
                )
            )


class HeldBatchTest(Uploading, QuietBase):
    """A batch of files still going up when the working time starts waits
    its usual time (decided 2026-11-29 by the user, verification)"""

    def test_one_mail_with_the_whole_batch(self):
        self.folder = ops.create_folder(
            project=self.project, title="Minutes", creator=self.ada, visible=True
        )
        self.upload(f"{MONDAY} 07:58", "a.txt", more=True)
        self.send(f"{MONDAY} 07:59")
        self.send(f"{MONDAY} 08:00")
        self.assertEqual(self.to_bob(), [])
        self.upload(f"{MONDAY} 08:01", "b.txt", more=False)
        self.send(f"{MONDAY} 08:10")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 08:12")
        (message,) = self.to_bob()
        self.assertIn("a.txt", message.body)
        self.assertIn("b.txt", message.body)


class DigestBatchTest(Uploading, QuietBase):
    """A digest waits for a batch of files still going up, and takes it
    whole (decided 2026-11-29 by the user, verification round 6: it took
    the part held or from before midnight, the rest came the next day)"""

    def setUp(self):
        super().setUp()
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.working_from = dt.time(9, 30)
        self.bob.save()
        self.folder = ops.create_folder(
            project=self.project, title="Minutes", creator=self.ada, visible=True
        )

    def uploaded(self, message):
        return [
            line.strip() for line in message.body.splitlines() if "uploaded" in line
        ]

    def test_at_the_start_of_the_working_time(self):
        self.upload(f"{MONDAY} 09:28", "a.txt", more=True)
        self.send(f"{MONDAY} 09:29")
        self.send(f"{MONDAY} 09:30")
        self.upload(f"{MONDAY} 09:31", "b.txt", more=True)
        self.send(f"{MONDAY} 09:32")
        self.assertEqual(self.to_bob(), [])
        self.upload(f"{MONDAY} 09:35", "c.txt", more=False)
        self.send(f"{MONDAY} 09:36")
        (message,) = self.to_bob()
        self.assertEqual(
            self.uploaded(message), ["Ada Example uploaded 3 files to Minutes."]
        )

    def test_across_midnight_without_quiet_hours(self):
        self.bob.quiet_hours = False
        self.bob.save()
        self.upload("2026-11-19 23:58", "a.txt", more=True)
        self.upload("2026-11-20 00:01", "b.txt", more=False)
        self.send("2026-11-20 07:00")
        (message,) = self.to_bob()
        self.assertEqual(
            self.uploaded(message), ["Ada Example uploaded 2 files to Minutes."]
        )
        self.send("2026-11-21 07:00")
        self.assertEqual(self.to_bob(), [])


class QuietDigestTest(QuietBase):
    """Delivery "daily digest" with quiet hours: at the start of the first
    working time of the day instead of 07:00"""

    def setUp(self):
        super().setUp()
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.working_from = dt.time(9, 30)
        self.bob.save()

    def test_at_the_start_of_the_working_time(self):
        self.comment("2026-11-19 14:00", content="One")
        self.send("2026-11-20 07:00")
        self.send("2026-11-20 09:29")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-20 09:30")
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Biwak] What happened on 19 November 2026")
        self.assertIn("1 comment by Ada Example.", message.body)

    def test_not_on_other_days(self):
        """Not at the weekend: Monday's covers it"""
        self.comment("2026-11-20 14:00", content="Friday")
        self.comment("2026-11-21 14:00", content="Saturday")
        self.send("2026-11-21 09:30")
        self.send("2026-11-22 09:30")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 09:30")
        (message,) = self.to_bob()
        self.assertEqual(
            message.subject,
            "[Biwak] What happened from 20 November 2026 to 21 November 2026",
        )
        self.assertIn("2 comments by Ada Example.", message.body)

    def test_what_happened_in_the_quiet_time_today_comes_along(self):
        self.comment("2026-11-19 14:00", content="Yesterday")
        self.comment("2026-11-20 07:00", content="Early")
        self.send("2026-11-20 07:01")
        self.comment("2026-11-20 09:00", content="Before nine thirty")
        self.send("2026-11-20 09:10")
        self.send("2026-11-20 09:30")
        (message,) = self.to_bob()
        # Yesterday's, early today's and before 09:30
        self.assertIn("3 comments by Ada Example.", message.body)
        # What happens in the working time: tomorrow's
        self.comment("2026-11-20 10:00", content="Later")
        self.send("2026-11-20 10:30")
        self.assertEqual(self.to_bob(), [])

    def test_a_creations_minute_waits_for_the_next(self):
        """A to-do within its creation's minute goes with the next digest,
        as a mail per change waits for it (``due()``; found 2026-12-16 in
        verification round 33: it was in the digest before somebody taken
        off in it was forgotten)"""
        self.comment("2026-11-19 14:00", content="Yesterday")
        with time_machine.travel(at("2026-11-20 09:29:20"), tick=False):
            self.act(
                lambda: ops.create_todo(
                    todolist=self.shared,
                    title="Fresh",
                    creator=self.ada,
                    assignees=[self.bob],
                )
            )
        self.send("2026-11-20 09:29:30")
        self.send("2026-11-20 09:30")
        (message,) = self.to_bob()
        self.assertIn("1 comment by Ada Example.", message.body)
        self.assertNotIn("Fresh", message.body)
        self.send("2026-11-20 09:45")
        self.send("2026-11-20 20:00")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-23 09:30")
        (message,) = self.to_bob()
        self.assertIn("Fresh", message.body)

    def test_the_days_the_clocks_change(self):
        self.bob.working_days = list(range(7))
        self.bob.save()
        self.comment("2026-03-28 14:00")
        # 09:30 in summer time is 07:30 UTC
        for moment, count in [
            (dt.datetime(2026, 3, 29, 7, 29, tzinfo=dt.UTC), 0),
            (dt.datetime(2026, 3, 29, 7, 30, tzinfo=dt.UTC), 1),
        ]:
            self.send_at(moment)
            self.assertEqual(len(self.to_bob()), count, moment)

    def test_turning_them_off_waits_for_the_next_digest(self):
        """What waited goes with the next 07:00 digest, not at once
        (decided 2026-11-29 by the user, verification round 4)"""
        self.comment("2026-11-20 18:30")
        self.send("2026-11-20 19:00")
        self.bob.quiet_hours = False
        self.bob.save()
        self.send("2026-11-20 20:00")
        self.send("2026-11-21 06:59")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-21 07:00")
        self.assertEqual(len(self.to_bob()), 1)


class AwayTest(QuietBase):
    """Away until Wednesday 25 November 2026"""

    def setUp(self):
        super().setUp()
        self.bob.quiet_hours = False
        self.bob.away_until = dt.date(2026, 11, 25)
        self.bob.away_note = "Back on Thursday"
        self.bob.save()

    def test_held_while_away_one_digest_on_return(self):
        self.comment(f"{MONDAY} 09:00", content="One")
        self.comment("2026-11-25 23:00", self.other, content="Two")
        for when in [f"{MONDAY} 09:30", "2026-11-25 12:00", "2026-11-25 23:59"]:
            self.send(when)
            self.assertEqual(self.to_bob(), [], when)
        self.send("2026-11-26 00:00")
        (message,) = self.to_bob()
        self.assertEqual(
            message.subject,
            "[Biwak] What happened from 23 November 2026 to 25 November 2026",
        )
        self.assertIn("One", message.body)
        self.assertIn("Two", message.body)

    def test_respecting_quiet_hours(self):
        self.bob.quiet_hours = True
        self.bob.save()
        self.comment(f"{MONDAY} 09:00")
        self.comment(f"{MONDAY} 09:00", self.other)
        self.send("2026-11-26 00:00")
        self.send("2026-11-26 07:59")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-26 08:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_digests_wait_too(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send("2026-11-24 07:00")
        self.send("2026-11-25 07:00")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-26 07:00")
        (message,) = self.to_bob()
        self.assertIn("1 comment by Ada Example.", message.body)

    def test_back_early(self):
        """ "I'm back" ends it: what waited goes as one mail"""
        self.comment(f"{MONDAY} 09:00")
        self.comment(f"{MONDAY} 09:00", self.other)
        self.send(f"{MONDAY} 10:00")
        self.bob.away_until = None
        self.bob.save()
        self.send(f"{MONDAY} 10:01")
        (message,) = self.to_bob()
        self.assertTrue(message.subject.startswith("[Biwak] What happened"))

    def test_back_early_newer_changes_wait(self):
        """ "I'm back" releases only what is ``MERGE_AFTER`` old, the rest
        waits as usual (found 2026-12-14 in verification round 32: a
        change of the last minute went at once, within a to-do's minute)"""
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send(f"{MONDAY} 10:00")
        self.comment(f"{MONDAY} 10:05", self.other, content="Meanwhile")
        self.send(f"{MONDAY} 10:06")
        self.bob.away_until = None
        self.bob.save()
        self.send(f"{MONDAY} 10:07")
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Website] Order the tent")
        self.assertNotIn("Meanwhile", message.body)
        self.send(f"{MONDAY} 10:14")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 10:15")
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Website] Pack")

    def test_back_early_one_items_changes_wait_together(self):
        """An item with a change of the last ``MERGE_AFTER`` waits as a
        whole, one mail when its newest change is ``MERGE_AFTER`` old
        (decided 2026-12-16 by the user, verification round 33: the older
        change went at once, the newer six minutes later)"""
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send(f"{MONDAY} 10:00")
        self.comment(f"{MONDAY} 10:05", content="Two")
        self.send(f"{MONDAY} 10:06")
        self.bob.away_until = None
        self.bob.save()
        self.send(f"{MONDAY} 10:07")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 10:14")
        self.assertEqual(self.to_bob(), [])
        self.send(f"{MONDAY} 10:15")
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Website] Order the tent")
        self.assertIn("One", message.body)
        self.assertIn("Two", message.body)

    def test_back_early_with_digests(self):
        """ "I'm back": what waited for digest people goes with the next
        07:00 digest (decided 2026-11-29 by the user, verification round
        4)"""
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send("2026-11-24 07:00")
        self.bob.away_until = None
        self.bob.save()
        self.send("2026-11-24 10:01")
        self.send("2026-11-25 06:59")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-25 07:00")
        (message,) = self.to_bob()
        self.assertIn("1 comment by Ada Example.", message.body)

    def test_back_before_seven_with_digests(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send("2026-11-24 06:00")
        self.bob.away_until = None
        self.bob.save()
        self.send("2026-11-24 06:30")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-24 07:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_back_early_with_digests_and_quiet_hours(self):
        """With quiet hours, what waited for a digest person goes at the
        next start of the working time after "I'm back" (decided
        2026-11-29 by the user, verification round 5)"""
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.quiet_hours = True  # Monday to Friday, 08:00 to 18:00
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send("2026-11-24 08:00")
        self.bob.away_until = None
        self.bob.save()
        self.send("2026-11-24 10:01")
        self.send("2026-11-25 07:59")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-25 08:00")
        (message,) = self.to_bob()
        self.assertIn("1 comment by Ada Example.", message.body)

    def test_back_before_the_working_time_with_digests_and_quiet_hours(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.quiet_hours = True
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send("2026-11-24 07:00")
        self.bob.away_until = None
        self.bob.save()
        self.send("2026-11-24 07:30")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-24 08:00")
        self.assertEqual(len(self.to_bob()), 1)

    def back(self, when):
        from biwak.accounts import operations as account_ops

        with time_machine.travel(at(when), tick=False):
            account_ops.end_away(self.bob, actor=self.bob)

    def test_back_with_digests_without_a_run_since_seven(self):
        """What waited goes with the next 07:00 after "I'm back" also when
        no run held it since the last one (found 2026-11-29, verification
        round 5: cron down, it went at once)"""
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.quiet_hours = False
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send(f"{MONDAY} 20:00")
        self.back("2026-11-24 10:00")
        self.send("2026-11-24 10:01")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-25 07:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_back_with_quiet_hours_without_a_run_since_the_start(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.quiet_hours = True
        self.bob.save()
        self.comment(f"{MONDAY} 09:00", content="One")
        self.send(f"{MONDAY} 20:00")
        # Changed after the last run, never held by one
        self.comment(f"{MONDAY} 21:00", self.other, content="Two")
        self.back("2026-11-24 10:00")
        self.send("2026-11-24 10:01")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-25 08:00")
        (message,) = self.to_bob()
        self.assertIn("Order the tent", message.body)
        self.assertIn("Pack", message.body)

    def test_quiet_hours_off_without_a_run_since_seven(self):
        """Turning quiet hours off is like "I'm back" (round 4)"""
        from biwak.activity.operations import set_notification_settings

        self.bob.away_until = None
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.quiet_hours = True
        self.bob.save()
        self.comment(f"{MONDAY} 19:00", content="One")
        self.send(f"{MONDAY} 20:00")
        with time_machine.travel(at("2026-11-24 07:30"), tick=False):
            set_notification_settings(self.bob, quiet_hours=False)
        self.send("2026-11-24 07:31")
        self.assertEqual(self.to_bob(), [])
        self.send("2026-11-25 07:00")
        self.assertEqual(len(self.to_bob()), 1)

    def test_questions_arent_held_by_quiet_hours(self):
        """Check-in questions are asked at their own time; people away
        aren't asked at all (biwak/checkins/test_quiet_hours.py)"""
        with time_machine.travel(at("2027-03-19 12:00"), tick=False):
            checkins.create_question(
                project=self.project,
                title="How are you?",
                creator=self.ada,
                people=[self.bob],
                now=at("2027-03-19 12:00"),
                **MONDAY_9,
            )
        self.bob.away_until = None
        self.bob.quiet_hours = True
        self.bob.working_from = dt.time(10)
        self.bob.save()
        with (
            time_machine.travel(at("2027-03-22 09:00"), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            checkins.run(now=at("2027-03-22 09:00"))
        (message,) = self.to_bob()
        self.assertEqual(message.subject, "[Website] How are you?")

    def test_away_ends_by_itself(self):
        with time_machine.travel(at("2026-11-25 23:59"), tick=False):
            self.assertTrue(self.bob.is_away)
        with time_machine.travel(at("2026-11-26 00:00"), tick=False):
            self.assertFalse(self.bob.is_away)
            self.assertEqual(self.bob.away_text, "")
