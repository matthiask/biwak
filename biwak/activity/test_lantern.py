"""The lantern: the notifications in the app, reading them, and mails
leaving out what was read (specs/lantern.md)"""

import datetime as dt
import zoneinfo
from unittest import mock

import time_machine
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken, MailDelivery, NotificationLevel
from biwak.activity import lantern, mentions
from biwak.activity.mails import send_mails
from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import (
    set_level_override,
    set_notification_settings,
    subscribe,
)
from biwak.files import operations as file_ops
from biwak.items import operations as ops
from biwak.live import announce
from biwak.projects.models import Membership
from biwak.reactions.operations import add_reaction, remove_reaction
from biwak.test_utils import check_in_answers, person, project


ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")


class LanternTestCase(TestCase):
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
            todolist=self.shared, title="Order the tent", creator=self.ada
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Budget", creator=self.ada
        )
        for user in [self.bob, self.cleo]:
            subscribe(user, self.todo)
        subscribe(self.bob, self.secret)

    def act(self, run):
        with self.captureOnCommitCallbacks(execute=True):
            return run()

    def comment(self, item, content="Hi", author=None):
        return self.act(
            lambda: ops.add_comment(item, author=author or self.ada, content=content)
        )

    def items(self, user, **kwargs):
        return [
            item.title
            for item, _entries in lantern.by_item(
                lantern.wanted(list(lantern.notifications_for(user, **kwargs)), user)
            )
        ]


class ReadNotMailedTest(LanternTestCase):
    """Read in the lantern before its mail goes: left out of the mail"""

    def send(self, now):
        with self.captureOnCommitCallbacks(execute=True):
            return send_mails(now=now)

    def test_each_change_leaves_out_what_was_read(self):
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        lantern.read(self.bob, item=self.todo)
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=11)), 2)
        bobs = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertEqual([m.subject for m in bobs], ["[Website] Budget"])
        # Kept for the lantern, read and not sent
        read = Notification.objects.get(user=self.bob, event__item=self.todo)
        self.assertIsNotNone(read.read_at)
        self.assertIsNone(read.sent_at)
        # Not picked up again
        mail.outbox.clear()
        self.assertEqual(self.send(timezone.now() + dt.timedelta(minutes=10)), 0)

    def test_a_mail_with_everything_read_isnt_sent(self):
        self.comment(self.todo, "One")
        self.comment(self.todo, "Two")
        lantern.read(self.bob)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertFalse([m for m in mail.outbox if m.to == [self.bob.email]])
        self.assertEqual(
            Notification.objects.filter(user=self.bob, read_at__isnull=False).count(),
            2,
        )

    def test_read_between_listing_and_claiming(self):
        """``_claim()`` checks again: read meanwhile, not mailed"""
        self.comment(self.todo, "One")
        pks = list(
            Notification.objects.filter(user=self.bob).values_list("pk", flat=True)
        )
        lantern.read(self.bob)
        from biwak.activity.mails import _claim

        self.assertEqual(_claim(pks, timezone.now()), [])

    def test_digest_leaves_out_what_was_read(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 19, 22, 0, tzinfo=ZURICH)
        )
        lantern.read(self.bob, item=self.secret)
        self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH))
        (message,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertIn("Order the tent", message.body)
        self.assertNotIn("Budget", message.body)

    def test_a_digest_with_everything_read_isnt_sent(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.comment(self.todo, "One")
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 19, 22, 0, tzinfo=ZURICH)
        )
        lantern.read(self.bob)
        self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH))
        self.assertFalse([m for m in mail.outbox if m.to == [self.bob.email]])

    def test_delivery_none_mails_nothing_and_the_lantern_has_it(self):
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        self.comment(self.todo, "One")
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 19, 22, 0, tzinfo=ZURICH)
        )
        self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH))
        self.assertFalse([m for m in mail.outbox if m.to == [self.bob.email]])
        self.assertEqual(self.items(self.bob, unread=True), ["Order the tent"])

    def test_switching_back_from_none_mails_whats_unread(self):
        """No special case for the switch (decided 2026-11-21): whatever is
        unread and wasn't marked unread by hand goes out with the next
        mail"""
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        message = ops.create_message(
            project=self.project, title="News", content="", creator=self.ada
        )
        subscribe(self.bob, message)
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        self.comment(message, "Three")
        lantern.read(self.bob, item=self.secret)
        lantern.read(self.bob, item=message)
        lantern.unread(self.bob, item=message)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.bob.mail_delivery = MailDelivery.EACH
        self.bob.save()
        self.send(timezone.now() + dt.timedelta(minutes=11))
        (sent,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertIn("Order the tent", sent.subject + sent.body)
        self.assertNotIn("Budget", sent.subject + sent.body)
        self.assertNotIn("News", sent.subject + sent.body)

    def test_switching_back_from_none_sends_one_mail_of_what_piled_up(self):
        """What piled up goes as one mail in the digest's form, not a mail
        per item; a mail per change from then on (decided 2026-11-28)"""
        set_notification_settings(self.bob, delivery=MailDelivery.NONE)
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        self.send(timezone.now() + dt.timedelta(minutes=11))
        set_notification_settings(self.bob, delivery=MailDelivery.EACH)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        (sent,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertIn("Order the tent", sent.body)
        self.assertIn("Budget", sent.body)
        self.assertIn("One", sent.body)
        mail.outbox.clear()
        self.comment(self.todo, "Three")
        self.comment(self.secret, "Four")
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual(
            sorted(m.subject for m in mail.outbox if m.to == [self.bob.email]),
            ["[Website] Budget", "[Website] Order the tent"],
        )

    def test_switching_from_the_digest_sends_one_mail_of_what_waited(self):
        """What waited for the next digest goes as one mail in the digest's
        form at the switch, like switching from "No mails" (decided
        2026-11-28)"""
        set_notification_settings(self.bob, delivery=MailDelivery.DIGEST)
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        set_notification_settings(self.bob, delivery=MailDelivery.EACH)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        (sent,) = [m for m in mail.outbox if m.to == [self.bob.email]]
        self.assertIn("Order the tent", sent.body)
        self.assertIn("Budget", sent.body)
        self.assertIn("Two", sent.body)

    def test_switching_to_a_mail_per_change_and_back_waits_for_the_digest(self):
        """A misclick: what waits goes with the next digest, not at once
        (found 2026-11-28, verification round 2)"""
        zurich = zoneinfo.ZoneInfo("Europe/Zurich")
        set_notification_settings(self.bob, delivery=MailDelivery.DIGEST)
        afternoon = dt.datetime(2026, 11, 20, 14, 0, tzinfo=zurich)
        with time_machine.travel(afternoon, tick=False):
            self.comment(self.todo, "One")
            set_notification_settings(self.bob, delivery=MailDelivery.EACH)
            set_notification_settings(self.bob, delivery=MailDelivery.DIGEST)
        later = afternoon + dt.timedelta(minutes=30)
        with time_machine.travel(later, tick=False):
            self.send(later)
        self.assertEqual([m for m in mail.outbox if m.to == [self.bob.email]], [])
        morning = dt.datetime(2026, 11, 21, 7, 5, tzinfo=zurich)
        with time_machine.travel(morning, tick=False):
            self.send(morning)
        self.assertEqual(len([m for m in mail.outbox if m.to == [self.bob.email]]), 1)

    def test_a_change_after_reading_is_unread_again(self):
        """A merged edit moves the unsent notification forward: unread"""
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="One"))
        lantern.read(self.bob)
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="Two"))
        notification = Notification.objects.get(user=self.bob)
        self.assertIsNone(notification.read_at)

    def test_marked_unread_isnt_mailed(self):
        """Marked unread by hand (decided 2026-11-21): kept for the lantern,
        never mailed afterwards, by each change or the digest"""
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        lantern.read(self.bob)
        self.assertTrue(lantern.unread(self.bob, item=self.todo))
        self.assertEqual(lantern.unread_count(self.bob), 1)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.send(timezone.now() + dt.timedelta(days=1))
        self.assertEqual([m for m in mail.outbox if m.to == [self.bob.email]], [])
        self.assertEqual(lantern.unread_count(self.bob), 1)

    def test_a_first_mention_merged_into_one_marked_unread_is_mailed(self):
        """A merged edit mentioning them for the first time tells them
        (decided 2026-11-28): mailed and pushed, marked unread or not"""
        from biwak.activity import push
        from biwak.activity.test_push import subscribe_device

        subscribe_device(self.bob)
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes="First"))
        lantern.read(self.bob)
        self.assertTrue(lantern.unread(self.bob, item=self.todo))
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"First, {mentions.syntax(self.bob)}"
            )
        )
        (notification,) = Notification.objects.filter(user=self.bob)
        self.assertEqual(list(push.pending().filter(user=self.bob)), [notification])
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual(
            [m.subject for m in mail.outbox if m.to == [self.bob.email]],
            [f"[{self.project.name}] Order the tent"],
        )

    def test_an_edit_merged_into_one_marked_unread_mentioning_again(self):
        """Mentioned before marking it unread: the merged edit stays
        unmailed"""
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"{mentions.syntax(self.bob)}"
            )
        )
        lantern.read(self.bob)
        self.assertTrue(lantern.unread(self.bob, item=self.todo))
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"{mentions.syntax(self.bob)} too"
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual([m for m in mail.outbox if m.to == [self.bob.email]], [])

    def test_reading_clears_marked_unread(self):
        """Marked unread, then read: a merged edit is mailed and pushed
        again (decided 2026-11-29 by the user, verification round 4), the
        push for a mention new since (verification round 6)"""
        from biwak.activity import push
        from biwak.activity.test_push import subscribe_device

        subscribe_device(self.bob)
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"{mentions.syntax(self.bob)}"
            )
        )
        lantern.read(self.bob)
        self.assertTrue(lantern.unread(self.bob, item=self.todo))
        lantern.read(self.bob, item=self.todo)
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, notes="Nobody"))
        self.act(
            lambda: ops.update_todo(
                self.todo, actor=self.ada, notes=f"{mentions.syntax(self.bob)} too"
            )
        )
        (notification,) = Notification.objects.filter(user=self.bob)
        self.assertEqual(list(push.pending().filter(user=self.bob)), [notification])
        self.send(timezone.now() + dt.timedelta(minutes=11))
        self.assertEqual(
            [m.subject for m in mail.outbox if m.to == [self.bob.email]],
            [f"[{self.project.name}] Order the tent"],
        )


@override_settings(BASE_URL="https://biwak.example.org")
class ListingTest(LanternTestCase):
    def test_grouped_by_item_newest_first(self):
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        self.comment(self.todo, "Three")
        self.assertEqual(self.items(self.bob), ["Order the tent", "Budget"])
        _bookmarked, unread, read, more = lantern.menu(self.bob)
        self.assertEqual([len(entries) for _item, entries in unread], [2, 1])
        self.assertEqual((read, more), ([], False))
        lantern.read(self.bob, item=self.todo)
        _bookmarked, unread, read, _more = lantern.menu(self.bob)
        self.assertEqual([item.title for item, _e in unread], ["Budget"])
        self.assertEqual([item.title for item, _e in read], ["Order the tent"])

    def test_an_item_with_read_and_unread_notifications_is_one_entry(self):
        # Followed after the comment; completed afterwards
        self.comment(self.todo, "Packed it")
        lantern.read(self.bob, item=self.todo)
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        _bookmarked, unread, read, _more = lantern.menu(self.bob)
        self.assertEqual(read, [])
        [(item, entries)] = unread
        self.assertEqual(item, self.todo)
        self.assertEqual(
            [(n.event.action, n.read_at is None) for n in entries],
            [("completed", True), ("commented", False)],
        )

    def test_the_menu_has_the_latest_30_read(self):
        for index in range(lantern.MENU_READ + 5):
            self.comment(self.todo, f"Comment {index}")
        lantern.read(self.bob)
        _bookmarked, _unread, read, _more = lantern.menu(self.bob)
        self.assertEqual(sum(len(entries) for _item, entries in read), 30)

    def test_filters(self):
        self.comment(self.todo, "One")
        self.comment(self.secret, f"Two {mentions.syntax(self.bob)}")
        lantern.read(self.bob, item=self.secret)
        self.assertEqual(self.items(self.bob, unread=True), ["Order the tent"])
        self.assertEqual(self.items(self.bob, unread=False), ["Budget"])
        self.assertEqual(self.items(self.bob, mentions=True), ["Budget"])

    def test_a_client_never_sees_a_notification_about_something_internal(self):
        self.comment(self.todo, "Visible")
        self.assertEqual(self.items(self.cleo), ["Order the tent"])
        # The list hidden from clients: the notification stays, unseen
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(self.items(self.cleo), [])
        self.assertEqual(lantern.unread_count(self.cleo), 0)
        self.assertTrue(Notification.objects.filter(user=self.cleo).exists())
        # Even a notification nobody should have written: of an event of the
        # time the item was internal
        self.act(lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada))
        event = Event.objects.create(
            project=self.project, item=self.todo, actor=self.ada, action="edited"
        )
        Notification.objects.create(user=self.cleo, event=event)
        self.assertEqual(
            [
                n.event_id
                for n in lantern.notifications_for(self.cleo)
                if n.event_id == event.pk
            ],
            [],
        )

    def test_lost_access_and_trash_hide_them(self):
        limited = project("Limited", members=[self.ada, self.bob], all_access=False)
        todolist = ops.create_list(project=limited, title="Plans", creator=self.ada)
        todo = ops.create_todo(todolist=todolist, title="Secret", creator=self.ada)
        subscribe(self.bob, todo)
        self.comment(todo, "Psst")
        self.assertIn("Secret", self.items(self.bob))
        Membership.objects.filter(project=limited, user=self.bob).delete()
        self.assertNotIn("Secret", self.items(self.bob))
        self.comment(self.secret, "Two")
        self.act(lambda: ops.trash(self.secret, actor=self.ada))
        self.assertNotIn("Budget", self.items(self.bob))

    def test_a_level_changed_since_keeps_them(self):
        """Subscribing is the switch (specs/notifications.md, "Subscriptions"): the level
        decided who was told, changing it later hides nothing"""
        self.comment(self.secret, "Two")
        before = self.items(self.bob)
        self.assertNotEqual(before, [])
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=self.internal)
        self.assertEqual(self.items(self.bob), before)

    def test_entries_say_what_happened(self):
        self.comment(self.todo, f"Look {mentions.syntax(self.bob)}")
        self.act(lambda: add_reaction(self.cleo, "👍", item=self.todo))
        self.act(lambda: ops.complete(self.todo, actor=self.cleo))
        (notification, *_rest) = lantern.prepare(
            list(lantern.notifications_for(self.ada)), self.ada
        )
        self.client.force_login(self.ada)
        page = self.client.get(reverse("lantern")).content.decode()
        self.assertIn("Cleo Example completed it.", page)
        self.assertIn("Cleo Example reacted 👍", page)
        self.client.force_login(self.bob)
        page = self.client.get(reverse("lantern")).content.decode()
        self.assertIn("Ada Example commented:", page)
        self.assertIn("You were mentioned.", page)
        # Through the lantern, to the comment
        commented = Notification.objects.get(user=self.bob, event__action="commented")
        self.assertIn(reverse("lantern_open", args=[commented.pk]), page)
        comment = self.todo.comments.get()
        self.assertEqual(
            lantern.anchor(commented), f"/todos/{self.todo.pk}/#comment-{comment.pk}"
        )
        self.assertTrue(notification)


class ReadingTest(LanternTestCase):
    def test_opening_an_item_reads_nothing(self):
        """Only the lantern reads (decided 2026-11-21): the item's pages
        opened some other way (the feed, a list, a mail's link, a live
        update) leave the notifications unread"""
        message = ops.create_message(
            project=self.project, title="News", content="", creator=self.ada
        )
        doc = ops.create_doc(project=self.project, title="Notes", creator=self.ada)
        (answer,) = check_in_answers(self.project, [self.ada])
        for item in [message, doc, answer, self.internal]:
            subscribe(self.bob, item)
        self.comment(self.todo, "One")
        self.act(
            lambda: file_ops.update_message(message, actor=self.ada, content="New")
        )
        self.act(lambda: file_ops.update_doc(doc, actor=self.ada, content="New"))
        self.comment(answer, "Nice")
        self.act(lambda: ops.update_list(self.internal, actor=self.ada, title="New"))
        unread = lantern.unread_count(self.bob)
        self.client.force_login(self.bob)
        for url in [
            self.todo.get_absolute_url(),
            message.get_absolute_url(),
            doc.get_absolute_url(),
            reverse("doc_edit", args=[doc.pk]),
            answer.get_absolute_url(),
            reverse("question", args=[answer.parent_id]),
            self.internal.get_absolute_url(),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertEqual(lantern.unread_count(self.bob), unread)

    def test_following_an_entry_reads_its_item(self):
        """The entry's link reads the item's notifications (its comments'
        too) and opens the item where it applies; without JavaScript"""
        comment = self.comment(self.todo, "One")
        self.act(lambda: ops.update_todo(self.todo, actor=self.ada, title="Two"))
        self.comment(self.secret, "Three")
        self.client.force_login(self.bob)
        # Three notifications, two items
        self.assertEqual(lantern.unread_counts(self.bob), (3, 2))
        menu = self.client.get(reverse("lantern_menu")).content.decode()
        notification = Notification.objects.get(
            user=self.bob, event__data__comment=comment.pk
        )
        url = reverse("lantern_open", args=[notification.pk])
        # A link to the comment, posting here in the background
        self.assertIn(f'data-lantern-read="{url}"', menu)
        response = self.client.post(url)
        self.assertRedirects(
            response,
            f"{self.todo.get_absolute_url()}#comment-{comment.pk}",
            fetch_redirect_response=False,
        )
        self.assertEqual(lantern.unread_count(self.bob), 1)
        self.assertIn(
            f'data-lantern-read="{url}"',
            self.client.get(reverse("lantern")).content.decode(),
        )
        # In the background (frontend/lantern.js): no redirect
        response = self.client.post(url, headers={"HX-Request": "true"})
        self.assertEqual(response.status_code, 204)

    def test_following_is_a_post_with_a_csrf_token(self):
        """Another site can't read somebody's notifications: GET answers
        405 and reads nothing, a POST without the token is refused"""
        self.comment(self.todo, "One")
        notification = Notification.objects.get(
            user=self.bob, event__data__has_key="comment"
        )
        url = reverse("lantern_open", args=[notification.pk])
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(url).status_code, 405)
        checking = Client(enforce_csrf_checks=True)
        checking.force_login(self.bob)
        self.assertEqual(checking.post(url).status_code, 403)
        self.assertEqual(lantern.unread_count(self.bob), 1)

    def test_following_needs_the_notification_and_its_item(self):
        self.comment(self.todo, "One")
        notification = Notification.objects.get(user=self.cleo)
        url = reverse("lantern_open", args=[notification.pk])
        # Somebody else's
        self.client.force_login(self.bob)
        self.assertEqual(self.client.post(url).status_code, 404)
        # Of an item not seen anymore
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.client.force_login(self.cleo)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertIsNone(Notification.objects.get(user=self.cleo).read_at)

    def test_marking(self):
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        self.client.force_login(self.bob)
        response = self.client.post(reverse("lantern_read"), {"item": self.todo.pk})
        self.assertRedirects(response, reverse("lantern"))
        self.assertEqual(self.items(self.bob, unread=True), ["Budget"])
        self.client.post(reverse("lantern_unread"), {"item": self.todo.pk})
        self.assertEqual(
            self.items(self.bob, unread=True), ["Budget", "Order the tent"]
        )
        response = self.client.post(
            reverse("lantern_read"), {"all": "1"}, headers={"HX-Request": "true"}
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(lantern.unread_count(self.bob), 0)

    def until(self, html):
        """The cut-off "Mark all as read" posts"""
        import re

        return re.search(r'name="until" value="([^"]+)"', html).group(1)

    def test_marking_all_reads_up_to_the_newest_shown(self):
        """Not what arrived after the menu or the page was shown (decided
        2026-12-10 by the user, verification round 24)"""
        self.comment(self.todo, "One")
        self.client.force_login(self.bob)
        for name in ["lantern_menu", "lantern"]:
            with self.subTest(name=name):
                html = self.client.get(reverse(name)).content.decode()
                until = self.until(html)
                self.comment(self.secret, "Arrived after")
                response = self.client.post(
                    reverse("lantern_read"), {"all": "1", "until": until}
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.items(self.bob, unread=True), ["Budget"])
                lantern.read(self.bob)
                self.comment(self.todo, "Again")
        # Without a cut-off (an older page): all
        self.comment(self.secret, "Two")
        self.client.post(reverse("lantern_read"), {"all": "1"})
        self.assertEqual(lantern.unread_count(self.bob), 0)
        response = self.client.post(
            reverse("lantern_read"), {"all": "1", "until": "yesterday"}
        )
        self.assertEqual(response.status_code, 400)

    def test_marking_all_on_older_pages_reads_all(self):
        """ "Older" pages read all, up to the newest when it was shown"""
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        self.client.force_login(self.bob)
        _groups, cursor = lantern.page(self.bob, size=1)
        html = self.client.get(reverse("lantern"), {"before": cursor}).content.decode()
        self.client.post(
            reverse("lantern_read"), {"all": "1", "until": self.until(html)}
        )
        self.assertEqual(lantern.unread_count(self.bob), 0)

    def test_marking_all_with_mentions_only_reads_the_mentions(self):
        self.comment(self.todo, f"Look {mentions.syntax(self.bob)}")
        self.comment(self.secret, "Not a mention")
        self.client.force_login(self.bob)
        html = self.client.get(reverse("lantern"), {"mentions": "1"}).content.decode()
        self.assertIn('name="mentions" value="1"', html)
        self.client.post(
            reverse("lantern_read"),
            {"all": "1", "mentions": "1", "until": self.until(html)},
        )
        self.assertEqual(self.items(self.bob, unread=True), ["Budget"])

    def test_the_page_offers_marking_all_only_with_something_unread(self):
        """As the menu (decided 2026-12-10 by the user, verification round 24)"""
        self.client.force_login(self.bob)
        self.assertNotContains(self.client.get(reverse("lantern")), "Mark all as read")
        self.comment(self.secret, "Not a mention")
        self.assertContains(self.client.get(reverse("lantern")), "Mark all as read")
        # Mentions only: unread mentions
        self.assertNotContains(
            self.client.get(reverse("lantern"), {"mentions": "1"}), "Mark all as read"
        )
        self.comment(self.secret, f"Look {mentions.syntax(self.bob)}")
        self.assertContains(
            self.client.get(reverse("lantern"), {"mentions": "1"}), "Mark all as read"
        )

    def test_marking_needs_to_see_the_item(self):
        self.comment(self.secret, "Two")
        self.client.force_login(self.cleo)
        for name in ["lantern_read", "lantern_unread"]:
            for value in [self.secret.pk, "x", ""]:
                with self.subTest(name=name, value=value):
                    response = self.client.post(reverse(name), {"item": value})
                    self.assertEqual(response.status_code, 404)

    def test_marking_touches_only_what_one_sees(self):
        """Reading all counts and reads only notifications one sees (the
        others stay unread, unseen); marking unread doesn't bring back an
        internal event's"""
        self.comment(self.todo, "Visible")
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(lantern.read(self.cleo), 0)
        self.assertIsNone(Notification.objects.get(user=self.cleo).read_at)
        # Visible again, and a notification of an internal event, read
        self.act(lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada))
        self.assertEqual(lantern.read(self.cleo), 1)
        event = Event.objects.create(
            project=self.project, item=self.todo, actor=self.ada, action="edited"
        )
        internal = Notification.objects.create(
            user=self.cleo, event=event, read_at=timezone.now()
        )
        self.assertTrue(lantern.unread(self.cleo, item=self.todo))
        internal.refresh_from_db()
        self.assertIsNotNone(internal.read_at)
        self.assertEqual(lantern.unread_count(self.cleo), 1)


class PagesTest(LanternTestCase):
    def test_menu_count_and_page_as_staff_and_client(self):
        self.comment(self.todo, "Visible")
        self.comment(self.secret, "Internal")
        for user, count, sees, not_sees in [
            (self.bob, 2, ["Order the tent", "Budget"], []),
            (self.cleo, 1, ["Order the tent"], ["Budget", "Internal"]),
        ]:
            with self.subTest(user=user):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse("lantern_count")).json(),
                    {"unread": count},
                )
                for name in ["lantern", "lantern_menu"]:
                    page = self.client.get(reverse(name)).content.decode()
                    for title in sees:
                        self.assertIn(title, page)
                    for title in not_sees:
                        self.assertNotIn(title, page)

    def test_page_filters_and_pages(self):
        for index in range(3):
            self.comment(self.todo, f"Comment {index}")
        self.comment(self.secret, f"Hey {mentions.syntax(self.bob)}")
        self.client.force_login(self.bob)
        page = self.client.get(reverse("lantern"), {"mentions": "1"})
        self.assertContains(page, "Budget")
        self.assertNotContains(page, "Order the tent")
        groups, cursor = lantern.page(self.bob, size=2)
        self.assertEqual(
            [item.title for item, _e in groups], ["Budget", "Order the tent"]
        )
        groups, cursor = lantern.page(self.bob, size=2, before=cursor)
        self.assertEqual([len(e) for _i, e in groups], [2])
        self.assertIsNone(cursor)
        self.assertEqual(
            self.client.get(reverse("lantern"), {"before": "x"}).status_code, 400
        )

    def test_the_menu_is_in_the_navigation(self):
        self.client.force_login(self.cleo)
        page = self.client.get(reverse("projects"))
        self.assertContains(page, 'data-lantern="/lantern/menu/"')
        self.assertContains(page, 'data-live-socket="/ws/live/"')

    def test_mail_delivery_none_in_the_settings(self):
        self.client.force_login(self.bob)
        self.assertContains(
            self.client.get(reverse("settings")), 'name="mail_delivery" value="none"'
        )
        response = self.client.post(
            reverse("settings_notifications"),
            {"notification_level": "everything", "mail_delivery": "none"},
        )
        self.assertEqual(response.status_code, 302)
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.mail_delivery, MailDelivery.NONE)


class BookmarkingTest(LanternTestCase):
    def test_bookmarking_and_removing_the_bookmark(self):
        """ "Bookmark", not "Pin", in the lantern (decided 2026-11-21): the
        items' bookmarks, "Bookmarked" at the top"""
        from biwak.bookmarks.models import Bookmark

        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        lantern.read(self.bob, item=self.todo)
        self.client.force_login(self.bob)
        response = self.client.post(reverse("lantern_bookmark"), {"item": self.todo.pk})
        self.assertRedirects(response, reverse("lantern"))
        self.assertTrue(Bookmark.objects.filter(user=self.bob, item=self.todo).exists())
        bookmarked, unread, read, _more = lantern.menu(self.bob)
        # Read or not, with its latest notification, and only there
        self.assertEqual(
            [(i.title, len(e)) for i, e in bookmarked], [("Order the tent", 1)]
        )
        self.assertEqual([i.title for i, _e in unread], ["Budget"])
        self.assertEqual(read, [])
        page = self.client.get(reverse("lantern")).content.decode()
        self.assertIn("Bookmarked", page)
        self.assertIn("Remove the bookmark", page)
        self.assertIn("bi-bookmark-fill", page)
        self.assertNotIn("Pin", page)
        # Bookmarked on the item's page: at the top too
        self.client.post(
            reverse("item_bookmark", args=[self.secret.pk]), {"bookmark": "1"}
        )
        self.assertEqual(
            {i.title for i, _e in lantern.bookmarked(self.bob)},
            {"Order the tent", "Budget"},
        )
        self.client.post(
            reverse("lantern_bookmark"), {"item": self.todo.pk, "remove": "1"}
        )
        self.assertFalse(
            Bookmark.objects.filter(user=self.bob, item=self.todo).exists()
        )
        self.assertEqual(
            [i.title for i, _e in lantern.bookmarked(self.bob)], ["Budget"]
        )

    def test_a_client_bookmarks_only_what_she_sees(self):
        self.client.force_login(self.cleo)
        response = self.client.post(
            reverse("lantern_bookmark"), {"item": self.secret.pk}
        )
        self.assertEqual(response.status_code, 404)

    def test_mark_as_unread_brings_the_whole_entry_back(self):
        """What was read together comes back together, as "Mark as read"
        reads the whole entry (decided 2026-11-21)"""
        self.comment(self.todo, "One")
        self.comment(self.todo, "Two")
        lantern.read(self.bob)
        self.assertTrue(lantern.unread(self.bob, item=self.todo))
        self.assertEqual(lantern.unread_count(self.bob), 1)
        mine = Notification.objects.filter(user=self.bob, event__item=self.todo)
        self.assertEqual(mine.count(), 2)
        self.assertFalse(mine.exclude(read_at=None).exists())
        self.assertFalse(mine.filter(marked_unread_at=None).exists())
        self.client.force_login(self.bob)
        menu = self.client.get(reverse("lantern_menu")).content.decode()
        self.assertIn("Mark as read", menu)
        lantern.read(self.bob)
        menu = self.client.get(reverse("lantern_menu")).content.decode()
        self.assertIn("Mark as unread", menu)

    def test_mark_as_unread_leaves_what_was_read_earlier(self):
        """Read on another day stays read: only the entry's latest batch"""
        self.comment(self.todo, "Old")
        lantern.read(self.bob)
        self.comment(self.todo, "New")
        lantern.read(self.bob)
        lantern.unread(self.bob, item=self.todo)
        unread = Notification.objects.filter(user=self.bob, read_at=None)
        self.assertEqual(unread.count(), 1)


class PingTest(LanternTestCase):
    """The ping telling a person's tabs that their lantern changed
    (``announce.lantern_changed()``) follows the rules of what they see"""

    def pinged(self, run):
        """The people whose tabs ``run`` pings"""
        sent = []

        def send(groups, message):
            if message["type"] == "lantern.changed":
                sent.extend(groups)

        with mock.patch.object(announce, "_send", send):
            self.act(run)
        return {int(group.removeprefix("live-person-")) for group in sent}

    def test_internal_event_doesnt_ping_a_client(self):
        """An internal comment whose notify() runs after another request
        made the item visible: the client's tabs aren't pinged (and
        ``notify()`` leaves them out on main, branch mail-race)"""
        subscribe(self.cleo, self.secret)  # e.g. from when it was visible
        with self.captureOnCommitCallbacks() as callbacks:
            ops.add_comment(self.secret, author=self.ada, content="Psst")
        self.act(
            lambda: ops.set_visibility(self.internal, visible=True, actor=self.bob)
        )

        def run():
            for callback in callbacks:
                callback()

        self.assertNotIn(self.cleo.pk, self.pinged(run))

    def test_removed_reaction_of_an_internal_event_doesnt_ping_a_client(self):
        """Reacted while the item was internal, removed once it's visible:
        a notification of the internal event (one nobody should have
        written) doesn't make the client's tabs hear of it"""
        comment = self.comment(self.todo, "Hello", author=self.cleo)
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.act(lambda: add_reaction(self.ada, "👍", comment=comment))
        self.act(lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada))
        event = Event.objects.get(action="reacted")
        self.assertFalse(event.is_client_visible)
        Notification.objects.create(user=self.cleo, event=event)
        self.assertEqual(
            self.pinged(lambda: remove_reaction(self.ada, "👍", comment=comment)),
            set(),
        )

    def test_a_draft_pings_only_its_creator(self):
        """Nobody but its creator hears of a draft (decided 2026-11-29 by
        the user, verification round 5)"""
        draft = ops.create_draft(project=self.project, creator=self.ada)
        self.assertEqual(
            self.pinged(
                lambda: announce.lantern_changed([self.ada.pk, self.bob.pk], item=draft)
            ),
            {self.ada.pk},
        )

    def test_trashing_an_unread_item_pings_who_had_it_unread(self):
        """An unread item trashed or hidden from someone drops their count:
        their tabs are pinged too, without the item (decided 2026-12-10 by
        the user, verification round 24)"""
        self.comment(self.todo, "Hi")
        lantern.read(self.bob)
        # Cleo has it unread, Bob read it
        self.assertEqual(
            self.pinged(lambda: ops.trash(self.todo, actor=self.ada)), {self.cleo.pk}
        )

    def test_trashing_a_list_pings_who_had_its_todos_unread(self):
        self.comment(self.todo, "Hi")
        self.assertEqual(
            self.pinged(lambda: ops.trash(self.shared, actor=self.ada)),
            {self.bob.pk, self.cleo.pk},
        )

    def test_hiding_an_unread_item_from_a_client_pings_the_client(self):
        self.comment(self.todo, "Hi")
        lantern.read(self.bob)
        self.assertEqual(
            self.pinged(
                lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada)
            ),
            {self.cleo.pk},
        )
        # Nothing unread: not the client
        self.act(lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada))
        lantern.read(self.cleo)
        self.assertNotIn(
            self.cleo.pk,
            self.pinged(
                lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada)
            ),
        )

    def test_removing_someone_from_the_project_pings_them(self):
        from biwak.projects.operations import remove_member

        self.comment(self.todo, "Hi")
        self.assertIn(
            self.cleo.pk,
            self.pinged(lambda: remove_member(self.project, self.cleo, actor=self.ada)),
        )

    def test_a_role_changed_pings_the_person(self):
        from biwak.organizations.operations import access_changed, sight

        self.comment(self.secret, "Hi")
        seen = sight([self.bob.pk])
        self.bob.is_client = True
        self.bob.save(update_fields=["is_client"])
        self.assertIn(
            self.bob.pk,
            self.pinged(lambda: access_changed([self.bob.pk], seen=seen, actor=None)),
        )

    def test_limiting_the_project_pings_staff_losing_it(self):
        from biwak.projects.operations import update_project

        Membership.objects.filter(project=self.project, user=self.bob).delete()
        self.comment(self.todo, "Hi")
        self.assertIn(
            self.bob.pk,
            self.pinged(
                lambda: update_project(
                    self.project, actor=self.ada, is_all_access=False
                )
            ),
        )

    def test_moving_to_another_project_pings_who_loses_it(self):
        from biwak.test_utils import project as make_project

        other = make_project("Other", members=[self.ada], all_access=False)
        self.comment(self.todo, "Hi")
        self.assertEqual(
            self.pinged(
                lambda: ops.move_to_project(self.shared, project=other, actor=self.ada)
            ),
            {self.bob.pk, self.cleo.pk},
        )

    # Coming back into sight, the mirror (decided 2026-12-11 by the user,
    # verification round 25: an unread item coming back pinged nobody)

    def test_restoring_an_unread_item_pings_who_has_it_unread_again(self):
        self.comment(self.todo, "Hi")
        lantern.read(self.bob)
        # The list the to-do is in: its watchers aren't told of the restore
        self.act(lambda: ops.trash(self.shared, actor=self.ada))
        self.assertEqual(
            self.pinged(lambda: ops.restore(self.shared, actor=self.ada)),
            {self.cleo.pk},
        )

    def test_showing_an_unread_item_to_a_client_again_pings_the_client(self):
        self.comment(self.todo, "Hi")
        lantern.read(self.bob)
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(
            self.pinged(
                lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada)
            ),
            {self.cleo.pk},
        )
        # Read meanwhile: nothing comes back, no ping
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        lantern.read(self.cleo)
        Notification.objects.filter(user=self.cleo).update(read_at=timezone.now())
        self.assertNotIn(
            self.cleo.pk,
            self.pinged(
                lambda: ops.set_visibility(self.shared, visible=True, actor=self.ada)
            ),
        )

    def test_adding_someone_back_to_the_project_pings_them(self):
        from biwak.projects.operations import add_member, remove_member

        self.comment(self.todo, "Hi")
        self.act(lambda: remove_member(self.project, self.cleo, actor=self.ada))
        self.assertIn(
            self.cleo.pk,
            self.pinged(lambda: add_member(self.project, self.cleo, actor=self.ada)),
        )

    def test_opening_the_project_to_all_staff_again_pings_them(self):
        from biwak.projects.operations import update_project

        Membership.objects.filter(project=self.project, user=self.bob).delete()
        self.comment(self.todo, "Hi")
        self.act(
            lambda: update_project(self.project, actor=self.ada, is_all_access=False)
        )
        self.assertIn(
            self.bob.pk,
            self.pinged(
                lambda: update_project(self.project, actor=self.ada, is_all_access=True)
            ),
        )

    def test_moving_back_into_the_project_pings_who_sees_it_again(self):
        from biwak.test_utils import project as make_project

        other = make_project("Other", members=[self.ada], all_access=False)
        self.comment(self.todo, "Hi")
        self.act(
            lambda: ops.move_to_project(self.shared, project=other, actor=self.ada)
        )
        self.assertEqual(
            self.pinged(
                lambda: ops.move_to_project(
                    self.shared, project=self.project, actor=self.ada
                )
            ),
            {self.bob.pk, self.cleo.pk},
        )


class FaviconTest(LanternTestCase):
    def test_the_setting(self):
        self.client.force_login(self.bob)
        # On by default
        self.assertTrue(self.bob.lantern_in_favicon)
        page = self.client.get(reverse("projects"))
        self.assertContains(page, "data-lantern-favicon")
        self.assertContains(
            self.client.get(reverse("settings")), 'name="lantern_in_favicon"'
        )
        self.client.post(
            reverse("settings_notifications"),
            {"notification_level": "everything", "mail_delivery": "each"},
        )
        self.bob.refresh_from_db()
        self.assertFalse(self.bob.lantern_in_favicon)
        self.assertNotContains(
            self.client.get(reverse("projects")), "data-lantern-favicon"
        )
        self.client.post(
            reverse("settings_notifications"),
            {
                "notification_level": "everything",
                "mail_delivery": "each",
                "lantern_in_favicon": "on",
            },
        )
        self.bob.refresh_from_db()
        self.assertTrue(self.bob.lantern_in_favicon)
        self.assertContains(
            self.client.get(reverse("projects")), "data-lantern-favicon"
        )


class APITest(LanternTestCase):
    def call(self, method, user, path, data=None):
        from biwak.accounts.models import APIToken

        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"Authorization": f"Bearer {secret}"},
        )

    def test_list_as_staff_and_client(self):
        self.comment(self.todo, "Visible")
        self.comment(self.secret, f"Internal {mentions.syntax(self.bob)}")
        lantern.bookmark(self.bob, self.todo)
        data = self.call("get", self.bob, "lantern/").json()
        self.assertEqual(
            [
                (
                    e["event"]["item"]["title"],
                    e["read"],
                    e["mentioned"],
                    e["bookmarked"],
                )
                for e in data["results"]
            ],
            [("Budget", False, True, False), ("Order the tent", False, False, True)],
        )
        data = self.call("get", self.bob, "lantern/?mentions=true").json()
        self.assertEqual(len(data["results"]), 1)
        data = self.call("get", self.cleo, "lantern/").json()
        self.assertEqual(
            [e["event"]["item"]["title"] for e in data["results"]], ["Order the tent"]
        )
        self.assertTrue(data["results"][0]["event"]["visible_to_clients"])

    def test_read(self):
        self.comment(self.todo, "Visible")
        self.comment(self.secret, "Internal")
        response = self.call(
            "post", self.bob, "lantern/read/", {"item_id": self.todo.pk}
        )
        self.assertEqual(response.json(), {"read": 1})
        data = self.call("get", self.bob, "lantern/?unread=true").json()
        self.assertEqual(
            [e["event"]["item"]["title"] for e in data["results"]], ["Budget"]
        )
        self.assertEqual(
            self.call("post", self.bob, "lantern/read/", {"all": True}).json(),
            {"read": 1},
        )
        for data in [{}, {"all": True, "item_id": self.todo.pk}]:
            self.assertEqual(
                self.call("post", self.bob, "lantern/read/", data).status_code, 400
            )
        # Clients: reading all counts only what they see
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(
            self.call("post", self.cleo, "lantern/read/", {"all": True}).json(),
            {"read": 0},
        )
        # Internal items don't exist
        response = self.call(
            "post", self.cleo, "lantern/read/", {"item_id": self.secret.pk}
        )
        self.assertEqual(response.status_code, 404)

    def test_read_all_up_to_the_newest_listed(self):
        """``until`` the newest listed's ``created_at``, ``mentions`` only
        those mentioning you (decided 2026-12-10 by the user, verification
        round 24)"""
        self.comment(self.todo, f"Look {mentions.syntax(self.bob)}")
        self.comment(self.todo, "Not a mention")
        data = self.call("get", self.bob, "lantern/").json()
        self.comment(self.secret, f"Arrived after {mentions.syntax(self.bob)}")
        until = data["results"][0]["created_at"]
        response = self.call(
            "post",
            self.bob,
            "lantern/read/",
            {"all": True, "mentions": True, "until": until},
        )
        self.assertEqual(response.json(), {"read": 1})
        response = self.call(
            "post", self.bob, "lantern/read/", {"all": True, "until": until}
        )
        self.assertEqual(response.json(), {"read": 1})
        self.assertEqual(self.items(self.bob, unread=True), ["Budget"])
        # Only with all
        for data in [
            {"item_id": self.todo.pk, "until": until},
            {"item_id": self.todo.pk, "mentions": True},
        ]:
            response = self.call("post", self.bob, "lantern/read/", data)
            self.assertEqual(response.status_code, 400)

    def test_unread(self):
        """Marking an item's entry unread again, as the menu does (decided
        2026-11-28 by the user, verification round 2)"""
        self.comment(self.todo, "Visible")
        self.call("post", self.bob, "lantern/read/", {"all": True})
        path = "lantern/unread/"
        response = self.call("post", self.bob, path, {"item_id": self.todo.pk})
        self.assertEqual(response.json(), {"unread": True})
        data = self.call("get", self.bob, "lantern/?unread=true").json()
        self.assertEqual(
            [e["event"]["item"]["title"] for e in data["results"]],
            ["Order the tent"],
        )
        # Marked by hand: never mailed
        self.assertFalse(
            Notification.objects.filter(
                user=self.bob, read_at=None, marked_unread_at=None
            ).exists()
        )
        # Nothing read to mark unread
        response = self.call("post", self.bob, path, {"item_id": self.todo.pk})
        self.assertEqual(response.json(), {"unread": False})
        response = self.call("post", self.cleo, path, {"item_id": self.secret.pk})
        self.assertEqual(response.status_code, 404)


class AssignedAndMentionedTest(LanternTestCase):
    """One notification for a change which assigns and mentions the same
    person: the assignment's (decided 2026-11-21)"""

    def told(self, user):
        return list(
            Notification.objects
            .filter(user=user, event__item=self.item)
            .order_by("pk")
            .values_list("event__action", flat=True)
        )

    def create(self, **kwargs):
        self.item = self.act(
            lambda: ops.create_todo(
                todolist=self.shared, title="Pack", creator=self.ada, **kwargs
            )
        )

    def test_create_with_both(self):
        self.create(assignees=[self.bob], notes=f"For {mentions.syntax(self.bob)}")
        self.assertEqual(self.told(self.bob), ["assigned"])
        event = Notification.objects.get(user=self.bob, event__item=self.item).event
        self.assertEqual(event.data["mentioned"], [self.bob.pk])
        created = Event.objects.get(item=self.item, action="created")
        self.assertNotIn("mentioned", created.data)

    def test_edit_with_both(self):
        self.act(
            lambda: ops.update_todo(
                self.todo,
                actor=self.ada,
                notes=f"For {mentions.syntax(self.bob)}",
                assignees=[self.bob],
            )
        )
        self.item = self.todo
        # Bob followed the to-do already, and was told of its creation (a
        # fixture): only the new ones count
        Notification.objects.filter(user=self.bob, event__action="created").delete()
        self.assertEqual(self.told(self.bob), ["assigned"])

    def test_only_a_mention(self):
        self.create(notes=f"For {mentions.syntax(self.bob)}")
        self.assertEqual(self.told(self.bob), ["created"])
        event = Notification.objects.get(user=self.bob, event__item=self.item).event
        self.assertEqual(event.data["mentioned"], [self.bob.pk])

    def test_only_an_assignment(self):
        self.create(assignees=[self.bob])
        self.assertEqual(self.told(self.bob), ["created", "assigned"])
        assigned = Event.objects.get(item=self.item, action="assigned")
        self.assertNotIn("mentioned", assigned.data)

    def test_another_mentioned_and_another_assigned(self):
        self.create(assignees=[self.bob], notes=f"For {mentions.syntax(self.ada)}")
        self.create(
            assignees=[self.bob],
            notes=f"For {mentions.syntax(self.bob)}",
        )
        self.assertEqual(self.told(self.bob), ["assigned"])

    def test_a_later_mention_notifies(self):
        self.create(assignees=[self.bob])
        self.act(
            lambda: ops.add_comment(
                self.item, author=self.ada, content=mentions.syntax(self.bob)
            )
        )
        self.assertEqual(self.told(self.bob), ["created", "assigned", "commented"])
        self.act(
            lambda: ops.update_todo(
                self.item, actor=self.ada, notes=mentions.syntax(self.bob)
            )
        )
        self.assertEqual(self.told(self.bob)[-1], "edited")

    def test_wording_in_the_lantern_and_the_mail(self):
        self.create(assignees=[self.bob], notes=f"For {mentions.syntax(self.bob)}")
        self.client.force_login(self.bob)
        page = self.client.get(reverse("lantern")).content.decode()
        self.assertIn("Ada Example assigned you (and mentioned you).", page)
        self.assertNotIn("You were mentioned.", page)
        self.assertEqual(lantern.unread_count(self.bob), 1)
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=timezone.now() + dt.timedelta(minutes=11))
        message = next(m for m in mail.outbox if m.to == [self.bob.email])
        self.assertIn("Ada Example assigned you (and mentioned you).", message.body)
        self.assertEqual(message.body.count("mentioned you"), 1)
        # Others are told as before
        self.create(assignees=[self.bob, self.cleo])
        self.client.force_login(self.bob)
        page = self.client.get(reverse("lantern")).content.decode()
        self.assertIn("assigned you, Cleo Example.", page)


class CountByItemsTest(LanternTestCase):
    """The count is the number of entries the menu shows: the items with
    unread notifications (decided 2026-11-21)"""

    def test_several_notifications_on_one_item_count_once(self):
        for text in ["One", "Two", "Three"]:
            self.comment(self.todo, text)
        self.comment(self.secret, "Four")
        self.assertEqual(lantern.unread_counts(self.bob), (4, 2))
        self.assertEqual(lantern.unread_count(self.bob), 2)
        # A client only counts what it sees
        self.assertEqual(lantern.unread_counts(self.cleo), (3, 1))
        self.client.force_login(self.bob)
        self.assertEqual(
            self.client.get(reverse("lantern_count")).json(), {"unread": 2}
        )
        lantern.read(self.bob, item=self.todo)
        self.assertEqual(lantern.unread_counts(self.bob), (1, 1))

    def test_a_bookmarked_item_of_a_batch_counts_as_the_menu_shows_it(self):
        """Under "Bookmarked" on its own, the rest of the batch below
        (found 2026-11-28, verification round 2: counted as one)"""
        from biwak.bookmarks.operations import add_bookmark

        launch = ops.create_list(project=self.project, title="Launch", creator=self.ada)
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=launch)
        cook = ops.create_todo(todolist=self.internal, title="Cook", creator=self.ada)
        Notification.objects.all().delete()
        self.act(
            lambda: ops.move_todos([self.secret, cook], todolist=launch, actor=self.ada)
        )
        self.assertEqual(lantern.unread_counts(self.bob), (2, 1))
        add_bookmark(self.bob, item=cook)
        marks, unread, _read, _more = lantern.menu(self.bob)
        self.assertEqual((len(marks), len(unread)), (1, 1))
        self.assertEqual(lantern.unread_counts(self.bob), (2, 2))

    def test_following_a_bookmarked_item_of_a_batch_reads_only_its_entry(self):
        """The bookmarked item is an entry of its own: following it leaves
        the rest of the batch unread, following the batch leaves it (found
        2026-12-10, verification round 24)"""
        from biwak.bookmarks.operations import add_bookmark

        launch = ops.create_list(project=self.project, title="Launch", creator=self.ada)
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=launch)
        cook = ops.create_todo(todolist=self.internal, title="Cook", creator=self.ada)
        Notification.objects.all().delete()
        self.act(
            lambda: ops.move_todos([self.secret, cook], todolist=launch, actor=self.ada)
        )
        add_bookmark(self.bob, item=cook)
        self.client.force_login(self.bob)
        for followed, left in [(cook, self.secret), (self.secret, cook)]:
            with self.subTest(followed=followed.title):
                Notification.objects.update(read_at=None)
                notification = Notification.objects.get(
                    user=self.bob, event__item=followed
                )
                response = self.client.post(
                    reverse("lantern_open", args=[notification.pk]),
                    headers={"HX-Request": "true"},
                )
                self.assertEqual(response.status_code, 204)
                self.assertEqual(
                    list(
                        Notification.objects.filter(
                            user=self.bob, read_at__isnull=True
                        ).values_list("event__item", flat=True)
                    ),
                    [left.pk],
                )
                self.assertEqual(lantern.unread_count(self.bob), 1)

    def test_following_an_entry_reads_its_chain_as_the_menu_shows_it(self):
        """Three moves A, B, C of two to-dos each into one list, each within
        ``MERGE_AFTER`` of the one before, B read alone: the menu shows A
        and C apart (16 minutes), following A reads A only (found
        2026-12-11, verification round 25: chained with the read B, it read
        C too)"""
        launch = ops.create_list(project=self.project, title="Launch", creator=self.ada)
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=launch)
        batches = [
            [
                ops.create_todo(
                    todolist=self.internal, title=f"{name}{n}", creator=self.ada
                )
                for n in [1, 2]
            ]
            for name in "ABC"
        ]
        Notification.objects.all().delete()
        start = timezone.now()
        for minutes, todos in zip([0, 8, 16], batches, strict=True):
            with time_machine.travel(start + dt.timedelta(minutes=minutes)):
                self.act(
                    lambda todos=todos: ops.move_todos(
                        todos, todolist=launch, actor=self.ada
                    )
                )
        lantern.read(self.bob, items=batches[1])
        _marks, unread, _read, _more = lantern.menu(self.bob)
        self.assertEqual(len(unread), 2)
        a = Notification.objects.get(user=self.bob, event__item=batches[0][0])
        self.client.force_login(self.bob)
        self.client.post(
            reverse("lantern_open", args=[a.pk]), headers={"HX-Request": "true"}
        )
        self.assertEqual(
            {
                n.event.item.title
                for n in Notification.objects.filter(user=self.bob, read_at=None)
            },
            {"C1", "C2"},
        )

    def test_the_page_groups_its_entries_as_the_menu(self):
        """The A, B, C moves, B read alone: the page without "Unread" shows
        A and C as entries of their own and B as a read entry, as the menu,
        and following each reads only it (decided 2026-12-11 by the user,
        verification round 25: the page chained them into one entry)"""
        launch = ops.create_list(project=self.project, title="Launch", creator=self.ada)
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=launch)
        batches = [
            [
                ops.create_todo(
                    todolist=self.internal, title=f"{name}{n}", creator=self.ada
                )
                for n in [1, 2]
            ]
            for name in "ABC"
        ]
        Notification.objects.all().delete()
        start = timezone.now()
        for minutes, todos in zip([0, 8, 16], batches, strict=True):
            with time_machine.travel(start + dt.timedelta(minutes=minutes)):
                self.act(
                    lambda todos=todos: ops.move_todos(
                        todos, todolist=launch, actor=self.ada
                    )
                )
        lantern.read(self.bob, items=batches[1])
        for size in [50, 2]:
            with self.subTest(size=size):
                groups, cursor = lantern.page(self.bob, size=size)
                while cursor:
                    more, cursor = lantern.page(self.bob, size=size, before=cursor)
                    groups += more
                self.assertEqual(
                    [
                        (sorted(f.title for f in entry.files), entry.has_unread)
                        for entry, _e in groups
                    ],
                    [(["C1", "C2"], True), (["B1", "B2"], False), (["A1", "A2"], True)],
                )
        self.client.force_login(self.bob)
        for name, left in [("A", {"C1", "C2"}), ("C", set())]:
            a = Notification.objects.get(user=self.bob, event__item__title=f"{name}1")
            self.client.post(
                reverse("lantern_open", args=[a.pk]), headers={"HX-Request": "true"}
            )
            self.assertEqual(
                {
                    n.event.item.title
                    for n in Notification.objects.filter(user=self.bob, read_at=None)
                },
                left,
            )

    def test_only_bookmarked_items_unread_the_menu_marks_all_read(self):
        """Whenever the badge counts something (decided 2026-12-09 by the
        user, verification round 23: only bookmarked items unread, the
        menu had no "Mark all as read")"""
        from biwak.bookmarks.operations import add_bookmark

        self.comment(self.todo, "One")
        add_bookmark(self.bob, item=self.todo)
        self.client.force_login(self.bob)
        menu = self.client.get(reverse("lantern_menu")).content.decode()
        self.assertIn("Mark all as read", menu)
        lantern.read(self.bob)
        menu = self.client.get(reverse("lantern_menu")).content.decode()
        self.assertNotIn("Mark all as read", menu)

    def test_the_api_has_both_numbers(self):
        for text in ["One", "Two"]:
            self.comment(self.todo, text)
        self.comment(self.secret, "Three")
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        data = self.client.get(
            "/api/v1/lantern/", headers={"authorization": f"Bearer {secret}"}
        )
        self.assertEqual(data.status_code, 200)
        data = data.json()
        self.assertEqual((data["unread"], data["unread_items"]), (3, 2))
        self.assertEqual(len(data["results"]), 3)

    def test_counted_in_the_database(self):
        """Many unread notifications aren't loaded to be counted, the same
        number of queries for any number (consistent, 2026-11-28); only
        those whose order matters (completing and reopening, moves,
        batches) are, and the numbers stay those of the menu"""
        todos = [
            ops.create_todo(todolist=self.shared, title=f"To-do {n}", creator=self.ada)
            for n in range(10)
        ]
        for todo in todos:
            subscribe(self.bob, todo)
        events = Event.objects.bulk_create([
            Event(
                project=self.project,
                item=todos[n % 10],
                actor=self.ada,
                action="commented",
                is_client_visible=True,
            )
            for n in range(60)
        ])
        Notification.objects.bulk_create([
            Notification(user=self.bob, event=event) for event in events
        ])
        # Completed and reopened: cancels out; one "Assign…" of two
        self.act(lambda: ops.complete(self.secret, actor=self.ada))
        self.act(lambda: ops.reopen(self.secret, actor=self.ada))
        self.act(lambda: ops.assign_todos(todos[:2], [self.bob], actor=self.ada))
        self.act(lambda: ops.complete(todos[3], actor=self.ada))

        everything = lantern.group_batches(
            lantern.wanted(
                list(lantern.notifications_for(self.bob, unread=True)), self.bob
            )
        )
        expected = (len(everything), len({lantern.entry_key(n) for n in everything}))
        self.assertEqual(expected, (63, 11))

        loaded = []
        from_db = Notification.from_db.__func__

        def counting(cls, *args, **kwargs):
            instance = from_db(cls, *args, **kwargs)
            loaded.append(instance)
            return instance

        with (
            mock.patch.object(Notification, "from_db", classmethod(counting)),
            # One of them for the bookmarks among the batches' items
            self.assertNumQueries(6),
        ):
            self.assertEqual(lantern.unread_counts(self.bob), expected)
        # The completing and reopening, the to-do completed (and its
        # comments), the assignments
        self.assertLess(len(loaded), 15)


class UnreadMarkupTest(LanternTestCase):
    """Unread items have a dot and are told apart from read ones"""

    def test_read_and_unread_items_in_the_menu_and_on_the_page(self):
        self.comment(self.todo, "One")
        self.comment(self.secret, "Two")
        lantern.read(self.bob, item=self.todo)
        self.client.force_login(self.bob)
        for name in ["lantern_menu", "lantern"]:
            with self.subTest(name=name):
                html = self.client.get(reverse(name)).content.decode()
                # Not the navigation's
                html = html.split("<main", 1)[-1]
                sections = html.split('<section class="wb-lantern-item')[1:]
                self.assertEqual(len(sections), 2)
                unread = next(s for s in sections if "Budget" in s)
                read = next(s for s in sections if "Order the tent" in s)
                self.assertTrue(unread.startswith(" is-unread"))
                self.assertIn("wb-lantern-unread", unread)
                self.assertIn("wb-lantern-entry is-unread", unread)
                self.assertFalse(read.startswith(" is-unread"))
                self.assertNotIn("wb-lantern-unread", read)
                self.assertNotIn("wb-lantern-entry is-unread", read)
                # No headings, and no rule on top of the items' borders
                self.assertNotIn("<hr", html)
                self.assertNotIn(">Read<", html)


class BackAndForthTest(LanternTestCase):
    """Unread notifications of completing and reopening which cancel out
    don't show (decided 2026-11-21); an odd number shows the last"""

    def test_cancelled_out(self):
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 0)
        self.assertEqual(self.items(self.bob, unread=True), [])
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 1)
        [(_item, entries)] = lantern.menu(self.bob)[1]
        self.assertEqual([n.event.action for n in entries], ["completed"])

    def test_a_page_boundary_doesnt_split_them(self):
        # The page's edge falls between the completing and the reopening
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.comment(self.secret)
        groups, cursor = lantern.page(self.bob, size=2)
        self.assertEqual([item.title for item, _e in groups], ["Budget"])
        # No "Older" to an empty page (decided 2026-12-08, verification
        # round 21)
        self.assertIsNone(cursor)
        # And the menu's limit
        with mock.patch.object(lantern, "MENU_UNREAD", 1):
            unread = lantern.menu(self.bob)[1]
        self.assertEqual([item.title for item, _e in unread], ["Budget"])

    def test_a_page_reads_on_past_them(self):
        """A page has as many entries as asked for where there are, those
        cancelling out don't take their places"""
        self.comment(self.secret, "Before")
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.comment(self.secret, "After")
        groups, cursor = lantern.page(self.bob, size=2)
        self.assertEqual([len(e) for _i, e in groups], [2])
        self.assertIsNone(cursor)
        self.comment(self.secret, "Latest")
        groups, cursor = lantern.page(self.bob, size=2)
        self.assertEqual([len(e) for _i, e in groups], [2])
        groups, cursor = lantern.page(self.bob, size=2, before=cursor)
        self.assertEqual([len(e) for _i, e in groups], [1])
        self.assertIsNone(cursor)

    def test_menu_with_a_cancelled_pair_at_the_top(self):
        """The menu reads on past those cancelling out until it fills its
        limit, as a page (decided 2026-12-09, verification round 22)"""
        self.comment(self.secret, "Older")
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 1)
        with mock.patch.object(lantern, "MENU_UNREAD", 1):
            _marks, unread, _read, more = lantern.menu(self.bob)
        self.assertEqual([item.title for item, _e in unread], ["Budget"])
        self.assertFalse(more)
        self.comment(self.secret, "Newer")
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        with mock.patch.object(lantern, "MENU_UNREAD", 1):
            _marks, unread, _read, more = lantern.menu(self.bob)
        self.assertEqual([len(e) for _i, e in unread], [1])
        self.assertTrue(more)

    def test_a_read_completion_stays_and_the_reopening_shows(self):
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        lantern.read(self.bob)
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 1)

    def test_a_bookmarked_item_with_a_cancelled_pair_shows_its_comment(self):
        # The latest two cancel out; the older unread comment still shows
        # the bookmarked item, which the badge counts
        self.comment(self.todo, "Which tent?")
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        lantern.bookmark(self.bob, self.todo)
        self.assertEqual(lantern.unread_count(self.bob), 1)
        marks = lantern.menu(self.bob)[0]
        self.assertEqual([item.title for item, _e in marks], ["Order the tent"])
        [(_item, [notification])] = marks
        self.assertEqual(notification.event.action, "commented")

    def test_a_bookmarked_item_with_a_cancelled_pair_shows_the_read_one(self):
        self.comment(self.todo, "Which tent?")
        lantern.read(self.bob)
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        lantern.bookmark(self.bob, self.todo)
        self.assertEqual(lantern.unread_count(self.bob), 0)
        [(_item, [notification])] = lantern.menu(self.bob)[0]
        self.assertEqual(notification.event.action, "commented")

    def test_marking_unread_skips_a_pair_cancelling_out(self):
        """ "Mark as unread" takes the newest read notification the lantern
        shows, not a pair cancelling out once unread (decided 2026-12-10 by
        the user, verification round 24: it changed nothing, the API said
        ``unread: true``)"""
        self.comment(self.todo, "Which tent?")
        lantern.read(self.bob)
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        # "Mark all as read" reads the pair too (decided the same day)
        lantern.read(self.bob)
        self.assertTrue(lantern.unread(self.bob, item=self.todo))
        self.assertEqual(lantern.unread_count(self.bob), 1)
        # The pair stays read, in the entry
        [(_item, entries)] = lantern.menu(self.bob)[1]
        self.assertEqual(
            [(n.event.action, n.read_at is None) for n in entries],
            [("reopened", False), ("completed", False), ("commented", True)],
        )
        self.assertEqual(
            Notification.objects.filter(user=self.bob, read_at__isnull=True).count(),
            1,
        )

    def test_a_visibility_switched_back_split_by_a_page(self):
        """Switching the visibility and back cancels out across a page's
        edge, the menu's limit and in the badge, as completing and
        reopening (found 2026-12-14, verification round 32)"""
        subscribe(self.bob, self.internal)
        self.act(
            lambda: ops.set_visibility(self.internal, visible=True, actor=self.ada)
        )
        self.act(
            lambda: ops.set_visibility(self.internal, visible=False, actor=self.ada)
        )
        self.comment(self.secret)
        self.assertEqual(lantern.unread_count(self.bob), 1)
        groups, cursor = lantern.page(self.bob, size=2)
        self.assertEqual([item.title for item, _e in groups], ["Budget"])
        self.assertIsNone(cursor)
        with mock.patch.object(lantern, "MENU_UNREAD", 1):
            unread = lantern.menu(self.bob)[1]
        self.assertEqual([item.title for item, _e in unread], ["Budget"])

    def switch_back(self, by=None, *, minutes=30):
        """A message visible to clients made internal by Ada, ``minutes``
        before it's made visible again ``by`` her or someone else"""
        message = self.act(
            lambda: ops.create_message(
                project=self.project, title="Packing", creator=self.ada, visible=True
            )
        )
        for user in [self.bob, self.cleo]:
            subscribe(user, message)
            # Its posting read
            lantern.read(user)
        start = timezone.now()
        with time_machine.travel(start, tick=False):
            self.act(lambda: ops.set_visibility(message, visible=False, actor=self.ada))
        with time_machine.travel(start + dt.timedelta(minutes=minutes), tick=False):
            self.act(
                lambda: ops.set_visibility(message, visible=True, actor=by or self.ada)
            )
        return start + dt.timedelta(minutes=minutes)

    def client_mail(self, now):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=now + dt.timedelta(minutes=11))
        return [m for m in mail.outbox if m.to == [self.cleo.email]]

    def test_a_client_isnt_told_of_a_switch_back(self):
        """Made internal and visible again by the same person within the
        hour: clients never got the switch to internal, the missing half is
        read (decided 2026-12-14 by the user, verification round 32), as
        staff aren't told of either"""
        now = self.switch_back()
        for user in [self.bob, self.cleo]:
            with self.subTest(user=user):
                self.assertEqual(self.items(user, unread=True), [])
                self.assertEqual(lantern.unread_count(user), 0)
        self.assertEqual(self.client_mail(now), [])

    def test_a_client_is_told_after_the_hour(self):
        now = self.switch_back(minutes=61)
        self.assertEqual(self.items(self.cleo, unread=True), ["Packing"])
        self.assertEqual(lantern.unread_count(self.cleo), 1)
        (message,) = self.client_mail(now)
        self.assertIn("Ada Example made it visible to clients.", message.body)

    def test_a_client_is_told_when_someone_else_switched_it_back(self):
        """Not the same person's run: both told, as staff"""
        self.switch_back(self.bob)
        self.assertEqual(self.items(self.cleo, unread=True), ["Packing"])
        self.assertEqual(lantern.unread_count(self.cleo), 1)

    def trash_and_restore(self, by=None, *, minutes=30):
        """The to-do trashed by Ada, ``minutes`` before it's restored ``by``
        her or someone else"""
        start = timezone.now()
        with time_machine.travel(start, tick=False):
            self.act(lambda: ops.trash(self.todo, actor=self.ada))
        with time_machine.travel(start + dt.timedelta(minutes=minutes), tick=False):
            self.act(lambda: ops.restore(self.todo, actor=by or self.ada))
        return start + dt.timedelta(minutes=minutes)

    def mails(self, now):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=now + dt.timedelta(minutes=11))
        return [m for m in mail.outbox if "restored" in m.body]

    def test_restored_after_trashing_it_isnt_told(self):
        """Trashed and restored by the same person within the hour, an
        Undo: trashing tells nobody, the missing half is read, as the feed
        nets them out (decided 2026-12-16 by the user, verification round
        33)"""
        now = self.trash_and_restore()
        for user in [self.bob, self.cleo]:
            with self.subTest(user=user):
                self.assertEqual(self.items(user, unread=True), [])
                self.assertEqual(lantern.unread_count(user), 0)
        self.assertEqual(self.mails(now), [])

    def test_restored_after_the_hour_is_told(self):
        now = self.trash_and_restore(minutes=61)
        for user in [self.bob, self.cleo]:
            with self.subTest(user=user):
                self.assertEqual(self.items(user, unread=True), ["Order the tent"])
        self.assertEqual(len(self.mails(now)), 2)

    def test_restored_by_someone_else_is_told(self):
        self.trash_and_restore(self.bob)
        self.assertEqual(self.items(self.cleo, unread=True), ["Order the tent"])
        self.assertEqual(lantern.unread_count(self.cleo), 1)

    def test_marking_unread_with_only_a_pair_cancelling_out(self):
        self.act(lambda: ops.complete(self.todo, actor=self.ada))
        self.act(lambda: ops.reopen(self.todo, actor=self.ada))
        lantern.read(self.bob)
        self.assertFalse(lantern.unread(self.bob, item=self.todo))
        self.assertEqual(lantern.unread_count(self.bob), 0)


class CreatedAndAssignedTest(LanternTestCase):
    """A to-do assigned as it was created is one line, not "Ada added it."
    and "Ada assigned …" (decided 2026-12-13 by the user, UI review)"""

    def lines(self, user):
        self.client.force_login(user)
        html = self.client.get(reverse("lantern")).content.decode()
        return " ".join(html.split())

    def test_assigned_to_you(self):
        subscribe(self.bob, self.shared)
        subscribe(self.cleo, self.shared)
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        for user, whom in [(self.bob, "you"), (self.cleo, "Bob Example")]:
            with self.subTest(user=user):
                page = self.lines(user)
                self.assertIn(f"Ada Example added it and assigned {whom}.", page)
                self.assertNotIn("Ada Example added it.", page)
                self.assertNotIn("Ada Example assigned", page)

    def test_taking_it_on(self):
        subscribe(self.bob, self.shared)
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.ada],
            )
        )
        page = self.lines(self.bob)
        self.assertIn("Ada Example added it and took it on.", page)
        self.assertNotIn("Ada Example added it.", page)

    def test_at_the_creations_place(self):
        """The one line sits where the to-do was added, below a comment
        made before the next assignment (decided 2026-12-13 by the user,
        verification round 28)"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.comment(todo)
        self.act(lambda: ops.assign(todo, [dan], actor=self.ada))
        [(_item, entries)] = lantern.menu(self.bob)[1]
        self.assertEqual(
            [(n.event.action, n.line) for n in entries],
            [
                ("commented", "Ada Example commented:"),
                ("created", "Ada Example added it and assigned you, Dan Example."),
            ],
        )

    def test_taken_off_again(self):
        """Those taken off again within the minute aren't named; what's
        assigned after a removal is its own line (decided 2026-12-13 by the
        user, verification round 28)"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob, dan],
            )
        )
        self.act(lambda: ops.unassign(todo, [dan], actor=self.ada))
        self.act(lambda: ops.assign(todo, [self.ada], actor=self.ada))
        [(_item, entries)] = lantern.menu(self.bob)[1]
        self.assertEqual(
            [n.line for n in entries],
            [
                "Ada Example took it on.",
                "Ada Example added it and assigned you.",
            ],
        )

    def test_taken_off_again_and_mentioned(self):
        """Told only by an assignment made with the creation and taken back
        within the minute: the mention stays, the assignment goes (decided
        2026-12-13 by the user, verification round 29: "assigned you (and
        mentioned you)")"""
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        page = self.lines(self.bob)
        self.assertIn("Ada Example added it (and mentioned you).", page)
        self.assertNotIn("assigned you", page)
        # The API: the bookkeeping is for nobody
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        (result,) = self.client.get(
            "/api/v1/lantern/", headers={"authorization": f"Bearer {secret}"}
        ).json()["results"]
        self.assertNotIn("taken_off", result["event"]["data"])

    def test_taken_off_again_not_mentioned(self):
        """Told only by an assignment made with the creation and taken back
        within the minute: no lantern entry (decided 2026-12-13 by the user,
        verification round 29), the count too"""
        dan = person("Dan")
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob, dan],
            )
        )
        self.assertEqual(lantern.unread_count(self.bob), 1)
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 0)
        self.assertEqual(lantern.page(self.bob), ([], None))
        # Dan is still told
        self.assertIn("Ada Example added it and assigned you.", self.lines(dan))

    def test_taken_off_again_subscribed_to_the_list(self):
        """Subscribed to the list on "only what concerns me": the creation
        told them through the assignment only, so nothing is left (found
        2026-12-14 in verification round 30: every subscriber of the list
        counted as told of the creation, "Ada added it." stayed)"""
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        self.assertEqual(lantern.unread_count(self.bob), 0)

    def test_taken_off_again_watching_the_list(self):
        """Watching the list ("everything"), the creation stays"""
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        self.assertIn("Ada Example added it.", self.lines(self.bob))

    def taken_off_after_a_move(self, watched):
        """Created in Shared with Bob assigned, moved to Other and Bob
        taken off within the minute; whether Bob is still told of the
        creation"""
        other = ops.create_list(
            project=self.project, title="Other", creator=self.ada, visible=True
        )
        subscribe(self.bob, other if watched == "other" else self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.move_todo(todo, todolist=other, actor=self.ada))
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        return Notification.objects.filter(
            user=self.bob, event__item=todo, event__action=Action.CREATED
        ).exists()

    def test_taken_off_after_a_move_watching_the_first_list(self):
        """Moved to another list within the minute: the list it was created
        in is the one whose watchers were told of the creation, not the one
        it's in now (found 2026-12-14 in verification round 30)"""
        self.assertTrue(self.taken_off_after_a_move("shared"))

    def test_taken_off_after_a_move_watching_the_second_list(self):
        """The other way: watching only the list it moved into, told of the
        creation by the assignment only"""
        self.assertFalse(self.taken_off_after_a_move("other"))

    def mention_edited_out(self, *, before):
        """Created mentioning and assigning Bob, the mention edited out of
        the notes and Bob taken off within the minute, the edit ``before``
        the taking off or after it"""
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        steps = [
            lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"),
            lambda: ops.unassign(todo, [self.bob], actor=self.ada),
        ]
        for step in steps if before else steps[::-1]:
            self.act(step)
        # The edit tells through the subscription kept (decided 2026-12-14
        # by the user, verification round 30)
        self.assertIn("Ada Example changed it.", self.lines(self.bob))
        return Notification.objects.filter(
            user=self.bob,
            event__item=todo,
            event__action__in=[Action.CREATED, Action.ASSIGNED],
        )

    def test_taken_off_after_the_mention_was_edited_out(self):
        """Neither assigned nor mentioned any more: not told of the creation
        or the assignment (found 2026-12-14 in verification round 30: "Ada
        added it (and mentioned you)." stayed, ``forget_mentions()``
        skipping assignments)"""
        self.assertFalse(self.mention_edited_out(before=True).exists())

    def test_mention_edited_out_after_the_taking_off(self):
        """The other order, the same"""
        self.assertFalse(self.mention_edited_out(before=False).exists())

    def test_mention_edited_out_still_assigned(self):
        """Still assigned, the assignment's notification stays as it was,
        "(and mentioned you)" too (decided 2026-12-14 by the user,
        verification round 30)"""
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"))
        self.assertIn(
            "Ada Example assigned you (and mentioned you).", self.lines(self.bob)
        )

    def created_told(self, todo):
        """Whether Bob is told of the to-do's creation"""
        return Notification.objects.filter(
            user=self.bob, event__item=todo, event__action=Action.CREATED
        ).exists()

    def test_watching_mention_edited_out(self):
        """Watching the list, assigned and mentioned at the creation, the
        mention edited out and taken off within the minute (either order):
        told of the creation as without the assignment (found 2026-12-14 in
        verification round 31: the assignment had taken the creation's
        mention over, nothing was left)"""
        subscribe(self.bob, self.shared)
        for before in [True, False]:
            with self.subTest(before=before):
                self.assertEqual(
                    [n.event.action for n in self.mention_edited_out(before=before)],
                    [Action.CREATED],
                )
                Notification.objects.filter(user=self.bob).delete()

    def assigning_edit_mention_edited_out(self, *, before):
        """Created without Bob, an edit assigning and mentioning him, the
        mention edited out and Bob taken off within the minute"""
        todo = self.act(
            lambda: ops.create_todo(todolist=self.shared, title="New", creator=self.ada)
        )
        self.act(
            lambda: ops.update_todo(
                todo,
                actor=self.ada,
                notes=f"Ask {mentions.syntax(self.bob)}",
                assignees=[self.bob],
            )
        )
        steps = [
            lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"),
            lambda: ops.unassign(todo, [self.bob], actor=self.ada),
        ]
        for step in steps if before else steps[::-1]:
            self.act(step)
        return todo

    def test_assigning_edit_mention_edited_out(self):
        """An edit assigning and mentioning Bob, the mention edited out and
        Bob taken off within the minute (either order): the edit tells him
        through the subscription kept, as one assigning only (decided
        2026-12-14 by the user, verification round 30; found in round 31:
        the assignment had taken the edit's mention over)"""
        for before in [True, False]:
            with self.subTest(before=before):
                todo = self.assigning_edit_mention_edited_out(before=before)
                self.assertEqual(
                    list(
                        Notification.objects.filter(
                            user=self.bob, event__item=todo
                        ).values_list("event__action", flat=True)
                    ),
                    [Action.EDITED],
                )
                self.assertIn("Ada Example changed it.", self.lines(self.bob))

    def bob_told(self, todo):
        """What Bob is told of about the to-do"""
        return sorted(
            Notification.objects.filter(user=self.bob, event__item=todo).values_list(
                "event__action", flat=True
            )
        )

    def test_watching_mention_edited_out_after_the_minute(self):
        """Watching the list, assigned and mentioned at the creation, taken
        off within the minute and the mention edited out after it (before
        the mail): told of the creation as without the assignment (found
        2026-12-14 in verification round 32: the creation's minute was
        asked at the edit's time, though ``taken_off`` said it was)"""
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=2)):
            self.act(lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"))
        self.assertEqual(self.bob_told(todo), [Action.CREATED, Action.EDITED])
        self.assertIn("Ada Example added it.", self.lines(self.bob))

    def test_assigning_edit_mention_edited_out_after_the_minute(self):
        """An edit within the minute assigning and mentioning Bob, Bob taken
        off within it and the mention edited out after it: the edit tells
        him through the subscription kept, not kept out by its ``assigned``
        (found 2026-12-14 in verification round 32: nothing was left)"""
        todo = self.act(
            lambda: ops.create_todo(todolist=self.shared, title="New", creator=self.ada)
        )
        self.act(
            lambda: ops.update_todo(
                todo,
                actor=self.ada,
                notes=f"Ask {mentions.syntax(self.bob)}",
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=2)):
            self.act(lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"))
        self.assertEqual(self.bob_told(todo), [Action.EDITED])
        self.assertIn("Ada Example changed it.", self.lines(self.bob))

    def replaced(self, replace, *, watching=False):
        """Created with Bob assigned, replaced by Dan within the minute
        through ``replace(todo, dan)``; what Bob is told of"""
        dan = person("Dan")
        if watching:
            subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: replace(todo, dan))
        # Dan is told
        self.assertTrue(
            Notification.objects.filter(
                user=dan, event__item=todo, event__action=Action.ASSIGNED
            ).exists()
        )
        return self.bob_told(todo)

    def test_replaced_by_an_edit(self):
        """An edit replacing Bob within the creation's minute, and the
        assignment replacing him in it, don't tell him (decided 2026-12-14
        by the user, verification round 32: "Ada assigned Dan." and "Ada
        changed it.", subscribed only by the assignment taken back)"""
        self.assertEqual(self.replaced(self.edit_replacing), [])

    def edit_replacing(self, todo, dan):
        ops.update_todo(todo, actor=self.ada, title="Newer", assignees=[dan])

    def test_replaced_by_an_edit_watching(self):
        """Watching the list, told of the creation still"""
        self.assertEqual(
            self.replaced(self.edit_replacing, watching=True), [Action.CREATED]
        )

    def test_replaced_by_assign_instead_of(self):
        """ "Assign…" with "Instead of" the same (decided 2026-12-14 by the
        user, verification round 32)"""

        def replace(todo, dan):
            ops.assign_todos([todo], [dan], actor=self.ada, replace=True)

        self.assertEqual(self.replaced(replace), [])

    def test_replaced_after_the_minute(self):
        """After the creation's minute the assignment tells its subscribers
        as before"""

        def replace(todo, dan):
            with time_machine.travel(timezone.now() + dt.timedelta(minutes=2)):
                ops.assign_todos([todo], [dan], actor=self.ada, replace=True)

        self.assertEqual(
            self.replaced(replace), [Action.ASSIGNED, Action.ASSIGNED, Action.CREATED]
        )

    def test_replaced_by_a_merged_edit(self):
        """An edit replacing Bob within the creation's minute merges into an
        earlier edit that told him through the assignment's subscription:
        that notification goes too (found 2026-12-16 in verification round
        33: "Ada changed it." stayed, ``keep_out()`` only stopped new
        ones)"""
        dan = person("Dan")
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.update_todo(todo, actor=self.ada, title="Newer"))
        self.assertIn(Action.EDITED, self.bob_told(todo))
        self.act(
            lambda: ops.update_todo(
                todo, actor=self.ada, title="Newest", assignees=[dan]
            )
        )
        self.assertEqual(
            Event.objects.filter(item=todo, action=Action.EDITED).count(), 1
        )
        self.assertEqual(self.bob_told(todo), [])

    def test_replaced_mentioned_and_edited_out(self):
        """Replaced by an edit within the creation's minute, then mentioned
        and the mention edited out again, all one merged edit: not told of
        it, the subscription the assignment taken back made doesn't count
        (found 2026-12-16 in verification round 33: ``told_anyway()``
        ignored ``replaced``, "Ada changed it." stayed)"""
        dan = person("Dan")
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(
            lambda: ops.update_todo(
                todo, actor=self.ada, title="Newer", assignees=[dan]
            )
        )
        self.assertEqual(self.bob_told(todo), [])
        self.act(
            lambda: ops.update_todo(
                todo, actor=self.ada, notes=f"Ask {mentions.syntax(self.bob)}"
            )
        )
        self.assertEqual(self.bob_told(todo), [Action.EDITED])
        self.act(lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"))
        self.assertEqual(
            Event.objects.filter(item=todo, action=Action.EDITED).count(), 1
        )
        self.assertEqual(self.bob_told(todo), [])

    def test_replaced_until_brought_back(self):
        """``replaced`` stays on a merged edit until ``bring_back()``, as
        ``unmentioned`` does: a later edit by Ada merged into it doesn't
        tell Bob, who holds the subscription; assigned again, it does
        (decided 2026-12-16 by the user, verification round 33)"""
        dan = person("Dan")
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(
            lambda: ops.update_todo(
                todo, actor=self.ada, title="Newer", assignees=[dan]
            )
        )
        edit = Event.objects.get(item=todo, action=Action.EDITED)
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=3)):
            self.act(lambda: ops.update_todo(todo, actor=self.ada, title="Newest"))
            edit.refresh_from_db()
            self.assertEqual(edit.data["replaced"], [self.bob.pk])
            self.assertEqual(self.bob_told(todo), [])
            self.act(lambda: ops.assign(todo, [self.bob], actor=self.ada))
            edit.refresh_from_db()
            self.assertNotIn("replaced", edit.data)
            self.act(lambda: ops.update_todo(todo, actor=self.ada, title="Last"))
        self.assertEqual(
            Event.objects.filter(item=todo, action=Action.EDITED).count(), 1
        )
        self.assertEqual(self.bob_told(todo), [Action.ASSIGNED, Action.EDITED])

    def test_read_then_assigned_and_mentioned_again(self):
        """Assigned and mentioned at the creation, taken off within the
        minute, read, the mention edited out; twenty minutes later an edit
        assigns and mentions Bob again and the mention is edited out: the
        read notification stays and the later edit doesn't tell him besides
        "assigned you" (found 2026-12-16 in verification round 33: the old
        assignment's mention was judged against the new mention's time,
        its read notification deleted, and ``_tell_instead()`` reached the
        later edit)"""
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        first = Notification.objects.get(
            user=self.bob, event__item=todo, event__action=Action.ASSIGNED
        )
        Notification.objects.filter(user=self.bob).update(read_at=timezone.now())
        self.act(lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"))
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=20)):
            self.act(
                lambda: ops.update_todo(
                    todo,
                    actor=self.ada,
                    notes=f"Ask {mentions.syntax(self.bob)} again",
                    assignees=[self.bob],
                )
            )
            later = Event.objects.filter(item=todo, action=Action.EDITED).latest("pk")
            self.assertFalse(
                Notification.objects.filter(user=self.bob, event=later).exists()
            )
            self.act(lambda: ops.update_todo(todo, actor=self.ada, notes="Ask"))
        self.assertFalse(
            Notification.objects.filter(user=self.bob, event=later).exists()
        )
        self.assertTrue(Notification.objects.filter(pk=first.pk).exists())

    def test_told_meanwhile_by_the_assignment(self):
        """Taken off within the creation's minute, the unseen notifications
        that only the assignment's subscription brought meanwhile (a
        comment) go too, as without the assignment (decided 2026-12-16 by
        the user, verification round 33); mentioned by the event, read or
        watching the list, they stay"""
        dan = person("Dan")
        for case, stays in [
            ("plain", False),
            ("mentioned", True),
            ("read", True),
            ("watching", True),
        ]:
            with self.subTest(case=case):
                if case == "watching":
                    subscribe(self.bob, self.shared)
                todo = self.act(
                    lambda case=case: ops.create_todo(
                        todolist=self.shared,
                        title=case,
                        creator=self.ada,
                        assignees=[self.bob],
                    )
                )
                self.comment(
                    todo,
                    content=f"Ask {mentions.syntax(self.bob)}"
                    if case == "mentioned"
                    else "Hi",
                )
                commented = Notification.objects.filter(
                    user=self.bob, event__item=todo, event__action=Action.COMMENTED
                )
                self.assertTrue(commented.exists())
                if case == "read":
                    commented.update(read_at=timezone.now())
                self.act(
                    lambda todo=todo: ops.assign_todos(
                        [todo], [dan], actor=self.ada, replace=True
                    )
                )
                self.assertEqual(commented.exists(), stays)

    def test_told_meanwhile_taken_off(self):
        """Taken off without anybody in their place, the same: what only the
        assignment's subscription told meanwhile goes"""
        dan = person("Dan")
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.update_todo(todo, actor=self.ada, title="Newer"))
        self.act(lambda: ops.assign(todo, [dan], actor=self.ada))
        self.assertEqual(
            self.bob_told(todo),
            [Action.ASSIGNED, Action.ASSIGNED, Action.CREATED, Action.EDITED],
        )
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        self.assertEqual(self.bob_told(todo), [])

    def test_taken_off_after_reading(self):
        """Read or marked unread, the notifications stay when taken off
        within the minute, as a removed mention's (decided 2026-12-14 by
        the user, verification round 32: they were deleted)"""
        for seen in ["read_at", "marked_unread_at"]:
            with self.subTest(seen=seen):
                todo = self.act(
                    lambda: ops.create_todo(
                        todolist=self.shared,
                        title="New",
                        creator=self.ada,
                        assignees=[self.bob],
                    )
                )
                Notification.objects.filter(user=self.bob, event__item=todo).update(**{
                    seen: timezone.now()
                })
                self.act(
                    lambda todo=todo: ops.unassign(todo, [self.bob], actor=self.ada)
                )
                self.assertEqual(self.bob_told(todo), [Action.ASSIGNED, Action.CREATED])

    def test_watching_taken_off_after_reading(self):
        """Watching the list, assigned and mentioned at the creation, read,
        the mention edited out and taken off within the minute (either
        order): the read notification stays, nothing is told in its place
        (decided 2026-12-14 by the user, verification round 32: a new
        unread "Ada added it." came after the taking off)"""
        subscribe(self.bob, self.shared)
        for before in [True, False]:
            with self.subTest(before=before):
                todo = self.act(
                    lambda: ops.create_todo(
                        todolist=self.shared,
                        title="New",
                        notes=f"Ask {mentions.syntax(self.bob)}",
                        creator=self.ada,
                        assignees=[self.bob],
                    )
                )
                Notification.objects.filter(user=self.bob, event__item=todo).update(
                    read_at=timezone.now()
                )
                steps = [
                    lambda todo=todo: ops.update_todo(
                        todo, actor=self.ada, notes="Ask"
                    ),
                    lambda todo=todo: ops.unassign(todo, [self.bob], actor=self.ada),
                ]
                for step in steps if before else steps[::-1]:
                    self.act(step)
                self.assertEqual(self.bob_told(todo), [Action.ASSIGNED, Action.EDITED])
                self.assertFalse(
                    Notification.objects
                    .filter(user=self.bob, event__item=todo, read_at=None)
                    .exclude(event__action=Action.EDITED)
                    .exists()
                )

    def test_subscribed_before_the_assignment(self):
        """The next to-do of a repeating one, its subscribers copied before
        Bob is assigned again: taken off within the minute, still told of
        it (decided 2026-12-14 by the user, verification round 31: a
        subscription older than the assignment counts)"""
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="Weekly",
                creator=self.ada,
                assignees=[self.bob],
                due_on=dt.date(2026, 12, 14),
                recurrence="RRULE:FREQ=WEEKLY",
            )
        )
        self.act(lambda: ops.complete(todo, actor=self.ada))
        following = (
            Notification.objects
            .filter(user=self.bob, event__action=Action.CREATED)
            .exclude(event__item=todo)
            .get()
            .event.item
        )
        self.act(lambda: ops.unassign(following, [self.bob], actor=self.ada))
        self.assertTrue(self.created_told(following))

    def test_stopped_watching_within_the_minute(self):
        """Watching the list at the creation: told of it, though no longer
        watching when taken off (the to-do's subscription decides, decided
        2026-12-14 by the user, verification round 31)"""
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        set_level_override(self.bob, NotificationLevel.CONCERNS_ME, item=self.shared)
        self.act(lambda: ops.unassign(todo, [self.bob], actor=self.ada))
        self.assertTrue(self.created_told(todo))

    def test_all_assignments_of_the_minute_join(self):
        """Every assignment by the creator within the minute joins the one
        line (decided 2026-12-13 by the user, verification round 27: two
        rows "added it and assigned …")"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.act(lambda: ops.assign(todo, [dan], actor=self.ada))
        page = self.lines(self.bob)
        self.assertEqual(page.count("Ada Example added it and assigned"), 1)
        self.assertIn("Ada Example added it and assigned you, Dan Example.", page)
        self.assertNotIn("Ada Example assigned", page)
        [(_item, entries)] = lantern.menu(self.bob)[1]
        self.assertEqual(len(entries), 1)

    def test_the_apis_mentioned_is_the_notifications_own(self):
        """Joining is the menu's: the API's ``mentioned`` stays each
        notification's, as ``?mentions=true`` finds them (decided
        2026-12-13 by the user, verification round 27)"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[dan],
            )
        )
        self.assertIn("You were mentioned.", self.lines(self.bob))
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        for query, expected in [
            ("", ["assigned", "created"]),
            ("?mentions=true", ["created"]),
        ]:
            response = self.client.get(
                f"/api/v1/lantern/{query}",
                headers={"authorization": f"Bearer {secret}"},
            )
            with self.subTest(query=query):
                results = response.json()["results"]
                self.assertEqual([n["event"]["action"] for n in results], expected)
                self.assertEqual(
                    [n["mentioned"] for n in results],
                    [action == "created" for action in expected],
                )

    def test_taking_it_on_later(self):
        subscribe(self.bob, self.todo)
        self.act(lambda: ops.assign(self.todo, [self.ada], actor=self.ada))
        page = self.lines(self.bob)
        self.assertIn("Ada Example took it on.", page)
        self.assertNotIn("assigned Ada", page)

    def test_a_pages_edge(self):
        """The page looks up the creation beyond its edge and ends below it,
        with what happened in between (decided 2026-12-13 by the user,
        verification round 28: "assigned you." on one page, "added it." on
        the next)"""
        dan = person("Dan")
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                creator=self.ada,
                assignees=[self.bob],
            )
        )
        self.comment(self.todo)
        self.act(lambda: ops.assign(todo, [dan], actor=self.ada))
        groups, cursor = lantern.page(self.bob, size=1)
        self.assertIsNone(cursor)
        self.assertEqual(
            [[n.line for n in entries] for _item, entries in groups],
            [
                ["Ada Example commented:"],
                ["Ada Example added it and assigned you, Dan Example."],
            ],
        )
        # Something older still on the next page
        Notification.objects.filter(user=self.bob).update(
            created_at=timezone.now() + dt.timedelta(minutes=5)
        )
        older = self.comment(self.todo)
        Notification.objects.filter(event__data__comment=older.pk).update(
            created_at=timezone.now()
        )
        groups, cursor = lantern.page(self.bob, size=1)
        self.assertEqual(len(groups), 2)
        more, cursor = lantern.page(self.bob, size=1, before=cursor)
        self.assertEqual(
            [[n.line for n in entries] for _item, entries in more],
            [["Ada Example commented:"]],
        )
        self.assertIsNone(cursor)

    def test_interleaved_at_a_pages_edge(self):
        """To-dos added and assigned interleaved: the creations the added
        rows' assignments join are looked up too (decided 2026-12-13 by the
        user, verification round 29: "Ada assigned you." split from its
        creation on the next page)"""
        subscribe(self.bob, self.shared)

        def create(title):
            return self.act(
                lambda: ops.create_todo(
                    todolist=self.shared, title=title, creator=self.ada
                )
            )

        first = create("First")
        second = create("Second")
        self.act(lambda: ops.assign(first, [self.bob], actor=self.ada))
        create("Third")
        self.act(lambda: ops.assign(second, [self.bob], actor=self.ada))
        groups, cursor = lantern.page(self.bob, size=1)
        self.assertIsNone(cursor)
        lines = {
            item.title: [n.line for n in entries if n.line] for item, entries in groups
        }
        self.assertEqual(
            lines,
            {
                "First": ["Ada Example added it and assigned you."],
                "Second": ["Ada Example added it and assigned you."],
                "Third": ["Ada Example added it."],
            },
        )


class BookmarkedCreatedAndAssignedTest(LanternTestCase):
    def test_the_one_line(self):
        """A bookmarked item's latest says the lantern's one line too
        (decided 2026-12-13 by the user, verification round 27)"""
        subscribe(self.bob, self.shared)
        todo = self.act(
            lambda: ops.create_todo(
                todolist=self.shared,
                title="New",
                notes=f"Ask {mentions.syntax(self.bob)}",
                creator=self.ada,
                assignees=[self.ada],
            )
        )
        lantern.bookmark(self.bob, todo)
        [(_item, [notification])] = lantern.menu(self.bob)[0]
        self.assertEqual(notification.line, "Ada Example added it and took it on.")
        self.assertTrue(notification.shows_mentioned)
        self.assertFalse(notification.mentioned)
