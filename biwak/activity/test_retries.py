"""Retries of notification mails to people who don't want them any more or
whose mails wait (specs/mail-sending.md, decided 2026-11-29 by the user,
verification round 9)"""

import datetime as dt
import zoneinfo

import time_machine
from django.core import mail
from django.utils import timezone

from biwak.activity import lantern, mentions
from biwak.activity.models import Notification
from biwak.activity.operations import subscribe, unsubscribe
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
        """Given up quietly (decided 2026-12-02 by the user, verification
        rounds 12 and 13)"""
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later)
        self.act(lambda: ops.delete_comment(comment, actor=self.ada))
        result = outbox.retry(now=later + dt.timedelta(hours=3))
        self.assertEqual(result, {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])
        row = OutgoingMail.objects.get()
        self.assertEqual(
            row.last_error,
            "Not sent: the comment was deleted or edited since. OSError: down",
        )

    def test_comment_edited_after_the_mail_was_built(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later)
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.act(
                lambda: ops.edit_comment(
                    comment, actor=self.ada, content="A plan, nothing secret"
                )
            )
        result = outbox.retry(now=later + dt.timedelta(hours=3))
        self.assertEqual(result, {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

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
        """Given up only when every comment it tells about changed, as
        it is only when everything in it was read (``_not_wanted()``)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        later = timezone.now() + dt.timedelta(minutes=11)
        comment = self.comment_failing(later, content="Two")
        self.act(lambda: ops.delete_comment(comment, actor=self.ada))
        result = outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual(result, {outbox.SENT: 1})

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
