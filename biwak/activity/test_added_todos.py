"""What the list's ``added_todos`` event tells of the to-dos added from
text once they change: removed mentions, to-dos moved away or trashed
before the mail (specs/notifications.md, specs/todos-from-text.md)"""

import datetime as dt

import time_machine
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import APIToken
from biwak.activity import lantern
from biwak.activity.mails import send_mails
from biwak.activity.mentions import syntax
from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import subscribe
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_from_text import Fixture
from biwak.outbox import sending as outbox
from biwak.outbox.test_sending import failing
from biwak.test_utils import project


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


@override_settings(BASE_URL="https://biwak.example.org")
class MovedAwayTest(AddedTodosBase, TestCase):
    """A to-do added from text and trashed or moved away before the mail
    drops its mentions, as removing them does (decided 2026-12-08 by the
    user, verification round 20: a client was still told of a to-do moved
    into an internal list)"""

    def mailed(self):
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(hours=1))
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        return sorted(m.to[0] for m in mail.outbox)

    def test_moved_into_an_internal_list(self):
        self.add(f"- Call {syntax(self.cleo)}\n- Other\n")
        call = self.todo(f"Call {syntax(self.cleo)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [])
        self.assertFalse(Notification.objects.filter(user=self.cleo).exists())

    def test_a_form_created_to_do_moved(self):
        """The control: a to-do created by the form tells nobody after
        moving into an internal list"""
        Event.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            call = ops.create_todo(
                todolist=self.list,
                title=f"Call {syntax(self.cleo)}",
                creator=self.ada,
            )
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [])

    def test_moved_to_another_project(self):
        other = project("Other", members=[self.ada, self.bob])
        target = ops.create_list(project=other, title="Elsewhere", creator=self.ada)
        self.add(f"- Call {syntax(self.cleo)}\n- Ask {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.cleo)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos_to([call], todolist=target, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])

    def test_trashed(self):
        """Staff too: not told as mentioned"""
        self.add(f"- Call {syntax(self.bob)}\n- Other\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(call, actor=self.ada)
        self.assertEqual(self.mailed(), [])
        event = Event.objects.get(action=Action.ADDED_TODOS)
        self.assertNotIn("mentioned", event.data)

    def test_trashed_a_watcher_is_still_told_of_the_adding(self):
        subscribe(self.bob, self.list)
        self.add(f"- Call {syntax(self.bob)}\n- Other\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(call, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])
        self.assertNotIn("You were mentioned", mail.outbox[0].body)

    def test_another_to_do_still_mentions_them(self):
        self.add(f"- Call {syntax(self.bob)}\n- Ask {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])

    def test_both_moved_away(self):
        self.add(f"- Call {syntax(self.bob)}\n- Ask {syntax(self.bob)}\n- Other\n")
        todos = [
            self.todo(f"Call {syntax(self.bob)}"),
            self.todo(f"Ask {syntax(self.bob)}"),
        ]
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos(todos, todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [])


@override_settings(BASE_URL="https://biwak.example.org")
class CountTest(AddedTodosBase, TestCase):
    """ "Ada added N to-dos." counts what the reader sees now, not the
    adding (decided 2026-12-08 by the user, verification round 20)"""

    def setUp(self):
        super().setUp()
        subscribe(self.bob, self.list)

    def mailed(self):
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(hours=1))
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        return {m.to[0]: m.body for m in mail.outbox}

    def test_one_trashed_one_moved(self):
        self.add("- One\n- Two\n- Three\n- Four\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(self.todo("One"), actor=self.ada)
            ops.move_todos([self.todo("Two")], todolist=self.internal, actor=self.ada)
        body = self.mailed()[self.bob.email]
        self.assertIn("Ada Example added 2 to-dos.", body)
        notification = Notification.objects.get(user=self.bob)
        self.assertEqual(
            lantern.prepare([notification], self.bob)[0].line,
            "Ada Example added 2 to-dos.",
        )

    def test_all_gone(self):
        """Nothing of the adding left: nothing to tell, as for a to-do
        trashed before its mail"""
        self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(self.todo("One"), actor=self.ada)
            ops.trash(self.todo("Two"), actor=self.ada)
        self.assertEqual(self.mailed(), {})

    def test_the_api_names_only_to_dos_the_reader_sees(self):
        self.add(f"- Call {syntax(self.cleo)}\n- Ask {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.cleo)}")
        ask = self.todo(f"Ask {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([ask], todolist=self.internal, actor=self.ada)
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        response = self.client.get(
            f"/api/v1/projects/{self.project.pk}/feed/",
            headers={"authorization": f"Bearer {secret}"},
        )
        (event,) = [
            e for e in response.json()["results"] if e["action"] == "added_todos"
        ]
        self.assertEqual(event["data"]["mentioning"], [call.pk])


@override_settings(BASE_URL="https://biwak.example.org")
class LanternTest(AddedTodosBase, TestCase):
    def test_the_badge_leaves_out_an_adding_with_nothing_left(self):
        """Counted as the menu shows it (found 2026-12-08, verification
        round 21: the badge counted it, the menu hid it)"""
        subscribe(self.bob, self.list)
        self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(self.todo("One"), actor=self.ada)
            ops.trash(self.todo("Two"), actor=self.ada)
        self.assertEqual(lantern.menu(self.bob)[1], [])
        self.assertEqual(lantern.unread_counts(self.bob), (0, 0))
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        data = self.client.get(
            "/api/v1/lantern/", headers={"authorization": f"Bearer {secret}"}
        ).json()
        self.assertEqual((data["unread"], data["unread_items"]), (0, 0))
        self.assertEqual(data["results"], [])


@override_settings(BASE_URL="https://biwak.example.org")
class RetryTest(AddedTodosBase, TestCase):
    """A retry of an "added N to-dos" mail says what its reader sees now:
    built again when an added to-do was trashed, moved or restored since
    (found 2026-12-08, verification round 21: a client mentioned in a
    to-do moved into an internal list was still told, staff got the old
    count)"""

    def failed(self, text):
        self.add(text)
        self.later = timezone.now() + dt.timedelta(minutes=11)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=self.later)
        mail.outbox.clear()

    def meanwhile(self):
        """After the mail was built"""
        return time_machine.travel(self.later + dt.timedelta(minutes=1), tick=False)

    def retried(self):
        at = self.later + dt.timedelta(hours=1)
        with self.captureOnCommitCallbacks(execute=True):
            outbox.retry(now=at)
            send_mails(now=at + dt.timedelta(minutes=11))
            outbox.retry(now=at + dt.timedelta(minutes=11))
        return {m.to[0]: m.body for m in mail.outbox}

    def test_moved_into_an_internal_list(self):
        self.failed(f"- Call {syntax(self.cleo)}\n- Other\n")
        call = self.todo(f"Call {syntax(self.cleo)}")
        with self.meanwhile(), self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertNotIn(self.cleo.email, self.retried())

    def test_trashed_staff_get_the_count_now(self):
        subscribe(self.bob, self.list)
        self.failed("- One\n- Two\n")
        with self.meanwhile(), self.captureOnCommitCallbacks(execute=True):
            ops.trash(self.todo("One"), actor=self.ada)
        body = self.retried()[self.bob.email]
        self.assertIn("Ada Example added 1 to-do.", body)

    def test_unchanged_goes_as_it_is(self):
        subscribe(self.bob, self.list)
        self.failed("- One\n- Two\n")
        body = self.retried()[self.bob.email]
        self.assertIn("Ada Example added 2 to-dos.", body)
