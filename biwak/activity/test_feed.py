import datetime as dt
import re
from unittest import mock
from zoneinfo import ZoneInfo

import time_machine
from django.db import connection
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.utils.html import strip_tags

from biwak import cursors
from biwak.accounts.models import APIToken, User
from biwak.activity import feed
from biwak.activity.mails import describe
from biwak.activity.models import Action, Event
from biwak.activity.operations import importing, record
from biwak.bookmarks.operations import add_bookmark
from biwak.formats import format_date
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects.models import Membership
from biwak.projects.operations import (
    add_member,
    archive_project,
    remove_member,
    unarchive_project,
)
from biwak.test_utils import external, person, project


NOW = dt.datetime(2026, 11, 20, 12, 0, tzinfo=dt.UTC)


def event_at(actor, action, item, when, **data):
    """An event at a time (``record()`` uses the current time)"""
    event = record(actor=actor, action=action, project=item.project, item=item, **data)
    Event.objects.filter(pk=event.pk).update(created_at=when)
    return Event.objects.get(pk=event.pk)


def squash(response):
    """The page's text with whitespace collapsed"""
    return " ".join(response.content.decode().split())


def page_text(response):
    """The text of the page's main part, without tags"""
    return page_text_of(response.content.decode())


def page_text_of(html):
    html = html.split("<main", 1)[1].split("</main>")[0]
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class FeedBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = person("Ada")
        cls.bob = person("Bob")
        cls.cleo = person("Cleo", client=True)
        cls.project = project(members=[cls.ada, cls.bob, cls.cleo])
        cls.internal = ops.create_list(
            project=cls.project, title="Internal", creator=cls.ada
        )
        cls.shared = ops.create_list(
            project=cls.project, title="Shared", creator=cls.ada, visible=True
        )
        cls.secret = ops.create_todo(
            todolist=cls.internal, title="Secret", creator=cls.ada
        )
        cls.todo = ops.create_todo(
            todolist=cls.shared, title="Open point", creator=cls.ada
        )
        Event.objects.all().delete()

    def todos(self, todolist, count):
        todos = [
            ops.create_todo(todolist=todolist, title=f"Todo {n}", creator=self.ada)
            for n in range(count)
        ]
        Event.objects.all().delete()
        return todos


class ArchivedProjectTest(FeedBase):
    def test_archived_projects_are_out_of_the_feed(self):
        ops.create_todo(todolist=self.shared, title="Zebra crossing", creator=self.ada)
        archive_project(self.project, actor=self.ada)
        self.assertFalse(feed.feed_events(self.ada).exists())
        # A project's own feed stays readable
        self.assertTrue(feed.feed_events(self.ada, project=self.project).exists())


class ProjectArchivedTest(FeedBase):
    def test_the_line_names_the_project(self):
        # Found 2026-12-14 (verification round 30): "Ada brought Untitled
        # back from the archive"
        archive_project(self.project, actor=self.ada)
        unarchive_project(self.project, actor=self.ada)
        self.client.force_login(self.ada)
        for url in ["/feed/", f"/projects/{self.project.pk}/"]:
            with self.subTest(url=url):
                text = page_text(self.client.get(url))
                self.assertIn("Ada brought Website back from the archive", text)
                self.assertIn("Ada archived Website", text)
                self.assertNotIn("Untitled", text)


class MergeTest(FeedBase):
    def entries(self):
        events = list(feed.feed_events(self.ada))
        feed.attach(events, self.ada)
        return feed.merge(events)

    def test_consecutive_events_merge(self):
        for n, todo in enumerate(self.todos(self.shared, 5)):
            event_at(
                self.ada,
                Action.COMPLETED,
                todo,
                NOW - dt.timedelta(minutes=10 * n),
            )
        (entry,) = self.entries()
        self.assertEqual(entry.count, 5)
        self.assertEqual(entry.what, "5 to-dos")
        self.assertEqual(entry.where, "Shared")

    def test_not_across_lists_people_actions_or_hours(self):
        a, b = self.todos(self.shared, 2)
        (c,) = self.todos(self.internal, 1)
        event_at(self.ada, Action.COMPLETED, a, NOW)
        # Another list
        event_at(self.ada, Action.COMPLETED, c, NOW - dt.timedelta(minutes=1))
        event_at(self.ada, Action.COMPLETED, b, NOW - dt.timedelta(minutes=2))
        self.assertEqual([e.count for e in self.entries()], [1, 1, 1])
        Event.objects.all().delete()
        # Another person
        event_at(self.ada, Action.COMPLETED, a, NOW)
        event_at(self.bob, Action.COMPLETED, b, NOW - dt.timedelta(minutes=1))
        self.assertEqual([e.count for e in self.entries()], [1, 1])
        Event.objects.all().delete()
        # Another action
        event_at(self.ada, Action.COMPLETED, a, NOW)
        event_at(self.ada, Action.REOPENED, b, NOW - dt.timedelta(minutes=1))
        self.assertEqual([e.count for e in self.entries()], [1, 1])
        Event.objects.all().delete()
        # More than an hour apart, but chains of events within an hour merge
        event_at(self.ada, Action.COMPLETED, a, NOW)
        event_at(self.ada, Action.COMPLETED, b, NOW - dt.timedelta(minutes=61))
        self.assertEqual([e.count for e in self.entries()], [1, 1])
        event_at(self.ada, Action.COMPLETED, a, NOW - dt.timedelta(minutes=100))
        self.assertEqual([e.count for e in self.entries()], [1, 2])

    def test_not_across_midnight(self):
        a, b = self.todos(self.shared, 2)
        zurich = ZoneInfo("Europe/Zurich")
        event_at(
            self.ada,
            Action.COMPLETED,
            a,
            dt.datetime(2026, 11, 20, 0, 10, tzinfo=zurich),
        )
        event_at(
            self.ada,
            Action.COMPLETED,
            b,
            dt.datetime(2026, 11, 19, 23, 50, tzinfo=zurich),
        )
        entries = self.entries()
        self.assertEqual([e.count for e in entries], [1, 1])
        days = feed.by_day(entries)
        self.assertEqual(
            [day for day, _entries in days],
            [dt.date(2026, 11, 20), dt.date(2026, 11, 19)],
        )

    def test_day_grouping_uses_the_local_time_zone(self):
        a, b = self.todos(self.shared, 2)
        # 23:30 UTC is already the next day in Zurich, 22:30 UTC isn't
        event_at(
            self.ada, Action.EDITED, a, dt.datetime(2026, 1, 5, 23, 30, tzinfo=dt.UTC)
        )
        event_at(
            self.bob, Action.EDITED, b, dt.datetime(2026, 1, 5, 22, 30, tzinfo=dt.UTC)
        )
        days = feed.by_day(self.entries())
        self.assertEqual(
            [(day, len(entries)) for day, entries in days],
            [(dt.date(2026, 1, 6), 1), (dt.date(2026, 1, 5), 1)],
        )

    def test_project_events_merge_per_project(self):
        for user in [self.bob, self.cleo]:
            record(
                actor=self.ada,
                action=Action.ADDED,
                project=self.project,
                user=user.pk,
                name=user.full_name,
            )
        (entry,) = self.entries()
        self.assertEqual(entry.what, "2 people")
        self.assertEqual(entry.where, "Website")


class CreatedAndAssignedTest(FeedBase):
    """Creating a to-do and assigning it in one go is one line (decided
    2026-11-27)"""

    def entries(self):
        events = list(feed.feed_events(self.ada))
        feed.attach(events, self.ada)
        return feed.merge(events)

    def test_one_entry(self):
        ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.bob]
        )
        (entry,) = self.entries()
        self.assertEqual(entry.latest.action, Action.CREATED)
        self.assertEqual(
            [e.action for e in entry.latest.assigned_with.events], [Action.ASSIGNED]
        )

    def test_several_merge_as_created(self):
        for n in range(3):
            ops.create_todo(
                todolist=self.shared,
                title=f"Pack {n}",
                creator=self.ada,
                assignees=[self.ada],
            )
        (entry,) = self.entries()
        self.assertEqual(entry.what, "3 to-dos")

    def test_assigning_later_stays_apart(self):
        todo = ops.create_todo(todolist=self.shared, title="Pack", creator=self.ada)
        Event.objects.filter(item=todo).update(created_at=NOW - dt.timedelta(hours=2))
        ops.assign(todo, [self.bob], actor=self.ada)
        self.assertEqual(
            [e.action for entry in self.entries() for e in entry.events],
            [Action.ASSIGNED, Action.CREATED],
        )

    def test_the_page(self):
        ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.ada]
        )
        ops.create_todo(
            todolist=self.shared, title="Ship", creator=self.ada, assignees=[self.bob]
        )
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        # The merged entry's rows: the title and what the line doesn't say
        # (decided 2026-12-13 by the user)
        self.assertIn("Ada created 2 to-dos in Shared", text)
        self.assertIn("Pack taken on", text)
        self.assertIn("Ship assigned to Bob", text)
        self.assertNotIn("created Pack", text)
        self.assertNotIn("assigned Bob to", text)

    def test_all_assignments_of_the_minute(self):
        """Every assignment by the creator within the minute joins the
        line, as in the lantern (decided 2026-12-13 by the user,
        verification round 27)"""
        todo = ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.ada]
        )
        ops.assign(todo, [self.bob], actor=self.ada)
        (entry,) = self.entries()
        self.assertEqual(entry.latest.action, Action.CREATED)
        self.client.force_login(self.cleo)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada created Pack and assigned it to Ada , Bob", text)
        self.assertNotIn("took", text)
        self.assertNotIn("assigned Bob to", text)

    def test_taken_on_again_after_giving_it_up(self):
        """Taken on, given up and taken on again within the minute: the
        last taking on stays its own line, above the removal, not hidden in
        the creation's line below it, which doesn't name Ada (decided
        2026-12-13 by the user, verification round 28)"""
        todo = ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.ada]
        )
        ops.unassign(todo, [self.ada], actor=self.ada)
        ops.assign(todo, [self.ada], actor=self.ada)
        self.client.force_login(self.cleo)
        text = page_text(self.client.get("/feed/"))
        self.assertNotIn("and took it on", text)
        self.assertLess(text.index("took on Pack"), text.index("gave up Pack"))
        self.assertLess(text.index("gave up Pack"), text.index("created Pack"))

    def test_taken_off_again_left_out(self):
        """Someone taken off again within the minute isn't named in the
        creation's line (decided 2026-12-13 by the user, verification round
        28)"""
        todo = ops.create_todo(
            todolist=self.shared,
            title="Pack",
            creator=self.ada,
            assignees=[self.ada, self.bob],
        )
        ops.unassign(todo, [self.ada], actor=self.ada)
        self.client.force_login(self.cleo)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada created Pack and assigned it to Bob", text)
        self.assertNotIn("Ada , Bob", text)
        ops.unassign(todo, [self.bob], actor=self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertNotIn("assigned it", text)
        self.assertIn("created Pack", text)


class TakingItOnTest(FeedBase):
    """Assigning oneself reads "took on", one wording with "created … and
    took it on"; the project page puts a creation and its assignment in one
    line; a merged entry's rows are the titles alone (decided 2026-12-13
    by the user, UI review)"""

    def test_alone_and_merged(self):
        todos = self.todos(self.shared, 3)
        with time_machine.travel(NOW, tick=False):
            for todo in todos:
                ops.assign(todo, [self.ada], actor=self.ada)
        time = format_date(timezone.localtime(NOW), "TIME_FORMAT")
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                text = page_text(self.client.get("/feed/"))
                # The time in the gutter, before the line (decided 2026-12-13)
                self.assertIn("Ada took on 3 to-dos in Shared", text)
                self.assertLess(text.index(time), text.index("Ada took on"))
                self.assertIn("Todo 0", text)
                # The line says who did what, the rows name the to-dos
                self.assertNotIn("took on Todo", text)
                self.assertNotIn("assigned Ada to", text)
                # The rows don't repeat Ada, nor the entry's time
                self.assertEqual(text.count("Ada took on"), 1)
                self.assertEqual(text.count(time), 1)

    def test_rows_are_titles_in_every_language(self):
        """ "Ada hat 3 To-dos erledigt", then the titles: not "hat Todo 0
        erledigt" on every row (decided 2026-12-13 by the user)"""
        todos = self.todos(self.shared, 3)
        with time_machine.travel(NOW, tick=False):
            for todo in todos:
                ops.complete(todo, actor=self.ada)
        self.ada.language = "de"
        self.ada.save()
        self.client.force_login(self.ada)
        html = self.client.get("/feed/").content.decode()
        rows = html.split('class="list-unstyled wb-feed-rows">', 1)[1].split("</ul>")[0]
        text = " ".join(re.sub(r"<[^>]+>", " ", rows).split())
        self.assertEqual(text, "Todo 2 Todo 1 Todo 0")
        self.assertIn("hat 3 To-dos erledigt", page_text(self.client.get("/feed/")))

    def test_a_row_at_another_time_has_it(self):
        todos = self.todos(self.shared, 2)
        with time_machine.travel(NOW, tick=False):
            ops.assign(todos[0], [self.ada], actor=self.ada)
        with time_machine.travel(NOW + dt.timedelta(minutes=5), tick=False):
            ops.assign(todos[1], [self.ada], actor=self.ada)
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertEqual(
            text.count(format_date(timezone.localtime(NOW), "TIME_FORMAT")), 1
        )

    def test_with_others_it_assigns(self):
        ops.assign(self.todo, [self.ada, self.bob], actor=self.ada)
        self.client.force_login(self.cleo)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada assigned Ada , Bob to Open point", text)

    def test_another_persons_wording_stays(self):
        ops.assign(self.todo, [self.bob], actor=self.ada)
        self.client.force_login(self.bob)
        self.assertIn(
            "Ada assigned Bob to Open point", page_text(self.client.get("/feed/"))
        )

    def test_giving_up_alone_and_merged(self):
        # "gave up" as the timeline's "Ada gave this up", not "Ada removed
        # Ada from …" (decided 2026-12-14 by the user, verification round 32)
        todos = self.todos(self.shared, 3)
        for todo in todos:
            ops.assign(todo, [self.ada, self.bob], actor=self.ada)
        Event.objects.all().delete()
        ops.unassign(todos[0], [self.ada], actor=self.ada)
        self.client.force_login(self.cleo)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada gave up Todo 0", text)
        self.assertNotIn("removed Ada", text)
        for todo in todos[1:]:
            ops.unassign(todo, [self.ada], actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                text = page_text(self.client.get("/feed/")).split(" Filter ")[-1]
                self.assertIn("Ada gave up 3 to-dos in Shared", text)
                self.assertNotIn("removed", text)
                self.assertNotIn("given up", text)
        self.ada.language = "de"
        self.ada.save()
        self.client.force_login(self.ada)
        self.assertIn(
            "Ada hat 3 To-dos abgegeben", page_text(self.client.get("/feed/"))
        )
        ops.assign(todos[0], [self.ada], actor=self.ada)
        Event.objects.all().delete()
        ops.unassign(todos[0], [self.ada], actor=self.ada)
        self.assertIn("Ada hat Todo 0 abgegeben", page_text(self.client.get("/feed/")))

    def test_giving_up_among_removals(self):
        todos = self.todos(self.shared, 2)
        for todo in todos:
            ops.assign(todo, [self.ada, self.bob], actor=self.ada)
        Event.objects.all().delete()
        ops.unassign(todos[0], [self.ada], actor=self.ada)
        ops.unassign(todos[1], [self.bob], actor=self.ada)
        self.client.force_login(self.ada)
        html = self.client.get("/feed/").content.decode()
        self.assertIn("Ada removed people from 2 to-dos", page_text_of(html))
        rows = html.split('class="list-unstyled wb-feed-rows">', 1)[1].split("</ul>")[0]
        self.assertEqual(
            [
                " ".join(re.sub(r"<[^>]+>", " ", row).split())
                for row in rows.split("</li>")[:-1]
            ],
            ["Todo 1 removed Bob", "Todo 0 given up"],
        )

    def test_the_project_page(self):
        ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.ada]
        )
        ops.create_todo(
            todolist=self.shared, title="Ship", creator=self.ada, assignees=[self.bob]
        )
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                text = page_text(self.client.get(self.project.get_absolute_url()))
                self.assertIn("Ada created Pack and took it on", text)
                self.assertIn("Ada created Ship and assigned it to Bob", text)
                self.assertNotIn("assigned Ada to", text)
                self.assertNotIn("assigned Bob to", text)

    def test_the_project_pages_eight_lines_after_joining(self):
        """The project page cuts its 8 latest lines after joining: no
        assignment without its creation, and 8 lines of to-dos created and
        assigned (decided 2026-12-13 by the user, verification round 29:
        cut before, "Ada assigned Bob" alone)"""
        ops.create_todo(
            todolist=self.shared, title="Ship", creator=self.ada, assignees=[self.bob]
        )
        for n in range(7):
            ops.add_comment(self.todo, author=self.ada, content=f"Note {n}")
        self.client.force_login(self.ada)
        events = self.client.get(self.project.get_absolute_url()).context["events"]
        self.assertEqual(len(events), 8)
        self.assertNotIn(Action.ASSIGNED, [e.action for e in events])
        self.assertEqual(events[-1].action, Action.CREATED)
        self.assertEqual(events[-1].assigned_with.events[0].action, Action.ASSIGNED)
        for n in range(8):
            ops.create_todo(
                todolist=self.shared,
                title=f"Pack {n}",
                creator=self.ada,
                assignees=[self.ada],
            )
        events = self.client.get(self.project.get_absolute_url()).context["events"]
        self.assertEqual([e.action for e in events], [Action.CREATED] * 8)

    def test_the_project_page_reads_at_most_100_events(self):
        """A busy minute (an "Assign…" of 150 to-dos) isn't read whole:
        past ``LATEST_AT_MOST`` events, an assignment may show without its
        creation (decided 2026-12-14 by the user, verification round 30)"""
        now = timezone.now()
        Event.objects.bulk_create(
            Event(
                project=self.project,
                item=self.todo,
                actor=self.ada,
                action=Action.EDITED,
                created_at=now - dt.timedelta(seconds=n / 10),
            )
            for n in range(150)
        )
        events = feed.latest(Event.objects.filter(project=self.project), 8)
        self.assertEqual(len(events), feed.LATEST_AT_MOST)
        self.assertEqual(feed.LATEST_AT_MOST, 100)

    def test_reading_on_checks_again_after_joining(self):
        """Reading on to the 8th line's creation joins its assignment, and
        the next line moves up: its creation is read too (found 2026-12-14
        in verification round 31: ``latest()`` read on once and stopped)"""
        first, eighth, ninth = self.todos(self.shared, 3)
        now = timezone.now()

        def at(seconds, action, item=self.todo):
            data = {"assignees": [self.bob.pk]} if action == Action.ASSIGNED else {}
            return Event(
                project=self.project,
                item=item,
                actor=self.ada,
                action=action,
                data=data,
                created_at=now - dt.timedelta(seconds=seconds),
            )

        Event.objects.bulk_create([
            # Six lines, then a to-do created and assigned nine times: one
            # line of ten events
            *(at(10 + n, Action.EDITED) for n in range(6)),
            *(at(91 + n, Action.ASSIGNED, first) for n in range(9)),
            at(100, Action.CREATED, first),
            # The 8th and 9th lines, assignments whose creations are within
            # their minute, below the minute read first
            at(130, Action.ASSIGNED, eighth),
            at(131, Action.ASSIGNED, ninth),
            at(185, Action.CREATED, eighth),
            at(191, Action.CREATED, ninth),
        ])
        events = feed.latest(Event.objects.filter(project=self.project), 8)
        lines = feed.with_assignments(events)[:8]
        self.assertNotIn(Action.ASSIGNED, [e.action for e in lines])
        self.assertEqual(lines[-1].item, eighth)


class ConversationTest(FeedBase):
    def comment(self, author, minutes, item=None, text="Hm"):
        comment = ops.add_comment(item or self.todo, author=author, content=text)
        Event.objects.filter(data__comment=comment.pk).update(
            created_at=NOW - dt.timedelta(minutes=minutes)
        )
        return comment

    def entries(self, user=None):
        user = user or self.ada
        events = list(feed.feed_events(user))
        feed.attach(events, user)
        return feed.merge(events)

    def test_comments_on_one_item_by_anyone_make_a_conversation(self):
        self.comment(self.ada, 30, text="First")
        self.comment(self.bob, 20, text="Second")
        self.comment(self.ada, 10, text="Third")
        (entry,) = self.entries()
        self.assertTrue(entry.is_conversation)
        self.assertEqual(entry.item, self.todo)
        self.assertEqual(
            [e.excerpt for e in entry.comments], ["First", "Second", "Third"]
        )

    def faces(self, user):
        """The first conversation's faces, front first, by their titles
        ("+N" for the chip): those at rest and all of the petal"""
        self.client.force_login(user)
        html = self.client.get("/feed/").content.decode()
        mark = html.split('class="wb-feed-faces">', 1)[1].split("</div>")[0]
        # The front face comes last in the markup, above those behind it
        front = re.findall(r'title="([^"]+)"', mark)[-1]
        rest, petal = [front], [front]
        for chunk in mark.split('class="wb-feed-face-behind')[1:]:
            classes = chunk.split('"', 1)[0]
            if "wb-feed-face-more" in classes:
                face = re.search(r">(\+\d+)<", chunk)[1]
            else:
                face = re.search(r'title="([^"]+)"', chunk)[1]
            petal.append(face)
            if "wb-feed-face-petal" not in classes:
                rest.append(face)
        return rest, petal

    def mark(self, user):
        """The first conversation's faces at rest, front first"""
        return self.faces(user)[0]

    def test_the_viewer_behind_the_others(self):
        """The first other person to comment in front, the viewer behind as
        a crescent: they took part (decided 2026-12-14 by the user,
        comparing with Basecamp); the headline names nobody"""
        self.comment(self.bob, 30, text="First")
        self.comment(self.ada, 10, text="Second")
        # Ada wrote last: Bob's face in front, her own behind
        self.assertEqual(self.mark(self.ada), ["Bob Example", "Ada Example"])
        # Bob sees Ada in front
        self.assertEqual(self.mark(self.bob), ["Ada Example", "Bob Example"])
        html = self.client.get("/feed/").content.decode()
        headline = html.split('class="wb-feed-headline">', 1)[1].split("</div>")[0]
        self.assertEqual(
            " ".join(strip_tags(headline).split()), "Conversation on Open point"
        )
        # The comment icon stays in the gutter
        gutter = html.split('class="wb-feed-kind">', 1)[1].split("</span>")[0]
        self.assertIn("bi-chat", gutter)

    def test_the_others_in_the_order_they_first_commented(self):
        dan = person("Dan")
        Membership.objects.create(project=self.project, user=dan)
        self.comment(self.bob, 40, text="One")
        self.comment(dan, 30, text="Two")
        self.comment(self.bob, 20, text="Three")
        self.comment(self.ada, 10, text="Four")
        # Two behind at rest: the viewer's comes after the others
        self.assertEqual(
            self.mark(self.ada), ["Bob Example", "Dan Example", "Ada Example"]
        )
        # Somebody who didn't comment sees the three in their order
        eve = person("Eve")
        Membership.objects.create(project=self.project, user=eve)
        self.assertEqual(self.mark(eve), ["Bob Example", "Dan Example", "Ada Example"])

    def test_two_behind_at_rest_all_in_the_petal(self):
        dan, eve, finn = (person(n) for n in ["Dan", "Eve", "Finn"])
        for someone in [dan, eve, finn]:
            Membership.objects.create(project=self.project, user=someone)
        self.comment(dan, 50)
        self.comment(self.ada, 40)
        self.comment(eve, 30)
        self.comment(self.bob, 20)
        self.comment(finn, 10)
        rest, petal = self.faces(self.ada)
        self.assertEqual(rest, ["Dan Example", "Eve Example", "Bob Example"])
        # Pointed at: everybody, the viewer last
        self.assertEqual(
            petal,
            [
                "Dan Example",
                "Eve Example",
                "Bob Example",
                "Finn Example",
                "Ada Example",
            ],
        )

    def test_eight_faces_in_the_petal_then_more(self):
        names = [f"Person{n}" for n in range(10)]
        people = []
        for minutes, name in enumerate(names):
            someone = person(name)
            people.append(someone)
            Membership.objects.create(project=self.project, user=someone)
            self.comment(someone, 50 - minutes)
        self.comment(self.ada, 10)
        rest, petal = self.faces(self.ada)
        self.assertEqual(rest, [f"{name} Example" for name in names[:3]])
        # Eight faces, the viewer's always among them, behind the others
        # (decided 2026-12-14 by the user, verification round 32: "+N"
        # never stands for the viewer), then the last three others as "+3"
        self.assertEqual(
            petal,
            [f"{name} Example" for name in names[:7]] + ["Ada Example", "+3"],
        )
        # Its title names whom it stands for (decided 2026-12-14 by the
        # user, verification round 31), people who left "(inactive)" as
        # their avatars' titles (decided 2026-12-14 by the user,
        # verification round 32)
        User.objects.filter(pk=people[9].pk).update(is_active=False)
        self.client.force_login(self.ada)
        self.assertContains(
            self.client.get("/feed/"),
            'title="Person7 Example, Person8 Example, Person9 Example (inactive)"',
        )
        # Named to screen readers too, not only on hover (decided
        # 2026-12-16 by the user, verification round 33)
        self.assertIn(
            'role="img" aria-label="3 more: Person7 Example, Person8 Example,'
            ' Person9 Example (inactive)"',
            squash(self.client.get("/feed/")),
        )
        # Somebody who didn't comment: the first eight, then "+3"
        eve = person("Eve")
        Membership.objects.create(project=self.project, user=eve)
        rest, petal = self.faces(eve)
        self.assertEqual(petal, [f"{name} Example" for name in names[:8]] + ["+3"])
        # Exactly eight: no "+N"
        Event.objects.filter(actor__in=people[7:]).delete()
        rest, petal = self.faces(self.ada)
        self.assertEqual(
            petal, [f"{name} Example" for name in names[:7]] + ["Ada Example"]
        )

    def test_the_viewer_alone(self):
        self.comment(self.ada, 30, text="Note to self")
        self.comment(self.ada, 10, text="Another")
        self.assertEqual(self.faces(self.ada), (["Ada Example"], ["Ada Example"]))
        # Others see the same
        self.assertEqual(self.mark(self.bob), ["Ada Example"])

    def test_faces_without_a_viewer(self):
        """Rendered outside a request nobody is left out"""
        self.comment(self.ada, 30)
        self.comment(self.bob, 10)
        (entry,) = self.entries()
        self.assertEqual(entry.faces(), [self.ada, self.bob])
        self.assertEqual(entry.faces(self.ada), [self.bob, self.ada])

    def test_clients_arent_shown_internal_commenters(self):
        """A client's conversation has the comments they may see: a person
        whose comments were all internal shows no face, not in the petal
        either"""
        dan = person("Dan")
        Membership.objects.create(project=self.project, user=dan)
        self.comment(dan, 50, self.secret, text="Internal")
        ops.set_visibility(self.internal, visible=True, actor=self.ada)
        self.comment(self.ada, 30, self.secret, text="Now visible")
        self.comment(self.cleo, 20, self.secret, text="Thanks")
        self.assertEqual(self.faces(self.cleo), (["Ada Example", "Cleo Example"],) * 2)
        self.assertEqual(
            self.mark(self.bob), ["Dan Example", "Ada Example", "Cleo Example"]
        )

    def test_other_events_in_between_dont_break_it_up(self):
        self.comment(self.ada, 40, text="First")
        event_at(self.bob, Action.COMPLETED, self.todo, NOW - dt.timedelta(minutes=30))
        self.comment(self.bob, 20, text="Second")
        reaction = event_at(
            self.ada, Action.REACTED, self.todo, NOW - dt.timedelta(minutes=10)
        )
        entries = self.entries()
        # The conversation sits where its newest comment is: below the reaction
        self.assertEqual([e.is_conversation for e in entries], [False, True, False])
        self.assertEqual(entries[0].latest.pk, reaction.pk)
        self.assertEqual(entries[1].count, 2)
        self.assertEqual(entries[2].latest.action, Action.COMPLETED)

    def test_the_whole_day_not_across_items_or_midnight(self):
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        Event.objects.all().delete()
        self.comment(self.ada, 5, text="One")
        self.comment(self.bob, 6, other, text="Two")
        self.comment(self.bob, 60, text="Three")
        # Hours before the one after it, the same day (decided 2026-12-08)
        self.comment(self.bob, 300, text="Four")
        self.comment(self.ada, 700, text="Five")
        counts = [(e.is_conversation, e.count) for e in self.entries()]
        # "Two" is on another item
        self.assertEqual(counts, [(True, 4), (False, 1)])
        Event.objects.all().delete()
        zurich = ZoneInfo("Europe/Zurich")
        midnight = dt.datetime(2026, 11, 21, 0, 0, tzinfo=zurich)
        for n, when in enumerate([midnight, midnight - dt.timedelta(minutes=10)]):
            comment = ops.add_comment(self.todo, author=self.ada, content=str(n))
            Event.objects.filter(data__comment=comment.pk).update(created_at=when)
        self.assertEqual([e.is_conversation for e in self.entries()], [False, False])

    def test_the_page(self):
        self.comment(self.ada, 30, text="Can we do Monday?")
        self.comment(self.bob, 20, text="Monday works")
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertIn("Conversation on Open point", page_text(response))
        self.assertContains(response, "Can we do Monday?")
        self.assertContains(response, "Monday works")
        self.assertNotContains(response, "commented on")
        self.assertNotContains(response, "<details>")
        self.assertLess(
            response.text.index("Can we do Monday?"),
            response.text.index("Monday works"),
        )

    def test_clients_see_the_comments_they_may_see(self):
        # Comments while the list was internal are no events for clients
        self.comment(self.ada, 50, self.secret, text="Internal one")
        self.comment(self.ada, 40, self.secret, text="Internal two")
        ops.set_visibility(self.internal, visible=True, actor=self.ada)
        self.comment(self.ada, 30, self.secret, text="Now visible")
        self.comment(self.cleo, 20, self.secret, text="Thanks")
        self.comment(self.ada, 10, self.secret, text="Welcome")
        self.client.force_login(self.cleo)
        response = self.client.get("/feed/")
        self.assertIn("Conversation on Secret", page_text(response))
        self.assertNotContains(response, "Internal one")
        self.assertNotContains(response, "Internal two")
        for text in ["Now visible", "Thanks", "Welcome"]:
            self.assertContains(response, text)
        # Staff see all five in one conversation
        self.client.force_login(self.ada)
        days = self.client.get("/feed/").context["days"]
        entries = [e for _day, _label, es in days for e in es]
        (entry,) = [e for e in entries if e.is_conversation]
        self.assertEqual(entry.count, 5)
        # And a client sees nothing of a list that's internal again
        ops.set_visibility(self.internal, visible=False, actor=self.ada)
        self.client.force_login(self.cleo)
        self.assertNotIn("on Secret", page_text(self.client.get("/feed/")))

    def test_a_fixed_number_of_queries(self):
        def queries():
            self.client.force_login(self.ada)
            with CaptureQueriesContext(connection) as captured:
                self.client.get("/feed/")
            return len(captured)

        self.comment(self.ada, 100, text="Start")
        self.comment(self.bob, 90, text="Reply")
        few = queries()
        for n in range(8):
            self.comment(self.bob, 80 - n, text=f"More {n}")
        # More faces, in the petal and beyond it
        for n in range(10):
            someone = person(f"Person{n}")
            Membership.objects.create(project=self.project, user=someone)
            self.comment(someone, 60 - n, text=f"Joining {n}")
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        for n in range(4):
            self.comment(self.ada, 20 - n, other, text=f"Elsewhere {n}")
        self.assertEqual(queries(), few)


class ConversationPagesTest(FeedBase):
    """A conversation is complete on the page with its newest comment, the
    next page leaves its comments out (decided 2026-12-08)"""

    def setUp(self):
        self.one, self.two = self.todos(self.shared, 2)

    def comment(self, author, when, item=None, text="Hm"):
        comment = ops.add_comment(item or self.todo, author=author, content=text)
        Event.objects.filter(data__comment=comment.pk).update(created_at=when)
        return comment

    def fill(self, count, start):
        """``count`` events by Ada which don't merge, a few seconds apart"""
        for n in range(count):
            action, todo = (
                (Action.EDITED, self.one) if n % 2 else (Action.PINNED, self.two)
            )
            event_at(self.ada, action, todo, start - dt.timedelta(seconds=5 * n))

    def pages(self, user, url="/feed/"):
        """The entries of every page"""
        self.client.force_login(user)
        pages = []
        while url:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            pages.append([e for _d, _l, es in response.context["days"] for e in es])
            url = response.context["older"]
        return pages

    def conversations(self, entries):
        return [
            [e.excerpt for e in entry.comments]
            for entry in entries
            if entry.is_conversation
        ]

    def test_plain_events_beyond_two_pages(self):
        """More than a read of events of their own: the page stops reading
        once it has a page beyond its own for where to end, and the pages
        show each event once"""
        with mock.patch.object(feed, "PAGE_SIZE", 2):
            self.fill(11, NOW - dt.timedelta(hours=2))
            pages = self.pages(self.ada)
        self.assertEqual([sum(e.count for e in p) for p in pages], [2, 2, 2, 2, 2, 1])

    def test_complete_on_the_page_of_its_newest_comment(self):
        self.comment(self.ada, NOW - dt.timedelta(hours=10), text="Early")
        self.fill(feed.PAGE_SIZE + 10, NOW - dt.timedelta(minutes=2))
        self.comment(self.bob, NOW - dt.timedelta(minutes=1), text="Late")
        first, second = self.pages(self.ada)
        self.assertEqual(self.conversations(first), [["Early", "Late"]])
        self.assertEqual(sum(e.count for e in first), feed.PAGE_SIZE + 1)
        # The next page doesn't repeat it
        self.assertEqual(self.conversations(second), [])
        self.assertEqual(sum(e.count for e in second), 11)
        self.assertNotIn("Early", [e.latest.excerpt for e in second])

    def test_a_conversation_below_the_edge_and_a_comment_arriving_later(self):
        self.fill(feed.PAGE_SIZE + 10, NOW - dt.timedelta(minutes=2))
        self.comment(self.ada, NOW - dt.timedelta(hours=9), text="Below")
        self.comment(self.bob, NOW - dt.timedelta(hours=10), text="Further below")
        self.client.force_login(self.ada)
        first = self.client.get("/feed/")
        self.assertNotContains(first, "Below")
        # A comment on the same item after the first page was shown: the next
        # page still has the conversation it didn't show
        self.comment(self.cleo, NOW + dt.timedelta(minutes=1), text="Later")
        second = self.client.get(first.context["older"])
        entries = [e for _d, _l, es in second.context["days"] for e in es]
        self.assertEqual(self.conversations(entries), [["Further below", "Below"]])
        # Loaded again, the first page has all three, the next one none
        first, second = self.pages(self.ada)
        self.assertEqual(
            self.conversations(first), [["Further below", "Below", "Later"]]
        )
        self.assertEqual(self.conversations(second), [])

    def test_across_midnight_the_older_day_stays_on_its_page(self):
        midnight = dt.datetime(2026, 11, 20, 0, 0, tzinfo=ZoneInfo("Europe/Zurich"))
        self.comment(self.ada, midnight - dt.timedelta(hours=2), text="Yesterday")
        self.fill(feed.PAGE_SIZE + 10, midnight + dt.timedelta(minutes=30))
        self.comment(self.bob, midnight + dt.timedelta(hours=1), text="Today")
        first, second = self.pages(self.ada)
        self.assertNotIn("Yesterday", [getattr(e.latest, "excerpt", "") for e in first])
        self.assertIn("Yesterday", [e.latest.excerpt for e in second])

    def test_clients_get_the_comments_they_may_see(self):
        self.comment(self.ada, NOW - dt.timedelta(hours=11), self.secret, "Hidden")
        ops.set_visibility(self.internal, visible=True, actor=self.ada)
        Event.objects.exclude(action=Action.COMMENTED).delete()
        self.comment(self.ada, NOW - dt.timedelta(hours=10), self.secret, "Early")
        self.fill(feed.PAGE_SIZE + 10, NOW - dt.timedelta(minutes=2))
        self.comment(self.cleo, NOW - dt.timedelta(minutes=1), self.secret, "Late")
        first, second = self.pages(self.cleo)
        self.assertEqual(self.conversations(first), [["Early", "Late"]])
        self.assertEqual(self.conversations(second), [])
        first, second = self.pages(self.ada)
        self.assertEqual(self.conversations(first), [["Hidden", "Early", "Late"]])

    def test_filtered_by_a_person(self):
        self.comment(self.ada, NOW - dt.timedelta(hours=10), text="Early")
        self.comment(self.bob, NOW - dt.timedelta(hours=5), text="Bob's")
        self.fill(feed.PAGE_SIZE + 10, NOW - dt.timedelta(minutes=2))
        self.comment(self.ada, NOW - dt.timedelta(minutes=1), text="Late")
        first, second = self.pages(self.ada, f"/feed/?person={self.ada.pk}")
        self.assertEqual(self.conversations(first), [["Early", "Late"]])
        self.assertEqual(self.conversations(second), [])

    def test_no_empty_older_page_after_a_conversation(self):
        for minutes in range(10):
            self.comment(self.bob, NOW - dt.timedelta(hours=1, minutes=minutes))
        self.fill(feed.PAGE_SIZE - 1, NOW - dt.timedelta(minutes=2))
        self.comment(self.ada, NOW - dt.timedelta(minutes=1))
        pages = self.pages(self.ada)
        self.assertNotIn([], pages)
        self.assertEqual(sum(e.count for p in pages for e in p), feed.PAGE_SIZE + 10)

    def long_conversation(self):
        """A conversation of 13 comments above 7 events"""
        self.comment(self.ada, NOW - dt.timedelta(minutes=1), text="Last")
        for minutes in range(12):
            self.comment(self.bob, NOW - dt.timedelta(hours=1, minutes=minutes))
        self.fill(7, NOW - dt.timedelta(hours=3))

    @mock.patch.object(feed, "PAGE_SIZE", 5)
    def test_reads_on_past_a_long_conversation(self):
        self.long_conversation()
        first, second = self.pages(self.ada)
        # The conversation and four more, a page of its own events
        self.assertEqual([e.count for e in first], [13, 1, 1, 1, 1])
        self.assertEqual([e.count for e in second], [1, 1, 1])

    @mock.patch.object(feed, "PAGE_SIZE", 5)
    def test_reads_a_page_beyond_its_own_events_for_where_to_end(self):
        """Past a long conversation the page still looks a page beyond its
        own events for where it can end, without splitting a merged entry
        (verification round 21)"""
        todos = self.todos(self.shared, 8)
        self.comment(self.ada, NOW - dt.timedelta(minutes=1))
        for minutes in range(5):
            self.comment(self.bob, NOW - dt.timedelta(hours=1, minutes=minutes))
        for n, todo in enumerate(todos):
            event_at(
                self.ada,
                Action.EDITED,
                todo,
                NOW - dt.timedelta(hours=3, minutes=n),
            )
        self.fill(3, NOW - dt.timedelta(hours=6))
        edited = [
            [e.count for e in entries if e.latest.action == Action.EDITED]
            for entries in self.pages(self.ada)
        ]
        self.assertIn([8], edited)

    @mock.patch.object(feed, "PAGE_SIZE", 5)
    def test_the_look_ahead_counts_its_own_events(self):
        """Older comments of a conversation further up don't fill the look
        ahead: it's another page of the page's own events (decided
        2026-12-09, verification round 22)"""
        todos = self.todos(self.shared, 6)
        self.comment(self.ada, NOW - dt.timedelta(minutes=1))
        self.fill(3, NOW - dt.timedelta(minutes=2))
        event_at(self.bob, Action.EDITED, todos[0], NOW - dt.timedelta(minutes=30))
        for minutes in range(31, 38):
            self.comment(self.cleo, NOW - dt.timedelta(minutes=minutes))
        for n, todo in enumerate(todos[1:]):
            event_at(self.bob, Action.EDITED, todo, NOW - dt.timedelta(minutes=40 + n))
        self.fill(3, NOW - dt.timedelta(hours=3))
        edited = [
            [
                e.count
                for e in entries
                if e.latest.action == Action.EDITED and e.latest.actor == self.bob
            ]
            for entries in self.pages(self.ada)
        ]
        self.assertIn([6], edited)

    @mock.patch.object(feed, "PAGE_SIZE", 5)
    @mock.patch.object(feed, "READS", 1)
    def test_a_conversation_longer_than_the_reads(self):
        self.long_conversation()
        pages = self.pages(self.ada)
        self.assertEqual(pages[0][0].count, 13)
        self.assertNotIn([], pages)
        self.assertEqual(sum(e.count for p in pages for e in p), 20)
        # Without the events below, no next page
        Event.objects.exclude(action=Action.COMMENTED).delete()
        self.assertEqual([[e.count for e in p] for p in self.pages(self.ada)], [[13]])

    def test_a_comment_imported_between_the_pages(self):
        self.comment(self.bob, NOW - dt.timedelta(hours=10), text="Morning")
        self.fill(feed.PAGE_SIZE + 10, NOW - dt.timedelta(minutes=2))
        self.client.force_login(self.ada)
        first = self.client.get("/feed/")
        self.assertNotContains(first, "Morning")
        # Recorded at Basecamp's time, above the first page's cursor
        with importing(at=NOW - dt.timedelta(minutes=2, seconds=1)):
            ops.add_comment(self.todo, author=self.bob, content="Imported")
        second = self.client.get(first.context["older"])
        self.assertContains(second, "Morning")

    def test_a_fixed_number_of_queries(self):
        """One query for all conversations' older comments"""

        def queries():
            self.client.force_login(self.ada)
            with CaptureQueriesContext(connection) as captured:
                self.client.get("/feed/")
            return len(captured)

        self.fill(feed.PAGE_SIZE + 10, NOW - dt.timedelta(minutes=2))
        self.comment(self.ada, NOW - dt.timedelta(hours=8))
        self.comment(self.bob, NOW - dt.timedelta(minutes=1))
        few = queries()
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        for hours in [8, 9, 10]:
            self.comment(self.ada, NOW - dt.timedelta(hours=hours), other)
        self.comment(self.bob, NOW - dt.timedelta(seconds=30), other)
        self.comment(self.bob, NOW - dt.timedelta(seconds=20), self.one)
        self.assertEqual(queries(), few)


class FeedViewsTest(FeedBase):
    def test_staff_feed(self):
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.secret,
        )
        record(
            actor=self.bob,
            action=Action.COMMENTED,
            project=self.project,
            item=self.todo,
        )
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertContains(response, "Secret")
        self.assertContains(response, "Open point")
        self.assertContains(response, "Website")
        self.assertContains(response, "Today")
        self.assertContains(response, "Bob")

    def test_the_project_is_a_link(self):
        """Above every entry, not in a project's own activity (decided
        2026-12-14 by the user); a client sees entries, and so the links,
        only of projects they can open"""
        other = project("Shop", members=[self.ada])
        shop = ops.create_list(project=other, title="Inbox", creator=self.ada)
        ops.create_todo(todolist=shop, title="Elsewhere", creator=self.ada)
        ops.add_comment(self.todo, author=self.bob, content="One")
        ops.add_comment(self.todo, author=self.ada, content="Two")
        ops.complete(self.todo, actor=self.ada)

        def links(user, url):
            self.client.force_login(user)
            html = self.client.get(url).content.decode()
            return [
                re.search(r'href="([^"]+)"', label)[1]
                for label in html.split('class="wb-feed-project">')[1:]
            ]

        website = self.project.get_absolute_url()
        self.assertEqual(
            sorted(set(links(self.ada, "/feed/"))),
            sorted([website, other.get_absolute_url()]),
        )
        # Conversations' and single events' alike
        self.assertEqual(links(self.cleo, "/feed/"), [website, website])
        # Home's recent updates, from the bookmarked projects
        add_bookmark(self.cleo, project=self.project)
        self.assertEqual(links(self.cleo, "/"), [website, website])
        self.assertEqual(links(self.cleo, f"/people/{self.ada.pk}/"), [website] * 2)
        self.assertEqual(links(self.ada, f"/projects/{self.project.pk}/feed/"), [])

    def test_mentions_in_where_and_to(self):
        """Lists' titles with mentions show them as @Name, not the syntax"""
        mention = f"[@Bob Example](person:{self.bob.pk})"
        todolist = ops.create_list(
            project=self.project, title=f"For {mention}", creator=self.ada
        )
        # Merged: "2 to-dos in …"
        ops.create_todo(todolist=todolist, title="Pack", creator=self.ada)
        ops.create_todo(todolist=todolist, title="Go", creator=self.ada)
        record(
            actor=self.ada,
            action=Action.MOVED,
            project=self.project,
            item=self.secret,
            to=todolist.title,
        )
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertContains(response, "in For @Bob")
        self.assertRegex(response.content.decode(), r"to\s+For @Bob")
        self.assertNotContains(response, "person:")

    def test_client_feed_has_no_internal_events(self):
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.secret,
        )
        record(
            actor=self.ada,
            action=Action.EDITED,
            project=self.project,
            item=self.internal,
        )
        record(actor=self.ada, action=Action.JOINED, project=self.project)
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.todo,
        )
        self.client.force_login(self.cleo)
        for url in ["/feed/", f"/projects/{self.project.pk}/feed/"]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Open point")
                self.assertNotContains(response, "Secret")
                self.assertNotContains(response, "Internal")
                self.assertNotContains(response, "joined the project")
        # Filtered by the person too
        response = self.client.get("/feed/", {"person": self.ada.pk})
        self.assertContains(response, "Open point")
        self.assertNotContains(response, "Secret")

    def test_client_doesnt_see_where_to_do_moved(self):
        record(
            actor=self.ada,
            action=Action.MOVED,
            project=self.project,
            item=self.todo,
            to="Internal plans",
        )
        self.client.force_login(self.ada)
        self.assertContains(self.client.get("/feed/"), "Internal plans")
        self.client.force_login(self.cleo)
        self.assertNotContains(self.client.get("/feed/"), "Internal plans")

    def test_trashed_items_are_hidden(self):
        record(
            actor=self.ada, action=Action.EDITED, project=self.project, item=self.todo
        )
        ops.trash(self.todo, actor=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertNotContains(response, "Open point")
        # Deleted for good: gone
        record(
            actor=self.ada, action=Action.EDITED, project=self.project, item=self.secret
        )
        self.assertContains(self.client.get("/feed/"), "Secret")
        self.secret.delete()
        self.assertNotContains(self.client.get("/feed/"), "Secret")

    def test_limited_projects_stay_hidden(self):
        other = project("Hidden", members=[self.bob], all_access=False)
        item = ops.create_list(project=other, title="Plans", creator=self.bob)
        record(actor=self.bob, action=Action.EDITED, project=other, item=item)
        self.client.force_login(self.ada)
        self.assertNotContains(self.client.get("/feed/"), "Plans")
        self.assertEqual(
            self.client.get(f"/projects/{other.pk}/feed/").status_code, 404
        )
        self.client.force_login(self.bob)
        self.assertContains(self.client.get("/feed/"), "Plans")

    def test_filters(self):
        record(
            actor=self.ada,
            action=Action.COMPLETED,
            project=self.project,
            item=self.todo,
        )
        record(
            actor=self.bob, action=Action.EDITED, project=self.project, item=self.secret
        )
        record(
            actor=self.bob, action=Action.EDITED, project=self.project, item=self.shared
        )
        self.client.force_login(self.ada)

        def titles(**params):
            response = self.client.get("/feed/", params)
            return {t for t in ["Open point", "Secret", "Shared"] if t in response.text}

        # The titles of the lists are in the "in Shared" of the to-dos too, so
        # look at the entries only
        self.assertEqual(titles(kind="list"), {"Shared"})
        self.assertEqual(titles(person=self.bob.pk), {"Secret", "Shared"})
        self.assertEqual(titles(action="completed"), {"Open point"})
        self.assertEqual(titles(clients="on"), {"Open point", "Shared"})
        self.assertEqual(titles(kind="todo", person=self.bob.pk), {"Secret"})
        # Garbage is ignored
        self.assertEqual(self.client.get("/feed/?kind=nope&person=x").status_code, 200)
        # The person filter is a combobox (specs/ui.md, "Forms"), saying who
        # people are but not finding them by their address
        response = self.client.get("/feed/")
        self.assertContains(response, 'data-combobox=""')
        self.assertContains(response, "Bob Example · Our organization")
        self.assertNotContains(response, "data-search")

    def test_project_feed_and_person_filter(self):
        other = project("Other", members=[self.ada, self.bob])
        item = ops.create_list(project=other, title="Elsewhere", creator=self.bob)
        record(actor=self.bob, action=Action.EDITED, project=other, item=item)
        record(
            actor=self.ada, action=Action.EDITED, project=self.project, item=self.todo
        )
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{self.project.pk}/feed/")
        self.assertContains(response, "Open point")
        self.assertNotContains(response, "Elsewhere")
        response = self.client.get("/feed/", {"person": self.bob.pk})
        self.assertContains(response, "Elsewhere")
        self.assertNotContains(response, "Open point")
        # The person's own feed page is gone, without a redirect (decided
        # 2026-11-22): their page shows their last entries
        self.assertEqual(
            self.client.get(f"/people/{self.bob.pk}/feed/").status_code, 404
        )

    def test_pagination(self):
        for n in range(feed.PAGE_SIZE + 5):
            # Several events at the very same time
            event_at(
                self.ada,
                Action.EDITED,
                self.todo,
                NOW - dt.timedelta(minutes=n // 3 * 90),
            )
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertContains(response, "Older")
        seen = response.text.count('<li class="wb-event wb-feed-entry" data-kb-row>')
        older = response.context["older"]
        self.assertIn("before=", older)
        response = self.client.get(older)
        self.assertNotContains(response, "Older")
        # Entries are merged (one to-do: one row each), so count the events
        # in the entries
        total = sum(
            len(entry.events)
            for page in [self.client.get("/feed/"), response]
            for _day, _label, entries in page.context["days"]
            for entry in entries
        )
        self.assertEqual(total, feed.PAGE_SIZE + 5)
        self.assertTrue(seen)
        self.assertEqual(self.client.get("/feed/?before=x").status_code, 400)

    def test_cursor_out_of_range(self):
        self.client.force_login(self.ada)
        response = self.client.get("/feed/", {"before": "9" * 30 + ",1"})
        self.assertEqual(response.status_code, 400)

    def test_cursor_roundtrip(self):
        event = event_at(
            self.ada, Action.EDITED, self.todo, NOW + dt.timedelta(microseconds=7)
        )
        self.assertEqual(
            cursors.decode(feed.cursor_for(event)), (event.created_at, event.pk)
        )
        # With the newest event's ID when the first page was read
        # (specs/feed.md)
        self.assertEqual(
            feed._decode(feed.cursor_for(event, 1234)),
            (event.created_at, event.pk, 1234),
        )
        self.client.force_login(self.ada)
        for cursor in [
            "1,2,x",
            "1,2,3,4",
            "1,2," + "9" * 30,
            # Near the year 9999, beyond a local day
            "253402300799999999,1",
            "253402257600000000,1",
            # Beyond the database's IDs
            "1," + "9" * 20,
            "1,2," + "9" * 20,
        ]:
            response = self.client.get("/feed/", {"before": cursor})
            self.assertEqual(response.status_code, 400)
        # Older cursors with a time as their third part still work
        response = self.client.get("/feed/", {"before": "1,2,1795000000000000"})
        self.assertEqual(response.status_code, 200)

    def test_project_page_links_to_the_feed(self):
        self.client.force_login(self.ada)
        self.assertContains(
            self.client.get(self.project.get_absolute_url()),
            f"/projects/{self.project.pk}/feed/",
        )

    def test_merged_entry_shows_its_to_dos(self):
        for todo in self.todos(self.shared, 3):
            record(
                actor=self.ada, action=Action.COMPLETED, project=self.project, item=todo
            )
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertIn("completed 3 to-dos in Shared", " ".join(response.text.split()))
        # The single to-dos show right away, nothing is hidden in a details
        self.assertNotContains(response, "<details>")
        for n in range(3):
            self.assertContains(response, f"Todo {n}")
        self.assertEqual(timezone.localdate(), response.context["days"][0][0])


class PersonLinksTest(FeedBase):
    """Names in the activity link to the person's page where the viewer may
    open it, else they're plain text (decided 2026-11-22)"""

    def link(self, person):
        return f'href="/people/{person.pk}/"'

    def test_staff_get_links_from_actors_and_the_people_named(self):
        ops.assign(self.todo, [self.cleo], actor=self.bob)
        self.client.force_login(self.ada)
        for url in ["/feed/", f"/projects/{self.project.pk}/feed/"]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, self.link(self.bob))
                self.assertContains(response, self.link(self.cleo))
                self.assertIn("Bob assigned Cleo to", page_text(response))

    def test_a_client_gets_plain_text_for_somebody_it_may_not_know(self):
        record(
            actor=self.bob, action=Action.EDITED, project=self.project, item=self.todo
        )
        record(
            actor=self.ada, action=Action.EDITED, project=self.project, item=self.todo
        )
        # Bob left: Cleo shares no project with him anymore
        self.project.memberships.filter(user=self.bob).delete()
        self.client.force_login(self.cleo)
        response = self.client.get("/feed/")
        self.assertContains(response, self.link(self.ada))
        self.assertIn("Bob", page_text(response))
        self.assertNotContains(response, self.link(self.bob))
        # Own staff may know everybody
        self.client.force_login(self.ada)
        self.assertContains(self.client.get("/feed/"), self.link(self.bob))

    def test_my_activity_is_the_activity_filtered_by_me(self):
        self.client.force_login(self.cleo)
        response = self.client.get("/feed/")
        self.assertContains(response, f'href="/feed/?person={self.cleo.pk}"')
        self.assertContains(response, "My activity")

    def test_the_menu_entry_without_a_project_too(self):
        loner = person("Eve")
        self.client.force_login(loner)
        response = self.client.get("/feed/")
        self.assertContains(response, f'href="/feed/?person={loner.pk}"')
        self.assertTrue(
            response
            .context["form"]
            .fields["person"]
            .queryset.filter(pk=loner.pk)
            .exists()
        )


class EventsBeforeVisibleTest(TestCase):
    """Clients only see events of the time an item was visible to them:
    events store the title at the time, assignees and people mentioned
    (decided 2026-11-20, specs/access.md)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        # Created internally, renamed, moved into a visible list
        self.todo = ops.create_todo(
            todolist=internal, title="Raise the rate for Cleo", creator=self.ada
        )
        ops.assign(self.todo, [self.bob], actor=self.ada)
        ops.update_todo(self.todo, actor=self.ada, title="Plan the next phase")
        ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        # A visible list made internal and visible again
        self.other = ops.create_list(
            project=self.project, title="Later", creator=self.ada, visible=True
        )
        ops.set_visibility(self.other, visible=False, actor=self.ada)
        ops.update_list(self.other, actor=self.ada, title="Codename Falcon")
        ops.update_list(self.other, actor=self.bob, title="Later still")
        ops.set_visibility(self.other, visible=True, actor=self.ada)

    def test_events_store_whether_clients_saw_the_item(self):
        self.assertEqual(
            [
                (e.item.pk, e.action, e.is_client_visible)
                for e in Event.objects.filter(
                    item__in=[self.todo, self.other]
                ).order_by("pk")
            ],
            [
                (self.todo.pk, Action.CREATED, False),
                (self.todo.pk, Action.ASSIGNED, False),
                (self.todo.pk, Action.EDITED, False),
                (self.todo.pk, Action.MOVED, True),
                (self.other.pk, Action.CREATED, True),
                (self.other.pk, Action.VISIBILITY_CHANGED, False),
                (self.other.pk, Action.EDITED, False),
                (self.other.pk, Action.EDITED, False),
                (self.other.pk, Action.VISIBILITY_CHANGED, True),
            ],
        )

    def test_pages(self):
        self.client.force_login(self.cleo)
        for url in [
            "/feed/",
            f"/projects/{self.project.pk}/feed/",
            f"/feed/?person={self.ada.pk}",
            f"/people/{self.ada.pk}/",
            self.project.get_absolute_url(),
        ]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Plan the next phase")
                self.assertNotContains(response, "Raise the rate")
                self.assertNotContains(response, "Falcon")
        # Staff see everything
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertContains(response, "Raise the rate")
        self.assertContains(response, "Falcon")

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        headers = {"authorization": f"Bearer {secret}"}
        for path in [
            "feed/",
            f"projects/{self.project.pk}/feed/",
            f"people/{self.ada.pk}/feed/",
        ]:
            with self.subTest(path=path):
                results = self.client.get(f"/api/v1/{path}", headers=headers).json()[
                    "results"
                ]
                self.assertNotIn("Raise the rate", str(results))
                self.assertNotIn("Falcon", str(results))
                self.assertNotIn(
                    "assigned", [e["action"] for e in results]
                )  # Bob's ID while internal
                self.assertTrue(results)


class GroupMoveTest(FeedBase):
    """Moving a to-do to another group of its list (a board column) is an
    event, merged like edits (decided 2026-11-21)"""

    def setUp(self):
        super().setUp()
        self.doing = ops.create_group(todolist=self.shared.todolist, title="Doing")
        self.done = ops.create_group(todolist=self.shared.todolist, title="Done")

    def move(self, group, item=None, actor=None):
        item = item or self.todo
        ops.move_todo(item, todolist=item.parent, group=group, actor=actor or self.ada)

    def moves(self):
        return list(
            Event.objects.filter(action=Action.MOVED).values_list("data", flat=True)
        )

    def test_one_event_with_the_group(self):
        self.move(self.done)
        [data] = self.moves()
        self.assertEqual((data["group"], data["list"]), ("Done", "Shared"))
        self.client.force_login(self.ada)
        response = self.client.get("/feed/")
        self.assertIn("to Done", squash(response))

    def test_back_and_forth_is_one_event_with_the_last_group(self):
        self.move(self.done)
        self.move(self.doing)
        self.move(self.done)
        self.assertEqual([data["group"] for data in self.moves()], ["Done"])
        # Somebody else, or later: an event of its own
        self.move(self.doing, actor=self.bob)
        self.assertEqual(len(self.moves()), 2)
        Event.objects.update(created_at=timezone.now() - dt.timedelta(minutes=11))
        self.move(self.done, actor=self.bob)
        self.assertEqual(len(self.moves()), 3)

    def test_reordering_within_the_group_records_nothing(self):
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todo(other, todolist=self.shared, index=0, actor=self.ada)
        self.assertEqual(self.moves(), [])

    def test_clients_see_it_on_visible_todos_only(self):
        self.move(self.done)
        group = ops.create_group(todolist=self.internal.todolist, title="Hidden")
        self.move(group, item=self.secret)
        self.client.force_login(self.cleo)
        response = self.client.get("/feed/")
        self.assertIn("to Done", squash(response))
        self.assertNotContains(response, "Secret")
        self.assertNotContains(response, "Hidden")

    def test_mails_name_the_group_for_clients_too(self):
        self.move(self.done)
        event = Event.objects.get(action=Action.MOVED)
        for user in [self.bob, self.cleo]:
            self.assertEqual(describe(event, user), "Ada Example moved it to Done.")


class GroupOfAnotherProjectTest(FeedBase):
    """A column's title from the project a to-do came from shows only to
    those who see its list now (verification round 2, to fix): like the
    target lists of moves"""

    def setUp(self):
        super().setUp()
        self.dot = person("Dot", client=True)
        pitch = project("Pitch", members=[self.ada, self.dot], all_access=False)
        board = ops.create_list(
            project=pitch, title="Rate board", creator=self.ada, visible=True
        )
        self.raise_ = ops.create_group(todolist=board.todolist, title="Raise the rate")
        self.later = ops.create_group(todolist=board.todolist, title="Later")
        todo = ops.create_todo(todolist=board, title="Fonts", creator=self.ada)
        # On days of their own, so the feed shows each
        ops.move_todo(todo, todolist=board, group=self.raise_, actor=self.ada)
        Event.objects.update(created_at=timezone.now() - dt.timedelta(days=2))
        ops.move_todo(todo, todolist=board, group=None, actor=self.ada)
        Event.objects.filter(
            created_at__gt=timezone.now() - dt.timedelta(days=1)
        ).update(created_at=timezone.now() - dt.timedelta(days=1))
        todo.refresh_from_db()
        ops.move_todos_to([todo], todolist=self.shared, actor=self.ada)
        self.todo = todo
        self.moves = list(
            Event.objects.filter(action=Action.MOVED, item=todo, data__has_key="group")
        )

    def test_feed_timeline_mails_and_api(self):
        self.assertEqual(len(self.moves), 2)
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        for user, seen in [(self.cleo, False), (self.bob, False), (self.ada, True)]:
            with self.subTest(user=str(user)):
                self.client.force_login(user)
                feed_page = squash(
                    self.client.get(f"/projects/{self.project.pk}/feed/")
                )
                todo_page = squash(self.client.get(self.todo.get_absolute_url()))
                for page in [feed_page, todo_page]:
                    self.assertNotIn("Rate board", page)
                    if not seen:
                        self.assertNotIn("Raise the rate", page)
                        self.assertIn("to another group", page)
                texts = {
                    describe(event, user)
                    for event in Event.objects.filter(pk__in=[e.pk for e in self.moves])
                }
                self.assertEqual(
                    texts,
                    {
                        "Ada Example moved it to Raise the rate."
                        if seen
                        else "Ada Example moved it to another group.",
                        "Ada Example moved it out of its group.",
                    },
                )
        results = self.client.get(
            "/api/v1/feed/",
            {"action": "moved"},
            headers={"authorization": f"Bearer {secret}"},
        ).json()["results"]
        self.assertTrue(results)
        self.assertNotIn("Raise the rate", str(results))
        self.assertNotIn("Rate board", str(results))


class MoveTargetTest(FeedBase):
    """Clients see the target list of a move between lists if the list is
    visible to them now (decided 2026-11-21)"""

    def setUp(self):
        super().setUp()
        self.plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        self.drafts = ops.create_list(
            project=self.project, title="Drafts", creator=self.ada
        )
        self.second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()

    def move(self, todolist, todo=None):
        ops.move_todo(todo or self.todo, todolist=todolist, actor=self.ada)

    def feed(self, user):
        self.client.force_login(user)
        return self.client.get("/feed/")

    def keep_visible(self, *todos):
        """A to-do in an internal list is internal as well, which hides its
        events from clients anyway; to test the target list's own check the
        stored visibility stays"""
        Item.objects.filter(pk__in=[t.pk for t in todos]).update(is_client_visible=True)
        Event.objects.filter(item__in=todos).update(is_client_visible=True)

    def test_stores_the_lists_id(self):
        self.move(self.plans)
        [data] = Event.objects.values_list("data", flat=True)
        self.assertEqual((data["to"], data["to_id"]), ("Plans", self.plans.pk))

    def test_client_sees_a_visible_list_but_not_an_internal_one(self):
        self.move(self.plans)
        self.move(self.drafts, self.second)
        self.keep_visible(self.second)
        response = self.feed(self.cleo)
        self.assertIn("to Plans", squash(response))
        self.assertContains(response, "Second point")
        self.assertNotContains(response, "Drafts")
        for user in [self.ada, self.bob]:
            response = self.feed(user)
            self.assertIn("to Plans", squash(response))
            self.assertIn("to Drafts", squash(response))

    def test_a_list_made_internal_later_disappears(self):
        self.move(self.plans)
        self.assertIn("to Plans", squash(self.feed(self.cleo)))
        ops.set_visibility(self.plans, visible=False, actor=self.ada)
        self.keep_visible(self.todo)
        response = self.feed(self.cleo)
        self.assertContains(response, "Open point")
        self.assertNotContains(response, "Plans")
        self.assertIn("to Plans", squash(self.feed(self.ada)))

    def test_the_current_title_is_shown(self):
        self.move(self.plans)
        ops.update_list(self.plans, actor=self.ada, title="Roadmap")
        self.assertIn("to Roadmap", squash(self.feed(self.cleo)))
        self.assertNotIn("to Plans", squash(self.feed(self.cleo)))

    def test_old_events_without_the_id_stay_staff_only(self):
        record(
            actor=self.ada,
            action=Action.MOVED,
            project=self.project,
            item=self.todo,
            to="Plans",
        )
        self.assertIn("to Plans", squash(self.feed(self.ada)))
        self.assertNotContains(self.feed(self.cleo), "Plans")

    def test_api(self):
        def moved(user):
            _token, secret = APIToken.create_for(user=user, title="T", access="read")
            response = self.client.get(
                "/api/v1/feed/",
                {"action": "moved"},
                headers={"authorization": f"Bearer {secret}"},
            )
            [event] = response.json()["results"]
            return event["data"]

        self.move(self.plans)
        self.assertEqual(moved(self.cleo)["to"], "Plans")
        self.assertEqual(moved(self.cleo)["to_id"], self.plans.pk)
        ops.update_list(self.plans, actor=self.ada, title="Roadmap")
        self.assertEqual(moved(self.ada)["to"], "Roadmap")
        ops.set_visibility(self.plans, visible=False, actor=self.ada)
        self.keep_visible(self.todo)
        self.assertNotIn("to", moved(self.cleo))
        self.assertNotIn("to_id", moved(self.cleo))
        self.assertEqual(moved(self.ada)["to"], "Roadmap")
        # Where it came from is for the timeline only
        self.assertNotIn("to_was", moved(self.ada))

    def test_a_fixed_number_of_queries(self):
        def count(user):
            events = list(feed.feed_events(user))
            with CaptureQueriesContext(connection) as queries:
                feed.add_target_lists(events, user)
            return len(queries)

        self.move(self.plans)
        few = (count(self.cleo), count(self.ada))
        for n in range(5):
            todo = ops.create_todo(
                todolist=self.shared, title=f"More {n}", creator=self.ada
            )
            self.move(self.plans, todo)
        self.assertEqual((count(self.cleo), count(self.ada)), few)
        # Staff: one more, whether they're the own organization (the old
        # title of lists they can't see, specs/access.md)
        self.assertEqual(few, (1, 2))


class MoveOutOfGroupTest(FeedBase):
    def test_reads_out_of_its_group(self):
        group = ops.create_group(todolist=self.shared.todolist, title="Done")
        ops.move_todo(self.todo, todolist=self.shared, group=group, actor=self.ada)
        # In the group from before (moving it in and out at once is nothing)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=None, actor=self.ada)
        [event] = Event.objects.filter(action=Action.MOVED)
        self.assertEqual(event.data["group"], "")
        for user in [self.ada, self.cleo]:
            self.client.force_login(user)
            self.assertIn("out of its group", squash(self.client.get("/feed/")))
            self.assertEqual(
                describe(event, user), "Ada Example moved it out of its group."
            )


class ToggleNetTest(FeedBase):
    """Completing and reopening back and forth (decided 2026-11-21): every
    one is recorded; the feed shows a person's consecutive ones on an item
    (each within an hour of the one before, on the same day) as the net
    change, nothing when the to-do is back where it started"""

    def actions(self):
        return list(
            Event.objects
            .filter(item=self.todo)
            .order_by("created_at", "pk")
            .values_list("action", flat=True)
        )

    def shown(self):
        events = list(feed.feed_events(self.ada))
        feed.attach(events, self.ada)
        return [event.action for entry in feed.merge(events) for event in entry.events]

    def test_back_and_forth_is_recorded_and_shows_the_net_change(self):
        ops.complete(self.todo, actor=self.ada)
        ops.reopen(self.todo, actor=self.ada)
        self.assertEqual(self.actions(), [Action.COMPLETED, Action.REOPENED])
        self.assertEqual(self.shown(), [])
        ops.complete(self.todo, actor=self.ada)
        self.assertEqual(self.shown(), [Action.COMPLETED])
        self.client.force_login(self.bob)
        text = page_text(self.client.get("/feed/"))
        self.assertEqual(text.count("completed Open point"), 1)
        self.assertNotIn("reopened Open point", text)

    def test_visibility_back_and_forth_shows_nothing(self):
        # Visible, internal and visible again within the hour nets out
        # like completing and reopening, for clients too, who don't see
        # the switch to internal (decided 2026-12-14 by the user,
        # verification round 31)
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        ops.set_visibility(self.shared, visible=True, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                text = page_text(self.client.get("/feed/"))
                self.assertNotIn("Shared", text.split(" Filter ", 1)[-1])
        # Internal in the end: the last switch
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertEqual(text.count("Shared"), 1)
        self.assertIn("Ada hid Shared from clients", text)

    def test_other_events_in_between_dont_break_it_up(self):
        ops.complete(self.todo, actor=self.ada)
        ops.add_comment(self.todo, author=self.bob, content="Really?")
        ops.reopen(self.todo, actor=self.ada)
        self.assertEqual(self.shown(), [Action.COMMENTED])

    def test_someone_else_reopening_shows(self):
        ops.complete(self.todo, actor=self.ada)
        ops.reopen(self.todo, actor=self.bob)
        ops.complete(self.todo, actor=self.ada)
        self.assertEqual(
            self.shown(), [Action.COMPLETED, Action.REOPENED, Action.COMPLETED]
        )

    def test_biwak_and_the_import_are_different_people(self):
        """Without an actor both: Biwak's jobs and the import's own changes
        (``data["imported"]``) are told apart, as in the history (decided
        2026-11-29 by the user, verification)"""
        ops.mark_obsolete(self.todo, actor=None)  # the stale job
        with importing(at=timezone.now(), noted="basecamp"):
            ops.reopen(self.todo, actor=None)
        self.assertEqual(self.shown(), [Action.REOPENED, Action.MARKED_OBSOLETE])

    def test_biwak_acting_shows_its_logo(self):
        """Without an actor, the entry has Biwak's logo where a person's
        avatar would be (decided 2026-12-17 by the user)"""
        Event.objects.all().delete()
        ops.mark_obsolete(self.todo, actor=None)
        self.client.force_login(self.ada)
        html = self.client.get("/feed/").content.decode()
        self.assertIn("wb-avatar-biwak", html)
        self.assertIn("biwak/favicon", html)

    def test_lines_of_biwak_and_the_import_arent_merged(self):
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        Event.objects.all().delete()
        ops.mark_obsolete(self.todo, actor=None)
        with importing(at=timezone.now(), noted="basecamp"):
            ops.mark_obsolete(other, actor=None)
        events = list(feed.feed_events(self.ada))
        feed.attach(events, self.ada)
        self.assertEqual([len(entry.events) for entry in feed.merge(events)], [1, 1])

    def test_more_than_an_hour_apart_shows(self):
        event_at(self.ada, Action.COMPLETED, self.todo, NOW - dt.timedelta(minutes=61))
        event_at(self.ada, Action.REOPENED, self.todo, NOW)
        self.assertEqual(self.shown(), [Action.REOPENED, Action.COMPLETED])

    def test_chains_each_within_an_hour(self):
        event_at(self.ada, Action.COMPLETED, self.todo, NOW - dt.timedelta(minutes=100))
        event_at(self.ada, Action.REOPENED, self.todo, NOW - dt.timedelta(minutes=50))
        event_at(self.ada, Action.COMPLETED, self.todo, NOW)
        self.assertEqual(self.shown(), [Action.COMPLETED])


class ProjectPageNetTest(FeedBase):
    """The project page's latest events net out completing and reopening
    and moves back and forth as the feed does (found 2026-12-14 in
    verification round 31: they showed every one)"""

    def lines(self, user):
        self.client.force_login(user)
        return self.client.get(self.project.get_absolute_url()).context["events"]

    def test_completed_and_reopened_shows_nothing(self):
        ops.complete(self.todo, actor=self.ada)
        ops.reopen(self.todo, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.assertEqual(self.lines(user), [])
        ops.complete(self.todo, actor=self.ada)
        self.assertEqual([e.action for e in self.lines(self.ada)], [Action.COMPLETED])

    def test_moved_into_a_column_and_back_shows_nothing(self):
        done = ops.create_group(todolist=self.shared.todolist, title="Done")
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=done, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=None, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        self.assertEqual(self.lines(self.ada), [])

    def test_eight_lines_after_netting(self):
        for n in range(8):
            ops.add_comment(self.todo, author=self.ada, content=f"Note {n}")
        for _n in range(6):
            ops.complete(self.todo, actor=self.ada)
            ops.reopen(self.todo, actor=self.ada)
        lines = self.lines(self.ada)
        self.assertEqual([e.action for e in lines], [Action.COMMENTED] * 8)


class ProjectPageMovesAcrossTest(FeedBase):
    """The project page's latest lines of moves to another project as the
    activity's: a round trip leaves no line in the project it left, a move
    on there keeps "from Website" (found 2026-12-14 in verification round
    32)"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.cleo])
        self.inbox = ops.create_list(
            project=self.shop, title="Inbox", creator=self.ada, visible=True
        )
        self.later = ops.create_list(
            project=self.shop, title="Later", creator=self.ada, visible=True
        )
        Event.objects.all().delete()

    def text(self, user, project):
        self.client.force_login(user)
        return page_text(self.client.get(project.get_absolute_url()))

    def test_there_and_back_leaves_no_line(self):
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todos_to([self.todo], todolist=self.shared, actor=self.ada)
        self.assertNotIn("moved", self.text(self.ada, self.project))

    def test_moved_on_there_keeps_the_source(self):
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.later, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.assertIn(
                    "Ada moved Open point from Website to Later",
                    self.text(user, self.shop),
                )


class LatestCountsShownLinesTest(FeedBase):
    """``feed.latest()`` counts the lines as the project page shows them,
    the others' events read (``_others()``): never fewer than 8 where there
    are more (found 2026-12-14 in verification round 32: counted without
    them, a line they hide left 7)"""

    def at(self, minutes):
        return time_machine.travel(NOW - dt.timedelta(minutes=minutes), tick=False)

    def lines(self, user):
        self.client.force_login(user)
        with time_machine.travel(NOW, tick=False):
            return self.client.get(self.project.get_absolute_url()).context["events"]

    def fill(self):
        """An old comment, four completions undone (8 events, no line) and
        seven comments"""
        toggle, talk = self.todos(self.shared, 2)
        with self.at(300):
            ops.add_comment(talk, author=self.ada, content="Old")
        for n in range(4):
            with self.at(100 - 2 * n):
                ops.complete(toggle, actor=self.ada)
            with self.at(99 - 2 * n):
                ops.reopen(toggle, actor=self.ada)
        for n in range(7):
            with self.at(80 - n):
                ops.add_comment(talk, author=self.ada, content=f"Note {n}")

    def test_a_client(self):
        # Moved into an internal list and back: the client sees only the
        # move back, which the move they don't see cancels out
        self.fill()
        with self.at(20):
            ops.move_todo(self.todo, todolist=self.internal, actor=self.ada)
        with self.at(10):
            ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        lines = self.lines(self.cleo)
        self.assertEqual(len(lines), 8)
        self.assertNotIn(Action.MOVED, [e.action for e in lines])

    def test_staff(self):
        # An internal to-do's completion beyond what's read first, undone
        # within the hour: the reopening alone isn't a line
        self.fill()
        with self.at(130):
            ops.complete(self.secret, actor=self.ada)
        with self.at(90):
            ops.reopen(self.secret, actor=self.ada)
        lines = self.lines(self.ada)
        self.assertEqual(len(lines), 8)
        self.assertNotIn(Action.REOPENED, [e.action for e in lines])


class LatestLooksAheadTest(FeedBase):
    """``feed.latest()`` reads on to the older half of a completion or a
    move undone, as ``_edge()`` keeps them on one page: the project page
    nets them out as the activity does (found 2026-12-14 in verification
    round 32: "Ada reopened Open point" with its completion more than 16
    events and a minute below)"""

    def at(self, minutes):
        return time_machine.travel(NOW - dt.timedelta(minutes=minutes), tick=False)

    def lines(self, user):
        self.client.force_login(user)
        with time_machine.travel(NOW, tick=False):
            return self.client.get(self.project.get_absolute_url()).context["events"]

    def setUp(self):
        super().setUp()
        (self.topic,) = self.todos(self.shared, 1)

    def talk(self):
        for n in range(20):
            with self.at(50 - n):
                ops.add_comment(self.topic, author=self.bob, content=f"Note {n}")

    def test_completed_and_reopened(self):
        with self.at(60):
            ops.complete(self.todo, actor=self.ada)
        self.talk()
        with self.at(5):
            ops.reopen(self.todo, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                lines = self.lines(user)
                self.assertEqual([e.action for e in lines], [Action.COMMENTED] * 8)

    def test_moved_and_back(self):
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        with self.at(60):
            ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        self.talk()
        with self.at(5):
            ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        lines = self.lines(self.ada)
        self.assertEqual([e.action for e in lines], [Action.COMMENTED] * 8)

    def test_a_clients_round_trip_through_an_internal_list(self):
        # The client gets the first move and the last; the middle one,
        # into the internal list, links them (found 2026-12-16 in
        # verification round 33: "Ada moved Open point to Shared" for the
        # client, nothing for staff and in the client's activity)
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        with self.at(100):
            ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        with self.at(55):
            ops.move_todo(self.todo, todolist=self.internal, actor=self.ada)
        self.talk()
        with self.at(5):
            ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                lines = self.lines(user)
                self.assertEqual([e.action for e in lines], [Action.COMMENTED] * 8)

    def queries(self, user):
        self.client.force_login(user)
        with (
            time_machine.travel(NOW, tick=False),
            CaptureQueriesContext(connection) as queries,
        ):
            self.client.get(self.project.get_absolute_url())
        return len(queries)

    def test_a_chain_is_read_at_once(self):
        # Completed and reopened back and forth, each 50 minutes after the
        # one before: the chain is followed in memory, the page's queries
        # don't grow with its steps (a risk of verification round 33: two
        # more per step)
        self.talk()

        def chain(steps):
            Event.objects.filter(item=self.todo).delete()
            for n in range(steps):
                with self.at(5 + 50 * (steps - 1 - n)):
                    if n % 2:
                        ops.reopen(self.todo, actor=self.ada)
                    else:
                        ops.complete(self.todo, actor=self.ada)

        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                chain(2)
                short = self.queries(user)
                chain(12)
                self.assertEqual(self.queries(user), short)
                lines = self.lines(user)
                self.assertEqual([e.action for e in lines], [Action.COMMENTED] * 8)


class MoveBackTest(FeedBase):
    """A to-do moved into another column or list and back shows nothing,
    like completing and reopening (decision B, specs/feed.md)"""

    def shown(self):
        events = list(feed.feed_events(self.ada))
        feed.attach(events, self.ada)
        return [
            (event.action, event.data.get("group", event.data.get("to")))
            for entry in feed.merge(events)
            for event in entry.events
        ]

    def test_into_a_column_and_back(self):
        done = ops.create_group(todolist=self.shared.todolist, title="Done")
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=done, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=None, actor=self.ada)
        self.assertEqual(self.shown(), [])
        ops.move_todo(self.todo, todolist=self.shared, group=done, actor=self.ada)
        self.assertEqual(self.shown(), [(Action.MOVED, "Done")])

    def test_into_another_list_and_back(self):
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.add_comment(self.todo, author=self.bob, content="Why?")
        ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        self.assertEqual(self.shown(), [(Action.COMMENTED, None)])
        # Elsewhere in the end: the last move
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        self.assertEqual(
            self.shown(), [(Action.MOVED, "Plans"), (Action.COMMENTED, None)]
        )

    def test_into_an_internal_list_and_back_shows_clients_nothing_either(self):
        # The move into the internal list isn't the client's, but it's
        # still Ada's: staff see nothing, so the client neither (found
        # 2026-12-14, verification round 31: "moved Open point to Shared")
        ops.move_todo(self.todo, todolist=self.internal, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                for url in ["/feed/", f"/feed/?person={self.ada.pk}"]:
                    text = page_text(self.client.get(url))
                    self.assertNotIn("moved Open point", text)

    def test_out_of_the_clients_sight_and_on_into_another_list(self):
        # Through the internal list into another visible one: the last
        # move, as staff see it
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.internal, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                text = page_text(self.client.get("/feed/"))
                self.assertEqual(text.count("moved Open point"), 1)
                self.assertIn("Ada moved Open point to Plans", text)

    def test_someone_else_moving_it_back_shows(self):
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, actor=self.bob)
        self.assertEqual(len(self.shown()), 2)

    def test_someone_elses_move_in_between_shows_in_a_persons_feed(self):
        # The person's feed leaves Bob's move out, but it still breaks up
        # Ada's moves: they show as they do in the whole feed
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        later = ops.create_list(project=self.project, title="Later", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=later, actor=self.bob)
        ops.move_todo(self.todo, todolist=self.shared, actor=self.ada)
        self.client.force_login(self.ada)
        whole = page_text(self.client.get("/feed/"))
        self.assertEqual(whole.count("moved Open point"), 3)
        for url in [f"/people/{self.ada.pk}/", f"/feed/?person={self.ada.pk}"]:
            with self.subTest(url=url):
                text = page_text(self.client.get(url))
                # One entry, the to-do where it went in the end (decided
                # 2026-12-14 by the user)
                self.assertIn("Ada moved Open point to Shared", text)
                self.assertNotIn("Plans", text.split("Filter", 1)[-1])
                self.assertNotIn("Later", text.split("Filter", 1)[-1])

    def test_someone_elses_toggles_in_between_show_in_a_persons_feed(self):
        ops.complete(self.todo, actor=self.ada)
        ops.reopen(self.todo, actor=self.bob)
        ops.complete(self.todo, actor=self.bob)
        ops.reopen(self.todo, actor=self.ada)
        events = list(feed.feed_events(self.ada, person=self.ada))
        feed.attach(events, self.ada)
        shown = [e.action for entry in feed.merge(events) for e in entry.events]
        self.assertEqual(shown, [Action.REOPENED, Action.COMPLETED])

    def test_a_column_move_before_moving_to_another_list_and_back(self):
        # Ada drags it from X to Y, moves it into another list and back into
        # X: it's where it was, nothing says it's in Y
        x = ops.create_group(todolist=self.shared.todolist, title="ColX")
        y = ops.create_group(todolist=self.shared.todolist, title="ColY")
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=x, actor=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=y, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=x, actor=self.ada)
        self.assertEqual(self.shown(), [])

    def test_a_column_move_before_moving_back_into_another_column(self):
        # Back in the list, but in Y: the last move says so
        x = ops.create_group(todolist=self.shared.todolist, title="ColX")
        y = ops.create_group(todolist=self.shared.todolist, title="ColY")
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=x, actor=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=y, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=y, actor=self.ada)
        self.assertEqual(self.shown(), [(Action.MOVED, "Shared")])

    def test_column_moves_dont_merge_across_a_list_move(self):
        # A column move merges only into Ada's newest move of the to-do,
        # when that one is a column move too (found 2026-11-28, verification)
        a = ops.create_group(todolist=self.shared.todolist, title="ColA")
        b = ops.create_group(todolist=self.shared.todolist, title="ColB")
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        c = ops.create_group(todolist=plans.todolist, title="ColC")
        d = ops.create_group(todolist=plans.todolist, title="ColD")
        ops.move_todo(self.todo, todolist=self.shared, group=a, actor=self.ada)
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=b, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, group=c, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, group=d, actor=self.ada)
        moves = list(
            Event.objects
            .filter(item=self.todo, action=Action.MOVED)
            .order_by("created_at", "pk")
            .values_list("data", flat=True)
        )
        self.assertEqual(
            [(m.get("group"), m.get("group_was")) for m in moves],
            [("ColB", a.pk), (None, b.pk), ("ColD", c.pk)],
        )

    def test_moved_to_another_list_then_into_a_column_there(self):
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        later = ops.create_group(todolist=plans.todolist, title="Later")
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=plans, group=later, actor=self.ada)
        self.assertEqual(
            self.shown(), [(Action.MOVED, "Later"), (Action.MOVED, "Plans")]
        )


class FinalStateTest(FeedBase):
    """A merged entry shows each item once, in its final state, and counts
    items, not events (decided 2026-12-14 by the user)"""

    def setUp(self):
        super().setUp()
        self.plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        self.drafts = ops.create_list(
            project=self.project, title="Drafts", creator=self.ada
        )
        self.dan = person("Dan")
        self.project.memberships.create(user=self.dan)
        Event.objects.all().delete()

    def entries(self, user=None):
        user = user or self.ada
        events = list(feed.feed_events(user))
        feed.attach(events, user)
        return feed.merge(events)

    def rows(self, user):
        self.client.force_login(user)
        html = self.client.get("/feed/").content.decode()
        if 'class="list-unstyled wb-feed-rows">' not in html:
            return None
        rows = html.split('class="list-unstyled wb-feed-rows">', 1)[1].split("</ul>")
        return [
            " ".join(re.sub(r"<[^>]+>", " ", row).split())
            for row in rows[0].split("</li>")[:-1]
        ]

    def test_one_to_do_moved_twice_is_one_line(self):
        ops.move_todo(self.todo, todolist=self.plans, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.drafts, actor=self.ada)
        (entry,) = self.entries()
        self.assertEqual(entry.count, 1)
        self.assertFalse(entry.is_merged)
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada moved Open point to Drafts", text)
        shown = text.split("Visible to clients Filter", 1)[1]
        self.assertNotIn("Plans", shown)
        self.assertNotIn("to-dos", shown)
        self.assertIsNone(self.rows(self.ada))

    def test_rows_are_the_final_state(self):
        later = ops.create_group(todolist=self.shared.todolist, title="Later")
        done = ops.create_group(todolist=self.shared.todolist, title="Done")
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.shared, group=later, actor=self.ada)
        ops.move_todo(second, todolist=self.shared, group=later, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.shared, group=done, actor=self.ada)
        (entry,) = self.entries()
        self.assertEqual((entry.count, entry.what), (2, "2 to-dos"))
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                text = page_text(self.client.get("/feed/"))
                self.assertIn("Ada moved 2 to-dos", text)
                self.assertEqual(
                    self.rows(user), ["Open point to Done", "Second point to Later"]
                )

    def test_the_final_target_only_where_the_viewer_sees_it(self):
        # Moved through a list clients see into one they don't: they don't
        # learn about the first one either
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        ops.move_todo(self.todo, todolist=self.plans, actor=self.ada)
        ops.move_todo(second, todolist=self.drafts, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.drafts, actor=self.ada)
        # The to-dos' own visibility aside (``MoveTargetTest.keep_visible()``)
        Item.objects.filter(pk__in=[self.todo.pk, second.pk]).update(
            is_client_visible=True
        )
        Event.objects.update(is_client_visible=True)
        self.assertEqual(self.rows(self.cleo), ["Open point", "Second point"])
        self.assertNotIn("Plans", page_text(self.client.get("/feed/")))
        self.assertEqual(
            self.rows(self.ada), ["Open point to Drafts", "Second point to Drafts"]
        )

    def test_assignments_of_one_to_do_are_one_row(self):
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        ops.assign(self.todo, [self.bob], actor=self.ada)
        ops.assign(second, [self.bob], actor=self.ada)
        ops.assign(self.todo, [self.dan], actor=self.ada)
        (entry,) = self.entries()
        self.assertEqual(entry.what, "2 to-dos")
        self.client.force_login(self.ada)
        self.assertIn("Ada assigned 2 to-dos", page_text(self.client.get("/feed/")))
        self.assertEqual(
            self.rows(self.ada),
            ["Open point assigned to Bob , Dan", "Second point assigned to Bob"],
        )

    def test_one_to_do_assigned_twice_is_one_line(self):
        ops.assign(self.todo, [self.ada], actor=self.ada)
        ops.assign(self.todo, [self.bob], actor=self.ada)
        (entry,) = self.entries()
        self.assertEqual(entry.count, 1)
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada assigned Ada , Bob to Open point", text)
        self.assertNotIn("took on", text)

    def test_taken_on_and_assigned_to_another_isnt_taken_on(self):
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        ops.assign(self.todo, [self.ada], actor=self.ada)
        ops.assign(second, [self.ada], actor=self.ada)
        ops.assign(self.todo, [self.bob], actor=self.ada)
        (entry,) = self.entries()
        self.assertFalse(entry.took_on)
        self.assertEqual(entry.what, "2 to-dos")
        self.assertEqual(
            self.rows(self.ada),
            ["Open point assigned to Ada , Bob", "Second point taken on"],
        )

    def test_removals_say_people_were_removed(self):
        # "Ada removed 2 to-dos in Shared" read as if the to-dos went
        # (decided 2026-12-14 by the user, verification round 31)
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        for todo in [self.todo, second]:
            ops.assign(todo, [self.bob], actor=self.ada)
        Event.objects.all().delete()
        for todo in [self.todo, second]:
            ops.unassign(todo, [self.bob], actor=self.ada)
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada removed people from 2 to-dos in Shared", text)
        self.assertEqual(
            self.rows(self.ada), ["Second point removed Bob", "Open point removed Bob"]
        )

    def test_two_lists_merged_into_one(self):
        # A row for each merge, not the later one alone (found 2026-12-14,
        # verification round 31); the lists merged in are in the trash
        ops.merge_list(self.plans, into=self.shared, actor=self.ada)
        ops.merge_list(self.drafts, into=self.shared, actor=self.ada)
        (entry,) = self.entries()
        self.assertEqual(entry.what, "2 lists")
        self.client.force_login(self.ada)
        self.assertIn("Ada merged 2 lists", page_text(self.client.get("/feed/")))
        self.assertEqual(
            self.rows(self.ada), ["Shared from Drafts", "Shared from Plans"]
        )

    def test_a_list_merged_and_restored_is_one_line(self):
        # Both lists' events, one row per pair of lists (decided 2026-12-14
        # by the user, verification round 32: "merged 2 lists")
        ops.merge_list(self.plans, into=self.shared, actor=self.ada)
        ops.restore(Item.objects.get(pk=self.plans.pk), actor=self.ada)
        merges = [
            entry for entry in self.entries() if entry.latest.action == Action.MERGED
        ]
        self.assertEqual([entry.count for entry in merges], [1])
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/feed/"))
        self.assertIn("Ada merged Plans into Shared", text)
        self.assertNotIn("2 lists", text)

    def test_edits_of_one_item_count_once(self):
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        for title in ["Open point!", "Open point?"]:
            event_at(self.ada, Action.EDITED, self.todo, NOW, title=title)
        event_at(self.ada, Action.EDITED, second, NOW - dt.timedelta(minutes=1))
        (entry,) = self.entries()
        self.assertEqual((entry.count, entry.what), (2, "2 to-dos"))
        self.assertEqual([row.item for row in entry.rows], [self.todo, second])


class MovedAcrossThenOnTest(FeedBase):
    """Moved to another project and then on there within the hour: the
    line keeps the first move's source project and says the final target
    (decided 2026-12-14 by the user, verification round 31: it read "moved
    Open point from Website", the column lost)"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.cleo])
        self.inbox = ops.create_list(
            project=self.shop, title="Inbox", creator=self.ada, visible=True
        )
        self.later = ops.create_list(
            project=self.shop, title="Later", creator=self.ada, visible=True
        )
        self.doing = ops.create_group(todolist=self.inbox.todolist, title="Doing")
        Event.objects.all().delete()

    def text(self, user, url=None):
        # Shop's feed: in the whole one the trace left in Website (staff
        # only) is between the moves, which then don't merge
        self.client.force_login(user)
        return page_text(self.client.get(url or f"/projects/{self.shop.pk}/feed/"))

    def test_then_into_a_column(self):
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.inbox, group=self.doing, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                text = self.text(user)
                self.assertIn("Ada moved Open point from Website to Doing", text)
                self.assertEqual(text.count("moved Open point"), 1)
        # Clients see no trace, so the whole feed merges them too
        self.assertIn(
            "Ada moved Open point from Website to Doing", self.text(self.cleo, "/feed/")
        )

    def test_then_into_another_list(self):
        # The move to another project is hidden (``moved_back()``: the last
        # move into another list is the net change), its source isn't
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.later, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.assertIn(
                    "Ada moved Open point from Website to Later", self.text(user)
                )

    def test_the_source_only_where_the_viewer_may_open_it(self):
        # Cleo left Website: the column alone, as staff's line without it
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.inbox, group=self.doing, actor=self.ada)
        Membership.objects.filter(project=self.project, user=self.cleo).delete()
        text = self.text(self.cleo)
        self.assertIn("Ada moved Open point to Doing", text)
        self.assertNotIn("Website", text.split("Filter", 1)[-1])

    def test_there_and_back_leaves_no_trace(self):
        # The to-do's moves are hidden, so are the lines the projects keep
        # (decided 2026-12-14 by the user, verification round 31: "moved 1
        # to-do to Inbox in Shop")
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todos_to([self.todo], todolist=self.shared, actor=self.ada)
        for url in ["/feed/", f"/projects/{self.project.pk}/feed/"]:
            with self.subTest(url=url):
                self.assertNotIn(
                    "moved", self.text(self.ada, url).split(" Filter ")[-1]
                )

    def test_then_into_another_list_keeps_the_first_projects_line(self):
        # Not back in Website: its line stays (decided 2026-12-14 by the
        # user, verification round 32: ``moved_back()`` hiding the move to
        # Shop counted it as come back)
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.later, actor=self.ada)
        text = self.text(self.ada, f"/projects/{self.project.pk}/feed/")
        self.assertIn("Ada moved 1 to-do to Inbox in Shop", text)

    def test_on_to_a_third_project(self):
        # Website keeps its line, Shop's for a to-do only there for a moment
        # is hidden (decided 2026-12-14 by the user, verification round 32)
        third = project("Third", members=[self.ada])
        backlog = ops.create_list(project=third, title="Backlog", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todos_to([self.todo], todolist=backlog, actor=self.ada)
        text = self.text(self.ada, "/feed/").split(" Filter ")[-1]
        self.assertIn("Ada moved 1 to-do to Inbox in Shop", text)
        self.assertNotIn("to Backlog in Third", text)
        self.assertIn("Ada moved Open point from Website to Third", text)
        shop = self.text(self.ada).split(" Filter ")[-1]
        self.assertNotIn("moved", shop)

    def test_back_into_another_list_of_the_first(self):
        # Back in Website: neither project's line (decided 2026-12-14 by the
        # user, verification round 32)
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        Event.objects.all().delete()
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todos_to([self.todo], todolist=plans, actor=self.ada)
        text = self.text(self.ada, "/feed/").split(" Filter ")[-1]
        self.assertNotIn("1 to-do", text)
        self.assertEqual(text.count("moved"), 1)

    def test_back_into_another_list_reads_as_the_move_within(self):
        # Not "from Website to Website" (decided 2026-12-14 by the user,
        # verification round 32)
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        doing = ops.create_group(todolist=plans.todolist, title="Doing")
        Event.objects.all().delete()
        ops.move_todos_to([self.todo], todolist=self.inbox, actor=self.ada)
        ops.move_todos_to([self.todo], todolist=plans, actor=self.ada)
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                text = self.text(user, "/feed/").split(" Filter ")[-1]
                self.assertIn("Ada moved Open point to Plans", text)
                self.assertNotIn("from Website", text)
        # And on into a column there
        ops.move_todo(self.todo, todolist=plans, group=doing, actor=self.ada)
        text = self.text(self.ada, "/feed/").split(" Filter ")[-1]
        self.assertIn("Ada moved Open point to Doing", text)
        self.assertNotIn("from Website", text)

    def test_some_back_count_the_others(self):
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        ops.move_todos_to([self.todo, second], todolist=self.inbox, actor=self.ada)
        ops.move_todos_to([self.todo], todolist=self.shared, actor=self.ada)
        text = self.text(self.ada, "/feed/").split(" Filter ")[-1]
        self.assertIn("Ada moved 1 to-do to Inbox in Shop", text)
        self.assertIn("Ada moved Second point from Website to Shop", text)
        self.assertEqual(text.count("moved"), 2)

    def test_merged_rows(self):
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        ops.move_todos_to([self.todo, second], todolist=self.inbox, actor=self.ada)
        ops.move_todo(self.todo, todolist=self.inbox, group=self.doing, actor=self.ada)
        self.client.force_login(self.ada)
        url = f"/projects/{self.shop.pk}/feed/"
        html = self.client.get(url).content.decode()
        rows = html.split('class="list-unstyled wb-feed-rows">', 1)[1].split("</ul>")
        self.assertEqual(
            [
                " ".join(re.sub(r"<[^>]+>", " ", row).split())
                for row in rows[0].split("</li>")[:-1]
            ],
            [
                "Open point from Website to Doing",
                "Second point from Website to Shop",
            ],
        )


@time_machine.travel(NOW, tick=False)
class RowsWithoutItemTest(FeedBase):
    """Merged entries of events without an item say what and how many, the
    rows name each (decided 2026-12-14 by the user, verification round 30:
    they read "Untitled")"""

    def setUp(self):
        super().setUp()
        # Another agency's: an external of the first doesn't know them
        # once they're out of the project
        self.eve = external("Eve", organization_name="Other Agency")
        self.finn = external("Finn", organization_name="Other Agency")
        self.pia = external("Pia")
        self.project.memberships.create(user=self.pia)

    def rows(self, user, url="/feed/"):
        self.client.force_login(user)
        html = self.client.get(url).content.decode()
        if 'class="list-unstyled wb-feed-rows">' not in html:
            return None
        rows = html.split('class="list-unstyled wb-feed-rows">', 1)[1].split("</ul>")
        return [
            " ".join(re.sub(r"<[^>]+>", " ", row).split())
            for row in rows[0].split("</li>")[:-1]
        ]

    def test_people_added(self):
        add_member(self.project, self.eve, actor=self.ada)
        add_member(self.project, self.finn, actor=self.ada)
        self.client.force_login(self.ada)
        self.assertIn("Ada added 2 people", page_text(self.client.get("/feed/")))
        self.assertEqual(self.rows(self.ada), ["Finn", "Eve"])

    def test_people_removed_named_where_the_viewer_may_know_them(self):
        for user in [self.eve, self.finn]:
            self.project.memberships.create(user=user)
        remove_member(self.project, self.eve, actor=self.ada)
        remove_member(self.project, self.finn, actor=self.ada)
        self.client.force_login(self.ada)
        self.assertIn("Ada removed 2 people", page_text(self.client.get("/feed/")))
        self.assertEqual(self.rows(self.ada), ["Finn", "Eve"])
        # An external doesn't learn about people removed (round 5)
        self.assertEqual(self.rows(self.pia), ["Someone", "Someone"])
        self.assertNotRegex(page_text(self.client.get("/feed/")), r"\bEve\b")

    def test_to_dos_moved_to_another_project(self):
        other = project("Shop", members=[self.ada])
        inbox = ops.create_list(project=other, title="Inbox", creator=self.ada)
        todos = self.todos(self.shared, 3)
        ops.move_todos_to(todos[:2], todolist=inbox, actor=self.ada)
        ops.move_todos_to(todos[2:], todolist=inbox, actor=self.ada)
        url = f"/projects/{self.project.pk}/feed/"
        self.client.force_login(self.ada)
        self.assertIn("Ada moved 3 to-dos", page_text(self.client.get(url)))
        self.assertEqual(
            self.rows(self.ada, url),
            ["1 to-do to Inbox in Shop", "2 to-dos to Inbox in Shop"],
        )
        # The target only where the viewer may open it
        self.assertEqual(
            self.rows(self.pia, url),
            ["1 to-do to another project", "2 to-dos to another project"],
        )

    def test_visibility_changes_say_which_way(self):
        plans = ops.create_list(project=self.project, title="Plans", creator=self.ada)
        drafts = ops.create_list(
            project=self.project, title="Drafts", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        ops.set_visibility(plans, visible=True, actor=self.ada)
        ops.set_visibility(drafts, visible=False, actor=self.ada)
        self.client.force_login(self.ada)
        self.assertIn(
            "Ada changed the visibility of 2 lists",
            page_text(self.client.get("/feed/")),
        )
        self.assertEqual(
            self.rows(self.ada),
            ["Drafts hidden from clients", "Plans visible to clients"],
        )


class EveryActionRowTest(FeedBase):
    """A merged entry of every action: its rows say their item, a person
    or how many, never "Untitled" (verification round 30: rows copy
    activity/_event.html's branches, a new action needs its row too)"""

    def entry_html(self, events, user):
        events = list(Event.objects.filter(pk__in=[e.pk for e in events]))
        events.sort(key=lambda e: -e.pk)
        feed.attach(events, user)
        request = RequestFactory().get("/feed/")
        request.user = user
        entry = feed.Entry(events)
        self.assertTrue(entry.is_merged)
        html = render_to_string(
            "activity/_entries.html",
            {"days": [(NOW.date(), "", [entry])]},
            request=request,
        )
        return " ".join(strip_tags(html).split())

    def test_no_row_is_untitled(self):
        other = project("Shop", members=[self.ada])
        inbox = ops.create_list(project=other, title="Inbox", creator=self.ada)
        drafts = ops.create_list(project=self.project, title="Drafts", creator=self.ada)
        second = ops.create_todo(
            todolist=self.shared, title="Second point", creator=self.ada
        )
        Event.objects.all().delete()
        todos = [self.todo, second]
        lists = [self.shared, self.internal]
        data = {
            Action.ASSIGNED: {"assignees": [self.bob.pk]},
            Action.UNASSIGNED: {"assignees": [self.bob.pk]},
            Action.SHARED: {"people": [self.bob.pk]},
            Action.SHARED_PUBLICLY: {"expires_at": NOW.isoformat()},
            Action.REACTED: {"content": "+1"},
            Action.MOVED: {"to": inbox.title, "to_id": inbox.pk},
            Action.VISIBILITY_CHANGED: {"visible": True},
            Action.ADDED_TODOS: {"todos": 2},
        }
        # What happens to lists, and without any item, as recorded (the
        # project's own events are one row, no merged entry: ``_row_key()``)
        on_lists = {Action.MERGED, Action.VISIBILITY_CHANGED, Action.ADDED_TODOS}
        without_item = {
            Action.MOVED: {
                "todos": 2,
                "to": inbox.title,
                "to_id": inbox.pk,
                "to_project": other.name,
                "to_project_id": other.pk,
            },
            Action.MERGED: {
                "from_project": other.name,
                "from_project_id": other.pk,
                "to_project": self.project.name,
                "to_project_id": self.project.pk,
            },
        }
        # The project's own: no item
        projects = {
            Action.EDITED_PROJECT,
            Action.JOINED,
            Action.LEFT,
            Action.ADDED,
            Action.REMOVED,
        }
        cases = []
        for action in sorted(set(Action) - projects):
            items = lists if action in on_lists else todos
            extra = data.get(action, {})
            merges = {}
            if action == Action.MERGED:
                # Two merges into Shared, each a row of its own: the events
                # of one pair of lists are one (``_row_key()``)
                merges = {
                    item.pk: {
                        "from_list": source.title,
                        "from_list_id": source.pk,
                        "to_list": self.shared.title,
                        "to_list_id": self.shared.pk,
                    }
                    for item, source in zip(items, [self.internal, drafts], strict=True)
                }
            cases.append((
                action,
                [
                    {
                        "item": item,
                        "data": {
                            "title": item.title,
                            **extra,
                            **merges.get(item.pk, {}),
                        },
                    }
                    for item in items
                ],
            ))
        for action, extra in without_item.items():
            cases.append((action, [{"item": None, "data": extra}] * 2))
        # People added to and removed from the project
        for action in [Action.ADDED, Action.REMOVED]:
            cases.append((
                action,
                [
                    {"item": None, "data": {"user": user.pk, "name": user.full_name}}
                    for user in [self.bob, self.cleo]
                ],
            ))
        cases.extend([
            # A to-do moved to another project, its trace in the one it left
            (
                Action.MOVED,
                [
                    {
                        "item": None,
                        "data": {
                            "title": todo.title,
                            "kind": "todo",
                            "to_project": other.name,
                            "to_project_id": other.pk,
                        },
                    }
                    for todo in todos
                ],
            ),
            # A check-in's people asked
            (
                Action.EDITED,
                [
                    {
                        "item": todo,
                        "data": {
                            "title": todo.title,
                            "people": [self.bob.pk],
                            "people_was": [],
                        },
                    }
                    for todo in todos
                ],
            ),
        ])
        for action, rows in cases:
            events = [
                Event.objects.create(
                    actor=self.ada,
                    action=action,
                    project=self.project,
                    item=row["item"],
                    data=row["data"],
                )
                for row in rows
            ]
            with self.subTest(action=action, data=rows[0]["data"]):
                text = self.entry_html(events, self.ada)
                self.assertNotIn("Untitled", text)
                self.assertNotIn("1 item", text)
                self.assertNotIn("2 items", text)


class PageEdgeTest(FeedBase):
    """A page ends between entries: what merges is never split by a page's
    edge (specs/feed.md)"""

    def test_an_entry_is_never_split(self):
        todos = self.todos(self.shared, feed.PAGE_SIZE + 10)
        # Ten edits of other to-dos by Bob, then Ada's completions, all
        # within minutes: the edge falls among Ada's
        for n, todo in enumerate(todos):
            actor, action = (
                (self.bob, Action.EDITED) if n < 10 else (self.ada, Action.COMPLETED)
            )
            event_at(actor, action, todo, NOW - dt.timedelta(minutes=n))
        # An hour and more later on: a page may end there
        event_at(self.bob, Action.EDITED, self.todo, NOW - dt.timedelta(hours=3))
        self.client.force_login(self.ada)
        first = self.client.get("/feed/")
        entries = [e for _d, _l, es in first.context["days"] for e in es]
        self.assertEqual([e.count for e in entries], [10, feed.PAGE_SIZE])
        second = self.client.get(first.context["older"])
        entries = [e for _d, _l, es in second.context["days"] for e in es]
        self.assertEqual([e.count for e in entries], [1])

    def test_a_pair_cancelling_out_is_never_split(self):
        todos = self.todos(self.shared, feed.PAGE_SIZE - 1)
        for n, todo in enumerate(todos):
            event_at(self.bob, Action.EDITED, todo, NOW - dt.timedelta(hours=2 * n))
        last = NOW - dt.timedelta(hours=2 * feed.PAGE_SIZE)
        event_at(self.ada, Action.REOPENED, self.todo, last)
        event_at(self.ada, Action.COMPLETED, self.todo, last - dt.timedelta(minutes=5))
        self.client.force_login(self.ada)
        first = self.client.get("/feed/")
        self.assertNotIn("Ada reopened", page_text(first))
        self.assertIsNone(first.context["older"])


@time_machine.travel(NOW, tick=False)
class UnseenAtThePagesEdgeTest(FeedBase):
    """A client's moves through an internal list and back, split by a page's
    edge: the client sees none of them, as staff (found 2026-12-14,
    verification round 32: "moved Open point to Shared" on one page, "to
    Plans" on the next, staff nothing)"""

    def setUp(self):
        super().setUp()
        self.plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        fillers = self.todos(self.shared, 4)
        start = NOW - dt.timedelta(hours=3)
        moves = [
            (self.plans, start),
            (self.internal, start + dt.timedelta(minutes=50)),
            (self.shared, start + dt.timedelta(minutes=100)),
        ]
        for todolist, when in moves:
            ops.move_todo(self.todo, todolist=todolist, actor=self.ada)
            Event.objects.filter(action=Action.MOVED).filter(
                created_at__gt=when
            ).update(created_at=when)
        # Between the move into the internal list and back, which a client
        # doesn't get: a page of Bob's, none merging with the next
        for n, todo in enumerate(fillers):
            action = Action.EDITED if n % 2 else Action.COMPLETED
            event_at(self.bob, action, todo, start + dt.timedelta(minutes=99 - n))

    def pages(self, user):
        self.client.force_login(user)
        texts, url = [], "/feed/"
        while url:
            response = self.client.get(url)
            texts.append(page_text(response).split(" Filter ")[-1])
            url = response.context["older"]
        return texts

    @mock.patch.object(feed, "PAGE_SIZE", 5)
    def test_neither_half_shows(self):
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                pages = self.pages(user)
                self.assertNotIn("moved Open point", " ".join(pages))


class GoneAssigneesTest(TestCase):
    """Assigned and unassigned after a withdrawn invitation's account was
    deleted read without a hole, old events too (found 2026-11-28,
    verification round 2): "someone", like the to-do's history"""

    def test_the_feed(self):
        from biwak.items import operations as item_ops
        from biwak.projects import operations as project_ops
        from biwak.test_utils import person, project

        ada = person("Ada")
        website = project("Website", members=[ada])
        todolist = item_ops.create_list(
            project=website, title="Launch", creator=ada, visible=True
        )
        made = item_ops.create_todo(todolist=todolist, title="Copy", creator=ada)
        with self.captureOnCommitCallbacks(execute=True):
            dora, _created = project_ops.invite(
                website, email="dora@example.net", actor=ada
            )
        with time_machine.travel(dt.timedelta(minutes=5)):
            item_ops.assign(made, [dora], actor=ada)
        item_ops.create_todo(
            todolist=todolist, title="Pack", creator=ada, assignees=[dora]
        )
        # After the creation's minute: taken off within it, Dora wouldn't be
        # named (decided 2026-12-13 by the user, verification round 28)
        with time_machine.travel(dt.timedelta(minutes=10)):
            project_ops.withdraw_invitation(dora, actor=ada)
        self.assertFalse(type(dora).objects.filter(pk=dora.pk).exists())
        self.client.force_login(ada)
        text = " ".join(strip_tags(self.client.get("/feed/").content.decode()).split())
        self.assertIn("assigned someone to Copy", text)
        # A merged entry's row (decided 2026-12-13 by the user)
        self.assertIn("Copy removed someone", text)
        self.assertIn("created Pack and assigned it to someone", text)
        self.assertNotIn("assigned to", text)
        self.assertNotIn("removed from", text)
        # Mails and digests describe them the same way
        for event in Event.objects.filter(
            action__in=[Action.ASSIGNED, Action.UNASSIGNED], item=made
        ):
            self.assertIn("someone", describe(event, ada))
