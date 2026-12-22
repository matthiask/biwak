"""Ticking a box of, or editing, what the person doesn't see anymore under
the operation's locks (found 2026-12-22, verification round 39): ``Gone``,
before any conflict tells who is editing it or changed it last
(specs/access.md, "Decided under the locks")"""

import datetime as dt

from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from biwak.activity.models import Action, Event
from biwak.checkins import operations as checkin_ops
from biwak.checkins.models import Occurrence
from biwak.files import operations as file_ops
from biwak.items import editing, operations as ops
from biwak.items.models import Item
from biwak.items.test_checked_under_locks import APIMixin, meanwhile
from biwak.richtext import checklists
from biwak.test_utils import person, project


TEXT = "- [ ] Tent"
VERSION = checklists.text_hash(TEXT)


def fresh(item):
    return Item.objects.get(pk=item.pk)


class Fixture(APIMixin):
    """Cleo's item of every kind with a checklist, visible to her"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.list, title="Pack", creator=self.cleo, notes=TEXT
        )
        self.message = ops.create_message(
            project=self.project,
            title="Hello",
            content=TEXT,
            creator=self.cleo,
            visible=True,
        )
        self.file = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="plan.txt"),
            creator=self.cleo,
            visible=True,
        )
        file_ops.update_upload(self.file, actor=self.cleo, description=TEXT)
        self.question = checkin_ops.create_question(
            project=self.project,
            title="What did you pack?",
            creator=self.ada,
            rule="FREQ=DAILY",
            starts_on=timezone.localdate(),
            time_of_day=dt.time(9),
            visible=True,
        )
        self.occurrence = Occurrence.objects.create(
            question=self.question.question,
            date=timezone.localdate(),
            asked_at=timezone.now(),
        )
        self.answer = checkin_ops.answer(
            self.question, user=self.cleo, content=TEXT, occurrence=self.occurrence
        )
        # Each with what has its switch
        self.switches = [
            (self.todo, self.list),
            (self.message, self.message),
            (self.file, self.file),
            (self.answer, self.question),
        ]

    def hide(self, item):
        ops.set_visibility(fresh(item), visible=False, actor=self.ada)

    def edits(self, item):
        return Event.objects.filter(item=item, action=Action.EDITED).count()


class TickAnswerGoneTest(Fixture, TestCase):
    """The tick went through, with an ``edited`` event"""

    def assertUnchanged(self):
        self.answer.answer.refresh_from_db()
        self.assertEqual(self.answer.answer.content, TEXT)
        self.assertEqual(self.edits(self.answer), 0)

    def test_hidden_through_the_api(self):
        with meanwhile(ops, "tick", lambda: self.hide(self.question)):
            response = self.api(
                "post",
                f"items/{self.answer.pk}/tick/",
                {"index": 0, "version": VERSION},
                self.cleo,
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertUnchanged()

    def test_trashed_on_the_page(self):
        """With its question"""
        self.client.force_login(self.ada)
        with meanwhile(
            ops, "tick", lambda: ops.trash(fresh(self.question), actor=self.ada)
        ):
            response = self.client.post(
                f"/items/{self.answer.pk}/tick/", {"index": 0, "version": VERSION}
            )
        # The page reloads with the message
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn("isn’t here anymore", response.json()["message"])
        self.assertUnchanged()

    def test_update_answer(self):
        """The operation itself, before its conflict"""
        stale = self.answer.answer
        self.hide(self.question)
        for base in [None, "old"]:
            with self.subTest(base=base), self.assertRaises(ops.Gone):
                checkin_ops.update_answer(stale, "x", actor=self.cleo, base=base)
        self.assertUnchanged()


class ConflictsTellNothingTest(Fixture, TestCase):
    """A client heard of an internal edit: who and when"""

    def test_changed_meanwhile(self):
        for item, switch in self.switches:
            with self.subTest(kind=item.kind):
                stale = fresh(item)
                self.hide(switch)
                with self.assertRaises(ops.Gone):
                    ops.tick(stale, actor=self.cleo, index=0, version="old")

    def test_being_edited(self):
        for item, switch in self.switches:
            with self.subTest(kind=item.kind):
                stale = fresh(item)
                self.hide(switch)
                editing.start(item, self.ada)
                with self.assertRaises(ops.Gone):
                    ops.tick(stale, actor=self.cleo, index=0, version=VERSION)

    def test_answered_elsewhere(self):
        """The form opened without an answer"""
        with (
            meanwhile(checkin_ops, "_lock_question", lambda: self.hide(self.question)),
            self.assertRaises(checkin_ops.NotAllowed),
        ):
            checkin_ops.answer(
                fresh(self.question),
                user=self.cleo,
                content="x",
                occurrence=self.occurrence,
                base=checkin_ops.NO_ANSWER,
            )
