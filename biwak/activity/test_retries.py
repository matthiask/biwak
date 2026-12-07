"""Retries of notification mails to people who don't want them any more or
whose mails wait (specs/mail-sending.md, decided 2026-11-29 by the user,
verification round 9)"""

import datetime as dt
import zoneinfo

import time_machine
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from biwak.accounts.models import MailDelivery
from biwak.activity import lantern, mentions
from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import (
    set_notification_settings,
    subscribe,
    unsubscribe,
)
from biwak.activity.test_digest import DigestBase
from biwak.activity.test_mails import MailsBase
from biwak.activity.test_quiet_hours import MONDAY, QuietBase, Uploading, at
from biwak.files import operations as files
from biwak.items import operations as ops
from biwak.items.models import Comment, Item
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.outbox.test_sending import failing
from biwak.projects.models import Membership
from biwak.richtext import checklists
from biwak.test_utils import project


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

    def comment_failing(self, at, content="Secret giraffe plan, {bob}"):
        comment = None

        def post():
            nonlocal comment
            comment = ops.add_comment(
                self.todo,
                author=self.ada,
                content=content.format(bob=mentions.syntax(self.bob)),
            )

        self.act(post)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(at), 1)
        mail.outbox.clear()
        return comment

    def test_comment_deleted(self):
        """Its notification goes; nothing left, no mail (decided 2026-12-03
        by the user, verification round 14)"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later)
        self.act(lambda: ops.delete_comment(comment, actor=self.ada))
        result = outbox.retry(now=later + dt.timedelta(hours=3))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertEqual(mail.outbox, [])
        row = OutgoingMail.objects.get()
        self.assertEqual(
            row.last_error,
            "Not sent: a comment was edited or deleted since, the mail is"
            " built again. OSError: down",
        )
        self.assertFalse(Notification.objects.filter(user=self.bob).exists())
        self.assertEqual(self.send(later + dt.timedelta(hours=4)), 0)
        self.assertEqual(mail.outbox, [])

    def test_comment_edited_after_the_mail_was_built(self):
        """Built again with the text as it is now (decided 2026-12-03 by
        the user, verification round 14: a typo fixed dropped the mention's
        mail)"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later)
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: ops.edit_comment(
                    comment, actor=self.ada, content="A plan, nothing secret"
                )
            )
        result = outbox.retry(now=later + dt.timedelta(hours=3))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertEqual(mail.outbox, [])
        notification = Notification.objects.get(user=self.bob)
        self.assertIsNone(notification.sent_at)
        self.assertIsNone(notification.mail)
        self.assertEqual(self.send(later + dt.timedelta(hours=3, minutes=1)), 1)
        (message,) = mail.outbox
        self.assertIn("A plan, nothing secret", message.body)
        self.assertNotIn("giraffe", message.body)

    def test_comment_edited_before_the_mail_was_built(self):
        """The mail has the edited text"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = None

        def post():
            nonlocal comment
            comment = ops.add_comment(self.todo, author=self.ada, content="Draft")

        self.act(post)
        self.act(lambda: ops.edit_comment(comment, actor=self.ada, content="Final"))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(later), 1)
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.SENT: 1})
        self.assertIn("Final", mail.outbox[0].body)

    def test_one_of_two_comments_deleted(self):
        """The deleted one's notification goes, the rest is built again
        (decided 2026-12-03 by the user, verification round 14)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later, content="Zebra")
        self.act(lambda: ops.delete_comment(comment, actor=self.ada))
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        self.assertEqual(self.send(later + dt.timedelta(minutes=3)), 1)
        (message,) = mail.outbox
        self.assertIn("One", message.body)
        self.assertNotIn("Zebra", message.body)
        self.assertNotIn("Deleted comment", message.body)

    def test_with_another_change(self):
        """What else it tells about goes with it"""
        later = timezone.now() + dt.timedelta(minutes=11)
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        comment = self.comment_failing(later, content="Done, see the photo")
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(lambda: ops.edit_comment(comment, actor=self.ada, content="Done"))
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertEqual(self.send(later + dt.timedelta(minutes=3)), 1)
        (message,) = mail.outbox
        self.assertIn("completed", message.body)
        self.assertNotIn("photo", message.body)

    def test_mentioned_by_the_edit(self):
        """The edit telling Bob of a mention while the mail waits: one
        notification of the comment waits, the mail after has the mention"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later, content="Tent poles")
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: ops.edit_comment(
                    comment,
                    actor=self.ada,
                    content=f"Tent poles, {mentions.syntax(self.bob)}",
                )
            )
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertEqual(
            Notification.objects.filter(user=self.bob, sent_at=None).count(), 1
        )
        self.assertEqual(self.send(later + dt.timedelta(minutes=20)), 1)
        self.assertIn("Tent poles, @Bob", mail.outbox[0].body)

    def test_mentioned_by_the_edit_carries_the_trying(self):
        """The notification that goes on carries how long the mail was
        tried (found 2026-12-04, the risks of verification round 17: the
        one put back was deleted with it)"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later, content="Tent poles")
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: ops.edit_comment(
                    comment,
                    actor=self.ada,
                    content=f"Tent poles, {mentions.syntax(self.bob)}",
                )
            )
        outbox.retry(now=later + dt.timedelta(hours=3))
        waiting = Notification.objects.get(user=self.bob, sent_at=None)
        self.assertEqual(waiting.tried_for, dt.timedelta(hours=3))

    def test_edited_while_away(self):
        """Built again after the return"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later, content="Tent poles")
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(lambda: ops.edit_comment(comment, actor=self.ada, content="Pegs"))
        self.bob.away_until = timezone.localdate(later) + dt.timedelta(days=2)
        self.bob.save()
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertTrue(
            Notification.objects.filter(
                user=self.bob, sent_at=None, held_at__isnull=False
            ).exists()
        )

    def test_box_ticked_after_the_mail_was_built(self):
        """Ticking a box in the comment is an edit for retries: built again
        with the box as it is now (decided 2026-12-07 by the user,
        verification round 19: the retry showed the old box), without the
        comment showing "edited" on the page"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later, content="- [ ] Tent poles")
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: ops.tick(
                    self.todo,
                    actor=self.ada,
                    index=0,
                    version=checklists.text_hash(comment.content),
                    comment=comment,
                )
            )
        with self.captureOnCommitCallbacks(execute=True):
            result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertIsNone(Comment.objects.get().edited_at)
        self.assertEqual(self.send(later + dt.timedelta(minutes=3)), 1)
        (message,) = mail.outbox
        self.assertIn("☑ Tent poles", message.body)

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


class AddressChangedTest(MailsBase):
    """A retry after its person's address changed is checked like any
    other, the person found by the row (``OutgoingMail.person``), and goes
    to their address now (found 2026-12-04, verification round 15: found by
    the old address, it skipped every check)"""

    def setUp(self):
        super().setUp()
        self.later = timezone.now() + dt.timedelta(minutes=11)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(self.later), 1)
        mail.outbox.clear()
        self.old = self.bob.email
        self.bob.email = "bob.new@example.com"
        self.bob.save()

    def retry(self):
        return outbox.retry(now=self.later + dt.timedelta(minutes=2))

    def test_unsubscribed(self):
        unsubscribe(self.bob, self.todo)
        self.assertEqual(self.retry(), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_read(self):
        lantern.read(self.bob, item=self.todo)
        self.assertEqual(self.retry(), {outbox.DROPPED: 1})

    def test_deactivated(self):
        self.bob.is_active = False
        self.bob.save()
        self.assertEqual(self.retry(), {outbox.DROPPED: 1})

    def test_sent_to_the_address_now(self):
        self.assertEqual(self.retry(), {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [["bob.new@example.com"]])
        self.assertEqual(OutgoingMail.objects.get().recipients, ["bob.new@example.com"])


class TwoMailsInOneRunTest(MailsBase):
    """Two mails to one person built in one run each have their own
    notifications (found 2026-12-03, verification round 14: the outbox
    found them by the run's time and took the other's too)"""

    def setUp(self):
        super().setUp()
        self.other = ops.create_todo(
            todolist=self.shared, title="Pitch the tent", creator=self.ada
        )
        subscribe(self.bob, self.other)
        self.later = timezone.now() + dt.timedelta(minutes=11)
        self.comments = {}

        def post():
            for todo, content in [(self.todo, "Tent one"), (self.other, "Tent two")]:
                self.comments[todo] = ops.add_comment(
                    todo, author=self.ada, content=content
                )

        self.act(post)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(self.later), 2)
        mail.outbox.clear()

    def test_one_comment_deleted(self):
        self.act(lambda: ops.delete_comment(self.comments[self.todo], actor=self.ada))
        outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Tent two", mail.outbox[0].body)

    def test_away(self):
        self.bob.away_until = timezone.localdate(self.later) + dt.timedelta(days=2)
        self.bob.save()
        self.assertEqual(
            outbox.retry(now=self.later + dt.timedelta(minutes=2)), {outbox.HELD: 2}
        )
        self.assertEqual(mail.outbox, [])

    def test_the_migration_links_only_mails_told_apart(self):
        """Mails made before the link: their notifications found by their
        time, except two of one run to one person"""
        from importlib import import_module

        from django.db import connection

        migration = import_module("biwak.activity.migrations.0032_notification_mail")
        rows = list(OutgoingMail.objects.order_by("pk"))
        Notification.objects.update(mail=None)
        with connection.cursor() as cursor:
            cursor.execute(migration.LINK)
        self.assertFalse(Notification.objects.filter(mail__isnull=False).exists())
        rows[1].created_at += dt.timedelta(seconds=1)
        rows[1].save()
        Notification.objects.filter(event__item=self.other).update(
            sent_at=rows[1].created_at
        )
        with connection.cursor() as cursor:
            cursor.execute(migration.LINK)
        self.assertEqual(
            {
                (n.event.item_id, n.mail_id)
                for n in Notification.objects.filter(user=self.bob)
            },
            {(self.todo.pk, rows[0].pk), (self.other.pk, rows[1].pk)},
        )


class DigestRetryTest(DigestBase):
    """A digest whose comments were edited since is built again, with its
    to-dos (decided 2026-12-03 by the user, verification round 14)"""

    def setUp(self):
        super().setUp()
        Notification.objects.all().delete()
        self.make("Overdue", to=[self.bob], due_on=dt.date(2026, 11, 20))
        Notification.objects.all().delete()
        with time_machine.travel(at("2026-11-22 14:00"), tick=False):
            self.act(
                lambda: ops.add_comment(self.todo, author=self.ada, content="Tent one")
            )
        self.comment = Comment.objects.get()
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(f"{MONDAY} 07:00"), 1)
        mail.outbox.clear()

    def test_edited(self):
        with time_machine.travel(at(f"{MONDAY} 07:01"), tick=False):
            self.act(
                lambda: ops.edit_comment(self.comment, actor=self.ada, content="Tent 1")
            )
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            self.assertEqual(
                outbox.retry(now=at(f"{MONDAY} 07:02")), {outbox.REBUILT: 1}
            )
        self.send(f"{MONDAY} 07:03")
        (message,) = self.to_bob()
        self.assertIn("Needs you today", message.body)
        self.assertIn("Overdue", message.body)
        self.assertNotIn("Tent one", message.body)

    def test_deleted(self):
        """Nothing left, no digest, however much is overdue"""
        self.act(lambda: ops.delete_comment(self.comment, actor=self.ada))
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            self.assertEqual(
                outbox.retry(now=at(f"{MONDAY} 07:02")), {outbox.REBUILT: 1}
            )
        self.send(f"{MONDAY} 07:03")
        self.send("2026-11-24 07:00")
        self.assertEqual(self.to_bob(), [])


class SwitchedFromDigestRetryTest(DigestBase):
    """A digest's retry is put back held: after switching to a mail per
    change it goes as one mail, as what piled up does (decided 2026-12-07
    by the user, verification round 19: a mail per item)"""

    # When the digest goes (with quiet hours: the working time's start)
    digest_at = "07:00"

    def setUp(self):
        super().setUp()
        self.with_quiet_hours()
        Notification.objects.all().delete()
        self.comment("2026-11-22 14:00", content="Tent one")
        self.comment("2026-11-22 15:00", item=self.other, content="Pack two")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(self.after(0)), 1)
        mail.outbox.clear()

    def with_quiet_hours(self):
        pass

    def after(self, minutes):
        start = dt.datetime.fromisoformat(f"{MONDAY} {self.digest_at}")
        return str(start + dt.timedelta(minutes=minutes))

    def retry(self):
        with time_machine.travel(at(self.after(2)), tick=False):
            self.assertEqual(outbox.retry(now=at(self.after(2))), {outbox.REBUILT: 1})

    def test_each_change(self):
        with time_machine.travel(at(self.after(1)), tick=False):
            set_notification_settings(self.bob, delivery=MailDelivery.EACH)
        self.retry()
        self.send(self.after(3))
        (message,) = self.to_bob()
        self.assertIn("Order the tent", message.body)
        self.assertIn("Pack", message.body)

    def test_still_the_digest(self):
        """Without a switch it goes at once, not with the next digest"""
        self.retry()
        self.send(self.after(3))
        (message,) = self.to_bob()
        self.assertIn("Order the tent", message.body)
        self.assertIn("Pack", message.body)


class SwitchedFromQuietDigestRetryTest(SwitchedFromDigestRetryTest):
    """With quiet hours the digest goes at the start of the working time"""

    digest_at = "08:00"

    def with_quiet_hours(self):
        self.bob.quiet_hours = True
        self.bob.working_days = list(range(7))
        self.bob.working_from = dt.time(8)
        self.bob.working_until = dt.time(18)
        self.bob.save()


class RemovedMentionTest(MailsBase):
    """A mail given up or built again counts as never mailed: the
    notification of a mention removed since goes, as an unmailed one
    (decided 2026-12-03 by the user, verification round 14)"""

    def setUp(self):
        super().setUp()
        self.later = timezone.now() + dt.timedelta(minutes=11)
        self.comment = None

        def post():
            self.comment = ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"Tent poles, {mentions.syntax(self.cleo)}",
            )

        self.act(post)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(self.later)
        mail.outbox.clear()
        self.cleos = OutgoingMail.objects.get(recipients=[self.cleo.email])
        self.event = Event.objects.get(action=Action.COMMENTED)

    def unmention(self, at):
        with time_machine.travel(at, tick=False):
            self.act(
                lambda: ops.edit_comment(
                    self.comment, actor=self.ada, content="Tent poles"
                )
            )

    def assert_forgotten(self):
        self.assertFalse(Notification.objects.filter(user=self.cleo).exists())
        self.event.refresh_from_db()
        self.assertNotIn(self.cleo.pk, self.event.data.get("mentioned", []))
        self.assertIn(self.cleo.pk, self.event.data["unmentioned"])

    def test_built_again(self):
        self.unmention(self.later + dt.timedelta(minutes=1))
        outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.cleos.refresh_from_db()
        self.assertIsNotNone(self.cleos.given_up_at)
        self.assert_forgotten()
        self.send(self.later + dt.timedelta(minutes=30))
        self.assertNotIn([self.cleo.email], [m.to for m in mail.outbox])

    def test_given_up(self):
        self.unmention(self.later + dt.timedelta(minutes=1))
        with self.assertLogs("biwak.outbox.sending", "ERROR"):
            outbox.retry(now=self.later + dt.timedelta(hours=25))
        self.cleos.refresh_from_db()
        self.assertIsNotNone(self.cleos.given_up_at)
        self.assert_forgotten()

    def test_removed_after_giving_up(self):
        with self.assertLogs("biwak.outbox.sending", "ERROR"):
            outbox.retry(now=self.later + dt.timedelta(hours=25))
        self.unmention(self.later + dt.timedelta(hours=26))
        self.assert_forgotten()

    def test_mailed(self):
        """Removed after a mail that went, nothing changes (decided
        2026-12-02)"""
        outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.assertEqual(
            [m.to for m in mail.outbox if m.to == [self.cleo.email]],
            [[self.cleo.email]],
        )
        self.unmention(self.later + dt.timedelta(minutes=3))
        self.assertEqual(Notification.objects.filter(user=self.cleo).count(), 1)


class RemovedFromNotesTest(MailsBase):
    def test_the_retry_built_again(self):
        """A mention removed from a to-do's notes while its mail waits: the
        retry is built again with the notes as they are (decided 2026-12-05
        by the user, verification round 18; it went as it was, mailed,
        before), so the mention counts as never mailed and is forgotten,
        as one removed from a comment (decided 2026-12-03)"""
        later = timezone.now() + dt.timedelta(minutes=11)
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"Ask {mentions.syntax(self.cleo)}"
            )
        )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(later)
        mail.outbox.clear()
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes="Ask"))
        first = Event.objects.filter(action=Action.EDITED).earliest("pk")
        notification = Notification.objects.get(user=self.cleo, event=first)
        self.assertIsNotNone(notification.removed_mention_at)
        outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.filter(pk=notification.pk).exists())
        first.refresh_from_db()
        self.assertNotIn("mentioned", first.data)

    def test_the_retry_given_up(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"Ask {mentions.syntax(self.cleo)}"
            )
        )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(later)
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes="Ask"))
        with self.assertLogs("biwak.outbox.sending", "ERROR"):
            outbox.retry(now=later + dt.timedelta(hours=25))
        # The second edit tells her as a subscriber (the mention's
        # subscription stays, decided 2026-12-02)
        first = Event.objects.filter(action=Action.EDITED).earliest("pk")
        self.assertFalse(
            Notification.objects.filter(user=self.cleo, event=first).exists()
        )
        first.refresh_from_db()
        self.assertNotIn("mentioned", first.data)


class HeldRetryTest(DigestBase):
    """A mail that waited for the working time, built again after a failed
    attempt, goes as it would have: keeping when it waited (found
    2026-12-04, verification round 16: put back as never held, a quiet-hours
    person's digest waited a day, held mails went separately)"""

    def setUp(self):
        super().setUp()
        self.bob.quiet_hours = True
        self.bob.save()
        Notification.objects.all().delete()

    def fail_and_edit(self, sent_at):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(sent_at)
        mail.outbox.clear()
        comment = Comment.objects.earliest("pk")
        with time_machine.travel(at(f"{MONDAY} 08:01"), tick=False):
            self.act(lambda: ops.edit_comment(comment, actor=self.ada, content="Ni 1"))
        with time_machine.travel(at(f"{MONDAY} 08:02"), tick=False):
            self.assertEqual(
                outbox.retry(now=at(f"{MONDAY} 08:02")), {outbox.REBUILT: 1}
            )

    def test_the_digest(self):
        self.comment(f"{MONDAY} 02:00", content="Night one")
        self.send(f"{MONDAY} 02:05")
        self.fail_and_edit(f"{MONDAY} 08:00")
        self.send(f"{MONDAY} 08:03")
        self.assertEqual(len(self.to_bob()), 1)
        self.send(f"{MONDAY} 12:00")
        self.assertEqual(self.to_bob(), [])

    def test_held_mails_per_change(self):
        """Still one mail, the digest's form"""
        self.bob.mail_delivery = MailDelivery.EACH
        self.bob.save()
        self.comment(f"{MONDAY} 02:00", content="Night one")
        self.comment(f"{MONDAY} 02:00", self.other, content="Night two")
        self.send(f"{MONDAY} 02:15")
        self.fail_and_edit(f"{MONDAY} 08:00")
        self.send(f"{MONDAY} 08:03")
        (message,) = self.to_bob()
        self.assertIn("Ni 1", message.body)
        self.assertIn("Night two", message.body)


class SeenNowRetryTest(DigestBase):
    """A digest's retry is built again without what its person can't see
    any more (decided 2026-12-04 by the user, verification round 16)"""

    def setUp(self):
        super().setUp()
        self.cleo.mail_delivery = MailDelivery.DIGEST
        self.cleo.save()
        self.news()
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(f"{MONDAY} 07:00")
        mail.outbox.clear()

    def to_cleo(self):
        return [m for m in mail.outbox if m.to == [self.cleo.email]]

    def test_moved_into_an_internal_list(self):
        with time_machine.travel(at(f"{MONDAY} 07:01"), tick=False):
            self.act(
                lambda: ops.move_item(self.todo, parent=self.internal, actor=self.ada)
            )
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            result = outbox.retry(now=at(f"{MONDAY} 07:02"))
        # Bob's is built again too, as every digest's retry
        self.assertEqual(result, {outbox.REBUILT: 2})
        row = OutgoingMail.objects.get(recipients=[self.cleo.email])
        self.assertTrue(
            row.last_error.startswith(
                "Not sent: the recipient can't see some of it any more, the mail"
                " is built again."
            )
        )
        self.send(f"{MONDAY} 07:03")
        self.assertEqual(len(self.to_bob()), 1)
        self.send("2026-11-24 07:00")
        self.assertEqual(self.to_cleo(), [])
        # Back in the lantern when it's shown again, not mailed late
        notification = Notification.objects.get(user=self.cleo)
        self.assertTrue(notification.skipped)

    def test_still_seen(self):
        """Built again all the same (every digest's retry is), the same
        mail"""
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            result = outbox.retry(now=at(f"{MONDAY} 07:02"))
        self.assertEqual(result, {outbox.REBUILT: 2})
        self.send(f"{MONDAY} 07:03")
        self.assertEqual(len(self.to_cleo()), 1)
        self.assertEqual(len(self.to_bob()), 1)


class DigestSectionsRetryTest(DigestBase):
    """Every digest's retry is built again, with "Needs you today" and
    "Waiting on others" as they are then (found 2026-12-04, verification
    round 17: sent as it was when its notifications hadn't changed, a
    client's named a to-do moved into an internal list meanwhile, and
    somebody removed from a project got its to-do's title)"""

    def setUp(self):
        super().setUp()
        self.cleo.mail_delivery = MailDelivery.DIGEST
        self.cleo.save()

    def to_cleo(self):
        return [m for m in mail.outbox if m.to == [self.cleo.email]]

    def fail_then_retry(self, change):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(f"{MONDAY} 07:00")
        mail.outbox.clear()
        with time_machine.travel(at(f"{MONDAY} 07:01"), tick=False):
            change()
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            result = outbox.retry(now=at(f"{MONDAY} 07:02"))
        self.assertEqual(result, {outbox.REBUILT: 2})
        self.assertEqual(mail.outbox, [])
        self.send(f"{MONDAY} 07:03")

    def test_needs_you_moved_into_an_internal_list(self):
        secret = self.make(
            "Giraffe launch", to=[self.cleo], due_on=dt.date(2026, 11, 20)
        )
        self.news()
        self.fail_then_retry(
            lambda: self.act(
                lambda: ops.move_item(secret, parent=self.internal, actor=self.ada)
            )
        )
        (message,) = self.to_cleo()
        self.assertNotIn("Giraffe launch", message.body)
        self.assertIn("Order the tent", message.body)

    def test_waiting_on_others_after_leaving(self):
        """Bob assigned Ada an overdue to-do in another project, then
        left it"""
        zoo = project("Zoo", members=[self.ada, self.bob], all_access=False)
        todolist = ops.create_list(project=zoo, title="Animals", creator=self.ada)
        self.make(
            "Zebra merger",
            todolist=todolist,
            by=self.bob,
            to=[self.ada],
            due_on=dt.date(2026, 11, 20),
        )
        self.news()
        self.fail_then_retry(
            lambda: Membership.objects.filter(project=zoo, user=self.bob).delete()
        )
        (message,) = self.to_bob()
        self.assertNotIn("Zebra merger", message.body)


class EditedTextRetryTest(MailsBase):
    """A retry quoting a message or answer edited since is built again with
    the text as it is now, like comments (decided 2026-12-04 by the user,
    verification round 16)"""

    def setUp(self):
        super().setUp()
        self.later = timezone.now() + dt.timedelta(minutes=11)
        self.act(
            lambda: ops.create_message(
                project=self.project,
                title="Plan",
                content="Draft plan",
                creator=self.ada,
                also=[self.bob],
            )
        )
        self.message = Item.objects.get(title="Plan")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(self.later), 1)
        mail.outbox.clear()

    def edit(self, **changes):
        with time_machine.travel(self.later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: files.update_message(self.message, actor=self.ada, **changes)
            )

    def test_edited(self):
        self.edit(content="Final plan")
        result = outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertEqual(mail.outbox, [])
        self.assertTrue(
            OutgoingMail.objects.get().last_error.startswith(
                "Not sent: a text it quotes was edited since, the mail is built again."
            )
        )
        self.send(self.later + dt.timedelta(minutes=12))
        (message,) = mail.outbox
        self.assertIn("Final plan", message.body)
        self.assertNotIn("Draft plan", message.body)

    def test_only_its_title(self):
        """Not its text: sent as it is"""
        self.edit(title="Plan B")
        result = outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.SENT: 1})


class UnsubscribedRetryTest(DigestBase):
    """A mail built again after a failed attempt leaves out the items its
    person unsubscribed from since, as unsubscribing skips what waits
    (found 2026-12-05, verification round 18: put back after
    ``_skip_waiting()`` passed them by, they were mailed again)"""

    def fail_first(self):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(f"{MONDAY} 07:00")
        mail.outbox.clear()

    def test_the_digest(self):
        self.comment("2026-11-22 14:00")
        self.comment("2026-11-22 15:00", item=self.other, content="Packing")
        self.fail_first()
        with time_machine.travel(at(f"{MONDAY} 07:01"), tick=False):
            self.act(lambda: unsubscribe(self.bob, self.other))
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            result = outbox.retry(now=at(f"{MONDAY} 07:02"))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.send(f"{MONDAY} 07:03")
        (message,) = self.to_bob()
        self.assertIn("Order the tent", message.body)
        self.assertNotIn("Pack", message.body)
        self.assertTrue(
            Notification.objects.get(user=self.bob, event__item=self.other).skipped
        )

    def test_mentioned_there(self):
        """A mention still goes, as unsubscribing leaves it waiting"""
        self.comment("2026-11-22 14:00")
        self.comment(
            "2026-11-22 15:00",
            item=self.other,
            content=f"Packing, {mentions.syntax(self.bob)}",
        )
        self.fail_first()
        with time_machine.travel(at(f"{MONDAY} 07:01"), tick=False):
            self.act(lambda: unsubscribe(self.bob, self.other))
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            outbox.retry(now=at(f"{MONDAY} 07:02"))
        self.send(f"{MONDAY} 07:03")
        (message,) = self.to_bob()
        self.assertIn("Packing", message.body)


class ReadThenPutBackTest(DigestBase):
    """A notification read after the failed attempt and put back is unsent
    and read, as one read before it was mailed: the mail never went
    (checked 2026-12-05, the risks of verification round 18)"""

    def setUp(self):
        super().setUp()
        self.comment("2026-11-22 14:00")
        self.comment(
            "2026-11-22 15:00",
            item=self.other,
            content=f"Packing, {mentions.syntax(self.bob)}",
        )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(f"{MONDAY} 07:00")
        mail.outbox.clear()
        with time_machine.travel(at(f"{MONDAY} 07:01"), tick=False):
            lantern.read(self.bob, item=self.other)
        with time_machine.travel(at(f"{MONDAY} 07:02"), tick=False):
            outbox.retry(now=at(f"{MONDAY} 07:02"))
        self.send(f"{MONDAY} 07:03")
        (message,) = self.to_bob()
        self.assertNotIn("Packing", message.body)
        self.notification = Notification.objects.get(
            user=self.bob, event__item=self.other
        )
        self.assertIsNone(self.notification.sent_at)
        self.assertIsNotNone(self.notification.read_at)

    def test_the_mention_removed_stays_seen(self):
        comment = Comment.objects.get(item=self.other)
        with time_machine.travel(at(f"{MONDAY} 07:10"), tick=False):
            self.act(
                lambda: ops.edit_comment(comment, actor=self.ada, content="Packing")
            )
        self.notification.refresh_from_db()
        self.assertEqual(self.notification.event.data["mentioned"], [self.bob.pk])


class UnsubscribedBatchRetryTest(Uploading, QuietBase):
    """Files uploaded together: a retry after unsubscribing from one of
    them is built again without it (found 2026-12-05, verification round
    18)"""

    def test_unsubscribed_from_one(self):
        self.bob.quiet_hours = False
        self.bob.mail_delivery = MailDelivery.EACH
        self.bob.save()
        self.folder = ops.create_folder(
            project=self.project, title="Minutes", creator=self.ada, visible=True
        )
        subscribe(self.bob, self.folder)
        self.upload(f"{MONDAY} 09:00", "a.txt", more=True)
        self.upload(f"{MONDAY} 09:01", "b.txt", more=False)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(f"{MONDAY} 09:15")
        row = OutgoingMail.objects.get(recipients=[self.bob.email])
        self.assertIsNone(row.item_id)
        mail.outbox.clear()
        with time_machine.travel(at(f"{MONDAY} 09:16"), tick=False):
            self.act(lambda: unsubscribe(self.bob, Item.objects.get(title="a.txt")))
        with time_machine.travel(at(f"{MONDAY} 09:17"), tick=False):
            result = outbox.retry(now=at(f"{MONDAY} 09:17"))
        self.assertEqual(result.get(outbox.REBUILT), 1)
        row.refresh_from_db()
        self.assertTrue(
            row.last_error.startswith(
                "Not sent: the recipient unsubscribed from some of it"
            )
        )
        self.send(f"{MONDAY} 09:30")
        (message,) = self.to_bob()
        self.assertIn("b.txt", message.body)
        self.assertNotIn("a.txt", message.body)


class EditedQuotedTextRetryTest(MailsBase):
    """A retry quoting any text edited since is built again with the
    current one: a to-do's notes, a list's or a file's description, a
    doc, not only answers and messages (decided 2026-12-05 by the user,
    verification round 18)"""

    def setUp(self):
        super().setUp()
        self.later = timezone.now() + dt.timedelta(minutes=11)

    def fail_on(self, item):
        self.act(lambda: ops.add_comment(item, author=self.ada, content="Look"))
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(self.later), 1)
        mail.outbox.clear()

    def retried(self, edit):
        with time_machine.travel(self.later + dt.timedelta(minutes=1), tick=False):
            self.act(edit)
        result = outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.REBUILT: 1})
        self.assertTrue(
            OutgoingMail.objects.get().last_error.startswith(
                "Not sent: a text it quotes was edited since, the mail is built again."
            )
        )
        self.send(self.later + dt.timedelta(minutes=12))
        (message,) = mail.outbox
        return message

    def test_notes(self):
        self.fail_on(self.todo)
        message = self.retried(
            lambda: ops.update_todo(self.todo, actor=self.ada, notes="Three poles")
        )
        self.assertIn("Three poles", message.body)

    def test_file_description(self):
        upload = ops.create_upload(
            project=self.project,
            file=SimpleUploadedFile("tent.pdf", b"x"),
            creator=self.ada,
            description="Old plan",
        )
        subscribe(self.bob, upload)
        self.fail_on(upload)
        message = self.retried(
            lambda: files.update_upload(upload, actor=self.ada, description="New plan")
        )
        self.assertIn("New plan", message.body)
        self.assertNotIn("Old plan", message.body)

    def test_only_the_due_date(self):
        """Not a text: sent as it is"""
        self.fail_on(self.todo)
        with time_machine.travel(self.later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: ops.update_todo(
                    self.todo, actor=self.ada, due_on=dt.date(2026, 12, 24)
                )
            )
        result = outbox.retry(now=self.later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.SENT: 1})
