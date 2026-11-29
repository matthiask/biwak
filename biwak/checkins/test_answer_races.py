"""Answering decides under its locks (found 2026-11-29, verification round
8, specs/checkins.md): access, the person's answer in the trash or not,
and asking decide on rows read again once ``answer()`` and ``ask_due()``
hold their locks"""

from unittest.mock import patch

from django.core import mail
from django.test import TransactionTestCase, override_settings

from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, Occurrence
from biwak.checkins.support import MONDAY_9, CheckinTestCase, at
from biwak.inbound.models import InboundStatus
from biwak.inbound.support import replying
from biwak.inbound.support_mails import ReceiveMixin, sample
from biwak.items import operations as item_ops
from biwak.items.models import Item, Status
from biwak.items.test_lock_order import Race
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


class AccessLostMeanwhileTest(CheckinTestCase):
    """``can_answer()`` is checked before the locks; under the question's
    lock (which the switch takes) access is checked again"""

    def changed_after_the_check(self, change):
        real = ops._occurrence

        def changed(*args, **kwargs):
            # After answer()'s can_answer(), before its locks
            change()
            return real(*args, **kwargs)

        return patch.object(ops, "_occurrence", changed)

    def test_made_internal(self):
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-22 09:00")
        made_internal = self.changed_after_the_check(
            lambda: item_ops.set_visibility(
                Item.objects.get(pk=visible.pk), visible=False, actor=self.ada
            )
        )
        with made_internal, self.assertRaises(ops.NotAllowed):
            ops.answer(Item.objects.get(pk=visible.pk), user=self.cleo, content="Hi")
        self.assertFalse(Answer.objects.filter(author=self.cleo).exists())

    def test_removed_from_the_project(self):
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-22 09:00")
        removed = self.changed_after_the_check(
            lambda: project_ops.remove_member(self.project, self.cleo, actor=self.ada)
        )
        with removed, self.assertRaises(ops.NotAllowed):
            ops.answer(Item.objects.get(pk=visible.pk), user=self.cleo, content="Hi")
        self.assertFalse(Answer.objects.filter(author=self.cleo).exists())


class TrashedOrRestoredMeanwhileTest(CheckinTestCase):
    """Trashing and restoring an answer take its row's lock; ``answer()``
    reads the answer's status again under it: trashed meanwhile, staff's
    comes back by answering (a client answers anew), restored meanwhile,
    it's changed"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")

    def test_trashed_after_it_was_found(self):
        ops.answer(self.item, user=self.ada, content="Fine")
        real = ops.active_answer

        def trashed_meanwhile(occurrence, user):
            found = real(occurrence, user)
            if found is not None:
                item_ops.trash(Item.objects.get(pk=found.item_id), actor=self.bob)
            return found

        with patch.object(ops, "active_answer", trashed_meanwhile):
            result = ops.answer(self.item, user=self.ada, content="Busy")
        result.refresh_from_db()
        self.assertEqual(Answer.objects.get(item=result).content, "Busy")
        self.assertEqual(result.status, Status.ACTIVE)

    def test_a_clients_trashed_after_it_was_found(self):
        visible = self.question("Shared", visible=True, people=[self.cleo])
        self.run_at("2027-03-29 09:00")
        first = ops.answer(visible, user=self.cleo, content="Fine")
        real = ops.active_answer

        def trashed_meanwhile(occurrence, user):
            found = real(occurrence, user)
            if found is not None:
                item_ops.trash(Item.objects.get(pk=found.item_id), actor=self.ada)
            return found

        with patch.object(ops, "active_answer", trashed_meanwhile):
            result = ops.answer(visible, user=self.cleo, content="Busy")
        self.assertNotEqual(result, first)
        self.assertEqual(Answer.objects.get(item=result).content, "Busy")
        first.refresh_from_db()
        self.assertEqual((first.status, first.answer.content), (Status.TRASHED, "Fine"))

    def test_the_chosen_one_trashed(self):
        """Trashed after ``answer()`` read it again under the occurrence's
        lock (which trashing doesn't take): the API's ``answer_id`` names
        one on purpose, refused"""
        first = ops.answer(self.item, user=self.ada, content="Fine")
        real = ops.chosen_answer
        calls = []

        def trashed_meanwhile(item, user, answer):
            found = real(item, user, answer)
            calls.append(found)
            if found is not None and len(calls) == 2:
                item_ops.trash(Item.objects.get(pk=found.item_id), actor=self.bob)
            return found

        with (
            patch.object(ops, "chosen_answer", trashed_meanwhile),
            self.assertRaises(ValueError),
        ):
            ops.answer(self.item, user=self.ada, content="Busy", answer=first)
        self.assertEqual(Answer.objects.get(item=first).content, "Fine")

    def restored_by_answering(self, call):
        """``restorable_answer()``'s ``call`` (``answer()``'s; the page's
        own comes first) finds it, and it's restored meanwhile"""
        real = ops.restorable_answer
        calls = []

        def restored_meanwhile(occurrence, user):
            found = real(occurrence, user)
            calls.append(found)
            if found is not None and len(calls) == call:
                item_ops.restore(Item.objects.get(pk=found.pk), actor=self.bob)
            return found

        return patch.object(ops, "restorable_answer", restored_meanwhile)

    def test_restored_meanwhile_the_page(self):
        first = ops.answer(self.item, user=self.ada, content="Fine")
        item_ops.trash(first, actor=self.ada)
        self.client.force_login(self.ada)
        with self.restored_by_answering(2):
            response = self.client.post(
                f"/questions/{self.item.pk}/answer/", {"content": "Busy"}
            )
        self.assertRedirects(response, first.get_absolute_url())
        first.refresh_from_db()
        self.assertEqual((first.status, first.answer.content), (Status.ACTIVE, "Busy"))

    def test_restored_meanwhile_the_operation(self):
        first = ops.answer(self.item, user=self.ada, content="Fine")
        item_ops.trash(first, actor=self.ada)
        with self.restored_by_answering(1):
            result = ops.answer(self.item, user=self.ada, content="Busy")
        self.assertEqual(result, first)
        self.assertEqual(Answer.objects.get(item=first).content, "Busy")

    def test_the_chosen_one_trashed_on_the_page(self):
        """The form's chosen answer trashed after the page read it: the
        form's error, the text kept, no 500"""
        first = ops.answer(self.item, user=self.ada, content="Fine")
        real = ops.chosen_answer
        calls = []

        def trashed_meanwhile(item, user, answer):
            found = real(item, user, answer)
            calls.append(found)
            # The page's call, then answer()'s first
            if found is not None and len(calls) == 2:
                item_ops.trash(Item.objects.get(pk=found.item_id), actor=self.bob)
            return found

        self.client.force_login(self.ada)
        with patch.object(ops, "chosen_answer", trashed_meanwhile):
            response = self.client.post(
                f"/questions/{self.item.pk}/answer/",
                {"content": "Busy", "answer": first.pk},
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Busy")


@replying
class ReplyRestoringShowsMeanwhileTest(ReceiveMixin, CheckinTestCase):
    """A reply by mail checks ``RestoringShows`` before posting; the answer
    trashed after that check, ``answer()`` raises it: refused the same
    way, not an error"""

    def test_trashed_after_the_check(self):
        visible = self.question("Shared", visible=True, people=[self.ada])
        self.run_at("2027-03-22 09:00")
        reply_to = self.sent(self.ada)[-1].extra_headers["Reply-To"]
        token = reply_to.removeprefix("r-").split("@")[0]
        answer = ops.answer(visible, user=self.ada, content="Fine")
        item_ops.set_visibility(visible, visible=False, actor=self.ada)
        item_ops.add_comment(answer, author=self.bob, content="Internal remark")
        self.sent()
        real = ops.restorable_answer
        calls = []

        def trashed_after_the_check(occurrence, user):
            found = real(occurrence, user)
            calls.append(found)
            if len(calls) == 1:
                # Trashed while internal, the question shown again since
                item_ops.trash(Item.objects.get(pk=answer.pk), actor=self.ada)
                item_ops.set_visibility(
                    Item.objects.get(pk=visible.pk), visible=True, actor=self.ada
                )
            return found

        with patch.object(ops, "restorable_answer", trashed_after_the_check):
            message = self.receive(sample("gmail_de.eml", token))
        self.assertEqual(message.status, InboundStatus.RESTORING_SHOWS)
        self.assertEqual(Item.objects.get(pk=answer.pk).status, Status.TRASHED)
        (rejection,) = self.sent()
        self.assertIn("answer in the app", rejection.body)


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class UnderOtherLocksTest(TransactionTestCase):
    """Races with another transaction holding its locks (``Race``)"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.item = ops.create_question(
            project=self.project, title="How are you?", creator=self.ada,
            people=[self.ada, self.cleo], visible=True,
            now=at("2027-03-19 12:00"), **MONDAY_9,
        )  # fmt: skip

    def fresh(self, obj):
        return type(obj).objects.get(pk=obj.pk)

    def test_answering_while_the_client_is_removed(self):
        """Removing holds the project's row (its event) until it commits;
        ``answer()`` takes it last and checks access again then"""
        ops.ask_due(now=at("2027-03-22 09:00"))
        race = Race(
            lambda: project_ops.remove_member(
                self.fresh(self.project), self.fresh(self.cleo), actor=self.ada
            ),
            lambda: ops.answer(
                self.fresh(self.item), user=self.fresh(self.cleo), content="Hi"
            ),
        )
        self.assertNotIn("first", race.errors)
        self.assertIsInstance(race.errors.get("second"), ops.NotAllowed)
        self.assertFalse(Answer.objects.exists())

    def test_asking_while_the_question_is_trashed(self):
        race = Race(
            lambda: item_ops.trash(self.fresh(self.item), actor=self.ada),
            lambda: ops.ask_due(now=at("2027-03-22 09:00")),
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(Occurrence.objects.exists())

    def test_asking_while_the_project_is_archived(self):
        race = Race(
            lambda: project_ops.archive_project(
                self.fresh(self.project), actor=self.ada
            ),
            lambda: ops.ask_due(now=at("2027-03-22 09:00")),
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(Occurrence.objects.exists())
        self.assertEqual(mail.outbox, [])
