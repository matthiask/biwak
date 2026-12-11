"""The outbox forgetting a removed mention (``notify.forget_after_mail()``)
and an edit at the same moment don't lose each other's change of the
event's ``data`` (found 2026-12-04, the risks of verification round 15:
the outbox read the event without the project's lock and wrote it back
whole)"""

import datetime as dt
import threading
from unittest.mock import patch

import time_machine
from django.core import mail
from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from biwak.activity import mentions
from biwak.activity.mails import send_mails
from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import subscribe
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.outbox import sending as outbox
from biwak.outbox.models import OutgoingMail
from biwak.outbox.test_sending import failing
from biwak.projects.locks import try_lock_projects
from biwak.test_utils import person, project


class ForgettingRaceTest(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=shared, title="Order the tent", creator=self.ada
        )
        subscribe(self.bob, self.todo)
        start = timezone.now() - dt.timedelta(minutes=20)
        with time_machine.travel(start, tick=False):
            self.comment = ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"Tent poles, {mentions.syntax(self.cleo)}",
            )
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            send_mails(now=start + dt.timedelta(minutes=11))
        mail.outbox.clear()
        # Cleo's mention removed while her mail waits for a retry
        with time_machine.travel(start + dt.timedelta(minutes=12), tick=False):
            self.edit("Tent poles")

    def edit(self, content):
        self.comment.refresh_from_db()
        ops.edit_comment(self.comment, actor=self.ada, content=content)

    def test_an_edit_mentioning_somebody_meanwhile(self):
        """The retry is built again (the comment was edited), so Cleo's
        removed mention is forgotten; Bob's mention, added at the same
        moment, stays (the edit waits for the project's lock)"""
        race = Race(
            outbox.retry,
            lambda: self.edit(f"Tent poles, {mentions.syntax(self.bob)}"),
            pause="biwak.activity.notify.told_anyway",
        )
        self.assertEqual(race.errors, {})
        self.assertIsNotNone(
            OutgoingMail.objects.get(recipients=[self.cleo.email]).given_up_at
        )
        event = Event.objects.get(action=Action.COMMENTED)
        self.assertEqual(event.data.get("mentioned"), [self.bob.pk])

    def test_the_retry_during_an_edit(self):
        """The retry waits for the next run while the edit holds the
        project's lock: then it forgets Cleo's mention, keeping Bob's"""
        results = []
        race = Race(
            lambda: self.edit(f"Tent poles, {mentions.syntax(self.bob)}"),
            lambda: results.append(outbox.retry()),
            pause="biwak.items.operations._comment_mentions",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(results, [{outbox.BUSY: 2}])
        self.assertEqual(outbox.retry(), {outbox.REBUILT: 2})
        event = Event.objects.get(action=Action.COMMENTED)
        self.assertEqual(event.data.get("mentioned"), [self.bob.pk])


class SendingOutsideTheLocksTest(TransactionTestCase):
    """A retry sends after it let go of the projects' locks: requests there
    don't wait while the mailer answers (found 2026-12-04, verification
    round 16: up to 10 seconds)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada, self.bob])
        todolist = ops.create_list(
            project=self.project, title="Chores", creator=self.ada
        )
        self.todo = ops.create_todo(todolist=todolist, title="Pack", creator=self.ada)
        subscribe(self.bob, self.todo)
        start = timezone.now() - dt.timedelta(minutes=20)
        with time_machine.travel(start, tick=False):
            ops.add_comment(self.todo, author=self.ada, content="Tent poles")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            send_mails(now=start + dt.timedelta(minutes=11))
        mail.outbox.clear()

    def test_the_project_free_while_sending(self):
        sending, go = threading.Event(), threading.Event()
        send_messages = mail.mailers.default.__class__.send_messages
        results = []

        def slow(backend, messages):
            sending.set()
            go.wait(10)
            return send_messages(backend, messages)

        def retry():
            try:
                results.append(outbox.retry())
            finally:
                close_old_connections()
                connection.close()

        with patch.object(mail.mailers.default.__class__, "send_messages", slow):
            thread = threading.Thread(target=retry)
            thread.start()
            self.assertTrue(sending.wait(10))
            try:
                with transaction.atomic():
                    free = try_lock_projects(self.project)
            finally:
                go.set()
                thread.join(20)
        self.assertTrue(free)
        self.assertEqual(results, [{outbox.SENT: 1}])
        self.assertEqual([m.to for m in mail.outbox], [[self.bob.email]])

    def test_sent_once(self):
        """Another run trying it between the two steps (failing): the first
        leaves it to the next attempt, one attempt"""
        row = OutgoingMail.objects.get()
        locked = outbox._locked
        main = threading.current_thread()
        others = []

        def other():
            try:
                others.append(outbox.deliver(row.pk))
            finally:
                close_old_connections()
                connection.close()

        def between(pk, **state):
            if state and threading.current_thread() is main:
                thread = threading.Thread(target=other)
                thread.start()
                thread.join(20)
            return locked(pk, **state)

        with (
            patch.object(outbox, "_locked", between),
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
        ):
            self.assertIsNone(outbox.deliver(row.pk))
        self.assertEqual(others, [outbox.FAILED])
        row.refresh_from_db()
        self.assertEqual(row.attempts, 2)


class CarryingRaceTest(TransactionTestCase):
    """A merge carrying an adding and a mention edited out of one of its
    to-dos in another project at the same moment don't lose each other's
    change of the event's ``data`` (the risks of verification round 24:
    ``_carry_additions()`` wrote back what it had read before; the projects'
    locks don't meet)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        pitch = project("Pitch", members=[self.ada, self.bob])
        fair = project("Fair", members=[self.ada, self.bob])
        self.launch = ops.create_list(
            project=pitch, title="Launch", creator=self.ada, visible=True
        )
        self.target = ops.create_list(
            project=pitch, title="Target", creator=self.ada, visible=True
        )
        booth = ops.create_list(project=fair, title="Booth", creator=self.ada)
        self.title = f"Call {mentions.syntax(self.bob)}"
        ops.add_from_text(self.launch, f"- {self.title}\n- Other\n", actor=self.ada)
        self.call = Item.objects.get(title=self.title)
        ops.move_todos_to([self.call], todolist=booth, actor=self.ada)

    def test_a_mention_edited_out_meanwhile(self):
        def edit():
            call = Item.objects.get(pk=self.call.pk)
            ops.update_todo(call, actor=self.ada, title="Call nobody")

        race = Race(
            lambda: ops.merge_list(self.launch, into=self.target, actor=self.ada),
            edit,
            pause="biwak.outbox.sending.build_again",
        )
        self.assertEqual(race.errors, {})
        event = Event.objects.get(action=Action.ADDED_TODOS)
        self.assertEqual(event.item_id, self.target.pk)
        self.assertEqual(event.data["carried_from"], [self.launch.pk])
        self.assertNotIn(self.bob.pk, event.data.get("mentioned", ()))
        self.assertEqual(event.data["unmentioned"], [self.bob.pk])


class EmptyingRaceTest(TransactionTestCase):
    """A to-do added from text and moved to another project trashed while
    its old list is merged: the trashing waits for the merge's lock of the
    adding's event, or the merge for its own, and reads it as it is then
    (found 2026-12-11, verification round 25: ``forget_emptied()`` read
    the event unlocked, counted against the trashed source and deleted a
    notification the carry had skipped as told: never told)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        pitch = project("Pitch", members=[self.ada, self.bob])
        fair = project("Fair", members=[self.ada, self.bob])
        self.launch = ops.create_list(
            project=pitch, title="Launch", creator=self.ada, visible=True
        )
        self.target = ops.create_list(
            project=pitch, title="Target", creator=self.ada, visible=True
        )
        booth = ops.create_list(project=fair, title="Booth", creator=self.ada)
        subscribe(self.bob, self.launch)
        ops.add_from_text(self.launch, "- One\n- Other\n", actor=self.ada)
        self.one = Item.objects.get(title="One")
        ops.move_todos_to([self.one], todolist=booth, actor=self.ada)

    def test_trashed_while_its_old_list_is_merged(self):
        def trash():
            ops.trash(Item.objects.get(pk=self.one.pk), actor=self.ada)

        race = Race(
            trash,
            lambda: ops.merge_list(self.launch, into=self.target, actor=self.ada),
            pause="biwak.activity.mails.adding_left",
        )
        self.assertEqual(race.errors, {})
        event = Event.objects.get(action=Action.ADDED_TODOS)
        self.assertEqual(event.item_id, self.target.pk)
        self.assertTrue(
            Notification.objects.filter(event=event, user=self.bob).exists()
        )


class MovingSeveralRaceTest(TransactionTestCase):
    """Several to-dos added from text by different addings, moved together
    while their old list is merged: the move locks their addings' events
    once, in ID order, as the merge does (found 2026-12-11, verification
    round 26: locked per to-do, the second to-do's older event after the
    first's newer one, the two deadlocked)"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        pitch = project("Pitch", members=[self.ada, self.cleo])
        self.fair = project("Fair", members=[self.ada, self.cleo])
        self.launch = ops.create_list(
            project=pitch, title="Launch", creator=self.ada, visible=True
        )
        self.target = ops.create_list(
            project=pitch, title="Target", creator=self.ada, visible=True
        )
        booth = ops.create_list(
            project=self.fair, title="Booth", creator=self.ada, visible=True
        )
        self.inside = ops.create_list(
            project=self.fair, title="Inside", creator=self.ada
        )
        cleo = mentions.syntax(self.cleo)
        ops.add_from_text(self.launch, f"- Call {cleo}\n", actor=self.ada)
        ops.add_from_text(self.launch, f"- Ask {cleo}\n", actor=self.ada)
        self.y = Item.objects.get(title=f"Call {cleo}")
        self.x = Item.objects.get(title=f"Ask {cleo}")
        ops.move_todos_to([self.x, self.y], todolist=booth, actor=self.ada)

    def test_moved_into_an_internal_list_while_merged(self):
        def move():
            ops.move_todos(
                list(Item.objects.filter(pk=self.x.pk))
                + list(Item.objects.filter(pk=self.y.pk)),
                todolist=Item.objects.get(pk=self.inside.pk),
                actor=self.ada,
            )

        race = Race(
            move,
            lambda: ops.merge_list(self.launch, into=self.target, actor=self.ada),
            pause="biwak.activity.notify.still_mentioned",
        )
        self.assertEqual(race.errors, {})
        # Out of Cleo's sight: neither adding tells her, nothing is carried
        for event in Event.objects.filter(action=Action.ADDED_TODOS):
            self.assertEqual(event.item_id, self.launch.pk)
            self.assertNotIn(self.cleo.pk, event.data.get("mentioned", ()))
        self.assertFalse(Notification.objects.filter(user=self.cleo).exists())


class TellingCarriedRaceTest(TransactionTestCase):
    """A carried adding tells the target's watchers after the merge's
    commit, under its event's lock: a trashing emptying it meanwhile
    either waits, deleting what was written, or comes first, and nobody
    is told (found 2026-12-11, verification round 26: read unlocked, the
    target's watcher got a notification for the emptied adding, mailed
    after a restore)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.dan = person("Dan")
        pitch = project("Pitch", members=[self.ada, self.bob, self.dan])
        self.launch = ops.create_list(project=pitch, title="Launch", creator=self.ada)
        self.target = ops.create_list(project=pitch, title="Target", creator=self.ada)
        subscribe(self.bob, self.launch)
        subscribe(self.dan, self.target)
        ops.add_from_text(self.launch, "- One\n", actor=self.ada)
        self.one = Item.objects.get(title="One")
        # The merge's own telling after its commit held back for the race
        self.carried = []
        with patch("biwak.items.operations._tell_carried", self.carried.append):
            ops.merge_list(self.launch, into=self.target, actor=self.ada)
        self.assertEqual(len(self.carried), 1)

    def test_trashed_while_telling(self):
        race = Race(
            lambda: ops._tell_carried(self.carried[0]),
            lambda: ops.trash(Item.objects.get(pk=self.one.pk), actor=self.ada),
            pause="biwak.activity.notify.notify",
            waits=False,
        )
        self.assertEqual(race.errors, {})
        adding = Notification.objects.filter(
            user=self.dan, event__action=Action.ADDED_TODOS
        )
        self.assertFalse(adding.exists())
        self.assertTrue(race.waited)
        # Restored: told of the restore (watching), not of the adding
        ops.restore(Item.objects.get(pk=self.one.pk), actor=self.ada)
        self.assertFalse(adding.exists())
