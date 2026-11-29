"""Answering a question trashed after the request checked it (found
2026-11-29, after verification round 6): refused under the question's
lock on every entry point, nothing active inside the trashed question
(specs/checkins.md)"""

from contextlib import contextmanager
from unittest.mock import patch

from django.core import mail
from django.test import TransactionTestCase

from biwak import test_cli
from biwak.accounts.models import APIToken
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, Occurrence
from biwak.checkins.support import MONDAY_9, CheckinTestCase, at, on_the_checkins_day
from biwak.files.models import Attachment
from biwak.inbound.models import InboundStatus
from biwak.inbound.support import replying
from biwak.inbound.support_mails import ReceiveMixin, sample
from biwak.items import operations as item_ops
from biwak.items.models import Item, Status
from biwak.test_utils import person


GONE = "This isn’t here anymore: it was trashed, or you can’t see it anymore."


@contextmanager
def trashed_after_the_check(item, actor):
    """``answer()`` checked who may answer, then the question is trashed
    (while it picks the occurrence)"""
    real = ops._occurrence

    def picking(*args, **kwargs):
        item_ops.trash(Item.objects.get(pk=item.pk), actor=actor)
        return real(*args, **kwargs)

    with patch.object(ops, "_occurrence", picking):
        yield


class TrashedMeanwhileTest(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.occurrence = Occurrence.objects.get()
        self.sent()

    def assertNoActiveAnswer(self):
        self.assertFalse(
            Item.objects.filter(parent=self.item).exclude(status=Status.TRASHED)
        )

    def test_the_operation(self):
        with (
            trashed_after_the_check(self.item, self.bob),
            self.assertRaisesMessage(item_ops.Gone, GONE),
        ):
            ops.answer(self.item, user=self.ada, content="Fine")
        self.assertNoActiveAnswer()

    def test_changing_an_answer(self):
        ops.answer(self.item, user=self.ada, content="Fine")
        with (
            trashed_after_the_check(self.item, self.bob),
            self.assertRaises(item_ops.Gone),
        ):
            ops.answer(self.item, user=self.ada, content="Busy")
        self.assertEqual(Answer.objects.get().content, "Fine")

    def test_the_page(self):
        self.client.force_login(self.ada)
        with trashed_after_the_check(self.item, self.bob):
            response = self.client.post(
                f"/questions/{self.item.pk}/answer/", {"content": "Fine"}
            )
        # The text kept in the form
        self.assertContains(response, "This isn’t here anymore")
        self.assertContains(response, "Fine")
        self.assertNoActiveAnswer()

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        with trashed_after_the_check(self.item, self.bob):
            response = self.client.post(
                f"/api/v1/checkins/{self.item.pk}/answer/",
                {"content": "Fine"},
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], GONE)
        self.assertNoActiveAnswer()


@replying
class TrashedMeanwhileByMailTest(ReceiveMixin, CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        address = next(
            m for m in self.sent() if m.to == [self.ada.email]
        ).extra_headers["Reply-To"]
        self.token = address.removeprefix("r-").split("@")[0]

    def test_a_reply(self):
        """Refused like a reply to a question trashed before: the answer
        saying why, nothing posted, its attachments neither"""
        with (
            trashed_after_the_check(self.item, self.bob),
            self.captureOnCommitCallbacks(execute=True),
        ):
            message = self.receive(sample("apple_mail_en.eml", self.token))
        self.assertEqual(message.status, InboundStatus.NO_ACCESS)
        self.assertIsNone(message.answer)
        self.assertFalse(
            Item.objects.filter(parent=self.item).exclude(status=Status.TRASHED)
        )
        self.assertFalse(Attachment.objects.exists())
        self.assertEqual(
            [m.subject for m in mail.outbox], ["Your reply couldn't be posted"]
        )


@on_the_checkins_day
class TrashedMeanwhileCLITest(test_cli.CLITest):
    def test_answering(self):
        bob = person("Bob")
        item = ops.create_question(
            project=self.project,
            title="How are you?",
            creator=self.ada,
            people=[self.ada, bob],
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        ops.ask_due(now=at("2027-03-22 09:00"))
        with trashed_after_the_check(item, bob):
            result = self.biwak("checkins", "answer", item.pk, "Fine")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("This isn’t here anymore", result.output)
        self.assertFalse(Answer.objects.exists())


class RestoredWhileTheQuestionIsTrashedTest(TransactionTestCase):
    def test_restoring_an_answer_at_the_same_moment(self):
        """``restore()`` read the question's status without waiting for its
        trashing: the answer came back active inside the trashed question
        (found 2026-11-29, verification round 7)"""
        from biwak.items.test_lock_order import Race
        from biwak.test_utils import check_in_answers, project

        ada = person("Ada")
        answer = check_in_answers(project(members=[ada]), [ada])[0]
        item_ops.trash(answer, actor=ada)
        question = Item.objects.get(pk=answer.parent_id)
        race = Race(
            lambda: item_ops.trash(Item.objects.get(pk=question.pk), actor=ada),
            lambda: item_ops.restore(Item.objects.get(pk=answer.pk), actor=ada),
            pause="biwak.items.operations.record",
        )
        self.assertNotIn("first", race.errors)
        self.assertEqual(str(race.errors.get("second")), "Restore what it's in first.")
        self.assertEqual(Item.objects.get(pk=answer.pk).status, Status.TRASHED)
