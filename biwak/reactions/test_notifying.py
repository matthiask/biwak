import datetime as dt

from django.core import mail
from django.db.models import Q
from django.test import TestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import MailDelivery, NotificationLevel
from biwak.activity.mails import send_mails
from biwak.activity.models import Notification
from biwak.activity.operations import set_level_override, subscribe
from biwak.items import operations as ops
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
