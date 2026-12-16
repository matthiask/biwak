"""What cancels out in the feed (specs/feed.md, "Completing and reopening
back and forth"), as found in verification round 33"""

import datetime as dt

import time_machine

from biwak.activity.models import Event
from biwak.activity.test_feed import NOW, FeedBase, page_text
from biwak.bookmarks.operations import add_bookmark
from biwak.items import operations as ops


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
