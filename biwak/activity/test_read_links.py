"""Following a mail's or a push's link reads its item (specs/lantern.md,
"Reading", decided 2026-12-11 by the user): signed in as the person the
token names, only that notification's item, then the page without the
parameter"""

import datetime as dt
import json
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core import mail
from django.test import override_settings
from django.utils import timezone

from biwak.accounts.models import MailDelivery
from biwak.activity import lantern, mentions, push
from biwak.activity.models import Notification
from biwak.activity.operations import subscribe
from biwak.activity.reading import read_url, token
from biwak.activity.test_mails import ZURICH, MailsBase
from biwak.activity.test_push import KEYS, subscribe_device
from biwak.items import operations as ops


LINK = re.compile(r"https://biwak\.example\.org(/\S*\?read=[^\s#]+)")


class ReadLinksTest(MailsBase):
    def setUp(self):
        super().setUp()
        self.other = ops.create_todo(
            todolist=self.shared, title="Buy pegs", creator=self.ada
        )
        subscribe(self.bob, self.other)

    def comment(self, item, content="Done?"):
        self.act(lambda: ops.add_comment(item, author=self.ada, content=content))

    def unread(self):
        """The titles of Bob's items with unread notifications"""
        return sorted({
            n.event.item.title for n in lantern.notifications_for(self.bob, unread=True)
        })

    def mailed_links(self):
        message = next(m for m in mail.outbox if m.to == [self.bob.email])
        mail.outbox.clear()
        return LINK.findall(message.body)

    def mail_link(self):
        """The link of Bob's mail about the to-do"""
        self.comment(self.todo)
        self.comment(self.other)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        links = {
            link
            for link in self.mailed_links()
            if link.startswith(f"/todos/{self.todo.pk}/")
        }
        (link,) = links
        return link

    def test_reads_the_item_signed_in_as_the_recipient(self):
        self.comment(self.todo, "Again")
        link = self.mail_link()
        self.assertEqual(self.unread(), ["Buy pegs", "Order the tent"])
        self.client.force_login(self.bob)
        response = self.client.get(link)
        # Without the parameter: reloads, bookmarks and shared links don't
        # carry it
        self.assertRedirects(
            response, self.todo.get_absolute_url(), fetch_redirect_response=False
        )
        # All of the item's notifications, not the other item's
        self.assertEqual(self.unread(), ["Buy pegs"])
        self.assertEqual(self.client.get(response.url).status_code, 200)

    def test_signed_out_reads_nothing_and_signing_in_keeps_it(self):
        link = self.mail_link()
        response = self.client.get(link)
        self.assertEqual(response.status_code, 302)
        (next_url,) = parse_qs(urlsplit(response.url).query)["next"]
        self.assertEqual(next_url, link)
        self.assertEqual(self.unread(), ["Buy pegs", "Order the tent"])
        # Signed in, the login's ``next`` reads
        self.client.force_login(self.bob)
        self.client.get(next_url)
        self.assertEqual(self.unread(), ["Buy pegs"])

    def test_another_persons_session_reads_nothing(self):
        subscribe(self.cleo, self.todo)
        link = self.mail_link()
        cleo_unread = lantern.unread_count(self.cleo)
        self.client.force_login(self.cleo)
        response = self.client.get(link)
        self.assertRedirects(
            response, self.todo.get_absolute_url(), fetch_redirect_response=False
        )
        self.assertEqual(self.unread(), ["Buy pegs", "Order the tent"])
        self.assertEqual(lantern.unread_count(self.cleo), cleo_unread)

    def test_a_tampered_token_reads_nothing(self):
        self.comment(self.todo)
        self.comment(self.other)
        notification = Notification.objects.get(user=self.bob, event__item=self.todo)
        other = Notification.objects.get(user=self.bob, event__item=self.other)
        value = token(notification)
        # The other notification's pk under this one's signature
        forged = token(other).split(":")[0] + ":" + value.split(":")[1]
        self.client.force_login(self.bob)
        for bad in [forged, value + "x", "nonsense", ""]:
            with self.subTest(bad):
                response = self.client.get(self.todo.get_absolute_url(), {"read": bad})
                self.assertRedirects(
                    response,
                    self.todo.get_absolute_url(),
                    fetch_redirect_response=False,
                )
                self.assertEqual(self.unread(), ["Buy pegs", "Order the tent"])

    def test_not_when_no_longer_visible(self):
        self.comment(self.todo)
        notification = Notification.objects.get(user=self.bob, event__item=self.todo)
        url = read_url(self.todo.get_absolute_url(), notification)
        self.act(lambda: ops.trash(self.todo, actor=self.ada))
        self.client.force_login(self.bob)
        response = self.client.get(url)
        self.assertRedirects(
            response, self.todo.get_absolute_url(), fetch_redirect_response=False
        )
        self.assertIsNone(Notification.objects.get(pk=notification.pk).read_at)

    def test_reads_again_after_access_came_back(self):
        """No expiry, also across losing access (decided 2026-12-11 by the
        user, verification round 26): it reads only what they see again"""
        from biwak.projects import operations as project_ops

        self.project.is_all_access = False
        self.project.save()
        link = self.mail_link()
        self.client.force_login(self.bob)
        self.act(
            lambda: project_ops.remove_member(self.project, self.bob, actor=self.ada)
        )
        self.client.get(link)
        self.act(lambda: project_ops.add_member(self.project, self.bob, actor=self.ada))
        self.assertEqual(self.unread(), ["Buy pegs", "Order the tent"])
        self.client.get(link)
        self.assertEqual(self.unread(), ["Buy pegs"])

    def test_keeps_the_other_parameters(self):
        self.comment(self.todo)
        notification = Notification.objects.get(user=self.bob, event__item=self.todo)
        url = read_url(f"{self.todo.get_absolute_url()}?tab=a%26b", notification)
        self.client.force_login(self.bob)
        response = self.client.get(url)
        self.assertRedirects(
            response,
            f"{self.todo.get_absolute_url()}?tab=a%26b",
            fetch_redirect_response=False,
        )
        self.assertEqual(self.unread(), [])

    def test_the_token_goes_before_the_fragment(self):
        self.comment(self.todo)
        notification = Notification.objects.get(user=self.bob, event__item=self.todo)
        url = read_url("https://biwak.example.org/todos/1/#comment-2", notification)
        self.assertRegex(
            url, r"^https://biwak\.example\.org/todos/1/\?read=\S+#comment-2$"
        )

    def test_a_digest_reads_only_the_followed_item(self):
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.comment(self.todo)
        self.comment(self.other)
        Notification.objects.update(
            created_at=dt.datetime(2026, 11, 19, 22, 0, tzinfo=ZURICH)
        )
        self.send(dt.datetime(2026, 11, 20, 7, 0, tzinfo=ZURICH))
        links = self.mailed_links()
        # One per item, each with its own notification's token
        self.assertEqual(len(links), 2)
        (link,) = [
            found for found in links if found.startswith(f"/todos/{self.other.pk}/")
        ]
        self.client.force_login(self.bob)
        self.client.get(link)
        self.assertEqual(self.unread(), ["Order the tent"])

    def test_settings_and_unsubscribing_carry_no_token(self):
        self.comment(self.todo)
        self.send(timezone.now() + dt.timedelta(minutes=11))
        message = next(m for m in mail.outbox if m.to == [self.bob.email])
        for line in message.body.splitlines():
            if "settings" in line or "Unsubscribe" in line:
                with self.subTest(line):
                    self.assertNotIn("read=", line)

    @override_settings(**KEYS)
    def test_a_push_reads(self):
        subscribe_device(self.bob, created_at=timezone.now() - dt.timedelta(hours=1))
        self.act(
            lambda: ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"Poles, {mentions.syntax(self.bob)}?",
            )
        )
        self.comment(self.other)
        with patch("pywebpush.webpush") as webpush:
            push.send_due(timezone.now() + dt.timedelta(minutes=11))
        (call,) = webpush.call_args_list
        url = json.loads(call.kwargs["data"])["url"]
        self.assertIn("?read=", url)
        self.client.force_login(self.bob)
        self.client.get(url.removeprefix("https://biwak.example.org").split("#")[0])
        self.assertEqual(self.unread(), ["Buy pegs"])

    def assign_both(self):
        """The to-dos of one "Assign…" mailed to Bob, and a comment on a
        third to-do; the mail's links"""
        third = ops.create_todo(
            todolist=self.shared, title="Rent a van", creator=self.ada
        )
        subscribe(self.bob, third)
        self.comment(third)
        self.act(
            lambda: ops.assign_todos(
                [self.todo, self.other], [self.bob], actor=self.ada
            )
        )
        self.send(timezone.now() + dt.timedelta(minutes=11))
        message = next(
            m for m in mail.outbox if m.to == [self.bob.email] and "to-dos" in m.subject
        )
        mail.outbox.clear()
        return LINK.findall(message.body)

    def test_a_batchs_todo_link_reads_only_its_todo(self):
        links = self.assign_both()
        (link,) = [
            found for found in links if found.startswith(f"/todos/{self.todo.pk}/")
        ]
        self.client.force_login(self.bob)
        self.client.get(link)
        self.assertEqual(self.unread(), ["Buy pegs", "Rent a van"])

    def test_a_batchs_own_link_reads_its_entry(self):
        """As following the batch's entry in the lantern (decided 2026-12-11
        by the user): all its to-dos, nothing else"""
        links = self.assign_both()
        (batch,) = [found for found in links if found.startswith("/todos/?")]
        self.client.force_login(self.bob)
        response = self.client.get(batch)
        self.assertRedirects(response, "/todos/", fetch_redirect_response=False)
        self.assertEqual(self.unread(), ["Rent a van"])

    def test_no_open_redirect(self):
        """A path starting with two slashes stays on the site (found
        2026-12-11, verification round 26: it redirected to another host,
        as CVE-2018-14574)"""
        self.client.force_login(self.bob)
        for path in ["//evil.example/", "///evil.example/", "/\\evil.example/"]:
            with self.subTest(path):
                response = self.client.get("/x", {"read": "nonsense"}, PATH_INFO=path)
                self.assertEqual(response.status_code, 302)
                self.assertFalse(
                    urlsplit(response.url).netloc
                    or response.url.startswith(("//", "/\\")),
                    response.url,
                )

    def test_a_decoded_path_stays_the_path(self):
        """``%3F`` and ``%23`` in the path stay in the path"""
        self.client.force_login(self.bob)
        response = self.client.get(
            "/x", {"read": "nonsense", "tab": "a"}, PATH_INFO="/files/a?b#c/"
        )
        self.assertEqual(response.url, "/files/a%3Fb%23c/?tab=a")

    def test_a_batchs_own_link_after_its_newest_todo_was_read(self):
        """Reads what's still unread of the batch mailed (decided 2026-12-11
        by the user, verification round 26: it read nothing once its
        newest to-do was read alone)"""
        links = self.assign_both()
        (batch,) = [found for found in links if found.startswith("/todos/?")]
        newest = (
            Notification.objects
            .filter(user=self.bob, event__data__has_key="batch")
            .latest("created_at", "pk")
            .event.item
        )
        lantern.read(self.bob, item=newest)
        self.assertEqual(len(self.unread()), 2)
        self.client.force_login(self.bob)
        self.client.get(batch)
        self.assertEqual(self.unread(), ["Rent a van"])

    def test_a_batchs_own_link_reads_only_what_it_told(self):
        """Not what was chained into the lantern's entry after the mail
        (decided 2026-12-11 by the user, verification round 26)"""
        links = self.assign_both()
        (batch,) = [found for found in links if found.startswith("/todos/?")]
        later = [
            ops.create_todo(todolist=self.shared, title=title, creator=self.ada)
            for title in ["Pack lamps", "Pack stoves"]
        ]
        self.act(lambda: ops.assign_todos(later, [self.bob], actor=self.ada))
        self.client.force_login(self.bob)
        self.client.get(batch)
        self.assertEqual(self.unread(), ["Pack lamps", "Pack stoves", "Rent a van"])
