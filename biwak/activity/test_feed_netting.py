"""What cancels out in the feed (specs/feed.md, "Completing and reopening
back and forth"), as found in verification round 33"""

import datetime as dt

import time_machine
from django.test import SimpleTestCase

from biwak.activity import feed, mentions
from biwak.activity.feed import LATEST_AT_MOST, PAGE_SIZE
from biwak.activity.models import Action, Event
from biwak.activity.operations import record
from biwak.activity.test_feed import NOW, FeedBase, page_text
from biwak.bookmarks.operations import add_bookmark
from biwak.items import operations as ops
from biwak.test_utils import project


def at(when, change, *args, **kwargs):
    """``change(*args, **kwargs)`` at the time ``when``"""
    with time_machine.travel(when, tick=False):
        return change(*args, **kwargs)


def activity(text):
    """A page's text after the filters' form"""
    return text.split(" Filter ")[-1]


@time_machine.travel(NOW, tick=False)
class HiddenChainTest(FeedBase):
    """A client's move whose run through internal lists began more than an
    hour before: hidden as staff see it hidden, the run's moves out of the
    client's sight read back along the chain (found 2026-12-16 in
    verification round 33: ``_others()`` read an hour back)"""

    def setUp(self):
        super().setUp()
        drafts = ops.create_list(project=self.project, title="Drafts", creator=self.ada)
        Event.objects.all().delete()
        start = NOW - dt.timedelta(hours=2)
        for minutes, todolist in [(0, self.internal), (50, drafts), (100, self.shared)]:
            at(
                start + dt.timedelta(minutes=minutes),
                ops.move_todo,
                self.todo,
                todolist=todolist,
                actor=self.ada,
            )

    def text(self, user, url):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def test_the_activity(self):
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.assertNotIn("moved Open point", self.text(user, "/feed/"))
        # Staff with "visible to clients" too
        self.assertNotIn("moved Open point", self.text(self.ada, "/feed/?clients=on"))

    def test_the_project_page_and_home(self):
        add_bookmark(self.cleo, project=self.project)
        for url in [self.project.get_absolute_url(), "/"]:
            with self.subTest(url=url):
                self.assertNotIn("moved Open point", self.text(self.cleo, url))


@time_machine.travel(NOW, tick=False)
class ActionFilterTest(FeedBase):
    """Under the action filter a completion the same person reopened within
    the hour shows nothing, as unfiltered, whatever the to-do's visibility
    (decided 2026-12-16 by the user, verification round 33: it showed for
    a visible to-do, not for an internal one, and only with something
    newer on the page)"""

    def completed(self, user):
        self.client.force_login(user)
        return activity(page_text(self.client.get("/feed/?action=completed")))

    def test_reopened_within_the_hour(self):
        for todo in [self.todo, self.secret]:
            at(NOW - dt.timedelta(minutes=30), ops.complete, todo, actor=self.ada)
            at(NOW - dt.timedelta(minutes=20), ops.reopen, todo, actor=self.ada)
        self.assertNotIn("completed", self.completed(self.ada))
        # Something newer on the page changes nothing
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.bob)
        ops.complete(other, actor=self.bob)
        text = self.completed(self.ada)
        self.assertIn("Bob completed Other", text)
        self.assertNotIn("Ada completed", text)
        self.assertNotIn("Ada completed", self.completed(self.cleo))

    def test_reopened_by_somebody_else_shows(self):
        at(NOW - dt.timedelta(minutes=30), ops.complete, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=20), ops.reopen, self.todo, actor=self.bob)
        self.assertIn("Ada completed Open point", self.completed(self.ada))

    def test_reopened_after_more_than_an_hour_shows(self):
        at(NOW - dt.timedelta(minutes=90), ops.complete, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=20), ops.reopen, self.todo, actor=self.ada)
        self.assertIn("Ada completed Open point", self.completed(self.ada))

    def test_along_a_chain(self):
        # Completed, reopened, completed and reopened, each within the hour
        # of the one before: back where it started
        for minutes, change in [(150, ops.complete), (100, ops.reopen)]:
            at(NOW - dt.timedelta(minutes=minutes), change, self.todo, actor=self.ada)
        for minutes, change in [(50, ops.complete), (0, ops.reopen)]:
            at(NOW - dt.timedelta(minutes=minutes), change, self.todo, actor=self.ada)
        self.assertNotIn("completed", self.completed(self.ada))


@time_machine.travel(NOW, tick=False)
class MovesOfTwoRunsTest(FeedBase):
    """A person's moves of a to-do another person's move breaks up, one row
    where that move is left out (filtered by the person, a client): from
    where the first began to where the last ended (found 2026-12-16 in
    verification round 33: "Ada moved Open point from Website to
    Website")"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.bob, self.cleo])
        self.inbox = ops.create_list(
            project=self.shop, title="Inbox", creator=self.ada, visible=True
        )
        self.later = ops.create_list(project=self.shop, title="Later", creator=self.ada)
        Event.objects.all().delete()

    def move(self, minutes, actor, todolist):
        at(
            NOW - dt.timedelta(minutes=minutes),
            ops.move_todos_to,
            [self.todo],
            todolist=todolist,
            actor=actor,
        )

    def text(self, user, url):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def test_there_and_back_with_somebody_elses_move_between(self):
        self.move(30, self.ada, self.inbox)
        self.move(20, self.bob, self.later)
        self.move(10, self.ada, self.shared)
        whole = self.text(self.ada, "/feed/")
        self.assertEqual(whole.count("moved Open point"), 3)
        # Back in Website: the move within it
        for user, url in [
            (self.ada, f"/feed/?person={self.ada.pk}&kind=todo"),
            (self.cleo, "/feed/"),
        ]:
            with self.subTest(user=user, url=url):
                text = self.text(user, url)
                self.assertEqual(text.count("moved Open point"), 1)
                self.assertIn("Ada moved Open point to Shared", text)
                self.assertNotIn("Website to Website", text)

    def test_back_then_on_to_a_third_project(self):
        plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        third = project("Third", members=[self.ada, self.cleo])
        backlog = ops.create_list(
            project=third, title="Backlog", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        self.move(40, self.ada, self.inbox)
        self.move(35, self.ada, plans)
        at(
            NOW - dt.timedelta(minutes=30),
            ops.move_todo,
            self.todo,
            todolist=self.internal,
            actor=self.bob,
        )
        self.move(20, self.ada, backlog)
        for user, url in [
            (self.ada, f"/feed/?person={self.ada.pk}"),
            (self.cleo, "/feed/"),
        ]:
            with self.subTest(user=user, url=url):
                text = self.text(user, url)
                self.assertEqual(text.count("moved Open point"), 1)
                self.assertIn("Ada moved Open point from Website to Third", text)


@time_machine.travel(NOW, tick=False)
class ItemsMovedBackTest(FeedBase):
    """Lists, messages, docs and folders moved to another project and back
    within the hour net out like to-dos, the lines both projects keep too
    (decided 2026-12-16 by the user, verification round 33: four lines)"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.cleo])
        self.third = project("Third", members=[self.ada, self.cleo])
        self.message = ops.create_message(
            project=self.project, title="Kick-off", creator=self.ada, visible=True
        )
        Event.objects.all().delete()

    def text(self, user, url):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def urls(self):
        return [
            "/feed/",
            f"/feed/?person={self.ada.pk}",
            f"/projects/{self.project.pk}/feed/",
            f"/projects/{self.shop.pk}/feed/",
        ]

    def test_there_and_back(self):
        for item in [self.shared, self.message]:
            at(
                NOW - dt.timedelta(minutes=30),
                ops.move_to_project,
                item,
                project=self.shop,
                actor=self.ada,
            )
            at(
                NOW - dt.timedelta(minutes=20),
                ops.move_to_project,
                item,
                project=self.project,
                actor=self.ada,
            )
        for user in [self.ada, self.cleo]:
            for url in self.urls():
                with self.subTest(user=user, url=url):
                    self.assertNotIn("moved", self.text(user, url))

    def test_on_to_a_third_project(self):
        # Shop, which it only passed through, keeps no line; Website keeps
        # its own
        at(
            NOW - dt.timedelta(minutes=30),
            ops.move_to_project,
            self.message,
            project=self.shop,
            actor=self.ada,
        )
        at(
            NOW - dt.timedelta(minutes=20),
            ops.move_to_project,
            self.message,
            project=self.third,
            actor=self.ada,
        )
        self.assertNotIn(
            "moved", self.text(self.ada, f"/projects/{self.shop.pk}/feed/")
        )
        website = self.text(self.ada, f"/projects/{self.project.pk}/feed/")
        self.assertEqual(website.count("moved"), 1)
        self.assertIn("Ada moved Kick-off to Shop", website)
        # The line Website keeps, and the move from it to the end
        text = self.text(self.ada, "/feed/")
        self.assertEqual(text.count("moved Kick-off"), 2)
        self.assertIn("Ada moved Kick-off from Website to Third", text)
        self.assertIn("Ada moved Kick-off to Shop", text)


@time_machine.travel(NOW, tick=False)
class TrashedAndRestoredTest(FeedBase):
    """Trashed and restored within the hour (an Undo) nets out in the feed,
    as the timeline combines them (decided 2026-12-16 by the user,
    verification round 33)"""

    def text(self, user, url="/feed/"):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def test_within_the_hour(self):
        at(NOW - dt.timedelta(minutes=30), ops.trash, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=20), ops.restore, self.todo, actor=self.ada)
        for user in [self.ada, self.cleo]:
            for url in [
                "/feed/",
                f"/feed/?person={self.ada.pk}",
                "/feed/?action=restored",
                self.project.get_absolute_url(),
            ]:
                with self.subTest(user=user, url=url):
                    text = self.text(user, url)
                    self.assertNotIn("trashed Open point", text)
                    self.assertNotIn("restored Open point", text)

    def test_trashed_again_shows_the_last(self):
        at(NOW - dt.timedelta(minutes=30), ops.trash, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=20), ops.restore, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=10), ops.trash, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=5), ops.restore, self.todo, actor=self.bob)
        text = self.text(self.ada)
        self.assertEqual(text.count("Open point"), 2)
        self.assertIn("Bob restored Open point", text)
        self.assertIn("Ada trashed Open point", text)

    def test_more_than_an_hour_apart_shows(self):
        at(NOW - dt.timedelta(minutes=90), ops.trash, self.todo, actor=self.ada)
        at(NOW - dt.timedelta(minutes=20), ops.restore, self.todo, actor=self.ada)
        text = self.text(self.ada)
        self.assertIn("Ada restored Open point", text)
        self.assertIn("Ada trashed Open point", text)


class NobodyLeftTest(FeedBase):
    """Assignments with everybody taken off again within the creation's
    minute are left out under the action filter and not counted in a
    merged line, unless they mention the reader, as on Home (decided
    2026-12-16 by the user, verification round 33: "Ada created Pack"
    under "assigned", a row "Pack" with nobody in "assigned 2 to-dos")"""

    def text(self, user, url):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def test_left_out(self):
        pack = ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.bob]
        )
        ops.unassign(pack, [self.bob], actor=self.ada)
        ops.create_todo(
            todolist=self.shared, title="Ship", creator=self.ada, assignees=[self.bob]
        )
        for user in [self.ada, self.bob, self.cleo]:
            with self.subTest(user=user):
                text = self.text(user, "/feed/?action=assigned")
                self.assertIn("Ada assigned Bob to Ship", text)
                self.assertNotIn("Pack", text)
                self.assertNotIn("2 to-dos", text)

    def test_alone(self):
        pack = ops.create_todo(
            todolist=self.shared, title="Pack", creator=self.ada, assignees=[self.bob]
        )
        ops.unassign(pack, [self.bob], actor=self.ada)
        self.assertNotIn("Pack", self.text(self.ada, "/feed/?action=assigned"))

    def test_mentioning_the_reader(self):
        # Brought in by the mention: the creation's line, as on Home
        asked = ops.create_todo(
            todolist=self.shared,
            title="Asked",
            notes=f"Ask {mentions.syntax(self.bob)}",
            creator=self.ada,
            assignees=[self.bob],
        )
        ops.unassign(asked, [self.bob], actor=self.ada)
        self.assertIn(
            "Ada created Asked", self.text(self.bob, "/feed/?action=assigned")
        )
        self.assertNotIn("Asked", self.text(self.ada, "/feed/?action=assigned"))


@time_machine.travel(NOW, tick=False)
class MoveOnBeyondTheEdgeTest(FeedBase):
    """A move on in the other project whose move there is beyond the page's
    edge (among ``_others()``) still says where it came from (found
    2026-12-17 in verification round 34: "Ada moved Open point to Later",
    "from Website" lost)"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.bob, self.cleo])
        self.inbox = ops.create_list(
            project=self.shop, title="Inbox", creator=self.ada, visible=True
        )
        self.later = ops.create_list(
            project=self.shop, title="Later", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        for minutes, todolist in [(30, self.inbox), (20, self.later)]:
            at(
                NOW - dt.timedelta(minutes=minutes),
                ops.move_todos_to,
                [self.todo],
                todolist=todolist,
                actor=self.ada,
            )

    def newer(self, count):
        """Newer events of Ada's, one entry, enough that the move to Shop
        is cut off what the page reads"""
        for _n in range(count):
            record(
                actor=self.ada,
                action=Action.CREATED,
                project=self.project,
                item=self.secret,
            )

    def test_the_person_page(self):
        self.newer(PAGE_SIZE - 1)
        self.client.force_login(self.ada)
        text = page_text(self.client.get(f"/people/{self.ada.pk}/"))
        self.assertIn("Ada moved Open point from Website to Later", text)

    def test_home(self):
        self.newer(LATEST_AT_MOST - 1)
        add_bookmark(self.ada, project=self.shop)
        add_bookmark(self.ada, project=self.project)
        self.client.force_login(self.ada)
        text = page_text(self.client.get("/"))
        self.assertIn("Ada moved Open point from Website to Later", text)


@time_machine.travel(NOW, tick=False)
class ItemBackAcrossRunsTest(FeedBase):
    """A list, message, doc … back in its project within the hour across two
    runs (another person's move between them left out) is left out as a
    round trip, as a to-do's reads as the move within the project (decided
    2026-12-17 by the user, verification round 34: "Ada moved Plans",
    naming nowhere)"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.bob, self.cleo])
        self.third = project("Third", members=[self.ada, self.bob, self.cleo])
        self.plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        for minutes, actor, target in [
            (30, self.ada, self.shop),
            (25, self.bob, self.third),
            (20, self.ada, self.project),
        ]:
            at(
                NOW - dt.timedelta(minutes=minutes),
                ops.move_to_project,
                self.plans,
                project=target,
                actor=actor,
            )

    def text(self, user, url):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def test_left_out(self):
        for user in [self.ada, self.cleo]:
            url = f"/feed/?person={self.ada.pk}&kind=list"
            with self.subTest(user=user):
                self.assertNotIn("Ada moved Plans", self.text(user, url))
        # The whole feed: each move, Bob's between them
        text = self.text(self.ada, "/feed/")
        self.assertIn("Ada moved Plans from Third to Website", text)
        self.assertIn("Bob moved Plans from Shop to Third", text)
        self.assertIn("Ada moved Plans from Website to Shop", text)


@time_machine.travel(NOW, tick=False)
class FilledOnItsWayTest(FeedBase):
    """A list moved to another project and back within the hour stays shown
    when something was moved into it meanwhile (decided 2026-12-17 by the
    user, verification round 34: "moved Open point from Website to Shop"
    was left standing alone, untrue)"""

    def setUp(self):
        super().setUp()
        self.shop = project("Shop", members=[self.ada, self.cleo])
        self.plans = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        Event.objects.all().delete()

    def text(self, user, url):
        self.client.force_login(user)
        return activity(page_text(self.client.get(url)))

    def move_plans(self, minutes, target):
        at(
            NOW - dt.timedelta(minutes=minutes),
            ops.move_to_project,
            self.plans,
            project=target,
            actor=self.ada,
        )

    def test_shown(self):
        self.move_plans(30, self.shop)
        at(
            NOW - dt.timedelta(minutes=25),
            ops.move_todos_to,
            [self.todo],
            todolist=self.plans,
            actor=self.ada,
        )
        self.move_plans(20, self.project)
        for user in [self.ada, self.cleo]:
            for url in ["/feed/", f"/feed/?person={self.ada.pk}"]:
                with self.subTest(user=user, url=url):
                    text = self.text(user, url)
                    self.assertIn("Ada moved Open point from Website to Shop", text)
                    self.assertIn("Ada moved Plans from Shop to Website", text)
                    self.assertIn("Ada moved Plans from Website to Shop", text)

    def test_nothing_moved_into_it(self):
        self.move_plans(30, self.shop)
        self.move_plans(20, self.project)
        self.assertNotIn("moved Plans", self.text(self.ada, "/feed/"))


class ClocksChangeTest(SimpleTestCase):
    """An hour before or after an event is an hour of real time, also the
    night the clocks change, within the event's local day (decided
    2026-12-17 by the user, verification round 34: it was wall time, two
    hours)"""

    def test_an_hour(self):
        # 02:30 summer time, the clocks go back from 03:00 to 02:00
        event = Event(created_at=dt.datetime(2026, 10, 25, 0, 30, tzinfo=dt.UTC))
        self.assertEqual(
            feed._beyond(event, 1), dt.datetime(2026, 10, 25, 1, 30, tzinfo=dt.UTC)
        )
        # 03:30 winter time
        event = Event(created_at=dt.datetime(2026, 10, 25, 2, 30, tzinfo=dt.UTC))
        self.assertEqual(
            feed._beyond(event, -1), dt.datetime(2026, 10, 25, 1, 30, tzinfo=dt.UTC)
        )

    def test_within_the_day(self):
        # 23:30 and 00:30 local time
        event = Event(created_at=dt.datetime(2026, 10, 24, 21, 30, tzinfo=dt.UTC))
        self.assertEqual(
            feed._beyond(event, 1), dt.datetime(2026, 10, 24, 22, 0, tzinfo=dt.UTC)
        )
        event = Event(created_at=dt.datetime(2026, 10, 24, 22, 30, tzinfo=dt.UTC))
        self.assertEqual(
            feed._beyond(event, -1), dt.datetime(2026, 10, 24, 22, 0, tzinfo=dt.UTC)
        )


@time_machine.travel(NOW, tick=False)
class FolderMovesInARunTest(FeedBase):
    """Moves into and out of a folder don't net out and don't break up a
    person's run (``timeline._move_kind()``), so reading back along a run
    beyond the events read follows past another person's
    (``feed._run_reach()``; decided 2026-12-17 by the user, verification
    round 34)"""

    def test_the_person_page(self):
        shop = project("Shop", members=[self.ada, self.bob])
        third = project("Third", members=[self.ada, self.bob])
        doc = ops.create_doc(project=self.project, title="Kick-off", creator=self.ada)
        drafts = ops.create_folder(project=third, title="Drafts", creator=self.bob)
        Event.objects.all().delete()
        for minutes, target in [(130, shop), (70, third)]:
            at(
                NOW - dt.timedelta(minutes=minutes),
                ops.move_to_project,
                doc,
                project=target,
                actor=self.ada,
            )
        for minutes, parent in [(45, drafts), (40, None)]:
            at(
                NOW - dt.timedelta(minutes=minutes),
                ops.move_item,
                doc,
                parent=parent,
                actor=self.bob,
            )
        at(
            NOW - dt.timedelta(minutes=10),
            ops.move_to_project,
            doc,
            project=self.project,
            actor=self.ada,
        )
        # The first two moves beyond what the page reads
        for _n in range(PAGE_SIZE - 2):
            record(
                actor=self.ada,
                action=Action.CREATED,
                project=self.project,
                item=self.secret,
            )
        self.client.force_login(self.ada)
        text = page_text(self.client.get(f"/people/{self.ada.pk}/"))
        self.assertIn("Ada created Secret", text)
        self.assertNotIn("moved Kick-off", text)


@time_machine.travel(NOW, tick=False)
class FirstMoveInternalTest(FeedBase):
    """An internal to-do moved to another project's internal list and on
    into a visible list there: the first project named only to those who
    got the first move (decided 2026-12-18 by the user, verification round
    36: a client read "from Website")"""

    def test_named_only_to_staff(self):
        shop = project("Shop", members=[self.ada, self.cleo])
        shop_internal = ops.create_list(project=shop, title="Backlog", creator=self.ada)
        shop_shared = ops.create_list(
            project=shop, title="Shared", creator=self.ada, visible=True
        )
        Event.objects.all().delete()
        at(
            NOW - dt.timedelta(minutes=20),
            ops.move_todos_to,
            [self.secret],
            todolist=shop_internal,
            actor=self.ada,
        )
        at(
            NOW - dt.timedelta(minutes=10),
            ops.move_todo,
            self.secret,
            todolist=shop_shared,
            actor=self.ada,
        )
        for user, named in [(self.ada, True), (self.cleo, False)]:
            self.client.force_login(user)
            for url in ["/feed/", f"/feed/?project={shop.pk}", f"/projects/{shop.pk}/"]:
                with self.subTest(user=user, url=url):
                    text = page_text(self.client.get(url))
                    self.assertIn("Ada moved Secret", text)
                    self.assertEqual("from Website" in text, named)

    def move_through(self, *todolists):
        """``self.secret`` moved into each of ``todolists``, ten minutes
        apart, the last ten minutes ago"""
        Event.objects.all().delete()
        for n, todolist in enumerate(todolists):
            at(
                NOW - dt.timedelta(minutes=10 * (len(todolists) - n)),
                ops.move_todos_to,
                [self.secret],
                todolist=todolist,
                actor=self.ada,
            )

    def lists(self, name):
        """A project's internal and visible list"""
        other = project(name, members=[self.ada, self.cleo])
        return (
            ops.create_list(project=other, title="Backlog", creator=self.ada),
            ops.create_list(
                project=other, title="Shared", creator=self.ada, visible=True
            ),
        )

    def test_the_filter_reads_as_the_client(self):
        # Staff's "visible to clients" filter drops the run as a client's
        # view does (decided 2026-12-20 by the user, verification round 37)
        shop_internal, shop_shared = self.lists("Shop")
        _garden_internal, garden_shared = self.lists("Garden")
        self.move_through(shop_internal, shop_shared, garden_shared)
        self.client.force_login(self.cleo)
        client = activity(page_text(self.client.get("/feed/")))
        self.assertIn("Ada moved Secret from Shop to Garden", client)
        self.client.force_login(self.ada)
        text = activity(page_text(self.client.get("/feed/")))
        self.assertIn("Ada moved Secret from Website to Garden", text)
        filtered = activity(page_text(self.client.get("/feed/?clients=on")))
        self.assertIn("Ada moved Secret from Shop to Garden", filtered)
        self.assertNotIn("Website", filtered)

    def test_back_in_the_first_project(self):
        # Out of Website through Shop's lists and back within the hour: a
        # move within Website for everybody, the client naming no project
        # staff don't (decided 2026-12-20 by the user, verification round
        # 37: the client read "from Shop to Website")
        shop_internal, shop_shared = self.lists("Shop")
        self.move_through(shop_internal, shop_shared, self.shared)
        for user, url in [
            (self.ada, "/feed/"),
            (self.ada, "/feed/?clients=on"),
            (self.cleo, "/feed/"),
            (self.cleo, f"/projects/{self.project.pk}/"),
        ]:
            with self.subTest(user=user, url=url):
                self.client.force_login(user)
                text = activity(page_text(self.client.get(url)))
                self.assertIn("Ada moved Secret to Shared", text)
                self.assertNotIn("Shop", text)
