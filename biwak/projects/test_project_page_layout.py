"""The project page's layout (specs/core.md, "The project page"; decided
2026-12-13 by the user, UI review): one empty state, a short activity, the
lists' rows without an icon each"""

import datetime as dt
import re

from django.test import TestCase
from django.utils import timezone

from biwak.checkins import operations as checkin_ops
from biwak.items import operations as ops
from biwak.test_utils import person, project, tags


class Base(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])

    def html(self, user):
        self.client.force_login(user)
        response = self.client.get(self.project.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def empty_state(self, html):
        (found,) = re.findall(
            r"<div class=\"card mb-3\" data-empty-project>.*?</div>\s*</div>",
            html,
            re.DOTALL,
        )
        return found


class EmptyProjectTest(Base):
    def test_one_empty_state_with_what_staff_may_start(self):
        html = self.html(self.ada)
        found = self.empty_state(html)
        self.assertIn("No to-do lists, messages, docs or files yet.", found)
        self.assertIn(f'href="/projects/{self.project.pk}/lists/new/"', found)
        self.assertIn(f'href="/projects/{self.project.pk}/messages/new/"', found)
        for text in [
            "No lists yet.",
            "No messages yet.",
            "No docs or files yet.",
            "0 folders",
            "Nothing yet.",
            "All activity",
            "All messages",
        ]:
            with self.subTest(text=text):
                self.assertNotIn(text, html)

    def test_clients_start_with_a_message(self):
        found = self.empty_state(self.html(self.cleo))
        self.assertNotIn("/lists/new/", found)
        self.assertIn(f'href="/projects/{self.project.pk}/messages/new/"', found)

    def test_templates_too(self):
        self.project.is_template = True
        self.project.save()
        found = self.empty_state(self.html(self.ada))
        self.assertIn("/lists/new/", found)
        self.assertIn("/messages/new/", found)

    def test_archived_nothing_to_start(self):
        self.project.archived_at = timezone.now()
        self.project.save()
        found = self.empty_state(self.html(self.ada))
        self.assertIn("No to-do lists, messages, docs or files yet.", found)
        self.assertNotIn("/new/", found)

    def test_anything_ends_it(self):
        ops.create_message(
            project=self.project, title="Kick-off", content="Hi", creator=self.cleo
        )
        html = self.html(self.ada)
        self.assertNotIn("data-empty-project", html)
        self.assertIn("No lists yet.", html)
        self.assertIn("No docs or files yet.", html)
        # The counters only with something to count
        self.assertNotIn("0 folders", html)
        self.assertIn("All activity", html)

    def test_check_ins_end_it(self):
        """A project with check-ins isn't empty (decided 2026-12-13 by the
        user, verification round 27); an internal one only for staff"""
        checkin_ops.create_question(
            project=self.project,
            title="What are you working on?",
            creator=self.ada,
            rule="FREQ=WEEKLY;BYDAY=MO",
            starts_on=timezone.localdate(),
            time_of_day=dt.time(9),
        )
        self.assertNotIn("data-empty-project", self.html(self.ada))
        self.assertIn("data-empty-project", self.html(self.cleo))


class ActivityTest(Base):
    def test_at_most_eight_then_all_activity(self):
        for n in range(10):
            ops.create_message(
                project=self.project, title=f"Note {n}", content="Hi", creator=self.ada
            )
        html = self.html(self.ada)
        self.assertEqual(len(tags(html, cls="wb-event")), 8)
        self.assertIn(
            f'<a href="/projects/{self.project.pk}/feed/">All activity</a>', html
        )


class ListRowsTest(Base):
    def test_no_icon_per_list(self):
        """The section says they're to-do lists; docs and files keep theirs"""
        ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        ops.create_doc(
            project=self.project, title="Brief", content="", creator=self.ada
        )
        html = self.html(self.ada)
        self.assertNotIn("bi-list-check", html)
        self.assertIn("bi-file-earmark-text", html)
