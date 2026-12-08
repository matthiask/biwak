"""What the list's ``added_todos`` event tells of the to-dos added from
text once they change: removed mentions, to-dos moved away or trashed
before the mail (specs/notifications.md, specs/todos-from-text.md)"""

import datetime as dt

import time_machine
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from biwak.activity.mails import send_mails
from biwak.activity.mentions import syntax
from biwak.activity.models import Action, Event, Notification
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_from_text import Fixture
from biwak.outbox import sending as outbox
from biwak.outbox.test_sending import failing


class AddedTodosBase(Fixture):
    def add(self, text):
        Event.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_from_text(self.list, text, actor=self.ada)
        return Event.objects.get(action=Action.ADDED_TODOS)

    def todo(self, title):
        return Item.objects.get(title=title)


@override_settings(BASE_URL="https://biwak.example.org")
class ForgettingTest(AddedTodosBase, TestCase):
    def test_removed_after_a_move(self):
        """Found by its event's ``mentioning``, not its list now (found
        2026-12-08, verification round 20)"""
        event = self.add(f"- Call {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        call.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(call, actor=self.ada, title="Call nobody")
        self.assertFalse(
            Notification.objects.filter(event=event, user=self.bob).exists()
        )

    def test_the_retry_given_up_keeps_the_lists_own_mention(self):
        """The mention removed from a to-do while the mail waited, the mail
        given up: what's forgotten is the adding's mention, not the one of
        the list's description (a risk of verification round 20)"""
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_list(
                self.list, actor=self.ada, description=f"Ask {syntax(self.bob)}"
            )
        edit = Event.objects.get(item=self.list, action=Action.EDITED)
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_from_text(self.list, f"- Call {syntax(self.bob)}\n", actor=self.ada)
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=later)
        mail.outbox.clear()
        call = self.todo(f"Call {syntax(self.bob)}")
        with (
            time_machine.travel(later + dt.timedelta(minutes=1), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.update_todo(call, actor=self.ada, title="Call nobody")
        with (
            self.assertLogs("biwak.outbox.sending", "ERROR"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            outbox.retry(now=later + dt.timedelta(hours=25))
        self.assertTrue(Notification.objects.filter(event=edit, user=self.bob).exists())
        edit.refresh_from_db()
        self.assertEqual(edit.data["mentioned"], [self.bob.pk])
