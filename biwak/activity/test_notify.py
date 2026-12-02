import datetime as dt

from django.core import mail
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import NotificationLevel
from biwak.activity import lantern, mails, mentions
from biwak.activity.mails import _deliverable, send_mails
from biwak.activity.models import (
    Action,
    Event,
    LevelOverride,
    Mention,
    Notification,
    Subscription,
)
from biwak.activity.notify import (
    effective_level,
    everybody,
    notify,
    notify_people,
    told_by_default,
    told_line,
    who_can_see,
)
from biwak.activity.operations import (
    record,
    set_level_override,
    subscribe,
    unsubscribe,
)
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects import operations as project_ops
from biwak.test_utils import external, organization, person, project, watching_unseen


class NotifyTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Visible", creator=self.ada
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )

    def fresh(self):
        return Item.objects.select_related("todo").get(pk=self.todo.pk)

    def told(self, run):
        """Runs ``run`` and the notifications after the commit; who was told"""
        before = set(Notification.objects.values_list("pk", flat=True))
        with self.captureOnCommitCallbacks(execute=True):
            run()
        return {
            n.user
            for n in Notification.objects.exclude(pk__in=before).select_related("user")
        }

    def test_comment(self):
        subscribe(self.bob, self.todo)
        subscribe(self.cleo, self.todo)
        told = self.told(
            lambda: ops.add_comment(self.todo, author=self.ada, content="Hi")
        )
        self.assertEqual(told, {self.bob, self.cleo})
        # Never the actor
        told = self.told(
            lambda: ops.add_comment(self.todo, author=self.bob, content="Hi")
        )
        self.assertEqual(told, {self.ada, self.cleo})

    def test_client_not_told_about_internal_items(self):
        subscribe(self.cleo, self.secret)  # e.g. before it was hidden
        subscribe(self.bob, self.secret)
        told = self.told(
            lambda: ops.add_comment(self.secret, author=self.ada, content="Hi")
        )
        self.assertEqual(told, {self.bob})

    def test_lost_access(self):
        """Visibility is checked when notifying, not when subscribing"""
        subscribe(self.cleo, self.todo)
        subscribe(self.bob, self.todo)
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        told = self.told(
            lambda: ops.add_comment(self.todo, author=self.ada, content="Hi")
        )
        self.assertEqual(told, {self.bob})
        limited = project("Salaries", members=[self.ada, self.bob], all_access=False)
        salaries = ops.create_list(project=limited, title="2027", creator=self.ada)
        subscribe(self.bob, salaries)
        project_ops.remove_member(limited, self.bob, actor=self.ada)
        subscribe(self.bob, salaries)  # even if the subscription stayed
        self.assertEqual(
            self.told(lambda: ops.update_list(salaries, actor=self.ada, title="X")),
            set(),
        )

    def test_inactive_not_told(self):
        subscribe(self.bob, self.todo)
        self.bob.is_active = False
        self.bob.save()
        self.assertEqual(
            self.told(lambda: ops.add_comment(self.todo, author=self.ada, content="x")),
            set(),
        )

    def test_created_tells_container_subscribers(self):
        subscribe(self.bob, self.shared)
        told = self.told(
            lambda: ops.create_todo(todolist=self.shared, title="New", creator=self.ada)
        )
        self.assertEqual(told, {self.bob})

    def test_assigned_and_completed(self):
        told = self.told(lambda: ops.assign(self.todo, [self.bob], actor=self.ada))
        self.assertEqual(told, {self.bob})
        told = self.told(lambda: ops.complete(self.todo, actor=self.bob))
        self.assertEqual(told, {self.ada})
        told = self.told(lambda: ops.reopen(self.todo, actor=self.ada))
        self.assertEqual(told, {self.bob})

    def test_other_events(self):
        subscribe(self.bob, self.shared)
        subscribe(self.bob, self.todo)
        self.assertTrue(
            self.told(
                lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada)
            )
        )
        # Moving tells nobody (decided 2026-11-22, specs/handover.md) but
        # the watchers of the list it comes into (decided 2026-11-28,
        # ``WatchingListsTest``): Bob subscribed to it, not watching it
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=self.shared)
        # Each read as a request would (an instance from before the switch
        # is refused as moved meanwhile, verification round 6)
        for action in [
            lambda: ops.move_todo(self.fresh(), todolist=self.internal, actor=self.ada),
            lambda: ops.move_todo(self.fresh(), todolist=self.shared, actor=self.ada),
        ]:
            with self.subTest(action=action):
                self.assertEqual(self.told(action), set())
        # Trashed: nobody can see it any more, nobody is told
        self.assertEqual(self.told(lambda: ops.trash(self.todo, actor=self.ada)), set())
        self.assertEqual(
            self.told(lambda: ops.restore(self.todo, actor=self.ada)), {self.bob}
        )

    def test_archiving_a_list_notifies_nobody(self):
        subscribe(self.bob, self.shared)
        self.assertEqual(
            self.told(lambda: ops.archive(self.shared, actor=self.ada)), set()
        )
        self.assertEqual(
            self.told(lambda: ops.unarchive(self.shared, actor=self.ada)), set()
        )

    def test_project_events_notify_nobody(self):
        dan = person("Dan")
        self.assertEqual(
            self.told(
                lambda: project_ops.add_member(self.project, dan, actor=self.ada)
            ),
            set(),
        )
        event = record(actor=self.ada, action=Action.JOINED, project=self.project)
        self.assertEqual(notify(event.pk), [])

    def test_subscribed_means_everything(self):
        """Subscribing is the switch (specs/notifications.md, "Subscriptions"): whatever
        the level, a subscriber is told about everything on the item; not
        subscribed, nothing but a mention"""
        comment = lambda: ops.add_comment(self.todo, author=self.ada, content="x")  # noqa: E731
        for level in NotificationLevel:
            edit = lambda level=level: ops.update_todo(  # noqa: E731
                self.todo, actor=self.ada, title=f"New {level}"
            )
            with self.subTest(level=level):
                self.bob.notification_level = level
                self.bob.save()
                subscribe(self.bob, self.todo)
                self.assertEqual(self.told(comment), {self.bob})
                Notification.objects.all().delete()
                self.assertEqual(self.told(edit), {self.bob})
                Notification.objects.all().delete()
                unsubscribe(self.bob, self.todo)
                self.assertEqual(self.told(comment), set())

    def test_mentions_on_every_level(self):
        """Mentions are someone deliberately asking for you (decided
        2026-11-22): they tell and subscribe on every level"""
        mention = lambda: ops.add_comment(  # noqa: E731
            self.todo, author=self.ada, content=mentions.syntax(self.bob)
        )
        for level in NotificationLevel:
            with self.subTest(level=level):
                self.bob.notification_level = level
                self.bob.save()
                Mention.objects.all().delete()
                Subscription.objects.filter(user=self.bob).delete()
                self.assertEqual(self.told(mention), {self.bob})
                # Subscribed by it: the next comment tells them
                self.assertEqual(
                    self.told(
                        lambda: ops.add_comment(self.todo, author=self.ada, content="x")
                    ),
                    {self.bob},
                )

    def test_what_they_do_subscribes_them_on_concerns_me(self):
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        comment = lambda: ops.add_comment(self.todo, author=self.ada, content="x")  # noqa: E731
        self.assertEqual(self.told(comment), set())
        # Commenting
        ops.add_comment(self.todo, author=self.bob, content="me too")
        self.assertEqual(self.told(comment), {self.bob})
        # Being assigned, and told so
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        self.assertEqual(
            self.told(lambda: ops.assign(other, [self.bob], actor=self.ada)),
            {self.bob},
        )
        self.assertEqual(
            self.told(lambda: ops.complete(other, actor=self.ada)), {self.bob}
        )

    def test_new_to_dos_in_a_list_by_its_level(self):
        """Subscribed to a list, the level for it decides whether a new to-do
        in it tells the person: "everything" does, the others don't"""
        subscribe(self.bob, self.shared)
        new = lambda: ops.create_todo(  # noqa: E731
            todolist=self.shared, title="New", creator=self.ada
        )
        self.assertEqual(self.told(new), {self.bob})
        LevelOverride.objects.create(
            user=self.bob, project=self.project, level=NotificationLevel.CONCERNS_ME
        )
        self.assertEqual(self.told(new), set())
        # The list's level wins over the project's
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=self.shared)
        self.assertEqual(effective_level(self.bob, self.todo), "everything")
        self.assertEqual(self.told(new), {self.bob})
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=self.shared)
        self.assertEqual(self.told(new), set())
        # Mentioned in the new one: told
        self.assertEqual(
            self.told(
                lambda: ops.create_todo(
                    todolist=self.shared,
                    title=f"For {mentions.syntax(self.bob)}",
                    creator=self.ada,
                )
            ),
            {self.bob},
        )

    def test_only_lists_have_levels(self):
        with self.assertRaisesMessage(ValueError, "Only lists have a level"):
            set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=self.todo)
        self.assertIsNotNone(
            set_level_override(
                self.bob, NotificationLevel.CONCERNS_ME, item=self.shared
            )
        )

    def test_edits_merge(self):
        subscribe(self.bob, self.todo)
        told = self.told(
            lambda: ops.update_todo(self.todo, actor=self.ada, title="One")
        )
        self.assertEqual(told, {self.bob})
        first = Notification.objects.get()
        self.told(lambda: ops.update_todo(self.todo, actor=self.ada, title="Two"))
        event = Event.objects.get(action=Action.EDITED)
        self.assertEqual(event.data["title"], "Two")
        # Still one, unsent notification, moved forward
        notification = Notification.objects.get()
        self.assertGreater(notification.created_at, first.created_at)
        # Sent (the 30-minute cap): what follows is a new event, Bob is told
        # again (decided 2026-11-28, verification round 3)
        Notification.objects.update(sent_at=timezone.now())
        told = self.told(
            lambda: ops.update_todo(self.todo, actor=self.ada, title="Three")
        )
        self.assertEqual(told, {self.bob})
        self.assertEqual(Event.objects.filter(action=Action.EDITED).count(), 2)
        self.assertEqual(Notification.objects.filter(sent_at=None).count(), 1)
        # Which merges as usual
        self.told(lambda: ops.update_todo(self.todo, actor=self.ada, title="Four"))
        self.assertEqual(Event.objects.filter(action=Action.EDITED).count(), 2)
        self.assertEqual(Notification.objects.count(), 2)
        # After 10 minutes, or by someone else, a new event
        Event.objects.filter(action=Action.EDITED).update(
            created_at=timezone.now() - dt.timedelta(minutes=11)
        )
        ops.update_todo(self.todo, actor=self.ada, title="Five")
        ops.update_todo(self.todo, actor=self.bob, title="Six")
        self.assertEqual(Event.objects.filter(action=Action.EDITED).count(), 4)

    def test_a_mention_removed_within_a_merged_edit_doesnt_count(self):
        """The event's mentions follow the text after its last merged
        change (consistent, 2026-11-28); who was told only of the mention
        isn't told any more (decided 2026-12-02), not even by the edits
        merged later, though still subscribed"""
        dan = person("Dan")
        project_ops.add_member(self.project, dan, actor=self.ada)
        self.told(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"Ask {mentions.syntax(self.bob)}"
            )
        )
        event = Event.objects.get(action=Action.EDITED)
        self.assertEqual(event.data["mentioned"], [self.bob.pk])
        self.told(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"Ask {mentions.syntax(dan)}"
            )
        )
        event.refresh_from_db()
        self.assertEqual(event.data["mentioned"], [dan.pk])
        self.assertEqual(event.data["unmentioned"], [self.bob.pk])
        self.assertFalse(
            Notification.objects.filter(user=self.bob, event=event).exists()
        )
        self.assertTrue(Subscription.objects.filter(user=self.bob, item=self.todo))
        self.told(lambda: ops.update_todo(self.todo, actor=self.ada, notes="Ask"))
        event.refresh_from_db()
        self.assertNotIn("mentioned", event.data)
        self.assertEqual(event.data["unmentioned"], [self.bob.pk, dan.pk])
        self.assertFalse(Notification.objects.filter(event=event).exists())

    def test_one_unsent_notification_per_person_and_event(self):
        """Two notify() at once (two quick edits merged into one event) can't
        tell anybody twice: the database refuses a second unsent one"""
        subscribe(self.bob, self.todo)
        self.told(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        notification = Notification.objects.get(user=self.bob)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(user=self.bob, event=notification.event)
        # Once sent, the next one may come
        Notification.objects.update(sent_at=timezone.now())
        Notification.objects.create(user=self.bob, event=notification.event)

    def test_notify_people(self):
        """Those told by default, and the people added who can see it"""
        message = ops.create_message(
            project=self.project, title="News", creator=self.ada
        )
        # Bob wants everything; Cleo can't see the internal message
        self.assertEqual(
            set(
                Subscription.objects.filter(item=message).values_list("user", flat=True)
            ),
            {self.ada.pk, self.bob.pk},
        )
        unsubscribe(self.bob, message)
        self.assertEqual(
            notify_people(message, also=[self.bob, self.cleo], actor=self.ada),
            [self.bob],
        )

    def test_posting_per_level(self):
        """Posting tells those on "everything" (specs/notifications.md,
        "Subscriptions"); people added by name whatever their level"""
        dan, eve = person("Dan"), person("Eve")
        for user in [dan, eve]:
            project_ops.add_member(
                self.project, user, actor=self.ada, notify=project_ops.NOTIFY_DEFAULT
            )
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        project_ops.set_notify_choice(
            self.project, dan, project_ops.NOTIFY_TAGGED, actor=self.ada
        )
        # Bob's own level is "concerns me", but the project's choice "notified
        # by default" (adding him stored it) wins
        LevelOverride.objects.filter(user=self.bob).delete()
        told = self.told(
            lambda: ops.create_message(
                project=self.project, title="News", creator=self.ada, visible=True
            )
        )
        self.assertEqual(told, {self.cleo, eve})
        message = Item.objects.get(title="News")
        self.assertEqual(
            notify_people(message, also=[self.bob, dan], actor=self.ada),
            [self.cleo, eve, self.bob, dan],
        )


class RemovedMentionsTest(TestCase):
    """A mention removed before its mail sends none, unless the event tells
    the person anyway; mailed, nothing changes (decided 2026-12-02 by the
    user)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.dan = person("Dan", notification_level=NotificationLevel.CONCERNS_ME)
        self.project = project(members=[self.ada, self.bob, self.dan])
        todolist = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.todo = ops.create_todo(todolist=todolist, title="Tent", creator=self.ada)

    def run_(self, run):
        with self.captureOnCommitCallbacks(execute=True):
            return run()

    def notes(self, notes, actor=None):
        self.run_(
            lambda: ops.update_todo(self.todo, actor=actor or self.ada, notes=notes)
        )

    def told(self, user, **kwargs):
        return Notification.objects.filter(user=user, **kwargs).count()

    def test_a_message(self):
        """Bob, told by default (on "everything"), keeps his; Dan, told
        only as mentioned, not"""
        from biwak.files import operations as file_ops

        text = f"{mentions.syntax(self.bob)} {mentions.syntax(self.dan)}"
        item = self.run_(
            lambda: ops.create_message(
                project=self.project, title="Hello", creator=self.ada, content=text
            )
        )
        created = Event.objects.get(item=item, action=Action.CREATED)
        self.assertEqual((self.told(self.bob), self.told(self.dan)), (1, 1))
        self.run_(
            lambda: file_ops.update_message(item, actor=self.ada, content="Nobody")
        )
        self.assertEqual(
            (self.told(self.bob, event=created), self.told(self.dan, event=created)),
            (1, 0),
        )
        # The edit tells its subscribers, Dan too: the mention subscribed him
        # (the subscription stays, decided 2026-12-02)
        self.assertEqual(self.told(self.dan, event__action=Action.EDITED), 1)
        created.refresh_from_db()
        self.assertNotIn("mentioned", created.data)
        self.assertEqual(created.data["unmentioned"], [self.dan.pk])

    def test_subscribed_before(self):
        subscribe(self.dan, self.todo)
        self.notes(f"Ask {mentions.syntax(self.dan)}")
        self.notes("Ask")
        self.assertEqual(self.told(self.dan), 1)
        event = Event.objects.get(action=Action.EDITED)
        self.assertNotIn("mentioned", event.data)
        self.assertNotIn("unmentioned", event.data)

    def test_after_the_mail(self):
        self.notes(f"Ask {mentions.syntax(self.dan)}")
        Notification.objects.update(sent_at=timezone.now())
        self.notes("Ask")
        first = Event.objects.filter(action=Action.EDITED).earliest("pk")
        self.assertEqual(self.told(self.dan, event=first, sent_at__isnull=False), 1)
        self.assertEqual(self.told(self.dan, event=first), 1)
        self.assertEqual(first.data["mentioned"], [self.dan.pk])

    def test_after_a_skipped_mail(self):
        """Marked sent without a mail (the to-do trashed at the time) isn't
        mailed: it goes too (found 2026-12-02, verification round 13)"""
        self.notes(f"Ask {mentions.syntax(self.dan)}")
        first = Event.objects.get(action=Action.EDITED)
        self.run_(lambda: ops.trash(self.todo, actor=self.ada))
        self.run_(lambda: send_mails(now=timezone.now() + dt.timedelta(hours=1)))
        self.assertEqual(self.told(self.dan, event=first, skipped=True), 1)
        self.run_(lambda: ops.restore(self.todo, actor=self.ada))
        self.notes("Ask")
        self.assertEqual(self.told(self.dan, event=first), 0)
        first.refresh_from_db()
        self.assertNotIn("mentioned", first.data)

    def test_assigned_meanwhile(self):
        """The assignment tells them; the mention's notification goes"""
        self.notes(f"Ask {mentions.syntax(self.dan)}")
        self.run_(lambda: ops.assign(self.todo, [self.dan], actor=self.ada))
        self.notes("Ask")
        self.assertEqual(
            list(
                Notification.objects.filter(user=self.dan).values_list(
                    "event__action", flat=True
                )
            ),
            [Action.ASSIGNED],
        )

    def test_mentioned_again(self):
        self.notes(f"Ask {mentions.syntax(self.dan)}")
        self.notes("Ask")
        self.notes(f"Ask {mentions.syntax(self.dan)}, please")
        event = Event.objects.get(action=Action.EDITED)
        self.assertEqual(event.data["mentioned"], [self.dan.pk])
        self.assertNotIn("unmentioned", event.data)
        self.assertEqual(self.told(self.dan, event=event), 1)

    def test_brought_back(self):
        """``unmentioned`` leaves out only people whose one reason to be
        told was the mention: commenting, being assigned or subscribing
        later brings them back (decided 2026-12-02 by the user,
        verification round 12)"""
        from biwak.activity.operations import subscribe_oneself, unsubscribe

        def subscribing(todo):
            unsubscribe(self.dan, todo)
            subscribe_oneself(self.dan, todo)

        ways = {
            "commenting": lambda todo: ops.add_comment(
                todo, author=self.dan, content="Me too"
            ),
            "assigned": lambda todo: ops.assign(todo, [self.dan], actor=self.bob),
            "subscribing": subscribing,
        }
        todolist = self.todo.parent
        for way, bring in ways.items():
            with self.subTest(way):
                self.todo = ops.create_todo(
                    todolist=todolist, title=way, creator=self.ada
                )
                self.notes(f"Ask {mentions.syntax(self.dan)}")
                self.notes("Ask")
                event = Event.objects.get(item=self.todo, action=Action.EDITED)
                self.assertEqual(event.data["unmentioned"], [self.dan.pk])
                self.run_(lambda bring=bring: bring(self.todo))
                self.notes("Ask again")
                event.refresh_from_db()
                self.assertNotIn("unmentioned", event.data)
                self.assertEqual(self.told(self.dan, event=event), 1)

    def test_the_api_and_the_page(self):
        from biwak.accounts.models import APIToken

        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")

        def patch(notes):
            return self.run_(
                lambda: self.client.patch(
                    f"/api/v1/todos/{self.todo.pk}/",
                    {"notes": notes},
                    content_type="application/json",
                    headers={"authorization": f"Bearer {secret}"},
                )
            )

        self.assertEqual(patch(f"Ask @{self.dan.email}").status_code, 200)
        self.assertEqual(self.told(self.dan), 1)
        self.assertEqual(patch("Ask").status_code, 200)
        self.assertEqual(self.told(self.dan), 0)
        # The page
        self.client.force_login(self.ada)

        def post(notes):
            return self.run_(
                lambda: self.client.post(
                    reverse("todo_edit", args=[self.todo.pk]),
                    {"form": "todo", "title": "Tent", "notes": notes},
                )
            )

        self.assertEqual(post(f"Ask {mentions.syntax(self.bob)}").status_code, 302)
        self.assertEqual(self.told(self.bob), 1)
        self.assertEqual(post("Ask").status_code, 302)
        self.assertEqual(self.told(self.bob), 0)


class WatchingListsTest(TestCase):
    """Subscribed to a list on "everything" (watching it): subscribed to
    every new to-do in it, told when to-dos move between its groups (a
    board for Kanban; decided 2026-11-26)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob", notification_level=NotificationLevel.CONCERNS_ME)
        self.cleo = person("Cleo", client=True)
        self.dan = person("Dan", notification_level=NotificationLevel.CONCERNS_ME)
        self.project = project(members=[self.ada, self.bob, self.cleo, self.dan])
        self.board = ops.create_list(
            project=self.project, title="Board", creator=self.ada, visible=True
        )
        self.other = ops.create_list(
            project=self.project, title="Other", creator=self.ada
        )
        self.doing = ops.create_group(todolist=self.board.todolist, title="Doing")
        self.done = ops.create_group(todolist=self.board.todolist, title="Done")
        self.todo = ops.create_todo(
            todolist=self.board, title="Fix the login", creator=self.ada
        )

    def told(self, run):
        before = set(Notification.objects.values_list("pk", flat=True))
        with self.captureOnCommitCallbacks(execute=True):
            run()
        return {
            n.user
            for n in Notification.objects.exclude(pk__in=before).select_related("user")
        }

    def watch(self, user):
        set_level_override(user, NotificationLevel.EVERYTHING, item=self.board)

    def move(self, group, *, actor=None, index=None):
        return lambda: ops.move_todo(
            self.todo,
            todolist=self.board,
            group=group,
            index=index,
            actor=actor or self.ada,
        )

    def send(self):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=timezone.now() + dt.timedelta(minutes=15))
        return [m.subject for m in mail.outbox if m.to == [self.bob.email]]

    def test_unwatching_stops_waiting_column_moves(self):
        """Unsubscribing from the list stops the mails waiting about moves
        told only because the person watched it (decided 2026-11-29 by the
        user, verification round 5); not those of a to-do they're
        subscribed to themselves"""
        # Watching after the to-do was created: not subscribed to it
        self.watch(self.bob)
        self.assertEqual(self.told(self.move(self.doing)), {self.bob})
        unsubscribe(self.bob, self.board)
        self.assertEqual(self.send(), [])

    def test_unwatching_keeps_moves_of_subscribed_to_dos(self):
        self.watch(self.bob)
        subscribe(self.bob, self.todo)
        self.assertEqual(self.told(self.move(self.doing)), {self.bob})
        unsubscribe(self.bob, self.board)
        self.assertEqual(self.send(), ["[Website] Fix the login"])

    def test_everything_for_a_list_subscribes_to_it(self):
        self.watch(self.bob)
        self.assertTrue(
            Subscription.objects.filter(user=self.bob, item=self.board).exists()
        )
        # Back to "only what concerns me" doesn't unsubscribe (additive)
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=self.board)
        self.assertTrue(
            Subscription.objects.filter(user=self.bob, item=self.board).exists()
        )

    def subscribers(self, item):
        return set(
            Subscription.objects.filter(item=item).values_list("user", flat=True)
        )

    def test_watchers_are_subscribed_to_to_dos_moved_in(self):
        """From another list or project, like new to-dos, those who see them
        (decided 2026-11-28)"""
        self.watch(self.bob)
        subscribe(self.dan, self.board)
        moved = ops.create_todo(todolist=self.other, title="Moved", creator=self.ada)
        ops.move_todos([moved], todolist=self.board, actor=self.ada)
        self.assertEqual(self.subscribers(moved), {self.ada.pk, self.bob.pk})
        # Not after unsubscribing from the to-do
        unsubscribe(self.bob, moved)
        ops.move_todos([moved], todolist=self.other, actor=self.ada)
        ops.move_todos([moved], todolist=self.board, actor=self.ada)
        self.assertEqual(self.subscribers(moved), {self.ada.pk})
        # From another project
        elsewhere = project(members=[self.ada, self.bob], name="Elsewhere")
        there = ops.create_list(project=elsewhere, title="There", creator=self.ada)
        moved = ops.create_todo(todolist=there, title="Far", creator=self.ada)
        ops.move_todos_to([moved], todolist=self.board, actor=self.ada)
        self.assertEqual(self.subscribers(moved), {self.ada.pk, self.bob.pk})
        # Watchers who can't see it aren't subscribed
        watching_unseen(self.cleo, self.other)
        ops.move_todos([self.todo], todolist=self.other, actor=self.ada)
        self.assertNotIn(self.cleo.pk, self.subscribers(self.todo))

    def test_watchers_are_subscribed_to_to_dos_added_from_text(self):
        """And told once, by the list's event (decided 2026-11-28)"""
        self.watch(self.bob)
        watching_unseen(self.cleo, self.other)
        told = self.told(
            lambda: ops.add_from_text(self.board, "- One\n- Two", actor=self.ada)
        )
        self.assertIn(self.bob, told)
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        for title in ["One", "Two"]:
            todo = Item.objects.get(title=title)
            self.assertEqual(self.subscribers(todo), {self.ada.pk, self.bob.pk})
        self.told(lambda: ops.add_from_text(self.other, "- Three", actor=self.ada))
        todo = Item.objects.get(title="Three")
        self.assertEqual(self.subscribers(todo), {self.ada.pk})

    def test_added_from_text_tells_the_watchers_only(self):
        """Like new to-dos one by one, not list subscribers on "only what
        concerns me" (decided 2026-11-28)"""
        self.watch(self.bob)
        subscribe(self.dan, self.board)
        told = self.told(
            lambda: ops.add_from_text(self.board, "- One\n- Two", actor=self.ada)
        )
        self.assertEqual(told, {self.bob})

    def test_watchers_are_subscribed_to_new_to_dos(self):
        self.watch(self.bob)
        # Subscribed to the list on "only what concerns me": not watching
        subscribe(self.dan, self.board)
        with self.captureOnCommitCallbacks(execute=True):
            new = ops.create_todo(todolist=self.board, title="New", creator=self.ada)
        self.assertEqual(
            set(Subscription.objects.filter(item=new).values_list("user", flat=True)),
            {self.ada.pk, self.bob.pk},
        )
        # So they hear what happens on it later
        self.assertEqual(
            self.told(lambda: ops.add_comment(new, author=self.ada, content="Hi")),
            {self.bob},
        )
        # Not if they unsubscribed from the list
        unsubscribe(self.bob, self.board)
        new = ops.create_todo(todolist=self.board, title="New", creator=self.ada)
        self.assertFalse(Subscription.objects.filter(user=self.bob, item=new).exists())

    def test_watchers_who_cant_see_the_to_do_arent_subscribed(self):
        watching_unseen(self.cleo, self.other)
        new = ops.create_todo(todolist=self.other, title="Secret", creator=self.ada)
        self.assertFalse(Subscription.objects.filter(user=self.cleo, item=new).exists())

    def test_moving_between_groups_tells_subscribers_and_watchers(self):
        subscribe(self.dan, self.todo)
        # Watching the list, not subscribed to the to-do (older than that)
        self.watch(self.bob)
        # Cleo is on "everything" (test_utils)
        subscribe(self.cleo, self.board)
        self.assertFalse(
            Subscription.objects.filter(user=self.bob, item=self.todo).exists()
        )
        self.assertEqual(
            self.told(self.move(self.doing)), {self.bob, self.cleo, self.dan}
        )
        # Never the actor; Ada created it
        self.assertEqual(
            self.told(self.move(self.done, actor=self.bob)),
            {self.ada, self.cleo, self.dan},
        )
        # Not a list subscriber on "only what concerns me"
        set_level_override(self.cleo, NotificationLevel.CONCERNS_ME, item=self.board)
        self.assertEqual(
            self.told(self.move(None, actor=self.dan)), {self.ada, self.bob}
        )

    def test_unsubscribing_from_the_to_do_stops_its_moves(self):
        """Unsubscribing is how to stop hearing about one item: also about
        its moves as the list's watcher (decided 2026-11-28)"""
        self.watch(self.bob)
        unsubscribe(self.bob, self.todo)
        self.assertEqual(self.told(self.move(self.doing)), set())
        # The list's other to-dos still tell, also when not subscribed
        self.todo = ops.create_todo(todolist=self.board, title="New", creator=self.ada)
        Subscription.objects.filter(user=self.bob, item=self.todo).delete()
        self.assertEqual(self.told(self.move(self.doing)), {self.bob})

    def test_reordering_within_a_group_tells_nobody(self):
        subscribe(self.dan, self.todo)
        self.watch(self.bob)
        ops.create_todo(todolist=self.board, title="Second", creator=self.ada)
        self.assertEqual(self.told(self.move(None, index=1)), set())

    def test_moving_into_another_list_tells_its_watchers(self):
        """Those watching the list it comes into who see it, nobody else,
        never the mover (decided 2026-11-28)"""
        eve = person("Eve")
        project_ops.add_member(self.project, eve, actor=self.ada)
        subscribe(self.dan, self.todo)
        # Subscribed to the list on "only what concerns me": not watching
        subscribe(self.dan, self.other)
        # Watching the list it leaves
        self.watch(self.bob)
        for user in [self.ada, eve]:
            set_level_override(user, NotificationLevel.EVERYTHING, item=self.other)
        # Cleo can't see the internal list
        watching_unseen(self.cleo, self.other)

        def into_other():
            ops.move_todo(self.todo, todolist=self.other, actor=self.ada)

        self.assertEqual(self.told(into_other), {eve})
        notification = Notification.objects.get(user=eve)
        self.assertEqual(
            mails.describe(notification.event, eve), "Ada Example moved it to Other."
        )
        # Not after unsubscribing from the to-do (like moves between groups)
        ops.move_todo(self.todo, todolist=self.board, actor=self.ada)
        unsubscribe(eve, self.todo)
        self.assertEqual(self.told(into_other), set())

    def test_moving_into_a_list_and_back_tells_nobody(self):
        """Each list's watchers hear one half of it: the move in and the
        move back cancel out across them, in the lantern and in mails
        (decided 2026-11-28 by the user, verification round 2); the
        subscriptions the move gave stay"""
        eve = person("Eve")
        project_ops.add_member(self.project, eve, actor=self.ada)
        self.watch(self.bob)
        set_level_override(eve, NotificationLevel.EVERYTHING, item=self.other)

        def there_and_back():
            ops.move_todo(self.todo, todolist=self.other, actor=self.ada)
            ops.move_todo(self.todo, todolist=self.board, actor=self.ada)

        self.assertEqual(self.told(there_and_back), {self.bob, eve})
        self.assertTrue(Subscription.objects.filter(user=eve, item=self.todo).exists())
        for user in [self.bob, eve]:
            unread = list(
                Notification.objects.filter(user=user).select_related("event__item")
            )
            self.assertEqual(_deliverable(unread, user), [], user)
        self.assertEqual(
            mails.send_mails(now=timezone.now() + dt.timedelta(minutes=11)), 0
        )
        self.assertFalse(Notification.objects.filter(user__in=[self.bob, eve]))

    def test_moved_back_by_someone_else_tells_nobody(self):
        """Whoever made the moves (decided 2026-11-28 by the user,
        verification round 3: Ada's move in and Dan's move back told both
        lists' watchers)"""
        eve = person("Eve")
        project_ops.add_member(self.project, eve, actor=self.ada)
        self.watch(self.bob)
        set_level_override(eve, NotificationLevel.EVERYTHING, item=self.other)

        def there_and_back():
            ops.move_todo(self.todo, todolist=self.other, actor=self.ada)
            ops.move_todo(self.todo, todolist=self.board, actor=self.dan)

        self.assertEqual(self.told(there_and_back) & {self.bob, eve}, {self.bob, eve})
        for user in [self.bob, eve]:
            unread = list(
                Notification.objects.filter(user=user).select_related("event__item")
            )
            self.assertEqual(_deliverable(unread, user), [], user)
            self.assertEqual(lantern.unread_count(user), 0, user)

    def test_moved_back_by_someone_else_later_tells(self):
        """Not within the window: news to the watchers of both lists"""
        eve = person("Eve")
        project_ops.add_member(self.project, eve, actor=self.ada)
        self.watch(self.bob)
        set_level_override(eve, NotificationLevel.EVERYTHING, item=self.other)
        self.told(lambda: ops.move_todo(self.todo, todolist=self.other, actor=self.ada))
        Event.objects.filter(action=Action.MOVED).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        self.told(lambda: ops.move_todo(self.todo, todolist=self.board, actor=self.dan))
        for user in [self.bob, eve]:
            unread = list(
                Notification.objects.filter(user=user).select_related("event__item")
            )
            self.assertEqual(len(_deliverable(unread, user)), 1, user)

    def test_moving_back_later_tells(self):
        """Not within the window: the move back is news to the watchers of
        the list it came back to"""
        eve = person("Eve")
        project_ops.add_member(self.project, eve, actor=self.ada)
        self.watch(self.bob)
        set_level_override(eve, NotificationLevel.EVERYTHING, item=self.other)
        self.told(lambda: ops.move_todo(self.todo, todolist=self.other, actor=self.ada))
        Event.objects.filter(action=Action.MOVED).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        self.told(lambda: ops.move_todo(self.todo, todolist=self.board, actor=self.ada))
        unread = list(
            Notification.objects.filter(user=self.bob).select_related("event__item")
        )
        self.assertEqual(len(_deliverable(unread, self.bob)), 1)

    def test_moving_back_is_not_mailed(self):
        """Into "Doing" and back out: nothing to tell, whether the moves
        merged into one event or not"""
        subscribe(self.dan, self.todo)

        def notifications():
            return list(
                Notification.objects.filter(user=self.dan).select_related("event__item")
            )

        for group in [self.doing, None]:
            self.told(self.move(group))
        self.assertEqual(len(notifications()), 1)
        self.assertEqual(_deliverable(notifications(), self.dan), [])
        # Separate events (more than 10 minutes apart, not merged)
        Notification.objects.all().delete()
        Event.objects.filter(action=Action.MOVED).delete()
        for group in [self.doing, None]:
            self.told(self.move(group))
            Event.objects.filter(action=Action.MOVED).update(
                created_at=timezone.now() - dt.timedelta(hours=1)
            )
        self.assertEqual(len(notifications()), 2)
        self.assertEqual(_deliverable(notifications(), self.dan), [])
        # Moved on: told
        self.told(self.move(self.done))
        self.assertEqual(len(_deliverable(notifications(), self.dan)), 1)


class ToldByDefaultTest(TestCase):
    """Whom something new tells without the poster choosing (decided
    2026-11-21: additive): the container's subscribers and those on
    "everything", who see it, never the poster"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.dan = person("Dan")
        self.project = project(members=[self.ada, self.bob, self.cleo, self.dan])
        for user in [self.bob, self.cleo, self.dan]:
            user.notification_level = NotificationLevel.CONCERNS_ME
            user.save()
        self.folder = ops.create_folder(
            project=self.project, title="Minutes", creator=self.ada, visible=True
        )

    def test_the_level_and_the_folders_subscribers(self):
        self.assertEqual(
            told_by_default(self.project, self.folder, visible=True, actor=self.bob),
            [self.ada],
        )
        subscribe(self.dan, self.folder)
        subscribe(self.cleo, self.folder)
        self.assertEqual(
            told_by_default(self.project, self.folder, visible=True, actor=self.bob),
            [self.ada, self.cleo, self.dan],
        )
        # Never the poster; clients only what they see
        self.assertEqual(
            told_by_default(self.project, self.folder, visible=False, actor=self.ada),
            [self.dan],
        )

    def test_creating_a_folder_doesnt_subscribe_its_creator(self):
        """Creating a folder is housekeeping, not following it: on "only
        what concerns me" its creator isn't told about new files (decided
        2026-11-22)"""
        folder = ops.create_folder(
            project=self.project, title="Drafts", creator=self.bob
        )
        self.assertFalse(Subscription.objects.filter(item=folder).exists())
        self.assertEqual(
            told_by_default(self.project, folder, visible=False, actor=self.dan),
            [self.ada],  # on "everything"
        )

    def test_posting_into_the_folder_tells_them(self):
        subscribe(self.dan, self.folder)
        with self.captureOnCommitCallbacks(execute=True):
            ops.create_doc(
                project=self.project,
                title="Notes",
                creator=self.bob,
                parent=self.folder,
            )
        self.assertEqual(
            set(Notification.objects.values_list("user", flat=True)),
            {self.ada.pk, self.dan.pk},
        )

    def test_the_line(self):
        people = [self.ada, self.bob, self.cleo, self.dan]
        self.assertEqual(
            told_line([], self.project, self.ada),
            "Nobody is told unless you add people.",
        )
        self.assertEqual(
            told_line(people[:3], self.project, self.dan),
            "Ada, Bob and Cleo will be told.",
        )
        self.assertEqual(
            told_line(people, self.project, self.dan),
            "Ada, Bob and 2 others will be told.",
        )
        # Names the poster may know: a client knows the members only
        outsider = person("Eve")
        self.assertEqual(
            told_line([outsider, self.ada], self.project, self.cleo),
            "Ada and 1 other will be told.",
        )


class EverybodyTest(TestCase):
    """The members on "everything" who see it, also before the item exists
    (``told_by_default()``)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        # Own staff see all-access projects, but aren't members
        person("Dan")

    def test_members_who_see_it(self):
        self.assertEqual(
            set(everybody(self.project, visible=False)), {self.ada, self.bob}
        )
        self.assertEqual(
            set(everybody(self.project, visible=True)),
            {self.ada, self.bob, self.cleo},
        )

    def test_on_everything_only(self):
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        set_level_override(
            self.cleo, NotificationLevel.CONCERNS_ME, project=self.project
        )
        self.assertEqual(everybody(self.project, visible=True), [self.ada])

    def test_the_level_of_the_container(self):
        todolist = ops.create_list(
            project=self.project, title="Plans", creator=self.ada
        )
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=todolist)
        self.assertEqual(
            set(everybody(self.project, todolist, visible=False)), {self.ada}
        )
        # The same as posting into it
        todo = ops.create_todo(todolist=todolist, title="One", creator=self.ada)
        self.assertEqual(everybody(self.project, todo, visible=False), [self.ada])


class WhoCanSeeTest(TestCase):
    def test_the_same_as_visible_to(self):
        """``who_can_see()`` restates ``Item.objects.visible_to()`` for
        everybody at once: both agree for every kind of person, project,
        switch and status"""
        ada = person("Ada")  # staff, member of both
        bob = person("Bob")  # staff, member of none
        cleo = person("Cleo", client=True)  # client, member of both
        dan = person("Dan", client=True)  # client, member of none
        eve = person("Eve", is_active=False)  # inactive staff, member
        fay = person("Fay", client=True, is_active=False)  # inactive client
        own = organization("Example Team", is_own=True)
        gus = person("Gus", organization=own)  # own staff, member of none
        pia = external("Pia")  # an external, member of both
        pat = external("Pat")  # an external, member of none
        people = [ada, bob, cleo, dan, eve, fay, gus, pia, pat]
        items = []
        for all_access in [True, False]:
            p = project(
                f"All access {all_access}",
                members=[ada, cleo, eve, fay, pia],
                all_access=all_access,
            )
            for visible in [True, False]:
                todolist = ops.create_list(
                    project=p, title="List", creator=ada, visible=visible
                )
                todo = ops.create_todo(todolist=todolist, title="To-do", creator=ada)
                trashed = ops.create_todo(todolist=todolist, title="Gone", creator=ada)
                ops.trash(trashed, actor=ada)
                folder = ops.create_folder(
                    project=p, title="Folder", creator=ada, visible=visible
                )
                # Drafts: only their creator's (decided 2026-11-29 by the
                # user, verification round 5)
                draft = ops.create_draft(project=p, parent=folder, creator=pia)
                items += [todolist, todo, trashed, folder, draft]
        for item in Item.objects.filter(pk__in=[i.pk for i in items]):
            with self.subTest(item=item, project=item.project):
                self.assertEqual(
                    set(who_can_see(item)),
                    {
                        user
                        for user in people
                        if Item.objects
                        .visible_to(user, drafts=True)
                        .filter(pk=item.pk)
                        .exists()
                    },
                )


class QueriesTest(TestCase):
    """notify() and checking again when sending don't grow with the people
    told or the items of a digest"""

    def queries(self, run):
        with CaptureQueriesContext(connection) as queries:
            run()
        return len(queries)

    def test_notify(self):
        ada = person("Ada")
        p = project(members=[ada])
        todolist = ops.create_list(project=p, title="List", creator=ada)
        todo = ops.create_todo(todolist=todolist, title="To-do", creator=ada)
        counts = []
        for count in [2, 8]:
            for n in range(count):
                user = person(f"P{count}x{n}")
                subscribe(user, todo)
                if n % 2:
                    user.notification_level = NotificationLevel.CONCERNS_ME
                    user.save()
                    set_level_override(
                        user, NotificationLevel.EVERYTHING, item=todolist
                    )
            ops.add_comment(todo, author=ada, content="Hi")
            event = Event.objects.latest("pk")
            counts.append(self.queries(lambda event=event: notify(event.pk)))
            self.assertEqual(
                Notification.objects.filter(event=event).count(),
                Subscription.objects.filter(item=todo).exclude(user=ada).count(),
            )
            Subscription.objects.filter(item=todo).exclude(user=ada).delete()
        self.assertEqual(counts[0], counts[1])

    def test_deliverable(self):
        ada, bob = person("Ada"), person("Bob")
        p = project(members=[ada, bob])
        counts = []
        for count in [2, 8]:
            todolist = ops.create_list(project=p, title="List", creator=ada)
            todos = [
                ops.create_todo(todolist=todolist, title=f"T{n}", creator=ada)
                for n in range(count)
            ]
            # A level changed since doesn't hold the mail back (subscribing
            # is the switch), a hidden item does
            set_level_override(bob, NotificationLevel.CONCERNS_ME, item=todolist)
            ops.trash(todos[0], actor=ada)
            events = [
                record(actor=ada, action=Action.EDITED, project=p, item=todo)
                for todo in todos
            ]
            notifications = [Notification(user=bob, event=event) for event in events]
            counts.append(self.queries(lambda n=notifications: _deliverable(n, bob)))
            self.assertEqual(len(_deliverable(notifications, bob)), count - 1)
        self.assertEqual(counts[0], counts[1])


class OnlyListsHaveLevelsMigrationTest(TestCase):
    def test_overrides_of_other_items_go(self):
        """specs/notifications.md, "Subscriptions": projects' and lists' stay"""
        from importlib import import_module

        from django.apps import apps

        migration = import_module(
            "biwak.activity.migrations.0015_only_lists_have_levels"
        )
        ada = person("Ada")
        p = project(members=[ada])
        todolist = ops.create_list(project=p, title="List", creator=ada)
        todo = ops.create_todo(todolist=todolist, title="To-do", creator=ada)
        message = ops.create_message(project=p, title="News", creator=ada)
        for item in [todolist, todo, message]:
            LevelOverride.objects.create(user=ada, item=item, level="concerns_me")
        LevelOverride.objects.create(user=ada, project=p, level="concerns_me")
        migration.forward(apps, None)
        self.assertEqual(
            set(LevelOverride.objects.values_list("item", "project")),
            {(todolist.pk, None), (None, p.pk)},
        )
