"""An item's comments on one surface with dividers, its timeline's lines
inside it as quiet rows (specs/ui.md, "Layout", decided 2026-12-13 by the
user, UI review: a card per comment)"""

import re

from django.core.files.base import ContentFile
from django.test import TestCase

from biwak.items import operations as ops
from biwak.test_utils import person, project, tags


def thread(response):
    """The thread's markup, from its start to the comment form"""
    html = response.content.decode()
    match = re.search(
        r'<div\s+id="live-comments".*?(?=name="form" value="comment")', html, re.DOTALL
    )
    return match[0]


class ThreadTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=shared, title="Pitch the tent", creator=self.ada
        )
        self.message = ops.create_message(
            project=self.project,
            title="Kick-off",
            content="Monday at nine",
            creator=self.ada,
            visible=True,
        )
        self.doc = ops.create_doc(
            project=self.project,
            title="Brief",
            content="The tent",
            creator=self.ada,
            visible=True,
        )
        self.upload = ops.create_upload(
            project=self.project,
            file=ContentFile(b"one", name="plan.pdf"),
            creator=self.ada,
            visible=True,
        )

    def test_every_page_with_comments_puts_them_on_one_surface(self):
        items = [self.todo, self.message, self.doc, self.upload]
        for item in items:
            ops.add_comment(item, author=self.ada, content="Sounds good")
            ops.add_comment(item, author=self.cleo, content="Agreed")
        for viewer in [self.ada, self.cleo]:
            self.client.force_login(viewer)
            for item in items:
                with self.subTest(viewer=viewer, kind=item.kind):
                    response = self.client.get(item.get_absolute_url())
                    html = thread(response)
                    self.assertEqual(len(tags(html, cls="wb-thread")), 1)
                    self.assertEqual(len(tags(html, cls="wb-thread-entry")), 2)
                    # No card but the reaction picker's, which floats
                    cards = tags(html, cls="card")
                    self.assertEqual(
                        [c for c in cards if "wb-reaction-picker" not in c["class"]],
                        [],
                    )

    def test_timeline_lines_are_rows_of_the_same_surface(self):
        ops.add_comment(self.todo, author=self.ada, content="Sounds good")
        ops.complete(self.todo, actor=self.ada)
        self.client.force_login(self.ada)
        html = thread(self.client.get(self.todo.get_absolute_url()))
        self.assertEqual(len(tags(html, cls="wb-thread-entry")), 1)
        self.assertEqual(len(tags(html, cls="wb-timeline-line")), 1)

    def test_without_comments_the_surface_is_empty(self):
        """And hidden by the stylesheet; a live update adds to it"""
        self.client.force_login(self.ada)
        html = thread(self.client.get(self.message.get_absolute_url()))
        self.assertEqual(len(tags(html, cls="wb-thread")), 1)
        self.assertEqual(tags(html, cls="wb-thread-entry"), [])
