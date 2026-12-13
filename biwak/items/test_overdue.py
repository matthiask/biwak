"""The due date as a badge (specs/todos.md, "The to-do's page"): danger when an open
to-do is past due, quiet "Today", never for completed ones"""

import datetime as dt
from zoneinfo import ZoneInfo

import time_machine
from django.test import TestCase
from django.urls import reverse

from biwak.items import operations as ops
from biwak.test_utils import person, project


NOW = dt.datetime(2026, 11, 20, 10, 0, tzinfo=ZoneInfo("Europe/Zurich"))
DAY = dt.timedelta(days=1)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = person("Ada")
        cls.project = project(members=[cls.ada])
        cls.todolist = ops.create_list(
            project=cls.project, title="Launch", creator=cls.ada
        )

    def setUp(self):
        travel = time_machine.travel(NOW, tick=False)
        travel.start()
        self.addCleanup(travel.stop)
        self.client.force_login(self.ada)
        self.today = NOW.date()

    def todo(self, due_on, *, completed=False):
        item = ops.create_todo(
            todolist=self.todolist, title="Pack", creator=self.ada, due_on=due_on
        )
        if completed:
            ops.complete(item, actor=self.ada)
        return item


class DueBadgeTest(Base):
    def pages(self, item):
        """Where a to-do shows its date: the list, the board, the to-do's
        page, "my to-dos" and the list by due date"""
        yield self.todolist.get_absolute_url()
        yield self.todolist.get_absolute_url() + "?view=board"
        yield item.get_absolute_url()
        yield reverse("todos") + "?assignee=anybody"
        yield reverse("project_todos", args=[self.project.pk])

    def assert_badge(self, item, expected):
        for url in self.pages(item):
            html = self.client.get(url).content.decode()
            # A later date is only text; the to-do's page has it in its facts
            shown = (
                None
                if url == item.get_absolute_url() and expected == "later"
                else expected
            )
            for state in ["overdue", "today", "later"]:
                self.assertEqual(
                    f'data-due="{state}"' in html, state == shown, (url, state)
                )

    def test_overdue(self):
        item = self.todo(self.today - DAY)
        self.assert_badge(item, "overdue")
        html = self.client.get(self.todolist.get_absolute_url()).content.decode()
        self.assertIn("Overdue · 19 Nov", html)
        self.assertIn("wb-tone-danger", html)

    def test_overdue_since_another_year(self):
        self.todo(dt.date(2024, 11, 17))
        html = self.client.get(self.todolist.get_absolute_url()).content.decode()
        self.assertIn("Overdue · 17 Nov 2024", html)

    def test_today(self):
        item = self.todo(self.today)
        self.assert_badge(item, "today")
        html = self.client.get(self.todolist.get_absolute_url()).content.decode()
        self.assertIn(">Today<", html)
        self.assertNotIn("wb-tone-danger", html)

    def test_later_is_plain_text(self):
        self.assert_badge(self.todo(self.today + DAY), "later")

    def test_no_date_no_badge(self):
        item = self.todo(None)
        for url in self.pages(item):
            self.assertNotContains(self.client.get(url), "data-due=")

    def test_completed_is_never_overdue(self):
        item = self.todo(self.today - DAY, completed=True)
        for url in [item.get_absolute_url(), reverse("todos") + "?completed=1"]:
            html = self.client.get(url).content.decode()
            self.assertNotIn('data-due="overdue"', html, url)
            self.assertNotIn("wb-tone-danger", html, url)

    def test_the_day_is_the_persons_today(self):
        # Just before midnight in Zurich it's still the 20th there
        with time_machine.travel(NOW.replace(hour=23, minute=50), tick=False):
            item = self.todo(self.today)
            self.assert_badge(item, "today")


class PaletteBadgeTest(Base):
    """Bookmarked to-dos in the palette's results"""

    def bookmarked(self, item):
        from biwak.bookmarks import operations as link_ops

        link_ops.add_bookmark(self.ada, item=item)
        return self.client.get(reverse("palette")).json()["bookmarks"][0]["due"]

    def test_overdue_today_later_and_completed(self):
        self.assertEqual(
            self.bookmarked(self.todo(self.today - DAY)),
            {"state": "overdue", "label": "Overdue · 19 Nov"},
        )
        self.assertEqual(
            self.bookmarked(self.todo(self.today)),
            {"state": "today", "label": "Today"},
        )
        self.assertIsNone(self.bookmarked(self.todo(self.today + DAY)))
        self.assertIsNone(self.bookmarked(self.todo(self.today - DAY, completed=True)))

    def test_the_year_of_an_older_one(self):
        self.assertEqual(
            self.bookmarked(self.todo(dt.date(2024, 11, 17))),
            {"state": "overdue", "label": "Overdue · 17 Nov 2024"},
        )

    def test_other_kinds_have_none(self):
        from biwak.bookmarks import operations as link_ops

        link_ops.add_bookmark(self.ada, item=self.todolist)
        data = self.client.get(reverse("palette")).json()
        self.assertIsNone(data["bookmarks"][0]["due"])


class TodoPageBadgeTest(Base):
    """On the to-do's page the badge sits next to the date in the facts
    (specs/todos.md, "The to-do's page")"""

    def facts(self, item):
        html = self.client.get(item.get_absolute_url()).content.decode()
        return html[html.index('<dl class="wb-facts">') : html.index("</dl>")]

    def test_overdue_next_to_the_date(self):
        facts = self.facts(self.todo(self.today - DAY))
        self.assertRegex(
            facts,
            r"19 Nov 2026</span>\s*<span\s+class=\"badge wb-tone-danger\""
            r"[^>]*>Overdue</span>",
        )

    def test_today_next_to_the_date(self):
        facts = self.facts(self.todo(self.today))
        self.assertRegex(facts, r"20 Nov 2026</span>\s*<span[^>]*>Today</span>")

    def test_later_is_just_the_date(self):
        facts = self.facts(self.todo(self.today + DAY))
        self.assertRegex(facts, r'title="Saturday, 21 November 2026"\s*>21 Nov 2026<')
        self.assertNotIn("data-due", facts)

    def test_no_badge_line_above_the_facts(self):
        item = self.todo(self.today - DAY)
        html = self.client.get(item.get_absolute_url()).content.decode()
        self.assertEqual(html.count('data-due="overdue"'), 1)


class EmptyFactsTest(Base):
    """Without a due date the facts say so in one phrase, the label only for
    screen readers (decided 2026-11-27); without a repeat nothing (decided
    2026-12-13 by the user, UI review)"""

    def facts(self, item):
        html = self.client.get(item.get_absolute_url()).content.decode()
        return html[html.index('<dl class="wb-facts">') : html.index("</dl>")]

    def test_no_due_date_and_no_repeat(self):
        facts = self.facts(self.todo(None))
        self.assertRegex(facts, r'<dt class="visually-hidden">Due on</dt>')
        self.assertIn("No due date", facts)
        # A to-do that doesn't repeat says nothing about it (decided
        # 2026-12-13 by the user, UI review)
        self.assertNotIn("Repeats", facts)
        self.assertNotIn("Doesn't repeat", facts)

    def test_labels_shown_with_a_date(self):
        facts = self.facts(self.todo(self.today + DAY))
        self.assertRegex(facts, r"<dt\s*>Due on</dt>")
        self.assertNotIn("No due date", facts)


class UnderHeadingTest(Base):
    """Under an "Overdue" or "Today" heading (Home, the to-dos by due date)
    rows show the plain date: the heading says it once (decided 2026-12-13
    by the user, UI review); elsewhere the badge stays"""

    def section(self, url, key):
        html = self.client.get(url).content.decode()
        start = html.index(f'data-section="{key}"')
        return html[start : html.index("</section>", start)]

    def assert_plain(self, section, state, day):
        self.assertIn(f'data-due="{state}"', section)
        self.assertNotIn("badge wb-tone", section)
        self.assertNotIn("Overdue ·", section)
        self.assertIn("bi-calendar-event", section)
        self.assertIn(day, section)

    def test_overdue_and_today_on_the_todos_page_by_due_date(self):
        overdue = self.todo(self.today - DAY)
        today = self.todo(self.today)
        ops.assign(overdue, [self.ada], actor=self.ada)
        ops.assign(today, [self.ada], actor=self.ada)
        url = reverse("todos") + "?grouping=due"
        self.assert_plain(self.section(url, "overdue"), "overdue", "Thu, 19 Nov")
        self.assert_plain(self.section(url, "today"), "today", "Fri, 20 Nov")

    def test_home(self):
        ops.assign(self.todo(self.today - DAY), [self.ada], actor=self.ada)
        ops.assign(self.todo(self.today), [self.ada], actor=self.ada)
        html = self.client.get(reverse("dashboard")).content.decode()
        start = html.index('data-section="overdue"')
        overdue = html[start : html.index('data-section="today"')]
        self.assert_plain(overdue, "overdue", "19 Nov")
        start = html.index('data-section="today"')
        today = html[start : html.index("</section>", start)]
        self.assert_plain(today, "today", "20 Nov")

    def test_the_badge_stays_by_project(self):
        ops.assign(self.todo(self.today - DAY), [self.ada], actor=self.ada)
        html = self.client.get(reverse("todos")).content.decode()
        self.assertIn("Overdue · 19 Nov", html)
