"""Mentions in a copy's title: " (copy)" never cuts a mention's syntax
(found 2026-12-11, verification round 25)."""

from django.test import TestCase

from biwak.activity.models import Action, Event
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_utils import person, project


def mention(user):
    return f"[@{user.get_short_name()}](person:{user.pk})"


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.zed = person("Zed")
        self.cleo = person("Cleo", client=True)
        self.dan = person("Dan", client=True, organization="Example Shop Ltd")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.zed])
        self.website = project("Website", members=[self.ada, self.dan])
        self.list = ops.create_list(
            project=self.pitch,
            title=f"Launch with {mention(self.bob)}",
            creator=self.ada,
        )

    def told(self, copy):
        event = Event.objects.get(item=copy, action=Action.CREATED)
        return event.data.get("mentioned", [])


class CopyTitleTest(Fixture, TestCase):
    def test_not_cut_inside_a_mention(self):
        """Found 2026-12-11, verification round 25: the cut for " (copy)"
        left half of the syntax"""
        limit = Item._meta.get_field("title").max_length
        tail = f" {mention(self.bob)}"
        title = "x" * (limit - len(tail)) + tail
        self.assertEqual(len(title), limit)
        ops.create_list(project=self.website, title=title, creator=self.ada)
        copied = ops.copy_title(title, self.website)
        self.assertEqual(copied, "x" * (limit - len(tail)) + " (copy)")
        self.assertLessEqual(len(copied), limit)
