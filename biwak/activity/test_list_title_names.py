"""The lists named by moves and merges in the feed, the timeline and mails
show their titles' mentions as the pages do: the current name to readers
who may know the person, the label to the others (found 2026-12-11,
verification round 26: the stored label showed)"""

import re

from django.test import TestCase

from biwak.activity.mails import describe
from biwak.activity.models import Action, Event
from biwak.items import operations as ops
from biwak.test_utils import person, project


def page_text(response):
    html = response.content.decode().split("<main", 1)[1].split("</main>")[0]
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class ListTitleNamesTest(TestCase):
    """Bob is staff, not a member: Ada may know him, Cleo (a client) may
    not, and reads the label"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.camp = project("Camp", members=[self.ada, self.cleo])
        self.inbox = ops.create_list(
            project=self.camp, title="Inbox", creator=self.ada, visible=True
        )
        self.target = ops.create_list(
            project=self.camp,
            title=f"Ask [@Bob](person:{self.bob.pk})",
            creator=self.ada,
            visible=True,
        )
        self.todo = ops.create_todo(
            todolist=self.inbox, title="Tent pegs", creator=self.ada
        )

    def rename(self):
        self.bob.full_name = "Robert Example"
        self.bob.save()

    def feed(self, user):
        self.client.force_login(user)
        return page_text(self.client.get("/feed/"))

    def test_moved(self):
        ops.move_todo(self.todo, todolist=self.target, actor=self.ada)
        self.rename()
        self.assertIn("to Ask @Robert", self.feed(self.ada))
        self.assertIn("to Ask @Bob", self.feed(self.cleo))
        for user, name in [(self.ada, "Robert"), (self.cleo, "Bob")]:
            event = Event.objects.get(action=Action.MOVED, item=self.todo)
            self.assertEqual(
                describe(event, user), f"Ada Example moved it to Ask @{name}."
            )

    def test_the_timeline(self):
        ops.move_todo(self.todo, todolist=self.target, actor=self.ada)
        self.rename()
        self.client.force_login(self.ada)
        text = page_text(self.client.get(self.todo.get_absolute_url()))
        self.assertIn("moved this to Ask @Robert", text)
        self.assertNotIn("@Bob", text)

    def test_merged(self):
        source = ops.create_list(
            project=self.camp,
            title=f"Old [@Bob](person:{self.bob.pk})",
            creator=self.ada,
            visible=True,
        )
        ops.merge_list(source, into=self.target, actor=self.ada)
        self.rename()
        self.assertIn("merged Old @Robert into Ask @Robert", self.feed(self.ada))
        self.assertIn("merged Old @Bob into Ask @Bob", self.feed(self.cleo))

    def test_the_subjects(self):
        """The feed's subjects: the title at the time, its mentions with
        the current names (decided 2026-12-13 by the user, verification
        round 27)"""
        self.rename()
        # A row of "Ada created 2 lists", the title alone (decided 2026-12-13)
        self.assertIn("created 2 lists in Camp Ask @Robert", self.feed(self.ada))
        self.assertIn("created 2 lists in Camp Ask @Bob", self.feed(self.cleo))
        # The title at the time
        ops.update_list(self.target, title="Tents", actor=self.ada)
        self.assertIn("created 2 lists in Camp Ask @Robert", self.feed(self.ada))
