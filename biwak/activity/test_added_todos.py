"""What the list's ``added_todos`` event tells of the to-dos added from
text once they change: removed mentions, to-dos moved away or trashed
before the mail (specs/notifications.md, specs/todos-from-text.md)"""

import datetime as dt

import time_machine
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import APIToken, MailDelivery
from biwak.activity import lantern, push
from biwak.activity.mails import added_count, send_mails
from biwak.activity.mentions import syntax
from biwak.activity.models import Action, Event, Notification, Subscription
from biwak.activity.operations import subscribe, unsubscribe
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_from_text import Fixture
from biwak.outbox import sending as outbox
from biwak.outbox.test_sending import failing
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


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

    def test_the_lists_description_edited_keeps_the_addings_mention(self):
        """The adding tells of its to-dos' mentions, not the description's
        (found 2026-12-11, verification round 25: removing the mention
        from the description forgot the adding's too)"""
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_list(
                self.list, actor=self.ada, description=f"Ask {syntax(self.bob)}"
            )
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_from_text(self.list, f"- Call {syntax(self.bob)}\n", actor=self.ada)
        event = Event.objects.get(action=Action.ADDED_TODOS)
        self.list.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_list(self.list, actor=self.ada, description="Ask nobody")
        self.assertTrue(
            Notification.objects.filter(event=event, user=self.bob).exists()
        )
        event.refresh_from_db()
        self.assertEqual(event.data["mentioned"], [self.bob.pk])

    def test_the_retry_given_up_keeps_a_mention_made_again(self):
        """The mentions removed from the to-dos while the mail waited, then
        one mentioning them again, the mail given up: still mentioned, so
        it's kept and told again (``forget_after_mail()``)"""
        event = self.add(f"- Call {syntax(self.bob)}\n- Ask {syntax(self.bob)}\n")
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=later)
        mail.outbox.clear()
        call = self.todo(f"Call {syntax(self.bob)}")
        ask = self.todo(f"Ask {syntax(self.bob)}")
        with (
            time_machine.travel(later + dt.timedelta(minutes=1), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.update_todo(call, actor=self.ada, title="Call nobody")
            ops.update_todo(ask, actor=self.ada, title="Ask nobody")
        self.assertIsNotNone(
            Notification.objects.get(event=event, user=self.bob).removed_mention_at
        )
        call.refresh_from_db()
        with (
            time_machine.travel(later + dt.timedelta(minutes=2), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.update_todo(call, actor=self.ada, title=f"Call {syntax(self.bob)}")
        with (
            self.assertLogs("biwak.outbox.sending", "ERROR"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            outbox.retry(now=later + dt.timedelta(hours=25))
        notification = Notification.objects.get(event=event, user=self.bob)
        self.assertIsNone(notification.removed_mention_at)
        event.refresh_from_db()
        self.assertIn(self.bob.pk, event.data["mentioned"])


@override_settings(BASE_URL="https://biwak.example.org")
class MovedAwayTest(AddedTodosBase, TestCase):
    """A to-do added from text and trashed before the mail drops its
    mentions, as removing them does (decided 2026-12-08 by the user,
    verification round 20). Moved away, its mentions follow it, as a form's
    to-do's do: told while they see it in its new place (decided 2026-12-08
    by the user, verification round 21, replacing round 20's "moved away
    drops its mentions"; a client was still told of a to-do moved into an
    internal list)"""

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

    def test_a_form_created_to_do_moved_where_they_see_it(self):
        """The control: a to-do created by the form still tells of its
        mention after moving into a list the person sees"""
        Event.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            call = ops.create_todo(
                todolist=self.list, title=f"Call {syntax(self.bob)}", creator=self.ada
            )
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])

    def test_moved_where_they_see_it(self):
        self.add(f"- Call {syntax(self.bob)}\n- Other\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])
        self.assertIn("Ada Example added 2 to-dos.", mail.outbox[0].body)
        notification = Notification.objects.get(user=self.bob)
        self.assertTrue(lantern.prepare([notification], self.bob)[0].mentioned)

    def test_the_only_one_moved_where_they_see_it(self):
        """Counted where it is now: the list has none of the adding left"""
        self.add(f"- Call {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])
        self.assertIn("Ada Example added 1 to-do.", mail.outbox[0].body)

    def test_moved_to_another_project(self):
        other = project("Other", members=[self.ada, self.bob])
        target = ops.create_list(project=other, title="Elsewhere", creator=self.ada)
        self.add(f"- Call {syntax(self.cleo)}\n- Ask {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.cleo)}")
        ask = self.todo(f"Ask {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos_to([call, ask], todolist=target, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])
        self.assertFalse(Notification.objects.filter(user=self.cleo).exists())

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

    def test_trashed_another_to_do_still_mentions_them(self):
        self.add(f"- Call {syntax(self.bob)}\n- Ask {syntax(self.bob)}\n")
        call = self.todo(f"Call {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(call, actor=self.ada)
        self.assertEqual(self.mailed(), [self.bob.email])

    def test_both_moved_out_of_sight_one_after_the_other(self):
        """The other to-do mentioning them counts only while they see it"""
        self.add(f"- Call {syntax(self.cleo)}\n- Ask {syntax(self.cleo)}\n- Other\n")
        for title in [f"Call {syntax(self.cleo)}", f"Ask {syntax(self.cleo)}"]:
            with self.captureOnCommitCallbacks(execute=True):
                ops.move_todos(
                    [self.todo(title)], todolist=self.internal, actor=self.ada
                )
        self.assertEqual(self.mailed(), [])
        self.assertFalse(Notification.objects.filter(user=self.cleo).exists())

    def test_moved_out_of_sight_and_back(self):
        """Nobody is told again"""
        self.add(f"- Call {syntax(self.cleo)}\n- Other\n")
        call = self.todo(f"Call {syntax(self.cleo)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        call.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.list, actor=self.ada)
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

    def test_all_gone_then_restored_or_moved_back(self):
        """The adding still tells nobody (decided 2026-12-08 by the user, verification round
        21)"""
        self.add("- One\n- Two\n")
        one, two = self.todo("One"), self.todo("Two")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(one, actor=self.ada)
            ops.move_todos([two], todolist=self.internal, actor=self.ada)
        self.assertEqual(self.mailed(), {})
        one.refresh_from_db()
        two.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.restore(one, actor=self.ada)
            ops.move_todos([two], todolist=self.list, actor=self.ada)
        # The restoring tells the to-do's subscribers, as any restoring
        self.assertNotIn("added", self.mailed().get(self.bob.email, ""))
        self.assertFalse(
            Notification.objects.filter(event__action=Action.ADDED_TODOS).exists()
        )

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

    def test_emptied_then_restored_stays_untold(self):
        """Without mails, or getting a digest, too: nothing left, nothing
        is told, also after a restore (found 2026-12-09, verification round
        23: only claimed notifications were deleted, the adding came back
        unread in the lantern)"""
        dan = person("Dan")
        self.project.memberships.create(user=dan)
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        dan.mail_delivery = MailDelivery.DIGEST
        dan.save()
        for user in [self.bob, dan]:
            subscribe(user, self.list)
        self.add("- One\n- Two\n")
        one, two = self.todo("One"), self.todo("Two")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(one, actor=self.ada)
            ops.trash(two, actor=self.ada)
        one.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.restore(one, actor=self.ada)
        # The lantern, its counts, the API and pushes read these
        self.assertFalse(
            Notification.objects.filter(event__action=Action.ADDED_TODOS).exists()
        )


@override_settings(BASE_URL="https://biwak.example.org")
class ListHiddenForNowTest(AddedTodosBase, TestCase):
    """The adding emptied because its whole list leaves the reader's
    sight (trashed, made internal, the client removed from the project):
    kept as every notification of an item hidden for now (marked sent
    without a mail when its mail was due), so showing the list again brings it
    back unread, as the list's other notifications and those of its
    to-dos. A to-do of it trashed or moved away meanwhile leaves it with
    what's left (decided 2026-12-10 by the user, verification round 24:
    it was deleted for good, nothing being seen now)."""

    def setUp(self):
        super().setUp()
        subscribe(self.cleo, self.list)
        self.add("- One\n- Two\n")
        self.todolist = Item.objects.get(pk=self.list.pk)

    def assertBackUnread(self, hide, show, *, meanwhile=None, count=2):
        with self.captureOnCommitCallbacks(execute=True):
            hide()
        if meanwhile:
            with self.captureOnCommitCallbacks(execute=True):
                meanwhile()
        self.assertEqual(lantern.unread_counts(self.cleo), (0, 0))
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(hours=1))
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        self.assertEqual(mail.outbox, [])
        notification = Notification.objects.get(
            user=self.cleo, event__action=Action.ADDED_TODOS
        )
        self.assertTrue(notification.skipped)
        self.todolist.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            show()
        line = f"Ada Example added {count} to-do{'s' if count > 1 else ''}."
        self.assertEqual(lantern.prepare([notification], self.cleo)[0].line, line)
        self.assertIn(
            notification.pk,
            [n.pk for n in lantern.notifications_for(self.cleo, unread=True)],
        )
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        self.assertNotIn(line, "".join(m.body for m in mail.outbox))

    def test_the_list_trashed_and_restored(self):
        self.assertBackUnread(
            lambda: ops.trash(self.todolist, actor=self.ada),
            lambda: ops.restore(self.todolist, actor=self.ada),
        )

    def test_the_list_made_internal_and_visible_again(self):
        self.assertBackUnread(
            lambda: ops.set_visibility(self.todolist, visible=False, actor=self.ada),
            lambda: ops.set_visibility(self.todolist, visible=True, actor=self.ada),
        )

    def test_the_client_removed_and_added_again(self):
        self.assertBackUnread(
            lambda: project_ops.remove_member(self.project, self.cleo, actor=self.ada),
            lambda: project_ops.add_member(self.project, self.cleo, actor=self.ada),
        )

    def test_a_to_do_trashed_while_made_internal(self):
        self.assertBackUnread(
            lambda: ops.set_visibility(self.todolist, visible=False, actor=self.ada),
            lambda: ops.set_visibility(self.todolist, visible=True, actor=self.ada),
            meanwhile=lambda: ops.trash(self.todo("One"), actor=self.ada),
            count=1,
        )

    def test_a_to_do_moved_away_while_the_client_was_removed(self):
        self.assertBackUnread(
            lambda: project_ops.remove_member(self.project, self.cleo, actor=self.ada),
            lambda: project_ops.add_member(self.project, self.cleo, actor=self.ada),
            meanwhile=lambda: ops.move_todos(
                [self.todo("One")], todolist=self.internal, actor=self.ada
            ),
            count=1,
        )

    def test_all_trashed_while_made_internal(self):
        """Nothing left: gone, as when the list is seen"""
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.todolist, visible=False, actor=self.ada)
            ops.trash(self.todo("One"), actor=self.ada)
            ops.trash(self.todo("Two"), actor=self.ada)
        self.assertFalse(Notification.objects.filter(user=self.cleo).exists())

    def test_the_to_do_mentioning_them_moved_out_of_their_sight(self):
        """Told only as mentioned: the mention moved out of their sight
        still forgets the adding for them"""
        Subscription.objects.filter(user=self.cleo).delete()
        title = f"Call {syntax(self.cleo)}"
        self.add(f"- {title}\n- Other\n")
        self.assertTrue(Notification.objects.filter(user=self.cleo).exists())
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.todolist, visible=False, actor=self.ada)
            ops.move_todos([self.todo(title)], todolist=self.internal, actor=self.ada)
        self.todolist.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.todolist, visible=True, actor=self.ada)
        self.assertFalse(
            Notification.objects.filter(
                user=self.cleo, event__action=Action.ADDED_TODOS
            ).exists()
        )


@override_settings(BASE_URL="https://biwak.example.org")
class RetryTest(AddedTodosBase, TestCase):
    """A retry of an "added N to-dos" mail says what its reader sees now:
    built again when an added to-do was trashed, moved, restored or had a
    mention edited out since
    (found 2026-12-08, verification round 21: a client mentioned in a
    to-do moved into an internal list was still told, staff got the old
    count)"""

    def failed(self, text, *, before=None):
        self.add(text)
        if before is not None:
            with self.captureOnCommitCallbacks(execute=True):
                before()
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

    def test_a_mention_edited_out_of_a_to_do_moved_away(self):
        """Counted where it was moved while it mentioned them; the mention
        edited out since, it isn't (found 2026-12-09, verification round
        23: the retry kept the old count)"""
        subscribe(self.bob, self.list)
        title = f"Call {syntax(self.bob)}"
        self.failed(
            f"- {title}\n- Other\n",
            before=lambda: ops.move_todos(
                [self.todo(title)], todolist=self.internal, actor=self.ada
            ),
        )
        with self.meanwhile(), self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(self.todo(title), actor=self.ada, title="Call nobody")
        self.retried()
        (body,) = [m.body for m in mail.outbox if "added" in m.body]
        self.assertIn("Ada Example added 1 to-do.", body)
        self.assertNotIn("You were mentioned", body)

    def test_unchanged_goes_as_it_is(self):
        subscribe(self.bob, self.list)
        self.failed("- One\n- Two\n")
        body = self.retried()[self.bob.email]
        self.assertIn("Ada Example added 2 to-dos.", body)


@override_settings(BASE_URL="https://biwak.example.org")
class MergedTest(AddedTodosBase, TestCase):
    """A list merged into another before the adding's mail carries the
    adding to the target's watchers, since to-dos were added there
    (decided 2026-12-08 by the user, verification round 21: the trashed
    source's event told nobody)"""

    def setUp(self):
        super().setUp()
        self.target = ops.create_list(
            project=self.project, title="Target", creator=self.ada, visible=True
        )

    def mailed(self):
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(hours=1))
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        return {m.to[0]: m.body for m in mail.outbox}

    def merge(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.merge_list(self.list, into=self.target, actor=self.ada)

    def test_the_targets_watchers_are_told(self):
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        self.merge()
        body = self.mailed()[self.bob.email]
        self.assertIn("Ada Example added 2 to-dos.", body)
        self.assertIn(f"/lists/{self.target.pk}/", body)
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)

    def test_the_sources_watchers_once(self):
        subscribe(self.bob, self.list)
        self.add("- One\n- Two\n")
        self.merge()
        self.assertIn("Ada Example added 2 to-dos.", self.mailed()[self.bob.email])
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)

    def test_a_mention_still_tells(self):
        self.add(f"- Call {syntax(self.cleo)}\n")
        self.merge()
        self.assertIn(self.cleo.email, self.mailed())

    def test_a_watcher_of_the_source_mentioned_in_a_to_do_moved_away(self):
        """Watching the source before the adding still tells them, the
        to-do mentioning them moved out of their sight after the merge
        (found 2026-12-09, verification round 23: the merge's subscription
        to the target was later than the mention, nobody was told)"""
        subscribe(self.cleo, self.list)
        self.add(f"- Call {syntax(self.cleo)}\n- Other\n")
        self.merge()
        call = self.todo(f"Call {syntax(self.cleo)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([call], todolist=self.internal, actor=self.ada)
        body = self.mailed()[self.cleo.email]
        self.assertIn("Ada Example added 1 to-do.", body)
        self.assertNotIn("You were mentioned", body)

    def test_watching_the_source_since_the_adding_isnt_told(self):
        """A watcher the merge made of the target counts only if they
        watched the source before the adding (decided 2026-12-11 by the
        user, verification round 26, as ``carried_from``)"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        subscribe(self.bob, self.list)
        self.add("- One\n- Two\n")
        subscribe(erin, self.list)
        self.merge()
        self.assertTrue(Subscription.objects.filter(user=erin, item=self.target))
        self.assertFalse(Notification.objects.filter(user=erin).exists())
        self.assertNotIn(erin.email, self.mailed())

    def test_a_mention_edited_out_after_watching_the_source_since(self):
        """Mentioned, then watching the source after the adding: the
        mention edited out after the merge, the adding doesn't tell them
        as a watcher either (``notify.told_anyway()``, the same rule)"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        self.add(f"- Call {syntax(erin)}\n- Other\n")
        subscribe(erin, self.list)
        self.merge()
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(
                self.todo(f"Call {syntax(erin)}"), actor=self.ada, title="Call"
            )
        self.assertFalse(
            Notification.objects.filter(
                user=erin, event__action=Action.ADDED_TODOS
            ).exists()
        )

    def test_emptied_then_merged_then_restored_tells_nobody(self):
        """Nothing left, nothing is told, also after a restore (found
        2026-12-10, verification round 24: carried anyway, the target's
        watchers and those forgotten were told after the restore)"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        subscribe(self.bob, self.list)
        subscribe(erin, self.target)
        self.add("- One\n- Two\n")
        one, two = self.todo("One"), self.todo("Two")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(one, actor=self.ada)
            ops.trash(two, actor=self.ada)
        self.merge()
        one.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.restore(one, actor=self.ada)
        self.assertFalse(
            Notification.objects.filter(event__action=Action.ADDED_TODOS).exists()
        )
        self.assertNotIn("added", "".join(self.mailed().values()))

    def test_emptied_restored_then_merged_tells_nobody(self):
        """Forgotten, not "not mailed yet": the target's watchers aren't
        told either (found 2026-12-11, verification round 25: carried as
        not mailed yet, everyone was told; decided 2026-12-11 by the user)"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        subscribe(self.bob, self.list)
        subscribe(erin, self.target)
        self.add("- One\n- Two\n")
        one, two = self.todo("One"), self.todo("Two")
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(one, actor=self.ada)
            ops.trash(two, actor=self.ada)
        one.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.restore(one, actor=self.ada)
        self.merge()
        self.assertFalse(
            Notification.objects.filter(event__action=Action.ADDED_TODOS).exists()
        )
        self.assertNotIn("added", "".join(self.mailed().values()))

    def test_the_targets_description_edited_keeps_the_addings_mention(self):
        """Carried, the adding isn't the target's description's either
        (found 2026-12-11, verification round 25)"""
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_list(
                self.target, actor=self.ada, description=f"Ask {syntax(self.bob)}"
            )
        event = self.add(f"- Call {syntax(self.bob)}\n")
        self.merge()
        self.target.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_list(self.target, actor=self.ada, description="Ask nobody")
        notification = Notification.objects.get(event=event, user=self.bob)
        self.assertTrue(lantern.prepare([notification], self.bob)[0].mentioned)
        event.refresh_from_db()
        self.assertEqual(event.data["mentioned"], [self.bob.pk])

    def test_a_watcher_of_the_target_whose_mention_was_edited_out(self):
        """Told as a watcher of the target, not as mentioned (found
        2026-12-10, verification round 24: left out as ``unmentioned``)"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        subscribe(erin, self.target)
        title = f"Call {syntax(erin)}"
        self.add(f"- {title}\n- Other\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(self.todo(title), actor=self.ada, title="Call nobody")
        self.assertFalse(
            Notification.objects.filter(
                user=erin, event__action=Action.ADDED_TODOS
            ).exists()
        )
        self.merge()
        self.mailed()
        (added,) = [m for m in mail.outbox if "added" in m.body]
        self.assertEqual(added.to, [erin.email])
        self.assertIn("Ada Example added 2 to-dos.", added.body)
        self.assertNotIn("You were mentioned", added.body)

    def at(self, minutes):
        start = getattr(self, "start", None) or timezone.now()
        self.start = start
        return time_machine.travel(start + dt.timedelta(minutes=minutes), tick=False)

    def assert_watcher_of_the_target_told(self, *, edited_before):
        """Erin starts watching the target after the adding mentioning
        her, before the merge: told as a watcher, whether her mention is
        edited out before or after the merge"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        title = f"Call {syntax(erin)}"
        with self.at(0):
            self.add(f"- {title}\n- Other\n")
        with self.at(1):
            subscribe(erin, self.target)

        def edit():
            with (
                self.at(3 if edited_before else 5),
                self.captureOnCommitCallbacks(execute=True),
            ):
                ops.update_todo(self.todo(title), actor=self.ada, title="Call nobody")

        if edited_before:
            edit()
        with self.at(4):
            self.merge()
        if not edited_before:
            edit()
        self.mailed()
        (added,) = [m for m in mail.outbox if "added" in m.body]
        self.assertEqual(added.to, [erin.email])
        self.assertIn("Ada Example added 2 to-dos.", added.body)
        self.assertNotIn("You were mentioned", added.body)

    def test_a_watcher_of_the_target_since_the_adding_edited_before(self):
        self.assert_watcher_of_the_target_told(edited_before=True)

    def test_a_watcher_of_the_target_since_the_adding_edited_after(self):
        """Watching the target before the carry counts (found 2026-12-11,
        verification round 25: a subscription before the mention was
        asked for, the to-dos came into the target at the merge)"""
        self.assert_watcher_of_the_target_told(edited_before=False)

    def test_a_client_watching_the_target_mentioned_in_a_to_do_out_of_sight(self):
        """Told as a watcher of the target when delivered too
        (``mails._adding_wanted()``)"""
        other = ops.create_list(
            project=self.project, title="Other", creator=self.ada, visible=True
        )
        title = f"Call {syntax(self.cleo)}"
        with self.at(0):
            self.add(f"- {title}\n- Plain\n")
        with self.at(1):
            subscribe(self.cleo, self.target)
        with self.at(2), self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([self.todo(title)], todolist=other, actor=self.ada)
        with self.at(3):
            self.merge()
        other.refresh_from_db()
        with self.at(4), self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(other, visible=False, actor=self.ada)
        body = self.mailed()[self.cleo.email]
        self.assertIn("Ada Example added 1 to-do.", body)
        self.assertNotIn("You were mentioned", body)

    def test_a_clients_skipped_unread_notification_comes_back(self):
        """Its list hidden for now, marked sent without a mail and unread:
        waiting too, carried, back unread with the to-dos (decided
        2026-12-11 by the user, verification round 25: it stayed with the
        trashed source)"""
        subscribe(self.cleo, self.list)
        event = self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.list, visible=False, actor=self.ada)
        self.assertEqual(self.mailed(), {})
        notification = Notification.objects.get(user=self.cleo)
        self.assertTrue(notification.skipped)
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        self.list.refresh_from_db()
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)
        self.assertEqual(
            lantern.prepare([notification], self.cleo)[0].line,
            "Ada Example added 2 to-dos.",
        )
        self.assertIn(
            notification.pk,
            [n.pk for n in lantern.notifications_for(self.cleo, unread=True)],
        )
        self.assertEqual(self.mailed(), {})

    def test_skipped_by_unsubscribing_or_a_bounce_is_waiting(self):
        """Every skipped, unread notification of someone who sees the list
        counts as waiting, unsubscribing and a bounce too (decided
        2026-12-13 by the user, verification round 28: the notification
        doesn't say why it was skipped; replaces round 27's "only the list
        hidden for now")"""
        dan, erin = person("Dan"), person("Erin")
        for user in [dan, erin]:
            self.project.memberships.create(user=user)
            subscribe(user, self.list)
        subscribe(self.bob, self.target)
        erin.mail_undeliverable_at = timezone.now()
        erin.save()
        event = self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            unsubscribe(dan, self.list)
        erin.mail_undeliverable_at = None
        erin.save()
        self.assertEqual(
            Notification.objects.filter(event=event, skipped=True).count(), 2
        )
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)
        self.assertIn("Ada Example added 2 to-dos.", self.mailed()[self.bob.email])

    def test_skipped_by_unsubscribing_of_a_person_without_mails(self):
        """Isn't waiting, as their unread isn't (decided 2026-12-13 by the
        user, verification round 29: it made the merge tell the target's
        watchers days later)"""
        dan = person("Dan")
        dan.mail_delivery = MailDelivery.NONE
        dan.save()
        self.project.memberships.create(user=dan)
        subscribe(dan, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            unsubscribe(dan, self.list)
        self.assertTrue(Notification.objects.get(user=dan).skipped)
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.list)
        self.assertEqual(self.mailed(), {})

    def test_skipped_and_unread_waits_for_7_days(self):
        """From the adding, at every merge (decided 2026-12-13 by the user,
        verification round 29: it waited at any age)"""
        subscribe(self.cleo, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.list, visible=False, actor=self.ada)
        self.assertEqual(self.mailed(), {})
        self.assertTrue(Notification.objects.get(user=self.cleo).skipped)
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(
                Item.objects.get(pk=self.list.pk), visible=True, actor=self.ada
            )
        later = ops.create_list(
            project=self.project, title="Later", creator=self.ada, visible=True
        )
        subscribe(self.bob, later)
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(days=6)
        )
        self.list.refresh_from_db()
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)
        self.assertIn(self.bob.email, self.mailed())
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(days=8)
        )
        with self.captureOnCommitCallbacks(execute=True):
            ops.merge_list(
                Item.objects.get(pk=self.target.pk), into=later, actor=self.ada
            )
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)

    def test_skipped_while_hidden_and_shown_again_before_the_merge(self):
        """Hidden from a client for now and shown again before the merge:
        still waiting, back unread with the to-dos (found 2026-12-13,
        verification round 28: only a list hidden at the merge counted)"""
        subscribe(self.cleo, self.list)
        event = self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.list, visible=False, actor=self.ada)
        self.assertEqual(self.mailed(), {})
        notification = Notification.objects.get(user=self.cleo)
        self.assertTrue(notification.skipped)
        self.list.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.list, visible=True, actor=self.ada)
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        self.list.refresh_from_db()
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)
        self.assertIn(
            notification.pk,
            [n.pk for n in lantern.notifications_for(self.cleo, unread=True)],
        )

    def test_skipped_of_a_client_who_left_isnt_waiting(self):
        """A client removed from the project sees neither list: theirs
        doesn't make the merge tell the target's watchers (found
        2026-12-13, verification round 28)"""
        subscribe(self.cleo, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.remove_member(self.project, self.cleo, actor=self.ada)
        self.assertEqual(self.mailed(), {})
        self.assertTrue(Notification.objects.get(user=self.cleo).skipped)
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.list)
        self.assertEqual(self.mailed(), {})

    def test_counts_only_the_to_dos_that_came_with_the_merge(self):
        """One moved into the target before told its watchers "moved in"
        already: not counted again (decided 2026-12-10 by the user,
        verification round 24)"""
        erin = person("Erin")
        self.project.memberships.create(user=erin)
        subscribe(self.bob, self.list)
        subscribe(erin, self.target)
        self.add("- One\n- Two\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([self.todo("One")], todolist=self.target, actor=self.ada)
        self.merge()
        mailed = self.mailed()
        for user in [self.bob, erin]:
            self.assertIn("Ada Example added 1 to-do.", mailed[user.email])
        # Bookkeeping, not in the API
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        response = self.client.get(
            f"/api/v1/projects/{self.project.pk}/feed/",
            headers={"authorization": f"Bearer {secret}"},
        )
        (event,) = [
            e for e in response.json()["results"] if e["action"] == "added_todos"
        ]
        for key in ["not_carried", "carried_from", "carried_at"]:
            self.assertNotIn(key, event["data"])

    @time_machine.travel(dt.datetime(2026, 11, 24, 13, tzinfo=dt.UTC), tick=False)
    def test_still_waiting_for_some_after_the_mail_of_others(self):
        """Carried for those whose notification still waits (a digest
        here), the target's watchers told; those mailed not again (decided
        2026-12-09 by the user, verification round 23: once anyone was
        mailed, the rest were never told)"""
        dan, erin = person("Dan"), person("Erin")
        erin.mail_delivery = MailDelivery.DIGEST
        erin.save()
        for user in [dan, erin]:
            self.project.memberships.create(user=user)
            subscribe(user, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        self.assertEqual(list(self.mailed()), [dan.email])
        self.merge()
        event.refresh_from_db()
        self.assertEqual(event.item, self.target)
        self.assertEqual(list(self.mailed()), [self.bob.email])
        waiting = Notification.objects.get(event=event, user=erin)
        self.assertIsNone(waiting.sent_at)
        self.assertEqual(Notification.objects.filter(user=dan).count(), 1)

    def test_after_the_mail_nobody_new(self):
        dan = person("Dan")
        subscribe(dan, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        self.assertEqual(list(self.mailed()), [dan.email])
        self.merge()
        self.assertEqual(self.mailed(), {})
        event.refresh_from_db()
        self.assertEqual(event.item, self.list)

    def test_an_old_adding_nobody_was_told_of_stays(self):
        """Its mail would have gone long ago"""
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        self.merge()
        self.assertEqual(self.mailed(), {})

    def test_read_in_the_lantern_then_merged_days_later(self):
        """Read, nothing of it waits: not carried (found 2026-12-09,
        verification round 22: taken for a notification still waiting)"""
        dan = person("Dan")
        self.project.memberships.create(user=dan)
        subscribe(dan, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        lantern.read(dan, item=self.list)
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        self.merge()
        self.assertEqual(list(self.mailed()), [])

    def test_without_mails_then_merged_days_later(self):
        dan = person("Dan")
        dan.mail_delivery = MailDelivery.NONE
        dan.save()
        self.project.memberships.create(user=dan)
        subscribe(dan, self.list)
        subscribe(self.bob, self.target)
        event = self.add("- One\n- Two\n")
        Event.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        self.merge()
        self.assertEqual(list(self.mailed()), [])

    def test_read_in_the_lantern_then_merged_isnt_told_again(self):
        """Carried, the reader isn't told again, also when the merge
        subscribes them to the target"""
        dan = person("Dan")
        self.project.memberships.create(user=dan)
        subscribe(dan, self.list)
        subscribe(self.bob, self.target)
        self.add("- One\n- Two\n")
        lantern.read(dan, item=self.list)
        self.merge()
        self.assertEqual(list(self.mailed()), [self.bob.email])
        self.assertIsNotNone(Notification.objects.get(user=dan).read_at)

    def test_a_failed_mail_waiting_for_its_retry_is_carried(self):
        """As unmailed (decided 2026-12-09 by the user, verification round
        22: the retry was dropped with the trashed source, nobody told)"""
        dan = person("Dan")
        self.project.memberships.create(user=dan)
        subscribe(dan, self.list)
        subscribe(self.bob, self.target)
        self.add("- One\n- Two\n")
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=later)
        mail.outbox.clear()
        with time_machine.travel(later + dt.timedelta(minutes=1), tick=False):
            self.merge()
        at = later + dt.timedelta(hours=1)
        with self.captureOnCommitCallbacks(execute=True):
            outbox.retry(now=at)
            send_mails(now=at + dt.timedelta(minutes=11))
            outbox.retry(now=at + dt.timedelta(minutes=11))
        mailed = sorted(m.to[0] for m in mail.outbox)
        self.assertEqual(mailed, sorted([dan.email, self.bob.email]))
        for m in mail.outbox:
            self.assertIn("Ada Example added 2 to-dos.", m.body)
            self.assertIn(f"/lists/{self.target.pk}/", m.body)


@override_settings(BASE_URL="https://biwak.example.org")
class LeftWithItsListTest(AddedTodosBase, TestCase):
    """A to-do added from text mentioning a client, moved to another list
    they see, which then leaves their sight (made internal, trashed,
    merged into an internal list, moved to another project, the client
    removed from its project): no longer "mentioned", not told (found
    2026-12-09, verification round 22: ``forget_left()`` ran only on the
    to-do's own move or trash, the client was mailed, shown "You were
    mentioned" and pushed). Judged when delivered."""

    def setUp(self):
        super().setUp()
        self.other = ops.create_list(
            project=self.project, title="Other", creator=self.ada, visible=True
        )
        self.add(f"- Call {syntax(self.cleo)}\n- Plain\n")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos(
                [self.todo(f"Call {syntax(self.cleo)}")],
                todolist=self.other,
                actor=self.ada,
            )
        self.other.refresh_from_db()

    def mailed(self):
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(hours=1))
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        return sorted(m.to[0] for m in mail.outbox)

    def assert_not_told(self):
        notification = Notification.objects.get(
            user=self.cleo, event__action=Action.ADDED_TODOS
        )
        prepared = lantern.prepare([notification], self.cleo)
        self.assertFalse(prepared[0].mentioned)
        self.assertEqual(lantern.wanted([notification], self.cleo), [])
        self.assertFalse(push.wanted(notification))
        self.assertEqual(lantern.unread_counts(self.cleo), (0, 0))
        self.assertEqual(self.mailed(), [])

    def test_still_told_while_they_see_it(self):
        """The control"""
        notification = Notification.objects.get(user=self.cleo)
        self.assertTrue(lantern.prepare([notification], self.cleo)[0].mentioned)
        self.assertTrue(push.wanted(notification))
        self.assertEqual(self.mailed(), [self.cleo.email])

    def test_made_internal(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.other, visible=False, actor=self.ada)
        self.assert_not_told()

    def test_trashed(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.trash(self.other, actor=self.ada)
        self.assert_not_told()

    def test_merged_into_an_internal_list(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.merge_list(self.other, into=self.internal, actor=self.ada)
        self.assert_not_told()

    def test_moved_to_another_project(self):
        elsewhere = project("Elsewhere", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_to_project(self.other, project=elsewhere, actor=self.ada)
        self.assert_not_told()

    def test_removed_from_its_project(self):
        elsewhere = project("Elsewhere", members=[self.ada, self.cleo])
        target = ops.create_list(
            project=elsewhere, title="There", creator=self.ada, visible=True
        )
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos_to(
                [self.todo(f"Call {syntax(self.cleo)}")],
                todolist=target,
                actor=self.ada,
            )
        self.assertEqual(
            lantern.prepare([Notification.objects.get(user=self.cleo)], self.cleo)[
                0
            ].mentioned,
            True,
        )
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.remove_member(elsewhere, self.cleo, actor=self.ada)
        self.assert_not_told()

    def test_a_watcher_is_still_told_not_as_mentioned(self):
        subscribe(self.cleo, self.list)
        Notification.objects.filter(user=self.cleo).update(created_at=timezone.now())
        Subscription.objects.filter(user=self.cleo, item=self.list).update(
            created_at=timezone.now() - dt.timedelta(days=1)
        )
        with self.captureOnCommitCallbacks(execute=True):
            ops.set_visibility(self.other, visible=False, actor=self.ada)
        notification = Notification.objects.get(user=self.cleo)
        self.assertFalse(lantern.prepare([notification], self.cleo)[0].mentioned)
        self.assertFalse(push.wanted(notification))
        self.assertEqual(self.mailed(), [self.cleo.email])
        self.assertIn("Ada Example added 1 to-do.", mail.outbox[0].body)

    def test_a_retry_isnt_sent(self):
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=later)
        mail.outbox.clear()
        with (
            time_machine.travel(later + dt.timedelta(minutes=1), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.set_visibility(self.other, visible=False, actor=self.ada)
        at = later + dt.timedelta(hours=1)
        with self.captureOnCommitCallbacks(execute=True):
            outbox.retry(now=at)
            send_mails(now=at + dt.timedelta(minutes=11))
            outbox.retry(now=at + dt.timedelta(minutes=11))
        self.assertEqual(mail.outbox, [])

    def test_a_retry_counts_what_a_watcher_sees_now(self):
        """Their list trashed since the mail was built: built again"""
        subscribe(self.bob, self.list)
        Event.objects.all().delete()
        Notification.objects.all().delete()
        self.add(f"- Ask {syntax(self.bob)}\n- More\n")
        ask = self.todo(f"Ask {syntax(self.bob)}")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([ask], todolist=self.other, actor=self.ada)
        later = timezone.now() + dt.timedelta(minutes=11)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            send_mails(now=later)
        mail.outbox.clear()
        self.other.refresh_from_db()
        with (
            time_machine.travel(later + dt.timedelta(minutes=1), tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ops.trash(self.other, actor=self.ada)
        at = later + dt.timedelta(hours=1)
        with self.captureOnCommitCallbacks(execute=True):
            outbox.retry(now=at)
            send_mails(now=at + dt.timedelta(minutes=11))
            outbox.retry(now=at + dt.timedelta(minutes=11))
        bodies = {m.to[0]: m.body for m in mail.outbox}
        self.assertIn("Ada Example added 1 to-do.", bodies[self.bob.email])


@override_settings(BASE_URL="https://biwak.example.org")
class OwnMentionsCountTest(AddedTodosBase, TestCase):
    """A to-do moved away counts only for those the adding itself
    mentioned (``data["mentioned"]``), not for a later edit's mention
    (decided 2026-12-09 by the user, verification round 22)"""

    def test_a_later_edits_mention(self):
        subscribe(self.bob, self.list)
        self.add("- One\n- Two\n")
        two = self.todo("Two")
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos([two], todolist=self.internal, actor=self.ada)
        two.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(two, actor=self.ada, title=f"Two {syntax(self.bob)}")
        event = Event.objects.get(action=Action.ADDED_TODOS)
        self.assertEqual(added_count(event, self.bob), 1)
