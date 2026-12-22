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
from biwak.items import editing, operations as ops, stale as stale_todos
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


class StaffEditTrashedMeanwhileTest(Fixture, TestCase):
    """Saved in the trash, with an ``edited`` event"""

    def trash(self, item):
        return lambda: ops.trash(fresh(item), actor=self.ada)

    def assertUnchanged(self, item, edits=0):
        self.assertEqual(fresh(item).title, item.title)
        self.assertEqual(self.edits(item), edits)

    def test_a_to_do_on_the_page(self):
        self.client.force_login(self.ada)
        with meanwhile(ops, "update_todo_and_carrier", self.trash(self.todo)):
            response = self.client.post(
                f"/todos/{self.todo.pk}/edit/",
                {"form": "todo", "title": "Changed", "notes": ""},
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertUnchanged(self.todo)

    def test_several_to_dos(self):
        """ "Due date…" and "Assign…" """
        for change in [
            lambda item: ops.date_todos(
                [item], actor=self.ada, dates=ops.Dates.KEEP, due_on=dt.date(2027, 1, 8)
            ),
            lambda item: ops.assign_todos([item], [self.ada], actor=self.ada),
        ]:
            stale = Item.objects.select_related("todo").get(pk=self.todo.pk)
            self.trash(self.todo)()
            with self.subTest(), self.assertRaises(ops.Gone):
                change(stale)
            ops.restore(fresh(self.todo), actor=self.ada)
        self.assertUnchanged(self.todo)
        self.assertFalse(self.todo.todo.assignees.exists())

    def test_a_folder(self):
        folder = ops.create_folder(
            project=self.project, title="Plans", creator=self.ada
        )
        stale = fresh(folder)
        self.trash(folder)()
        for changes in [{"title": "Changed"}, {"color": "heather"}]:
            with self.subTest(changes=changes), self.assertRaises(ops.Gone):
                file_ops.update_folder(stale, actor=self.ada, **changes)
        self.assertUnchanged(folder)
        self.assertEqual(fresh(folder).folder.color, "")

    def test_a_check_in_question(self):
        stale = fresh(self.question)
        self.trash(self.question)()
        for changes in [{"title": "Changed"}, {"people": [self.ada]}]:
            with self.subTest(changes=changes), self.assertRaises(ops.Gone):
                checkin_ops.update_question(stale, actor=self.ada, **changes)
        self.assertUnchanged(self.question)
        self.assertFalse(self.question.question.people.exists())


class PinTrashedMeanwhileTest(Fixture, TestCase):
    def test_pinning_and_unpinning(self):
        for change, action in [
            (file_ops.pin_message, Action.PINNED),
            (file_ops.unpin_message, Action.UNPINNED),
        ]:
            with self.subTest(action=action):
                stale = fresh(self.message)
                ops.trash(fresh(self.message), actor=self.ada)
                with self.assertRaises(ops.Gone):
                    change(stale, actor=self.ada)
                self.assertFalse(
                    Event.objects.filter(item=self.message, action=action).exists()
                )
                ops.restore(fresh(self.message), actor=self.ada)
                # Pinned for the second round
                file_ops.pin_message(fresh(self.message), actor=self.ada)


class ClientTrashHiddenMeanwhileTest(Fixture, TestCase):
    """Decided 2026-12-22 by the user, verification round 39"""

    def test_on_the_page(self):
        self.client.force_login(self.cleo)
        with meanwhile(ops, "trash", lambda: self.hide(self.list)):
            response = self.client.post(f"/items/{self.todo.pk}/trash/")
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.todo).status, "active")

    def test_through_the_api(self):
        with meanwhile(ops, "trash", lambda: self.hide(self.message)):
            response = self.api("delete", f"items/{self.message.pk}/", {}, self.cleo)
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(fresh(self.message).status, "active")

    def test_staff_go_ahead(self):
        stale = fresh(self.todo)
        self.hide(self.list)
        ops.trash(stale, actor=self.ada)
        self.assertEqual(fresh(self.todo).status, "trashed")

    def test_trashed_already(self):
        """Nothing happens, as before"""
        stale = fresh(self.todo)
        ops.trash(fresh(self.todo), actor=self.ada)
        ops.trash(stale, actor=self.cleo)
        self.assertEqual(
            Event.objects.filter(item=self.todo, action=Action.TRASHED).count(), 1
        )


class OtherActionsTrashedMeanwhileTest(Fixture, TestCase):
    """What else staff do to something trashed meanwhile is refused, not
    done in the trash with an event (decided 2026-12-22 by the user,
    verification round 39); completing a to-do isn't (specs/todos.md,
    "Ending")"""

    def refused(self, item, act, *, actions):
        stale = fresh(item)
        ops.trash(fresh(item), actor=self.ada)
        with self.assertRaises(ops.Gone):
            act(stale)
        self.assertFalse(Event.objects.filter(item=item, action__in=actions).exists())

    def test_pausing_a_question(self):
        self.refused(
            self.question,
            lambda item: checkin_ops.pause(item, actor=self.ada),
            actions=[Action.PAUSED],
        )

    def test_resuming_a_question(self):
        checkin_ops.pause(fresh(self.question), actor=self.ada)
        self.refused(
            self.question,
            lambda item: checkin_ops.resume(item, actor=self.ada),
            actions=[Action.RESUMED],
        )

    def test_a_folders_order(self):
        folder = ops.create_folder(
            project=self.project, title="Plans", creator=self.ada
        )
        self.refused(
            folder,
            lambda item: file_ops.set_ordering(item, "newest", actor=self.ada),
            actions=[],
        )
        self.assertNotEqual(fresh(folder).folder.ordering, "newest")

    def test_keeping_a_to_do_open(self):
        self.refused(
            self.todo,
            lambda item: stale_todos.keep(item, actor=self.ada),
            actions=[Action.KEPT],
        )

    def test_marking_a_to_do_obsolete(self):
        self.refused(
            self.todo,
            lambda item: ops.mark_obsolete(item, actor=self.ada),
            actions=[Action.MARKED_OBSOLETE],
        )

    def test_reopening_a_to_do(self):
        ops.complete(fresh(self.todo), actor=self.ada)
        self.refused(
            self.todo,
            lambda item: ops.reopen(item, actor=self.ada),
            actions=[Action.REOPENED],
        )

    def test_reopening_through_the_api(self):
        ops.complete(fresh(self.todo), actor=self.ada)
        with meanwhile(
            ops, "reopen", lambda: ops.trash(fresh(self.todo), actor=self.ada)
        ):
            response = self.api("post", f"todos/{self.todo.pk}/reopen/", None, self.ada)
        self.assertEqual(response.status_code, 410)
