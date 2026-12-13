"""Push notifications (specs/web-push.md): mentions and assignments only,
after the mails' merge window, not when read, not in quiet hours or while
away, only what the person may see; the browsers' push services stubbed"""

import base64
import datetime as dt
import json
from io import StringIO
from unittest.mock import Mock, patch

import time_machine
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from pywebpush import WebPushException

from biwak.accounts.models import PushSubscription
from biwak.activity import lantern, mentions, push, reading
from biwak.activity.models import Action, Notification
from biwak.activity.operations import subscribe
from biwak.activity.test_mails import MailsBase
from biwak.activity.test_quiet_hours import at
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_utils import person


def _keys():
    """A VAPID key pair: the private key as PEM, the public one as the
    browsers take it (base64url of the uncompressed point)"""
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    point = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return pem, base64.urlsafe_b64encode(point).decode().rstrip("=")


_PRIVATE, _PUBLIC = _keys()
KEYS = {
    "WEBPUSH_VAPID_PUBLIC_KEY": _PUBLIC,
    "WEBPUSH_VAPID_PRIVATE_KEY": _PRIVATE,
    "WEBPUSH_SUBJECT": "mailto:biwak@example.org",
}


def subscribe_device(user, name="phone", **kwargs):
    return PushSubscription.objects.create(
        user=user,
        endpoint=f"https://push.example.org/{user.pk}/{name}",
        p256dh="BKeyOfTheDevice",
        auth="secret",
        user_agent="Mozilla/5.0 (iPhone) Safari",
        **kwargs,
    )


@override_settings(**KEYS)
class PushBase(MailsBase):
    def setUp(self):
        super().setUp()
        self.start = timezone.now()
        self.phone = subscribe_device(self.bob, created_at=self.start)
        self.webpush = patch("pywebpush.webpush").start()
        self.addCleanup(patch.stopall)

    def later(self, minutes=11):
        return timezone.now() + dt.timedelta(minutes=minutes)

    def mention(self, who, item=None, author=None):
        self.act(
            lambda: ops.add_comment(
                item or self.todo,
                author=author or self.ada,
                content=f"Can you check the poles, {mentions.syntax(who)}?",
            )
        )

    def pushed(self):
        """The payloads pushed, per endpoint"""
        pushes = [
            (call.args[0]["endpoint"], json.loads(call.kwargs["data"]))
            for call in self.webpush.call_args_list
        ]
        self.webpush.reset_mock()
        return pushes


class WhatPushesTest(PushBase):
    def test_a_mention_after_the_merge_window(self):
        self.mention(self.bob)
        self.assertEqual(push.send_due(self.later(9)), 0)
        self.assertEqual(self.pushed(), [])
        self.assertEqual(push.send_due(self.later()), 1)
        ((endpoint, payload),) = self.pushed()
        self.assertEqual(endpoint, self.phone.endpoint)
        self.assertEqual(payload["title"], "Order the tent")
        self.assertEqual(
            payload["body"],
            # The lantern's line
            "Ada Example commented: You were mentioned.\n"
            "Can you check the poles, @Bob?\nWebsite",
        )
        self.assertEqual(payload["tag"], f"biwak-item-{self.todo.pk}")
        # Turning it off without signing in (a browser signed out)
        self.assertEqual(
            payload["actions"],
            [{"action": "off", "title": "Turn off on this device"}],
        )
        comment = self.todo.comments.get()
        # Tapping reads it (specs/web-push.md, decided 2026-12-11 by the user)
        self.assertEqual(
            payload["url"],
            reading.read_url(
                f"https://biwak.example.org/todos/{self.todo.pk}/#comment-{comment.pk}",
                Notification.objects.get(user=self.bob),
            ),
        )
        # Once
        self.assertEqual(push.send_due(self.later(20)), 0)
        self.phone.refresh_from_db()
        self.assertIsNotNone(self.phone.last_success_at)

    def test_the_request(self):
        self.mention(self.bob)
        push.send_due(self.later())
        (call,) = self.webpush.call_args_list
        self.assertEqual(
            call.args[0],
            {
                "endpoint": self.phone.endpoint,
                "keys": {"p256dh": "BKeyOfTheDevice", "auth": "secret"},
            },
        )
        self.assertEqual(call.kwargs["ttl"], 12 * 3600)
        self.assertEqual(
            call.kwargs["vapid_claims"], {"sub": "mailto:biwak@example.org"}
        )

    def test_in_the_persons_language(self):
        self.bob.language = "de"
        self.bob.save()
        self.mention(self.bob)
        push.send_due(self.later())
        ((_endpoint, payload),) = self.pushed()
        self.assertTrue(
            payload["body"].startswith("Ada Example hat kommentiert: Du wurdest"),
            payload["body"],
        )

    def test_a_mention_in_a_todo_says_so(self):
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title=f"Fold the tent with {mentions.syntax(self.bob)}",
                creator=self.ada,
            )
        )
        push.send_due(self.later())
        ((_endpoint, payload),) = self.pushed()
        self.assertEqual(payload["title"], "Fold the tent with @Bob")
        self.assertEqual(
            payload["body"], "Ada Example added it. You were mentioned.\nWebsite"
        )

    def test_an_assignment(self):
        self.act(lambda: ops.assign(self.todo, [self.bob], actor=self.ada))
        push.send_due(self.later())
        ((_endpoint, payload),) = self.pushed()
        self.assertEqual(payload["title"], "Order the tent")
        self.assertEqual(payload["body"], "Ada Example assigned you.\nWebsite")

    def test_assigned_as_it_was_created(self):
        """The lantern's one line (decided 2026-12-13 by the user,
        verification round 27), also with the creation not pushed"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="Poles",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        poles = Item.objects.get(title="Poles")
        self.act(lambda: ops.assign(poles, [dan], actor=self.ada))
        push.send_due(self.later())
        ((_endpoint, payload),) = self.pushed()
        self.assertEqual(payload["title"], "Poles")
        self.assertEqual(
            payload["body"],
            "Ada Example added it and assigned you, Dan Example.\nWebsite",
        )

    def test_taken_off_again_within_the_minute_isnt_pushed(self):
        """Assigned as it was created and taken off again within the
        minute: no push about it (decided 2026-12-13 by the user,
        verification round 28)"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="Poles",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        poles = Item.objects.get(title="Poles")
        self.act(lambda: ops.assign(poles, [dan], actor=self.ada))
        self.act(lambda: ops.unassign(poles, [self.bob], actor=self.ada))
        self.assertEqual(push.send_due(self.later()), 0)
        self.assertEqual(self.pushed(), [])
        # Not later either: the notification went (decided 2026-12-13 by
        # the user, verification round 29: no lantern entry either)
        self.assertEqual(push.send_due(self.later(40)), 0)
        self.assertFalse(
            Notification.objects.filter(
                user=self.bob,
                event__action=Action.ASSIGNED,
                event__data__assignees__contains=[self.bob.pk],
            ).exists()
        )

    def test_taken_off_again_and_mentioned(self):
        """The mention is pushed, the assignment taken back within the
        minute isn't said (decided 2026-12-13 by the user, verification
        round 29: nothing was pushed)"""
        for subscribed in [False, True]:
            with self.subTest(subscribed=subscribed):
                if subscribed:
                    subscribe(self.bob, self.shared)
                title = f"Poles {subscribed}"
                self.act(
                    lambda title=title: ops.create_todo(
                        todolist=self.shared,
                        title=title,
                        notes=f"Ask {mentions.syntax(self.bob)}",
                        creator=self.ada,
                        assignees=[self.bob],
                    )
                )
                poles = Item.objects.get(title=title)
                self.act(
                    lambda poles=poles: ops.unassign(poles, [self.bob], actor=self.ada)
                )
                push.send_due(self.later())
                ((_endpoint, payload),) = self.pushed()
                self.assertEqual(payload["title"], title)
                self.assertEqual(
                    payload["body"],
                    "Ada Example added it (and mentioned you).\nWebsite",
                )

    def test_the_todos_of_one_assign_are_one_push(self):
        other = ops.create_todo(todolist=self.shared, title="Pegs", creator=self.ada)
        self.act(
            lambda: ops.assign_todos([self.todo, other], [self.bob], actor=self.ada)
        )
        push.send_due(self.later())
        ((_endpoint, payload),) = self.pushed()
        self.assertEqual(payload["title"], "To-dos")
        self.assertEqual(payload["body"], "Ada Example assigned you 2 to-dos.\nWebsite")
        # Reads what it told about
        told = list(Notification.objects.filter(user=self.bob))
        self.assertEqual(len(told), 2)
        self.assertEqual(
            payload["url"],
            reading.read_url("https://biwak.example.org/todos/", batch=told),
        )

    def test_not_other_changes(self):
        """Bob follows the to-do: comments and others' assignments reach him
        by mail and in the lantern, not as pushes"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        self.act(lambda: ops.assign(self.todo, [self.cleo], actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 1)
        self.assertEqual(push.send_due(self.later()), 0)
        self.assertEqual(self.pushed(), [])

    def test_not_own_actions(self):
        subscribe_device(self.ada, created_at=self.start)
        self.act(lambda: ops.assign(self.todo, [self.ada], actor=self.ada))
        self.mention(self.ada, author=self.ada)
        self.assertEqual(push.send_due(self.later()), 0)

    def test_one_push_per_item_with_the_latest_line(self):
        self.mention(self.bob)
        self.act(lambda: ops.assign(self.todo, [self.bob], actor=self.cleo))
        push.send_due(self.later())
        ((_endpoint, payload),) = self.pushed()
        self.assertEqual(payload["body"], "Cleo Example assigned you.\nWebsite")

    def test_waits_for_the_newest(self):
        self.mention(self.bob)
        with time_machine.travel(self.later(8)):
            self.mention(self.bob)
        self.assertEqual(push.send_due(self.later(12)), 0)
        self.assertEqual(push.send_due(self.later(19)), 1)

    def test_not_when_read_in_the_lantern(self):
        self.mention(self.bob)
        lantern.read(self.bob, item=self.todo)
        self.assertEqual(push.send_due(self.later()), 0)
        self.assertEqual(self.pushed(), [])

    def test_wanted(self):
        self.mention(self.bob)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Hi"))
        notifications = Notification.objects.filter(user=self.bob)
        self.assertEqual(
            [push.wanted(n) for n in notifications.order_by("pk")], [True, False]
        )
        self.assertEqual(
            list(push.pending().filter(user=self.bob)), [notifications.first()]
        )

    def test_every_device_independent_of_mail(self):
        self.bob.mail_delivery = "none"
        self.bob.save()
        laptop = subscribe_device(self.bob, "laptop", created_at=self.start)
        desktop = subscribe_device(self.bob, "desktop", created_at=self.start)
        self.mention(self.bob)
        self.assertEqual(push.send_due(self.later()), 1)
        pushes = self.pushed()
        # The same push on each of his devices, once
        self.assertEqual(
            sorted(endpoint for endpoint, _payload in pushes),
            sorted([self.phone.endpoint, laptop.endpoint, desktop.endpoint]),
        )
        self.assertEqual(len({json.dumps(payload) for _e, payload in pushes}), 1)
        self.assertEqual(
            PushSubscription.objects.filter(last_success_at__isnull=False).count(), 3
        )

    def test_one_device_failing_doesnt_keep_the_others(self):
        laptop = subscribe_device(self.bob, "laptop", created_at=self.start)

        def webpush(info, **kwargs):
            if info["endpoint"] == self.phone.endpoint:
                raise ConnectionError("unreachable")

        self.webpush.side_effect = webpush
        self.mention(self.bob)
        with self.assertLogs("biwak.activity.push", "ERROR"):
            self.assertEqual(push.send_due(self.later()), 1)
        laptop.refresh_from_db()
        self.assertIsNotNone(laptop.last_success_at)
        # Pushed: not again to the laptop next time
        self.assertIsNotNone(Notification.objects.get(user=self.bob).pushed_at)

    def test_not_what_was_before_subscribing(self):
        self.mention(self.bob)
        self.phone.created_at = self.later(1)
        self.phone.save()
        self.assertEqual(push.send_due(self.later()), 0)

    def test_not_a_merged_mention_from_before_subscribing(self):
        """A merged edit moves ``created_at``, not ``waiting_since`` (found
        2026-11-29, verification: it was pushed)"""
        start = timezone.now() + dt.timedelta(minutes=1)
        with time_machine.travel(start, tick=False):
            self.act(
                lambda: ops.update_todo(
                    self.todo,
                    actor=self.ada,
                    notes=f"Two poles, {mentions.syntax(self.bob)}?",
                )
            )
        self.phone.created_at = start + dt.timedelta(minutes=1)
        self.phone.save()
        with time_machine.travel(start + dt.timedelta(minutes=2), tick=False):
            self.act(
                lambda: ops.update_todo(
                    self.todo,
                    actor=self.ada,
                    notes=f"Three poles, {mentions.syntax(self.bob)}?",
                )
            )
        # Merged: one notification
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        self.assertEqual(push.send_due(start + dt.timedelta(minutes=13)), 0)

    def edit_notes(self, notes, at_minute):
        with time_machine.travel(
            self.start + dt.timedelta(minutes=at_minute), tick=False
        ):
            self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes=notes))

    def test_a_read_mention_merged_into_isnt_pushed(self):
        """Read in the lantern, the mention is seen: a merged edit keeping
        it pushes nothing (found 2026-11-29, verification round 6: reading
        moved ``waiting_since``, the edit pushed the old mention)"""
        self.edit_notes(f"Two poles, {mentions.syntax(self.bob)}?", 1)
        with time_machine.travel(self.start + dt.timedelta(minutes=2), tick=False):
            lantern.read(self.bob, item=self.todo)
        self.edit_notes(f"Three poles, {mentions.syntax(self.bob)}?", 3)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=14)), 0)

    def test_a_mention_new_since_reading_is_pushed(self):
        """Removed and mentioned again after reading: new, pushed"""
        self.edit_notes(f"Two poles, {mentions.syntax(self.bob)}?", 1)
        with time_machine.travel(self.start + dt.timedelta(minutes=2), tick=False):
            lantern.read(self.bob, item=self.todo)
        self.edit_notes("Two poles", 3)
        self.edit_notes(f"Three poles, {mentions.syntax(self.bob)}?", 4)
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=15)), 1)

    def test_a_mention_added_to_a_comment_is_pushed(self):
        """Editing a comment to mention Bob, who read it: the mention is
        new, pushed (decided 2026-12-02, ``notify.event_mentions()``)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="Poles?"))
        comment = self.todo.comments.get()
        lantern.read(self.bob, item=self.todo)
        with time_machine.travel(self.later(1)):
            self.act(
                lambda: ops.edit_comment(
                    comment,
                    actor=self.ada,
                    content=f"Poles, {mentions.syntax(self.bob)}?",
                )
            )
        # Still one, unread again
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        self.assertEqual(push.send_due(self.later(12)), 1)

    def test_a_mention_removed_before_its_push(self):
        """Bob, subscribed before, keeps the notification, no longer as
        mentioned: nothing pushed (decided 2026-12-02)"""
        self.mention(self.bob)
        comment = self.todo.comments.get()
        self.act(lambda: ops.edit_comment(comment, actor=self.ada, content="Poles?"))
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        self.assertEqual(push.send_due(self.later()), 0)

    def test_a_revived_mention_isnt_pushed_twice(self):
        """Pushed, then marked sent without a mail and told again by a
        merged edit: the mention was pushed already (verification round
        6's risk: reviving reset ``pushed_at``)"""
        # An edit session kept going: pushed after ``WAIT_AT_MOST``
        for minute in [1, 9, 17, 25]:
            self.edit_notes(f"{minute} poles, {mentions.syntax(self.bob)}?", minute)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=32)), 1)
        Notification.objects.filter(user=self.bob).update(
            sent_at=self.start + dt.timedelta(minutes=32), skipped=True
        )
        self.edit_notes(f"Three poles, {mentions.syntax(self.bob)}?", 34)
        notification = Notification.objects.get(user=self.bob)
        self.assertIsNone(notification.sent_at)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=60)), 0)

    def test_a_revived_mention_from_before_subscribing(self):
        """Marked sent without a mail before the device subscribed, told
        again by a merged edit: still from before (verification round 6)"""
        self.edit_notes(f"Two poles, {mentions.syntax(self.bob)}?", 1)
        Notification.objects.filter(user=self.bob).update(
            sent_at=self.start + dt.timedelta(minutes=2), skipped=True
        )
        self.phone.created_at = self.start + dt.timedelta(minutes=3)
        self.phone.save()
        self.edit_notes(f"Three poles, {mentions.syntax(self.bob)}?", 4)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=20)), 0)

    def trash_and_restore(self, *, mailed):
        """Mentioned in an edit session kept going, the to-do trashed
        before the push went (after ``WAIT_AT_MOST``): claimed, nothing
        delivered; restored, the session's next edit tells Bob again"""
        for minute in [1, 9, 17, 25]:
            self.edit_notes(f"{minute} poles, {mentions.syntax(self.bob)}?", minute)
        with time_machine.travel(self.start + dt.timedelta(minutes=26), tick=False):
            self.act(lambda: ops.trash(self.todo, actor=self.ada))
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=32)), 0)
        self.assertEqual(self.pushed(), [])
        if mailed:
            self.send(self.start + dt.timedelta(minutes=32))
        with time_machine.travel(self.start + dt.timedelta(minutes=33), tick=False):
            self.act(lambda: ops.restore(self.todo, actor=self.ada))
        self.edit_notes(f"Three poles, {mentions.syntax(self.bob)}?", 34)

    def test_a_push_never_delivered_doesnt_count(self):
        """Decided 2026-11-29 by the user (verification round 7): claimed
        but never delivered isn't pushed: revived after a restore, it is"""
        self.trash_and_restore(mailed=True)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=60)), 1)

    def test_a_push_never_delivered_restored_before_the_mail(self):
        self.trash_and_restore(mailed=False)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=60)), 1)
        # Once
        self.edit_notes(f"Four poles, {mentions.syntax(self.bob)}?", 61)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=90)), 0)

    def test_a_mention_after_marking_unread_gets_its_own_hours(self):
        """Its 12 hours of trying start again, as for one marked sent
        without a mail and told again (found 2026-11-29, verification)"""
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes="Two poles"))
        long_ago = timezone.now() - dt.timedelta(hours=13)
        Notification.objects.filter(user=self.bob).update(
            marked_unread_at=timezone.now(),
            pushed_at=long_ago,
            push_tried_at=long_ago,
        )
        with time_machine.travel(self.later(1), tick=False):
            self.act(
                lambda: ops.update_todo(
                    self.todo,
                    actor=self.ada,
                    notes=f"Two poles, {mentions.syntax(self.bob)}?",
                )
            )
        self.assertEqual(push.send_due(self.later(13)), 1)

    def test_nothing_without_keys(self):
        self.mention(self.bob)
        with override_settings(WEBPUSH_VAPID_PRIVATE_KEY=""):
            self.assertFalse(push.enabled())
            self.assertEqual(push.send_due(self.later()), 0)
        self.assertEqual(self.pushed(), [])

    def test_the_private_key_on_one_line(self):
        """For an environment variable: the PEM's lines between the markers
        joined"""
        pem = KEYS["WEBPUSH_VAPID_PRIVATE_KEY"]
        line = "".join(pem.strip().splitlines()[1:-1])
        for key in [pem, line]:
            with override_settings(WEBPUSH_VAPID_PRIVATE_KEY=key):
                self.assertEqual(
                    push._vapid_key().public_key.public_numbers(),
                    serialization
                    .load_pem_private_key(pem.encode(), None)
                    .public_key()
                    .public_numbers(),
                )

    def test_the_command(self):
        self.mention(self.bob)
        with time_machine.travel(self.later()):
            out = StringIO()
            call_command("send_mails", verbosity=2, stdout=out)
        self.assertIn("1 pushes sent.", out.getvalue())
        self.assertEqual(len(self.pushed()), 1)


class VisibilityTest(PushBase):
    def test_clients_only_what_they_may_see(self):
        """Mentioned while the list was visible, hidden before the push:
        nothing, like the mail"""
        subscribe_device(self.cleo, created_at=self.start)
        self.mention(self.cleo)
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(push.send_due(self.later()), 0)
        self.assertEqual(self.pushed(), [])
        self.assertIsNotNone(Notification.objects.get(user=self.cleo).pushed_at)

    def test_a_client_mentioned_where_they_see(self):
        subscribe_device(self.cleo, created_at=self.start)
        self.mention(self.cleo)
        self.assertEqual(push.send_due(self.later()), 1)

    def test_not_after_leaving_the_project(self):
        self.mention(self.bob)
        self.project.memberships.filter(user=self.bob).delete()
        self.project.is_all_access = False
        self.project.save()
        self.assertEqual(push.send_due(self.later()), 0)


class QuietTest(PushBase):
    def quiet_mention(self, when):
        self.bob.quiet_hours = True
        self.bob.save()
        with time_machine.travel(at(when), tick=False):
            self.mention(self.bob)
            self.phone.created_at = timezone.now() - dt.timedelta(days=1)
            self.phone.save()

    def test_quiet_hours_push_at_the_working_times_start(self):
        """Judged when it would go, held by the working time: it goes at
        its start (decided 2026-11-28 by the user, verification round 2;
        it was marked pushed at once and never went)"""
        self.quiet_mention("2026-11-20 18:30")
        self.assertEqual(push.send_due(at("2026-11-20 18:45")), 0)
        self.assertIsNone(Notification.objects.get(user=self.bob).pushed_at)
        self.assertEqual(push.send_due(at("2026-11-21 10:00")), 0)
        self.assertEqual(self.pushed(), [])
        self.assertEqual(push.send_due(at("2026-11-23 08:00")), 1)
        self.assertEqual(len(self.pushed()), 1)
        # The lantern has it, unread
        self.assertEqual(lantern.unread_count(self.bob), 1)

    def test_a_mention_just_before_the_working_time(self):
        self.quiet_mention("2026-11-20 07:55")
        self.assertEqual(push.send_due(at("2026-11-20 07:56")), 0)
        self.assertEqual(push.send_due(at("2026-11-20 08:00")), 0)
        self.assertEqual(push.send_due(at("2026-11-20 08:05")), 1)

    def test_a_mention_just_before_the_working_times_end(self):
        self.quiet_mention("2026-11-20 17:55")
        self.assertEqual(push.send_due(at("2026-11-20 18:00")), 0)
        self.assertEqual(push.send_due(at("2026-11-20 18:05")), 0)
        self.assertIsNone(Notification.objects.get(user=self.bob).pushed_at)
        self.assertEqual(push.send_due(at("2026-11-23 08:00")), 1)

    def test_read_meanwhile_isnt_pushed(self):
        self.quiet_mention("2026-11-20 18:30")
        lantern.read(self.bob, item=self.todo)
        self.assertEqual(push.send_due(at("2026-11-23 08:00")), 0)

    def test_in_working_time(self):
        self.bob.quiet_hours = True
        self.bob.save()
        with time_machine.travel(at("2026-11-20 10:00"), tick=False):
            self.mention(self.bob)
            self.phone.created_at = timezone.now() - dt.timedelta(days=1)
            self.phone.save()
        self.assertEqual(push.send_due(at("2026-11-20 10:15")), 1)

    def test_away(self):
        self.bob.away_until = timezone.localdate() + dt.timedelta(days=2)
        self.bob.save()
        self.mention(self.bob)
        self.assertEqual(push.send_due(self.later()), 0)
        self.assertEqual(self.pushed(), [])
        self.assertIsNotNone(Notification.objects.get(user=self.bob).pushed_at)

    def test_dropped_while_away_isnt_pushed(self):
        """Dropped while away, the notification wasn't pushed: a mention
        removed meanwhile isn't mailed afterwards (found 2026-12-02,
        verification round 13: it counted as pushed, so seen)"""
        from biwak.accounts.models import User
        from biwak.test_utils import person

        dan = person("Dan")
        self.project.memberships.create(user=dan)
        subscribe_device(dan, created_at=self.start)
        dan.away_until = timezone.localdate() + dt.timedelta(days=2)
        dan.save()
        self.mention(dan)
        self.assertEqual(push.send_due(self.later()), 0)
        comment = self.todo.comments.get()
        self.act(
            lambda: ops.edit_comment(comment, actor=self.ada, content="The poles?")
        )
        User.objects.filter(pk=dan.pk).update(away_until=None)
        self.send(self.later(60))
        self.assertFalse(Notification.objects.filter(user=dan))

    def test_dropped_while_away_isnt_pushed_later(self):
        """Back again, an edit merged into it doesn't push the mention
        dropped while away (nothing later, the lantern has it)"""
        self.bob.away_until = timezone.localdate() + dt.timedelta(days=2)
        self.bob.save()
        self.edit_notes(f"Two poles, {mentions.syntax(self.bob)}?", 1)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=11)), 0)
        self.bob.away_until = None
        self.bob.save()
        self.edit_notes(f"Three poles, {mentions.syntax(self.bob)}?", 11)
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        self.assertEqual(push.send_due(self.start + dt.timedelta(minutes=22)), 0)
        self.assertEqual(self.pushed(), [])

    def edit_notes(self, notes, at_minute):
        with time_machine.travel(
            self.start + dt.timedelta(minutes=at_minute), tick=False
        ):
            self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes=notes))

    def test_held_by_the_working_time_into_being_away(self):
        """Judged when it would go: away by then, nothing later"""
        self.quiet_mention("2026-11-20 18:30")
        self.bob.away_until = dt.date(2026, 11, 23)
        self.bob.save()
        self.assertEqual(push.send_due(at("2026-11-23 08:00")), 0)
        self.assertIsNotNone(Notification.objects.get(user=self.bob).pushed_at)
        self.assertEqual(push.send_due(at("2026-11-24 08:00")), 0)
        self.assertEqual(self.pushed(), [])

    def test_held_and_failing_is_tried_again(self):
        """The 12 hours of trying count from the working time's start, when
        it became due, not from the mention (found 2026-11-28 building
        round 2's decisions: held over the weekend, a first failure gave
        up at once)"""
        self.quiet_mention("2026-11-20 18:30")
        self.webpush.side_effect = WebPushException(
            "failed", response=Mock(status_code=500)
        )
        with self.assertLogs("biwak.activity.push", "WARNING"):
            self.assertEqual(push.send_due(at("2026-11-23 08:00")), 0)
        self.assertIsNone(Notification.objects.get(user=self.bob).pushed_at)
        self.webpush.side_effect = None
        self.assertEqual(push.send_due(at("2026-11-23 08:10")), 1)

    def test_failing_is_given_up_after_the_ttl(self):
        """The 12 hours count from the first start of the working time
        after it became due, not from each working day's (found
        2026-11-28, verification round 3: it was tried again every
        working day); not pushed at all once they passed"""
        self.quiet_mention("2026-11-20 10:00")
        self.webpush.side_effect = WebPushException(
            "failed", response=Mock(status_code=500)
        )
        with self.assertLogs("biwak.activity.push", "WARNING"):
            self.assertEqual(push.send_due(at("2026-11-20 10:15")), 0)
            self.assertEqual(push.send_due(at("2026-11-20 17:59")), 0)
        self.webpush.reset_mock()
        self.assertEqual(push.send_due(at("2026-11-24 09:00")), 0)
        self.webpush.assert_not_called()

    def test_held_due_counts_from_the_working_times_start(self):
        """Due just after the working time's end: the 12 hours count from
        the next start"""
        self.quiet_mention("2026-11-20 17:55")
        self.webpush.side_effect = WebPushException(
            "failed", response=Mock(status_code=500)
        )
        with self.assertLogs("biwak.activity.push", "WARNING"):
            self.assertEqual(push.send_due(at("2026-11-23 08:00")), 0)
        self.webpush.side_effect = None
        self.assertEqual(push.send_due(at("2026-11-23 17:00")), 1)

    def test_quiet_hours_turned_off_meanwhile(self):
        """The 12 hours count from the first try, not from when it became
        due by the current settings (decided 2026-11-29 by the user,
        verification round 4: turning quiet hours off dropped it untried)"""
        self.quiet_mention("2026-11-20 18:30")
        self.assertEqual(push.send_due(at("2026-11-21 10:00")), 0)
        self.bob.quiet_hours = False
        self.bob.save()
        self.assertEqual(push.send_due(at("2026-11-21 10:01")), 1)

    def test_working_days_added_meanwhile(self):
        self.quiet_mention("2026-11-20 18:30")
        self.assertEqual(push.send_due(at("2026-11-21 10:00")), 0)
        self.bob.working_days = list(range(7))
        self.bob.save()
        self.assertEqual(push.send_due(at("2026-11-22 08:00")), 1)

    def test_failing_just_before_the_working_times_end(self):
        """One failure at 17:59 is tried again at the next start: the 12
        hours of trying are the person's working time (decided 2026-11-29
        building round 4's decisions)"""
        self.quiet_mention("2026-11-20 17:40")
        self.webpush.side_effect = WebPushException(
            "failed", response=Mock(status_code=500)
        )
        with self.assertLogs("biwak.activity.push", "WARNING"):
            self.assertEqual(push.send_due(at("2026-11-20 17:59")), 0)
        self.webpush.side_effect = None
        self.assertEqual(push.send_due(at("2026-11-23 08:00")), 1)


class FailuresTest(PushBase):
    def failing(self, status):
        return WebPushException("failed", response=Mock(status_code=status))

    def test_gone_deletes_the_subscription(self):
        laptop = subscribe_device(self.bob, "laptop", created_at=self.start)

        def webpush(info, **kwargs):
            if info["endpoint"] == self.phone.endpoint:
                raise self.failing(410)

        self.webpush.side_effect = webpush
        self.mention(self.bob)
        self.assertEqual(push.send_due(self.later()), 1)
        self.assertEqual(list(self.bob.push_subscriptions.all()), [laptop])

    def test_not_found_too(self):
        self.webpush.side_effect = self.failing(404)
        self.mention(self.bob)
        self.assertEqual(push.send_due(self.later()), 0)
        self.assertFalse(self.bob.push_subscriptions.exists())
        self.assertIsNotNone(Notification.objects.get(user=self.bob).pushed_at)

    def test_other_errors_try_again_next_run(self):
        self.webpush.side_effect = self.failing(500)
        self.mention(self.bob)
        with self.assertLogs("biwak.activity.push", "WARNING"):
            self.assertEqual(push.send_due(self.later()), 0)
        self.assertTrue(self.bob.push_subscriptions.exists())
        self.assertIsNone(Notification.objects.get(user=self.bob).pushed_at)
        self.webpush.side_effect = None
        self.assertEqual(push.send_due(self.later(12)), 1)

    def test_sent_outside_a_transaction(self):
        """The notifications are claimed in a short transaction and pushed
        outside it, so marking them read in the lantern doesn't wait for
        the push services (review 2026-11-23); claimed, a second run
        doesn't push them again"""
        depth = len(connection.atomic_blocks)
        during = []

        def webpush(info, **kwargs):
            during.append((len(connection.atomic_blocks), push.pending().count()))

        self.webpush.side_effect = webpush
        self.mention(self.bob)
        self.assertEqual(push.send_due(self.later()), 1)
        self.assertEqual(during, [(depth, 0)])
        self.assertIsNotNone(Notification.objects.get(user=self.bob).pushed_at)

    def test_a_bad_private_key(self):
        """A key that doesn't parse: one error per run, the pushes count
        as failed, so the TTL drops them (review 2026-11-23)"""
        other = ops.create_todo(todolist=self.shared, title="Pack", creator=self.ada)
        self.mention(self.bob)
        self.mention(self.bob, item=other)
        with override_settings(WEBPUSH_VAPID_PRIVATE_KEY="not a key"):
            with self.assertLogs("biwak.activity.push", "ERROR") as logs:
                self.assertEqual(push.send_due(self.later()), 0)
            self.assertEqual(len(logs.records), 1)
            self.assertEqual(push.pending().count(), 2)
            with self.assertLogs("biwak.activity.push", "ERROR"):
                self.assertEqual(push.send_due(self.later(13 * 60)), 0)
            self.assertEqual(push.pending().count(), 0)
        self.assertEqual(self.pushed(), [])

    def test_given_up_after_the_ttl(self):
        self.webpush.side_effect = ConnectionError("unreachable")
        self.mention(self.bob)
        with self.assertLogs("biwak.activity.push", "ERROR"):
            self.assertEqual(push.send_due(self.later()), 0)
        self.assertIsNone(Notification.objects.get(user=self.bob).pushed_at)
        # Not even tried once the 12 hours passed (decided 2026-11-28)
        self.webpush.reset_mock()
        self.assertEqual(push.send_due(self.later(13 * 60)), 0)
        self.webpush.assert_not_called()
        self.assertIsNotNone(Notification.objects.get(user=self.bob).pushed_at)
