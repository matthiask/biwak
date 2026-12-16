import datetime as dt
import zoneinfo
from unittest.mock import patch

import time_machine
from django.core import mail
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import MailDelivery, NotificationLevel
from biwak.activity import lantern, mails as mails_module, mentions
from biwak.activity.mails import send_mails, unsubscribe_token
from biwak.activity.models import Action, Event, Notification, Subscription
from biwak.activity.operations import subscribe, unsubscribe
from biwak.activity.reading import read_url
from biwak.files import attachments
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.projects import locks
from biwak.test_utils import person, project


ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class MailsBase(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.shared,
            title="Order the tent",
            creator=self.ada,
            notes="Two **poles**",
        )
        subscribe(self.bob, self.todo)

    def act(self, run):
        with self.captureOnCommitCallbacks(execute=True):
            run()

    def send(self, now):
        with self.captureOnCommitCallbacks(execute=True):
            return send_mails(now=now)


class MailsTest(MailsBase):
    def test_merged_after_ten_minutes(self):
        """Mails wait 10 minutes after the newest change (decided
        2026-11-21: urgent things get a call; the lantern is immediate)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.act(
            lambda: ops.add_comment(
                self.todo,
                author=self.cleo,
                content=f"Two, {mentions.syntax(self.bob)}",
            )
        )
        now = timezone.now()
        self.assertEqual(self.send(now + dt.timedelta(minutes=9)), 0)
        self.assertEqual(lantern.unread_count(self.bob), 1)
        self.assertEqual(self.send(now + dt.timedelta(minutes=11)), 2)
        # Ada gets Cleo's comment, Bob both in one mail
        self.assertEqual(len(mail.outbox), 2)
        message = next(m for m in mail.outbox if m.to == [self.bob.email])
        self.assertEqual(message.subject, "[Website] Order the tent")
        self.assertEqual(
            message.from_email, '"Cleo Example (Biwak)" <biwak@example.org>'
        )
        self.assertTrue(message.body.startswith("Clients can see this."))
        self.assertIn("Ada Example commented:\n\nOne", message.body)
        self.assertIn("Two, @Bob", message.body)
        self.assertIn("Two **poles**", message.body)
        self.assertIn(f"https://biwak.example.org/todos/{self.todo.pk}/", message.body)
        html = message.alternatives[0].content
        self.assertIn("<strong>poles</strong>", html)
        self.assertIn('<span class="wb-mention" title="Bob Example">@Bob</span>', html)
        thread = f"<item-{self.todo.pk}@biwak.example.org>"
        self.assertEqual(message.extra_headers["In-Reply-To"], thread)
        self.assertEqual(message.extra_headers["References"], thread)
        self.assertIn("@biwak.example.org>", message.extra_headers["Message-ID"])
        self.assertEqual(
            message.extra_headers["List-Unsubscribe-Post"],
            "List-Unsubscribe=One-Click",
        )
        self.assertEqual(message.extra_headers["Auto-Submitted"], "auto-generated")
        self.assertFalse(Notification.objects.filter(sent_at__isnull=True).exists())
        # Nothing twice
        self.assertEqual(self.send(now + dt.timedelta(minutes=20)), 0)

    def test_clients_arent_told_clients_can_see_it(self):
        """Everything a client sees is visible to them: their mails don't
        start with "Clients can see this." (decided 2026-12-13 by the user),
        staff's still do"""
        subscribe(self.cleo, self.todo)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.send(timezone.now() + dt.timedelta(minutes=11))
        to_cleo = next(m for m in mail.outbox if m.to == [self.cleo.email])
        to_bob = next(m for m in mail.outbox if m.to == [self.bob.email])
        self.assertNotIn("Clients can see this", to_cleo.body)
        self.assertNotIn("Clients can see this", to_cleo.alternatives[0].content)
        self.assertIn("One", to_cleo.body)
        self.assertTrue(to_bob.body.startswith("Clients can see this."))
        self.assertIn("Clients can see this", to_bob.alternatives[0].content)

    def test_newest_change_delays(self):
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(minutes=5))
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Two"))
        self.assertEqual(self.send(timezone.now()), 0)
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 1)
        self.assertIn("One", mail.outbox[0].body)
        self.assertIn("Two", mail.outbox[0].body)

    def busy(self, change):
        """``change(n)`` every 5 minutes for 45 minutes, sending every
        minute; when the first mail went, in minutes after the first
        change"""
        start = timezone.now()
        for minute in range(46):
            at = start + dt.timedelta(minutes=minute)
            if minute % 5 == 0:
                with time_machine.travel(at, tick=False):
                    self.act(lambda minute=minute: change(minute))
            if self.send(at):
                return minute
        return None

    def test_a_busy_thread_at_the_latest_after_30_minutes(self):
        """After its oldest waiting change (decided 2026-11-28 by the user,
        verification round 2: it waited until nothing happened for 10
        minutes)"""
        minute = self.busy(
            lambda n: ops.add_comment(self.todo, author=self.ada, content=f"No. {n}")
        )
        self.assertEqual(minute, 30)
        self.assertIn("No. 30", mail.outbox[0].body)
        self.assertIn("No. 0", mail.outbox[0].body)

    def test_a_merged_edit_at_the_latest_after_30_minutes(self):
        """A merged edit moves its notification forward: still the first
        change counts"""
        minute = self.busy(
            lambda n: ops.update_todo(self.todo, actor=self.ada, title=f"Tent {n}")
        )
        self.assertEqual(Event.objects.filter(action=Action.EDITED).count(), 1)
        self.assertEqual(minute, 30)

    def test_at_the_latest_not_within_a_creations_minute(self):
        """A chain of "Assign…" batches due through ``WAIT_AT_MOST`` waits
        while a to-do in it is within its creation's minute, until somebody
        taken off in it is forgotten (found 2026-12-16 in verification round
        33: a to-do created seconds before was mailed)"""
        start = timezone.now()
        todos = [
            ops.create_todo(todolist=self.shared, title=f"Pack {n}", creator=self.ada)
            for n in range(9)
        ]
        for n, minute in enumerate([0, 8, 16, 24]):
            with time_machine.travel(start + dt.timedelta(minutes=minute), tick=False):
                self.act(
                    lambda n=n: ops.assign_todos(
                        todos[2 * n : 2 * n + 2], [self.bob], actor=self.ada
                    )
                )
        with time_machine.travel(start + dt.timedelta(minutes=30, seconds=30)):
            fresh = ops.create_todo(
                todolist=self.shared, title="Fresh", creator=self.ada
            )
        with time_machine.travel(
            start + dt.timedelta(minutes=30, seconds=40), tick=False
        ):
            self.act(
                lambda: ops.assign_todos([fresh, todos[8]], [self.bob], actor=self.ada)
            )
        self.assertEqual(self.send(start + dt.timedelta(minutes=31)), 0)
        self.assertEqual(self.send(start + dt.timedelta(minutes=31, seconds=31)), 1)
        self.assertIn("Fresh", mail.outbox[0].body)
        self.assertIn("Pack 0", mail.outbox[0].body)

    def test_edits_after_the_capped_mail_are_told(self):
        """An edited event already mailed takes in nothing more: what
        follows is new, unread and mailed again (decided 2026-11-28,
        verification round 3)"""
        start = timezone.now()
        sent = []
        for minute in range(76):
            at = start + dt.timedelta(minutes=minute)
            if minute % 5 == 0 and minute <= 60:
                with time_machine.travel(at, tick=False):
                    self.act(
                        lambda m=minute: ops.update_todo(
                            self.todo, actor=self.ada, title=f"Tent {m}"
                        )
                    )
            if minute == 32:
                with time_machine.travel(at, tick=False):
                    lantern.read(self.bob, item=self.todo)
                    self.assertEqual(lantern.unread_count(self.bob), 0)
            if minute == 36:
                with time_machine.travel(at, tick=False):
                    self.assertEqual(lantern.unread_count(self.bob), 1)
            if self.send(at):
                sent.append(minute)
        # The second waited at most 30 minutes from minute 35
        self.assertEqual(sent, [30, 65])
        self.assertIn("Tent 60", mail.outbox[1].body)
        self.assertEqual(Event.objects.filter(action=Action.EDITED).count(), 2)

    def test_read_and_changed_again_waits_anew(self):
        """Read in the lantern: what's new since waits from then"""
        start = timezone.now()
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="Tent"))
        lantern.read(self.bob, item=self.todo)
        with time_machine.travel(start + dt.timedelta(minutes=25), tick=False):
            self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="Tents"))
        self.assertEqual(self.send(start + dt.timedelta(minutes=31)), 0)
        self.assertEqual(self.send(start + dt.timedelta(minutes=36)), 1)

    def test_skipped_notifications_dont_split_edits(self):
        """Somebody unsubscribing marks their notification sent without a
        mail: the editor's next change still merges, and who resubscribed
        is told again (decided 2026-11-29 by the user, verification round
        5: the others got "changed it" twice)"""
        carl = person("Carl")
        self.project.memberships.create(user=carl)
        subscribe(carl, self.todo)
        start = timezone.now()
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="Tent"))
        with time_machine.travel(start + dt.timedelta(minutes=2), tick=False):
            unsubscribe(carl, self.todo)
            subscribe(carl, self.todo)
        with time_machine.travel(start + dt.timedelta(minutes=4), tick=False):
            self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="Tents"))
        self.assertEqual(Event.objects.filter(action=Action.EDITED).count(), 1)
        self.assertEqual(self.send(start + dt.timedelta(minutes=15)), 2)
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox), [self.bob.email, carl.email]
        )
        self.assertEqual(Notification.objects.filter(user=carl).count(), 1)

    def test_internal_items_not_mailed_to_clients(self):
        """Access is checked again when sending"""
        subscribe(self.cleo, self.todo)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual([m.to for m in mail.outbox], [[self.bob.email]])
        # Kept for when it's visible again, never mailed (decided 2026-11-28)
        self.assertFalse(
            Notification.objects.filter(user=self.cleo, sent_at=None).exists()
        )
        self.assertNotIn("Clients can see this", mail.outbox[0].body)

    def test_internal_event_not_mailed_to_clients_after_the_item_became_visible(self):
        """A comment written while the list was internal, notified after
        another request made it visible"""
        todo = ops.create_todo(
            todolist=self.internal, title="Raise the rate", creator=self.ada
        )
        subscribe(self.cleo, todo)
        with self.captureOnCommitCallbacks(execute=False) as pending:
            ops.add_comment(todo, author=self.ada, content="Secret")
        self.act(
            lambda: ops.set_visibility(self.internal, visible=True, actor=self.ada)
        )
        for callback in pending:
            callback()
        self.assertFalse(
            Notification.objects.filter(
                user=self.cleo, event__action=Action.COMMENTED
            ).exists()
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertFalse([
            m for m in mail.outbox if "Secret" in m.body and self.cleo.email in m.to
        ])

    def test_existing_notification_of_an_internal_event_not_mailed(self):
        """The second guard: a notification which exists anyway, mailed
        each or in a digest"""
        todo = ops.create_todo(
            todolist=self.internal, title="Raise the rate", creator=self.ada
        )
        subscribe(self.cleo, todo)
        self.act(lambda: ops.add_comment(todo, author=self.ada, content="Secret"))
        self.act(
            lambda: ops.set_visibility(self.internal, visible=True, actor=self.ada)
        )
        event = Event.objects.get(item=todo, action=Action.COMMENTED)
        self.assertFalse(event.is_client_visible)
        for delivery in (MailDelivery.EACH, MailDelivery.DIGEST):
            self.cleo.mail_delivery = delivery
            self.cleo.save()
            Notification.objects.create(user=self.cleo, event=event)
            # After the next digest, whatever the time of day
            tomorrow = timezone.localtime() + dt.timedelta(days=1)
            self.send(tomorrow.replace(hour=7, minute=11))
            self.assertFalse([
                m for m in mail.outbox if "Secret" in m.body and self.cleo.email in m.to
            ])
            self.assertFalse(
                Notification.objects.filter(user=self.cleo, event=event).exists()
            )

    def test_level_changed_before_sending(self):
        """Subscribed means told (specs/notifications.md, "Subscriptions"): a level
        changed since doesn't hold the mail back"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 1)

    def test_deactivated_before_sending(self):
        """Inactive people get nothing; their notifications are deleted"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        self.assertTrue(Notification.objects.filter(user=self.bob).exists())
        self.bob.is_active = False
        self.bob.save()
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 0)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.filter(user=self.bob).exists())

    def test_trashed_before_sending_and_restored(self):
        """Not mailed while the item is trashed, but kept (decided
        2026-11-28): restoring brings them back unread in the lantern, not
        mailed late. Restored after the hour: within it, an Undo, the
        restoring isn't told (decided 2026-12-16 by the user, verification
        round 33)"""
        self.act(
            lambda: ops.add_comment(
                self.todo, author=self.ada, content="Bring the pegs"
            )
        )
        self.act(lambda: ops.trash(self.todo, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 0)
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 0)
        later = timezone.now() + dt.timedelta(minutes=61)
        with time_machine.travel(later, tick=False):
            self.act(lambda: ops.restore(self.todo, actor=self.ada))
        self.assertEqual(
            sorted(
                n.event.action for n in lantern.notifications_for(self.bob, unread=True)
            ),
            [Action.COMMENTED, Action.RESTORED],
        )
        self.send(later + dt.timedelta(minutes=11))
        (message,) = mail.outbox
        self.assertIn("restored", message.body)
        self.assertNotIn("Bring the pegs", message.body)

    def test_invisible_for_now_in_no_digest(self):
        """Hidden from clients before the digest: in no digest, then or
        later; made visible again, unread in the lantern"""
        self.cleo.mail_delivery = MailDelivery.DIGEST
        self.cleo.save()
        subscribe(self.cleo, self.todo)
        self.act(
            lambda: ops.add_comment(self.todo, author=self.ada, content="Tent poles")
        )
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.cleo), 0)
        tomorrow = timezone.localtime() + dt.timedelta(days=1)
        self.send(tomorrow.replace(hour=7, minute=11))
        self.act(lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.cleo), 1)
        self.send(tomorrow.replace(hour=7, minute=11) + dt.timedelta(days=1))
        self.assertFalse([
            m for m in mail.outbox if self.cleo.email in m.to and "Tent poles" in m.body
        ])

    def test_failed_sending_retries(self):
        """The outbox has the mail (specs/mail-sending.md): the notifications
        are sent, the mail goes out with a later try"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            patch.object(
                mail.mailers.default.__class__, "send_messages", side_effect=OSError
            ),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.assertEqual(self.send(later), 1)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.filter(sent_at__isnull=True).exists())
        self.assertEqual(self.send(later), 0)
        with self.captureOnCommitCallbacks(execute=True):
            # Dated by the run that made it
            outbox.retry(now=later + dt.timedelta(minutes=2))
        self.assertEqual([m.to for m in mail.outbox], [[self.bob.email]])

    def test_failed_building_retries(self):
        """A mail which can't be built leaves its notifications unsent"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            patch.object(mails_module, "item_mail", side_effect=ValueError),
            self.assertLogs("biwak.activity.mails", "ERROR"),
        ):
            self.assertEqual(self.send(later), 0)
        self.assertFalse(OutgoingMail.objects.exists())
        self.assertTrue(Notification.objects.filter(sent_at__isnull=True).exists())
        self.assertEqual(self.send(later), 1)

    def test_in_the_outbox_with_the_notifications(self):
        """Queued in the transaction which marks the notifications sent:
        both or neither (no mail lost to a crash in between)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        with self.captureOnCommitCallbacks() as callbacks:
            send_mails(now=timezone.now() + dt.timedelta(minutes=11))
        (row,) = OutgoingMail.objects.all()
        self.assertEqual(row.kind, "notification")
        self.assertEqual(row.recipients, [self.bob.email])
        self.assertFalse(Notification.objects.filter(sent_at=None).exists())
        self.assertEqual(mail.outbox, [])
        for callback in callbacks:
            callback()
        self.assertEqual(len(mail.outbox), 1)
        row.refresh_from_db()
        self.assertIsNotNone(row.sent_at)
        self.assertIsNone(row.message)

    def test_digest(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        other = ops.create_todo(todolist=self.internal, title="Pack", creator=self.ada)
        subscribe(self.bob, other)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.act(lambda: ops.add_comment(other, author=self.ada, content="Two"))
        evening = dt.datetime(2026, 11, 19, 22, 0, tzinfo=ZURICH)
        Notification.objects.update(created_at=evening)
        # Not before 07:00, not with each change
        self.assertEqual(self.send(dt.datetime(2026, 11, 20, 6, 59, tzinfo=ZURICH)), 0)
        # Today's wait for tomorrow
        self.act(lambda: ops.add_comment(other, author=self.ada, content="Today"))
        Notification.objects.filter(created_at__gt=evening).update(
            created_at=dt.datetime(2026, 11, 20, 6, 30, tzinfo=ZURICH)
        )
        self.assertEqual(self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH)), 1)
        message = mail.outbox[0]
        self.assertEqual(message.subject, "[Biwak] What happened on 19 November 2026")
        self.assertEqual(message.from_email, "Biwak <biwak@example.org>")
        self.assertIn("## Website", message.body)
        # One line per item, today's comment tomorrow
        url = read_url(
            f"https://biwak.example.org{self.todo.get_absolute_url()}",
            Notification.objects.get(user=self.bob, event__item=self.todo),
        )
        self.assertIn(
            "- Order the tent [Visible to clients]\n  1 comment by Ada Example.\n"
            f"  {url}\n",
            message.body,
        )
        self.assertIn("- Pack\n  1 comment by Ada Example.\n", message.body)
        self.assertNotIn("One", message.body)
        self.assertNotIn("List-Unsubscribe-Post", message.extra_headers)
        self.assertEqual(
            message.extra_headers["List-Unsubscribe"],
            "<https://biwak.example.org/accounts/settings/>",
        )
        self.assertEqual(message.extra_headers["Auto-Submitted"], "auto-generated")
        self.assertEqual(Notification.objects.filter(sent_at=None).count(), 1)
        self.assertEqual(self.send(dt.datetime(2026, 11, 20, 7, 1, tzinfo=ZURICH)), 0)

    def test_digest_of_several_days(self):
        """After a downtime, or switching to digests: the subject names the
        days it covers"""
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 17, 22, 0, tzinfo=ZURICH)
        )
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Two"))
        Notification.objects.filter(
            sent_at=None, created_at__gt=dt.datetime(2026, 11, 18, tzinfo=ZURICH)
        ).update(created_at=dt.datetime(2026, 11, 19, 9, 0, tzinfo=ZURICH))
        self.assertEqual(self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH)), 1)
        message = mail.outbox[0]
        self.assertEqual(
            message.subject,
            "[Biwak] What happened from 17 November 2026 to 19 November 2026",
        )
        self.assertIn(
            "What happened from 17 November 2026 to 19 November 2026", message.body
        )

    def test_sent_after_the_commit(self):
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        with self.captureOnCommitCallbacks() as callbacks:
            send_mails(now=timezone.now() + dt.timedelta(minutes=11))
            self.assertEqual(mail.outbox, [])
        # Not the project locks' marks (biwak/projects/locks.py)
        callbacks = locks.without_marks(callbacks)
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        self.assertEqual(len(mail.outbox), 1)

    def test_checklists_in_both_parts(self):
        self.act(
            lambda: ops.add_comment(
                self.todo, author=self.ada, content="- [x] Poles\n- [ ] Pegs"
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        message = next(m for m in mail.outbox if m.to == [self.bob.email])
        self.assertIn("- \u2611 Poles", message.body)
        self.assertIn("- \u2610 Pegs", message.body)
        html = message.alternatives[0].content
        self.assertIn("\u2611", html)
        self.assertNotIn("<input", html)

    def test_link_to_the_item_at_the_top_and_below(self):
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Done?"))
        self.send(timezone.now() + dt.timedelta(minutes=11))
        message = next(m for m in mail.outbox if m.to == [self.bob.email])
        # Following it reads the item (reading.py, decided 2026-12-11 by
        # the user)
        url = read_url(
            f"https://biwak.example.org{self.todo.get_absolute_url()}",
            Notification.objects.get(user=self.bob),
        )
        self.assertTrue(
            message.body.startswith(
                f"Clients can see this.\n\nOpen this to-do: {url}\n"
            )
        )
        self.assertEqual(message.body.count(url), 2)
        self.assertEqual(message.body.count(f"Open this to-do: {url}"), 2)
        html = message.alternatives[0].content
        # The top link, the title and the button
        self.assertEqual(html.count(f'href="{url}"'), 3)
        self.assertEqual(html.count("Open this to-do"), 2)

    def test_references_to_other_items_attachments(self):
        """Their names stay out of mails (specs/files.md); written by
        somebody who doesn't see them (who sees them gets rows of the
        item's own, decided 2026-11-29 by the user, verification round 5)"""
        secret = ops.create_todo(todolist=self.internal, title="Pay", creator=self.ada)
        salaries = attachments.upload(
            project=self.project,
            file=ContentFile(b"%PDF-", name="Salaries 2027.pdf"),
            uploaded_by=self.ada,
        )
        ops.update_todo(secret, actor=self.ada, notes=salaries.markdown)
        self.act(
            lambda: ops.add_comment(
                self.todo,
                author=self.cleo,
                content=f"See [the table](attachment:{salaries.key})",
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        ada = next(m for m in mail.outbox if m.to == [self.ada.email])
        for text in [ada.body, ada.alternatives[0].content]:
            self.assertIn("See attachment", text)
            self.assertNotIn("Salaries", text)
            self.assertNotIn(salaries.key, text)

    def test_attachments(self):
        """Attachments are links with BASE_URL"""
        attachment = attachments.upload(
            project=self.project,
            file=ContentFile(b"%PDF-", name="plan.pdf"),
            uploaded_by=self.ada,
        )
        self.act(
            lambda: ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"The [plan](attachment:{attachment.key})",
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        bob = next(m for m in mail.outbox if m.to == [self.bob.email])
        url = f"https://biwak.example.org{attachment.get_absolute_url()}"
        self.assertIn(f"The [plan]({url})", bob.body)
        self.assertIn(f'href="{url}"', bob.alternatives[0].content)

    def test_attachments_in_code_show_as_written(self):
        """Not a reference (decided 2026-12-04 by the user), as on pages"""
        attachment = attachments.upload(
            project=self.project,
            file=ContentFile(b"%PDF-", name="plan.pdf"),
            uploaded_by=self.ada,
        )
        ops.update_todo(self.todo, actor=self.ada, notes=attachment.markdown)
        self.act(
            lambda: ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"Write `attachment:{attachment.key}`",
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        bob = next(m for m in mail.outbox if m.to == [self.bob.email])
        self.assertIn(f"Write `attachment:{attachment.key}`", bob.body)

    def test_moving_tells_only_of_columns(self):
        """Moving into another list notifies nobody (decided 2026-11-22,
        specs/handover.md): the feed and the history say it; into another
        group of its list it does (decided 2026-11-26)"""
        subscribe(self.cleo, self.todo)
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        group = ops.create_group(todolist=plans.todolist, title="Done")
        self.act(lambda: ops.move_todo(self.todo, todolist=plans, actor=self.ada))
        self.assertFalse(Notification.objects.exists())
        self.act(
            lambda: ops.move_todo(
                self.todo, todolist=plans, group=group, actor=self.ada
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox),
            sorted([self.bob.email, self.cleo.email]),
        )
        self.assertIn("Ada Example moved it to Done.", mail.outbox[0].body)

    def test_describing_a_move(self):
        """Notifications of moves from before: clients don't learn where it
        moved (the name may be internal), the list checked now"""
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )

        def moved(**data):
            return Event(
                actor=self.ada,
                action=Action.MOVED,
                project=self.project,
                item=self.todo,
                data=data,
            )

        describe = mails_module.describe
        internal = moved(to="Internal plans")
        self.assertEqual(
            describe(internal, self.bob), "Ada Example moved it to Internal plans."
        )
        self.assertEqual(
            describe(moved(to="Internal plans"), self.cleo), "Ada Example moved it."
        )
        visible = moved(to="Plans", to_id=plans.pk)
        self.assertEqual(describe(visible, self.cleo), "Ada Example moved it to Plans.")
        ops.set_visibility(plans, visible=False, actor=self.ada)
        hidden = moved(to="Plans", to_id=plans.pk)
        self.assertEqual(describe(hidden, self.cleo), "Ada Example moved it.")
        self.assertEqual(
            describe(moved(group=""), self.bob),
            "Ada Example moved it out of its group.",
        )

    def test_mentions_in_the_lists_title(self):
        ops.update_list(
            self.shared, actor=self.ada, title=f"For {mentions.syntax(self.bob)}"
        )
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        self.send(timezone.now() + dt.timedelta(minutes=11))
        message = mail.outbox[0]
        self.assertIn("List: For @Bob", message.body)
        self.assertIn("For @Bob", message.alternatives[0].content)
        self.assertNotIn("person:", message.body + message.alternatives[0].content)

    def test_command(self):
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        Notification.objects.update(
            created_at=timezone.now() - dt.timedelta(minutes=11)
        )
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        self.assertEqual(len(mail.outbox), 1)

    def test_one_failing_mail_stops_nobody_else(self):
        """Logged, its notifications stay unsent for the next run"""
        carl = person("Carl")
        other = ops.create_todo(todolist=self.shared, title="Pack", creator=self.ada)
        subscribe(carl, other)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.act(lambda: ops.add_comment(other, author=self.ada, content="Two"))
        real = mails_module.item_mail

        def failing(user, item, notifications):
            if user == self.bob:
                raise RuntimeError("Broken")
            return real(user, item, notifications)

        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            patch.object(mails_module, "item_mail", failing),
            self.assertLogs("biwak.activity.mails", "ERROR"),
        ):
            self.assertEqual(self.send(later), 1)
        self.assertEqual([m.to for m in mail.outbox], [[carl.email]])
        self.assertTrue(
            Notification.objects.filter(user=self.bob, sent_at=None).exists()
        )
        self.assertEqual(self.send(later), 1)
        self.assertEqual(mail.outbox[1].to, [self.bob.email])

    def test_command_runs_check_ins_when_mails_fail(self):
        with (
            patch(
                "biwak.activity.management.commands.send_mails.send_mails",
                side_effect=RuntimeError,
            ),
            patch("biwak.checkins.operations.run") as run,
            self.assertLogs("biwak.activity.management.commands.send_mails", "ERROR"),
        ):
            call_command("send_mails", verbosity=0)
        run.assert_called_once()

    def test_unsubscribe(self):
        url = f"/unsubscribe/{unsubscribe_token(self.bob, self.todo)}/"
        # Asking only, without logging in
        response = self.client.get(url)
        self.assertContains(response, "Order the tent")
        self.assertTrue(Subscription.objects.filter(user=self.bob).exists())
        # One click (RFC 8058), no CSRF token
        client = self.client_class(enforce_csrf_checks=True)
        response = client.post(url, {"List-Unsubscribe": "One-Click"})
        self.assertContains(response, "Unsubscribed")
        self.assertFalse(
            Subscription.objects.filter(user=self.bob, item=self.todo).exists()
        )
        # Tampered tokens don't work
        self.assertEqual(self.client.post(url.replace(":", ":x", 1)).status_code, 404)
        # Who can't see the item any more doesn't learn its title
        secret = ops.create_todo(
            todolist=self.internal, title="Secret plan", creator=self.ada
        )
        url = f"/unsubscribe/{unsubscribe_token(self.cleo, secret)}/"
        self.assertNotContains(self.client.get(url), "Secret plan")

    def test_what_waits_isnt_mailed_after_unsubscribing(self):
        """Unsubscribed while a mail waits: not mailed or pushed, still in
        the lantern (decided 2026-11-29 by the user, verification round
        4); a mention of them still is"""
        from biwak.activity import push
        from biwak.activity.operations import unsubscribe
        from biwak.activity.test_push import subscribe_device

        subscribe_device(self.bob)
        other = ops.create_todo(todolist=self.shared, title="Pack", creator=self.ada)
        subscribe(self.bob, other)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.act(
            lambda: ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"Two, {mentions.syntax(self.bob)}",
            )
        )
        self.act(lambda: ops.add_comment(other, author=self.ada, content="Three"))
        self.act(
            lambda: ops.add_comment(
                other, author=self.ada, content=f"Four, {mentions.syntax(self.bob)}"
            )
        )
        unsubscribe(self.bob, other)
        self.assertEqual(lantern.unread_count(self.bob), 2)
        self.assertEqual(
            {n.event.item for n in push.pending().filter(user=self.bob)},
            {self.todo, other},
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        bodies = [m.body for m in mail.outbox if m.to == [self.bob.email]]
        self.assertEqual(len(bodies), 2)
        self.assertIn("One", bodies[0] + bodies[1])
        self.assertNotIn("Three", bodies[0] + bodies[1])
        self.assertIn("Four", bodies[0] + bodies[1])
        self.assertEqual(lantern.unread_count(self.bob), 2)

    def test_unsubscribe_link_of_new_items(self):
        """Watching the list (subscribed on "everything"): subscribed to the
        new to-do too, the link unsubscribes from the to-do, like from a
        post in a folder one follows; the list stays"""
        subscribe(self.bob, self.shared)
        self.act(
            lambda: ops.create_todo(todolist=self.shared, title="New", creator=self.ada)
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        message = mail.outbox[0]
        self.assertIn("Ada Example added it.", message.body)
        url = message.extra_headers["List-Unsubscribe"].strip("<>")
        self.client.post(url.removeprefix("https://biwak.example.org"))
        new = Item.objects.get(title="New")
        self.assertFalse(Subscription.objects.filter(user=self.bob, item=new).exists())
        self.assertTrue(
            Subscription.objects.filter(user=self.bob, item=self.shared).exists()
        )

    def test_unsubscribe_link_of_a_column_move(self):
        """Told about a move between its list's groups as the list's
        watcher, not subscribed to the to-do: the link unsubscribes from
        the to-do only (decided 2026-11-28), the list stays"""
        doing = ops.create_group(todolist=self.shared.todolist, title="Doing")
        subscribe(self.cleo, self.shared)
        self.assertFalse(
            Subscription.objects.filter(user=self.cleo, item=self.todo).exists()
        )
        self.act(
            lambda: ops.move_todo(
                self.todo, todolist=self.shared, group=doing, actor=self.ada
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        (message,) = [m for m in mail.outbox if m.to == [self.cleo.email]]
        url = message.extra_headers["List-Unsubscribe"].strip("<>")
        self.client.post(url.removeprefix("https://biwak.example.org"))
        self.assertTrue(
            Subscription.objects.filter(user=self.cleo, item=self.shared).exists()
        )
        mail.outbox.clear()
        self.act(lambda: ops.move_todo(self.todo, todolist=self.shared, actor=self.ada))
        self.send(timezone.now() + dt.timedelta(minutes=22))
        self.assertEqual([m for m in mail.outbox if m.to == [self.cleo.email]], [])


class BackAndForthTest(MailsBase):
    """Completing and reopening back and forth (decided 2026-11-21): what
    cancels out among the unsent notifications isn't mailed; once the
    completion went out, the reopening does too"""

    def test_what_cancels_out_isnt_mailed(self):
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        mail.outbox.clear()
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 0)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.filter(user=self.bob).exists())

    def test_a_completion_skipped_without_a_mail_cancels_out_too(self):
        """Marked sent without a mail (``skipped``), unread in the lantern:
        its reopening cancels out in mails as in the lantern (found
        2026-11-29, verification: the reopening was mailed alone)"""
        self.bob.mail_undeliverable_at = timezone.now()
        self.bob.save()
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        # Mail to them works again (the admin): what waited is skipped
        self.bob.mail_undeliverable_at = None
        self.bob.save()
        self.assertTrue(Notification.objects.get(user=self.bob).skipped)
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.assertEqual(lantern.menu(self.bob)[1], [])
        mail.outbox.clear()
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 0)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(lantern.menu(self.bob)[1], [])

    def test_the_net_change_is_mailed_once(self):
        for run in [ops.complete, ops.reopen, ops.complete]:
            self.act(lambda run=run: run(self.todo, actor=self.ada))
        mail.outbox.clear()
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 1)
        (message,) = mail.outbox
        self.assertEqual(message.body.count("completed"), 1)
        self.assertNotIn("reopened", message.body)

    def test_a_mailed_completion_is_followed_by_the_reopening(self):
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        mail.outbox.clear()
        now = timezone.now()
        self.assertEqual(self.send(now + dt.timedelta(minutes=11)), 1)
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.assertEqual(self.send(now + dt.timedelta(minutes=22)), 1)
        self.assertIn("completed", mail.outbox[0].body)
        self.assertIn("reopened", mail.outbox[1].body)

    def test_a_digest_tells_the_net_change_over_midnight(self):
        # Completed in the evening, reopened before the digest at 07:00:
        # nothing to tell, today or tomorrow
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 19, 23, 0, tzinfo=ZURICH)
        )
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        Notification.objects.filter(event__action=Action.REOPENED).update(
            created_at=dt.datetime(2026, 11, 20, 6, 0, tzinfo=ZURICH)
        )
        mail.outbox.clear()
        self.assertEqual(self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH)), 0)
        self.assertEqual(self.send(dt.datetime(2026, 11, 21, 7, 0, tzinfo=ZURICH)), 0)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.filter(user=self.bob).exists())

    def test_a_digest_tells_a_visibility_switched_back_over_midnight(self):
        """Switched at 23:50 and back at 00:10: in neither day's digest
        (found 2026-12-14, verification round 32: ``done_neighbours()``
        read only completing and reopening)"""
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        subscribe(self.bob, self.internal)
        self.act(
            lambda: ops.set_visibility(self.internal, visible=True, actor=self.ada)
        )
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 19, 23, 50, tzinfo=ZURICH)
        )
        self.act(
            lambda: ops.set_visibility(self.internal, visible=False, actor=self.ada)
        )
        Notification.objects.filter(event__data__visible=False).update(
            created_at=dt.datetime(2026, 11, 20, 0, 10, tzinfo=ZURICH)
        )
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 2)
        mail.outbox.clear()
        self.assertEqual(self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH)), 0)
        self.assertEqual(self.send(dt.datetime(2026, 11, 21, 7, 0, tzinfo=ZURICH)), 0)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(Notification.objects.filter(user=self.bob).exists())

    def test_digests_too(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Oops"))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        mail.outbox.clear()
        tomorrow = timezone.localtime() + dt.timedelta(days=1)
        self.assertEqual(self.send(tomorrow.replace(hour=8)), 1)
        (message,) = mail.outbox
        self.assertIn("1 comment by Ada Example.", message.body)
        self.assertNotIn("completed", message.body)
        self.assertNotIn("reopened", message.body)


class CreatedAndAssignedTest(MailsBase):
    """A to-do and the assignments its creator made with it are the
    lantern's one line in mails and digests too (decided 2026-12-13 by the
    user, verification round 27)"""

    def create(self, **kwargs):
        subscribe(self.bob, self.shared)
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared, title="New", creator=self.ada, **kwargs
            )
        )
        mail.outbox.clear()
        return Item.objects.get(title="New")

    def body(self):
        self.send(timezone.now() + dt.timedelta(minutes=11))
        (message,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        mail.outbox.clear()
        return message.body

    def test_a_mail_per_change(self):
        dan = person("Dan")
        todo = self.create(assignees=[self.bob])
        self.act(lambda: ops.assign(todo, [dan], actor=self.ada))
        body = self.body()
        self.assertIn("Ada Example added it and assigned you, Dan Example.", body)
        self.assertNotIn("Ada Example added it.", body)
        self.assertNotIn("Ada Example assigned", body)

    def test_mentioned(self):
        dan = person("Dan")
        self.create(notes=f"Ask {mentions.syntax(self.bob)}", assignees=[dan])
        self.assertIn(
            "Ada Example added it and assigned Dan Example (and mentioned you).",
            self.body(),
        )

    def test_the_digest(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.create(assignees=[self.ada])
        self.send(timezone.localtime() + dt.timedelta(days=1, hours=1))
        (message,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertIn("  Ada Example added it and took it on.\n", message.body)
        self.assertNotIn("Ada Example added it. ", message.body)

    def test_at_the_creations_place(self):
        """The one line sits where the to-do was added, in a mail per change
        and in the digest (decided 2026-12-13 by the user, verification
        round 28)"""
        dan = person("Dan")
        todo = self.create(assignees=[self.bob])
        self.act(lambda: ops.update_todo(todo, actor=self.ada, title="Newer"))
        self.act(lambda: ops.assign(todo, [dan], actor=self.ada))
        body = self.body()
        self.assertLess(
            body.index("Ada Example added it and assigned you, Dan Example."),
            body.index("Ada Example changed it."),
        )
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        other = self.create(assignees=[self.bob])
        self.act(lambda: ops.update_todo(other, actor=self.ada, title="Other"))
        self.act(lambda: ops.assign(other, [dan], actor=self.ada))
        self.send(timezone.localtime() + dt.timedelta(days=1, hours=1))
        (message,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertIn(
            "Ada Example added it and assigned you, Dan Example. Ada Example"
            " changed it.",
            " ".join(message.body.split()),
        )

    def test_taken_off_again(self):
        """Those taken off again within the minute aren't named (decided
        2026-12-13 by the user, verification round 28)"""
        dan = person("Dan")
        todo = self.create(assignees=[self.bob, dan])
        self.act(lambda: ops.unassign(todo, [dan], actor=self.ada))
        body = self.body()
        self.assertIn("Ada Example added it and assigned you.", body)
        self.assertNotIn("Dan", body)

    def test_nobody_left(self):
        dan = person("Dan")
        todo = self.create(notes=f"Ask {mentions.syntax(self.bob)}", assignees=[dan])
        self.act(lambda: ops.unassign(todo, [dan], actor=self.ada))
        body = self.body()
        self.assertIn("Ada Example added it (and mentioned you).", body)
        self.assertNotIn("assigned", body)

    def test_taken_off_again_and_mentioned(self):
        """Told only by the assignment taken back within the minute: the
        mention is mailed, the assignment isn't (decided 2026-12-13 by the
        user, verification round 29)"""
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        todo = Item.objects.get(title="New")
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        body = self.body()
        self.assertIn("Ada Example added it (and mentioned you).", body)
        self.assertNotIn("assigned", body)

    def test_taken_off_again_not_mentioned(self):
        """Told only by the assignment taken back within the minute: no mail
        (decided 2026-12-13 by the user, verification round 29)"""
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        todo = Item.objects.get(title="New")
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual([m for m in mail.outbox if m.to == [self.bob.email]], [])

    def test_in_the_assignees_order(self):
        """Named in the order they were assigned, not by the people's IDs"""
        dan = person("Dan")
        self.create(assignees=[dan, self.bob])
        self.assertIn(
            "Ada Example added it and assigned Dan Example, you.", self.body()
        )
