import datetime as dt
import importlib

from django.apps import apps
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.test import TestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import MailDelivery, NotificationLevel
from biwak.activity.mails import send_mails
from biwak.activity.models import Notification
from biwak.activity.operations import set_level_override, subscribe
from biwak.items import operations as ops
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind, OutgoingMail
from biwak.projects import operations as project_ops
from biwak.reactions import operations
from biwak.test_utils import person, project


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class NotifyingTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.carl = person("Carl")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.carl, self.cleo])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Order the tent", creator=self.ada
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        # Bob follows along: reactions never reach subscribers
        subscribe(self.bob, self.todo)
        subscribe(self.bob, self.secret)
        Notification.objects.all().delete()

    def react(self, user, content, **target):
        with self.captureOnCommitCallbacks(execute=True):
            operations.toggle_reaction(user, content, **target)

    def send(self, minutes=11):
        with self.captureOnCommitCallbacks(execute=True):
            return send_mails(now=timezone.now() + dt.timedelta(minutes=minutes))

    def told(self):
        return {n.user for n in Notification.objects.select_related("user")}

    def test_only_the_author(self):
        self.react(self.bob, "👍", item=self.todo)
        self.assertEqual(self.told(), {self.ada})

    def test_comment_author(self):
        comment = ops.add_comment(self.todo, author=self.carl, content="Hi")
        Notification.objects.all().delete()
        self.react(self.bob, "👍", comment=comment)
        self.assertEqual(self.told(), {self.carl})

    def test_nobody_for_yourself(self):
        self.react(self.ada, "👍", item=self.todo)
        self.assertEqual(self.told(), set())

    def test_levels(self):
        self.ada.notification_level = NotificationLevel.CONCERNS_ME
        self.ada.save()
        self.react(self.bob, "👍", item=self.todo)
        self.assertEqual(self.told(), {self.ada})
        # Also with an override for the list (decided 2026-11-22: reactions
        # tell on every level)
        Notification.objects.all().delete()
        set_level_override(self.ada, NotificationLevel.CONCERNS_ME, item=self.shared)
        self.react(self.bob, "🔥", item=self.todo)
        self.assertEqual(self.told(), {self.ada})

    def test_client_author_not_told_about_hidden_item(self):
        todo = ops.create_todo(todolist=self.shared, title="Theirs", creator=self.cleo)
        Notification.objects.all().delete()
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.react(self.bob, "👍", item=todo)
        self.assertEqual(self.told(), set())

    def test_lantern_only(self):
        """Reactions aren't mailed or pushed, they're in the lantern only
        (decided 2026-12-03 by the user, verification round 14)"""
        comment = ops.add_comment(self.todo, author=self.ada, content="Mine")
        Notification.objects.all().delete()
        self.react(self.bob, "👍", item=self.todo)
        self.react(self.carl, "💯", comment=comment)
        # Marked sent and pushed without a mail: nothing waits for them
        self.assertQuerySetEqual(
            Notification.objects.values_list(
                "user", "skipped", "read_at", Q(sent_at__isnull=False)
            ),
            [(self.ada.pk, True, None, True), (self.ada.pk, True, None, True)],
        )
        self.assertFalse(
            Notification.objects.filter(
                Q(sent_at=None) | Q(pushed_at=None) | Q(mail__isnull=False)
            ).exists()
        )
        self.assertEqual(self.send(), 0)
        self.assertEqual(mail.outbox, [])
        self.client.force_login(self.ada)
        response = self.client.get("/lantern/")
        self.assertContains(response, "reacted 👍")
        self.assertContains(response, "reacted 💯")

    def test_not_in_the_mail_about_a_comment(self):
        self.react(self.bob, "👍", item=self.todo)
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_comment(self.todo, author=self.carl, content="Ordered")
        self.send()
        (body,) = [m.body for m in mail.outbox if m.to == [self.ada.email]]
        self.assertIn("Ordered", body)
        self.assertNotIn("👍", body)
        self.assertNotIn("Reactions", body)

    def test_not_in_the_digest(self):
        self.ada.mail_delivery = MailDelivery.DIGEST
        self.ada.save()
        self.react(self.bob, "👍", item=self.todo)
        self.react(self.carl, "Thanks!", item=self.todo)
        # 07:30 two days later: digests go out after 07:00, whatever the
        # time the test runs at
        local = timezone.localtime()
        at = local.replace(hour=7, minute=30, second=0, microsecond=0)
        at += dt.timedelta(days=2)
        self.assertEqual(self.send(minutes=(at - local).total_seconds() / 60), 0)
        self.assertEqual(mail.outbox, [])

    def test_client_isnt_mailed_about_internal(self):
        """A client who created something that became internal is told
        nothing"""
        todo = ops.create_todo(todolist=self.shared, title="Theirs", creator=self.cleo)
        Notification.objects.all().delete()
        self.react(self.bob, "👍", item=todo)
        self.assertEqual(self.told(), {self.cleo})
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.assertEqual(self.send(), 0)
        self.assertEqual(mail.outbox, [])


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class BuiltBeforeTest(TestCase):
    """Mails built with reactions before they stopped being mailed, waiting
    for a retry, are built again without them (``activity`` migration
    0034): a reaction to a comment deleted since leaves no trace, a retry
    sent the deleted text (found 2026-12-03, verification round 14)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada, self.bob])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Order the tent", creator=self.ada
        )
        self.comment = ops.add_comment(
            self.todo, author=self.ada, content="The secret plan"
        )
        Notification.objects.all().delete()

    def old_mail(self, *notifications):
        """A mail as ``send_mails`` built it, its first attempt failed"""
        message = EmailMultiAlternatives(
            "[Project] Order the tent",
            "Reactions to your comment:\nBob Example: 👍\nThe secret plan",
            "biwak@example.org",
            [self.ada.email],
        )
        with self.captureOnCommitCallbacks(execute=False):
            row = outbox.send(message, MailKind.NOTIFICATION, item=self.todo)
        OutgoingMail.objects.filter(pk=row.pk).update(
            attempts=1, last_error="SMTPException: down"
        )
        Notification.objects.filter(pk__in=[n.pk for n in notifications]).update(
            sent_at=row.created_at, skipped=False, pushed_at=None, mail=row
        )
        return row

    def migrate(self):
        module = importlib.import_module(
            "biwak.activity.migrations.0034_reactions_lantern_only"
        )
        module.lantern_only(apps, None)

    def test_reactions_to_a_comment_deleted_since(self):
        with self.captureOnCommitCallbacks(execute=True):
            operations.add_reaction(self.bob, "👍", comment=self.comment)
        row = self.old_mail(Notification.objects.get())
        ops.delete_comment(self.comment, actor=self.ada)
        self.assertFalse(Notification.objects.exists())
        self.migrate()
        later = timezone.now() + dt.timedelta(minutes=11)
        self.assertEqual(outbox.retry(now=later), {})
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(send_mails(now=later), 0)
        self.assertEqual(mail.outbox, [])
        row.refresh_from_db()
        self.assertIsNotNone(row.given_up_at)
        self.assertTrue(row.last_error.startswith("Not sent: reactions aren't"))

    def test_the_rest_built_again(self):
        with self.captureOnCommitCallbacks(execute=True):
            operations.add_reaction(self.bob, "👍", item=self.todo)
            ops.add_comment(self.todo, author=self.bob, content="Ordered")
        reacted, commented = Notification.objects.order_by("pk")
        self.old_mail(reacted, commented)
        # Waiting to be mailed when the change came
        Notification.objects.filter(pk=reacted.pk).update(sent_at=None, mail=None)
        self.migrate()
        self.assertQuerySetEqual(
            Notification.objects.order_by("pk").values_list(
                "skipped", Q(sent_at__isnull=True)
            ),
            [(True, False), (False, True)],
        )
        later = timezone.now() + dt.timedelta(minutes=11)
        self.assertEqual(outbox.retry(now=later), {})
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(send_mails(now=later), 1)
        (message,) = mail.outbox
        self.assertIn("Ordered", message.body)
        self.assertNotIn("👍", message.body)

    def test_added_you_untouched(self):
        with self.captureOnCommitCallbacks(execute=False):
            project_ops.add_member(project("Garden"), self.bob, actor=self.ada)
        self.migrate()
        self.assertIsNone(OutgoingMail.objects.get().given_up_at)

    def test_unlinked_mail_goes_as_it_is(self):
        """A mail ``activity`` migration 0032 left without its notifications
        (two mails to one person in one run) has none to put back: given
        up, they'd stay marked sent, never mailed (found 2026-12-04,
        verification round 15). Its retry goes as it is."""
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_comment(self.todo, author=self.bob, content="Ordered")
        row = self.old_mail()
        Notification.objects.update(sent_at=row.created_at, mail=None)
        self.migrate()
        row.refresh_from_db()
        self.assertIsNone(row.given_up_at)
        self.assertIsNotNone(row.next_attempt_at)
        self.assertEqual(row.last_error, "SMTPException: down")
