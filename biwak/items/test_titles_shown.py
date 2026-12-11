"""Titles mentioning somebody are shown with ``@`` and the name wherever
they're shown, never as the syntax (found 2026-12-11, verification round
25: lists' titles with a mention, made by the API, and docs whose first
line mentions somebody showed ``[@Bob](person:N)`` on their pages, in
forms, messages, mails and pushes). The stored title keeps the syntax."""

import datetime
import re

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken, NotificationLevel
from biwak.accounts.readers import reading_as
from biwak.activity import lantern, push
from biwak.activity.models import Mention, Notification
from biwak.activity.operations import set_level_override
from biwak.items import operations as ops
from biwak.items.models import Item, Todo
from biwak.test_utils import person, project, tags


SYNTAX = "](person:"


class TitlesShownTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada, self.bob])
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            f"/api/v1/projects/{self.project.pk}/lists/",
            {"title": "Ask @Bob"},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.list = Item.objects.get(pk=response.json()["id"])
        self.assertIn(SYNTAX, self.list.title)
        self.other = ops.create_list(
            project=self.project,
            title=f"Later with [@Bob](person:{self.bob.pk})",
            creator=self.ada,
        )
        self.todo = ops.create_todo(
            todolist=self.list,
            title="Call the printer",
            creator=self.ada,
            due_on=datetime.date.today(),
            assignees=[self.ada],
        )
        self.doc = ops.create_doc(
            project=self.project,
            title=f"Notes for [@Bob](person:{self.bob.pk})",
            creator=self.ada,
            content="Agenda",
        )
        self.assertIn(SYNTAX, self.doc.title)
        self.client.force_login(self.ada)

    def assertShown(self, response):
        self.assertEqual(response.status_code, 200)
        text = response.content.decode()
        shown = [
            text[max(0, i - 120) : i + 20]
            for i in range(len(text))
            if text.startswith(SYNTAX, i)
        ]
        self.assertEqual(shown, [])
        self.assertIn("@Bob", text)

    def test_pages(self):
        archived = ops.create_list(
            project=self.project,
            title=f"Old [@Bob](person:{self.bob.pk})",
            creator=self.ada,
        )
        ops.archive(archived, actor=self.ada)
        for url in [
            reverse("list", args=[self.list.pk]),
            reverse("project", args=[self.project.pk]),
            reverse("todos"),
            reverse("project_todos", args=[self.project.pk]) + "?archived=1",
            reverse("list_merge", args=[self.list.pk]),
            reverse("todo_move_to", args=[self.todo.pk]),
            reverse("item_share", args=[self.doc.pk]),
            reverse("doc", args=[self.doc.pk]),
            reverse("doc_versions", args=[self.doc.pk]),
        ]:
            with self.subTest(url):
                self.assertShown(self.client.get(url))

    def test_trash(self):
        for item in [self.other, self.doc]:
            with self.subTest(item.kind):
                response = self.client.post(
                    reverse("item_trash", args=[item.pk]), follow=False
                )
                message = list(get_messages(response.wsgi_request))[-1]
                self.assertNotIn(SYNTAX, str(message))
                self.assertIn("@Bob", str(message))
        self.assertShown(
            self.client.get(reverse("project_trash", args=[self.project.pk]))
        )

    def test_files_trash(self):
        response = self.client.post(
            reverse("files_trash", args=[self.project.pk]),
            {"items": [self.doc.pk]},
        )
        (message,) = get_messages(response.wsgi_request)
        self.assertNotIn(SYNTAX, str(message))
        self.assertIn("@Bob", str(message))

    def test_merge(self):
        url = reverse("list_merge", args=[self.other.pk])
        # What it does, asked first
        response = self.client.post(url, {"todolist": self.list.pk})
        self.assertShown(response)
        confirmed = re.search(r'name="confirmed" value="([^"]+)"', response.text)[1]
        response = self.client.post(
            url, {"todolist": self.list.pk, "confirmed": confirmed}
        )
        self.assertEqual(response.status_code, 302)
        (message,) = get_messages(response.wsgi_request)
        self.assertNotIn(SYNTAX, str(message))
        self.assertIn("@Bob", str(message))

    def test_stale_mail(self):
        from biwak.items.stale import warning_mail

        Todo.objects.filter(item=self.todo).update(stale_warned_at=timezone.now())
        item = Item.objects.select_related("todo", "parent").get(pk=self.todo.pk)
        message = warning_mail(self.ada, [item])
        html = message.alternatives[0][0]
        for text in [message.body, html]:
            self.assertNotIn(SYNTAX, text)
            self.assertIn("@Bob", text)

    def test_str(self):
        with reading_as(self.ada):
            for item in [self.list, self.doc]:
                self.assertNotIn(SYNTAX, str(item))
                self.assertIn("@Bob", item.shown_title)

    def test_moved_batch(self):
        # The lantern's, the push's and the mail's title of to-dos moved
        # together into a list mentioning somebody
        set_level_override(self.bob, NotificationLevel.EVERYTHING, item=self.list)
        todos = [
            ops.create_todo(todolist=self.other, title=title, creator=self.ada)
            for title in ["Proof", "Order paper"]
        ]
        Notification.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            ops.move_todos_to(todos, todolist=self.list, actor=self.ada)
        with reading_as(self.bob):
            _marks, [(batch, _entries)], _read, _more = lantern.menu(self.bob)
            for text in [batch.title, batch.line, batch.subject]:
                self.assertNotIn(SYNTAX, str(text))
                self.assertIn("@Bob", str(text))
            content = push.content(
                self.bob, list(Notification.objects.filter(user=self.bob)), batch=True
            )
            self.assertNotIn(SYNTAX, content["title"])
            self.assertNotIn(SYNTAX, content["body"])


class DocVersionTitlesTest(TestCase):
    """The versions' titles are read with the doc as item, as the heading
    beside them (decided 2026-12-11 by the user, verification round 25:
    they showed the stored labels)"""

    def test_current_names(self):
        ada = person("Ada")
        bob = person("Bob")
        doc = ops.create_doc(
            project=project(members=[ada, bob]),
            title=f"Notes for [@Robby](person:{bob.pk})",
            creator=ada,
        )
        version = doc.doc.versions.get()
        self.client.force_login(ada)
        for url in [
            reverse("doc_versions", args=[doc.pk]),
            reverse("doc_version", args=[doc.pk, version.pk]),
        ]:
            with self.subTest(url):
                response = self.client.get(url)
                self.assertContains(response, "Notes for @Bob")
                # The diff shows the source as written
                self.assertNotContains(response, "Notes for @Robby")


class ListTitleMentionsTest(TestCase):
    """Lists' title fields offer the ``@`` list as messages' and files'
    do; the title stored with its labels made safe as theirs (decided
    2026-12-11 by the user, verification round 25)"""

    def setUp(self):
        self.ada = person("Ada")
        self.zed = person("Zed")
        self.project = project(members=[self.ada, self.zed])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada
        )
        self.client.force_login(self.ada)

    def field(self, response, name):
        (tag,) = tags(response.content.decode(), cls="form-control", name=name)
        return tag

    def test_the_forms_offer_it(self):
        mentionable = reverse("mentionable", args=[self.list.pk])
        mentionable_new = reverse("mentionable_new", args=[self.project.pk])
        for url, expected in [
            (reverse("list_edit", args=[self.list.pk]), mentionable),
            (reverse("list_copy", args=[self.list.pk]), mentionable),
            (reverse("list_new", args=[self.project.pk]), mentionable_new),
        ]:
            with self.subTest(url):
                field = self.field(self.client.get(url), "title")
                self.assertEqual(field["data-mentions"], expected)

    def test_the_description_too(self):
        response = self.client.get(reverse("list_edit", args=[self.list.pk]))
        self.assertEqual(
            self.field(response, "description")["data-mentions"],
            reverse("mentionable", args=[self.list.pk]),
        )

    def test_stored_with_safe_labels_and_told(self):
        response = self.client.post(
            reverse("list_edit", args=[self.list.pk]),
            {
                "title": f"Launch with [@zed@example.org](person:{self.zed.pk})",
                "description": "",
                "view": "list",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.list.refresh_from_db()
        # Never an address as the label (``safe_labels()``)
        self.assertNotIn("example.org", self.list.title)
        self.assertIn(f"](person:{self.zed.pk})", self.list.title)
        self.assertTrue(Mention.objects.filter(item=self.list, user=self.zed).exists())
