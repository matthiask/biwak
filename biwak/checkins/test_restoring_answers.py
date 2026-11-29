"""Answering again restores the answer from the trash; when that shows
clients what they didn't see, it asks like the trash page (decided
2026-11-28 by the user, verification round 3, specs/access.md): the
page's form, the API's ``show_to_clients``, the CLI's
``--show-to-clients``; a reply by mail is refused"""

from biwak.accounts.models import APIToken
from biwak.checkins import operations as ops
from biwak.checkins.models import Occurrence
from biwak.checkins.support import MONDAY_9, CheckinTestCase, at
from biwak.inbound.models import InboundStatus
from biwak.inbound.support import replying
from biwak.inbound.support_mails import ReceiveMixin, sample
from biwak.items import operations as items_ops
from biwak.items.models import Item, Status
from biwak.test_cli import CLITest
from biwak.test_utils import person


ASKS = "Makes 1 item and 1 comment visible to 1 client."


class RestoringAnswersTest(CheckinTestCase):
    """Ada's answer got an internal remark and went to the trash, the
    question was shown to clients since"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.answer = ops.answer(self.item, user=self.ada, content="Fine")
        items_ops.add_comment(self.answer, author=self.bob, content="Internal remark")
        items_ops.trash(self.answer, actor=self.ada)
        items_ops.set_visibility(self.item, visible=True, actor=self.ada)
        self.url = f"/questions/{self.item.pk}/answer/"

    def status(self):
        return Item.objects.get(pk=self.answer.pk).status

    def test_answering_asks(self):
        with self.assertRaises(ops.RestoringShows):
            ops.answer(self.item, user=self.ada, content="Better")
        self.assertEqual(self.status(), Status.TRASHED)
        ops.answer(self.item, user=self.ada, content="Better", show_to_clients=True)
        self.assertEqual(self.status(), Status.ACTIVE)

    def test_nothing_new_goes_on(self):
        """Trashed while clients saw it: as before"""
        # As it is now: shown with the question (an instance from before
        # is refused, ``refuse_shown()``)
        items_ops.restore(Item.objects.get(pk=self.answer.pk), actor=self.ada)
        items_ops.trash(Item.objects.get(pk=self.answer.pk), actor=self.ada)
        ops.answer(self.item, user=self.ada, content="Better")
        self.assertEqual(self.status(), Status.ACTIVE)

    def test_the_page_asks(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.url)
        self.assertContains(response, ASKS)
        self.assertContains(response, 'name="show_to_clients"')
        # A post without saying so asks (a page from before)
        response = self.client.post(self.url, {"content": "Better"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ASKS)
        self.assertEqual(self.status(), Status.TRASHED)
        response = self.client.post(
            self.url, {"content": "Better", "show_to_clients": "1"}
        )
        self.assertRedirects(
            response, self.answer.get_absolute_url(), fetch_redirect_response=False
        )
        self.assertEqual(self.status(), Status.ACTIVE)

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")

        def post(data):
            return self.client.post(
                f"/api/v1/checkins/{self.item.pk}/answer/",
                data,
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

        response = post({"content": "Better"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(ASKS, response.json()["detail"])
        self.assertEqual(
            [s["field"] for s in response.json()["send"]], ["show_to_clients"]
        )
        self.assertEqual(self.status(), Status.TRASHED)
        response = post({"content": "Better", "show_to_clients": True})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.status(), Status.ACTIVE)


@replying
class RestoringAnswersByMailTest(ReceiveMixin, CheckinTestCase):
    """The mail asked while the question was visible; hidden, Ada's answer
    got an internal remark and went to the trash, shown again since"""

    def test_refused(self):
        visible = self.question("Shared", visible=True, people=[self.ada])
        self.run_at("2027-03-22 09:00")
        reply_to = self.sent(self.ada)[-1].extra_headers["Reply-To"]
        token = reply_to.removeprefix("r-").split("@")[0]
        answer = ops.answer(visible, user=self.ada, content="Fine")
        items_ops.set_visibility(visible, visible=False, actor=self.ada)
        items_ops.add_comment(answer, author=self.bob, content="Internal remark")
        items_ops.trash(answer, actor=self.ada)
        items_ops.set_visibility(visible, visible=True, actor=self.ada)
        self.sent()
        message = self.receive(sample("gmail_de.eml", token))
        self.assertEqual(message.status, InboundStatus.RESTORING_SHOWS)
        self.assertEqual(Item.objects.get(pk=answer.pk).status, Status.TRASHED)
        self.assertEqual(Occurrence.objects.filter(question__item=visible).count(), 1)
        (rejection,) = self.sent()
        self.assertIn("answer in the app", rejection.body)


class RestoringAnswersCLITest(CLITest):
    def test_show_to_clients(self):
        bob = person("Bob")
        for user in [bob, person("Cleo", client=True)]:
            self.project.memberships.create(user=user)
        item = ops.create_question(
            project=self.project,
            title="How are you?",
            creator=self.ada,
            people=[self.ada],
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        ops.run(now=at("2027-03-22 09:00"))
        answer = ops.answer(item, user=self.ada, content="Fine")
        items_ops.add_comment(answer, author=bob, content="Internal remark")
        items_ops.trash(answer, actor=self.ada)
        items_ops.set_visibility(item, visible=True, actor=self.ada)
        result = self.biwak("checkins", "answer", item.pk, "Better")
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn(ASKS, result.output)
        self.assertIn("--show-to-clients", result.output)
        self.assertEqual(Item.objects.get(pk=answer.pk).status, Status.TRASHED)
        result = self.biwak(
            "checkins", "answer", item.pk, "Better", "--show-to-clients"
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(Item.objects.get(pk=answer.pk).status, Status.ACTIVE)


class ClientsAnswerAnewTest(CheckinTestCase):
    """Cleo's answer got an internal remark while the question was internal
    and went to the trash; the question was shown to clients again since.
    A client answers anew, told nothing about the old answer (decided
    2026-11-29 by the user, verification round 4): restoring is staff
    only."""

    def setUp(self):
        super().setUp()
        self.item = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-22 09:00")
        self.old = ops.answer(self.item, user=self.cleo, content="Fine")
        items_ops.set_visibility(self.item, visible=False, actor=self.ada)
        items_ops.add_comment(self.old, author=self.bob, content="Internal remark")
        items_ops.trash(self.old, actor=self.cleo)
        items_ops.set_visibility(self.item, visible=True, actor=self.ada)
        self.url = f"/questions/{self.item.pk}/answer/"

    def answers(self):
        return list(
            Item.objects
            .filter(answer__author=self.cleo)
            .order_by("pk")
            .values_list("status", "answer__content")
        )

    def test_answering_anew(self):
        new = ops.answer(self.item, user=self.cleo, content="Better")
        self.assertNotEqual(new.pk, self.old.pk)
        self.assertEqual(
            self.answers(),
            [(Status.TRASHED, "Fine"), (Status.ACTIVE, "Better")],
        )
        # Answering again changes the new one
        self.assertEqual(
            ops.answer(self.item, user=self.cleo, content="Best").pk, new.pk
        )
        self.assertEqual(
            self.answers(), [(Status.TRASHED, "Fine"), (Status.ACTIVE, "Best")]
        )

    def test_the_page_says_nothing(self):
        self.client.force_login(self.cleo)
        response = self.client.get(self.url)
        self.assertNotContains(response, "Answering restores")
        self.assertNotContains(response, ASKS)
        self.assertNotContains(response, 'name="show_to_clients"')
        response = self.client.post(
            self.url, {"content": "Better", "show_to_clients": "1"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.answers(),
            [(Status.TRASHED, "Fine"), (Status.ACTIVE, "Better")],
        )
        response = self.client.get(response.url, follow=True)
        self.assertNotContains(response, "Internal remark")

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="write")
        response = self.client.post(
            f"/api/v1/checkins/{self.item.pk}/answer/",
            {"content": "Better", "show_to_clients": True},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotEqual(response.json()["id"], self.old.pk)
        self.assertEqual(
            self.answers(),
            [(Status.TRASHED, "Fine"), (Status.ACTIVE, "Better")],
        )

    def test_staff_restore_it_next_to_the_new_one(self):
        """Restoring it next to the newer one is a staff decision"""
        ops.answer(self.item, user=self.cleo, content="Better")
        items_ops.restore(Item.objects.get(pk=self.old.pk), actor=self.ada)
        self.assertEqual(
            self.answers(), [(Status.ACTIVE, "Fine"), (Status.ACTIVE, "Better")]
        )
        # Answering again changes the newest
        ops.answer(self.item, user=self.cleo, content="Best")
        self.assertEqual(
            self.answers(), [(Status.ACTIVE, "Fine"), (Status.ACTIVE, "Best")]
        )

    def test_staff_answering_restores_only_without_a_newer_one(self):
        """Staff's answer in the trash comes back by answering (round 3),
        not when there's an active one"""
        ops.answer(self.item, user=self.ada, content="Ada's")
        trashed = ops.answer(self.item, user=self.ada, content="Ada's")
        items_ops.trash(trashed, actor=self.ada)
        self.assertEqual(
            ops.answer(self.item, user=self.ada, content="Again").pk, trashed.pk
        )
        self.assertEqual(Item.objects.get(pk=trashed.pk).status, Status.ACTIVE)


@replying
class ClientsAnswerAnewByMailTest(ReceiveMixin, CheckinTestCase):
    def test_answers_anew(self):
        visible = self.question("Shared", visible=True, people=[self.cleo])
        self.run_at("2027-03-22 09:00")
        reply_to = self.sent(self.cleo)[-1].extra_headers["Reply-To"]
        token = reply_to.removeprefix("r-").split("@")[0]
        old = ops.answer(visible, user=self.cleo, content="Fine")
        items_ops.set_visibility(visible, visible=False, actor=self.ada)
        items_ops.add_comment(old, author=self.bob, content="Internal remark")
        items_ops.trash(old, actor=self.cleo)
        items_ops.set_visibility(visible, visible=True, actor=self.ada)
        self.sent()
        message = self.receive(
            sample(
                "gmail_de.eml",
                token,
                replace=[("ada@example.org", self.cleo.email)],
            )
        )
        self.assertEqual(message.status, InboundStatus.POSTED)
        self.assertEqual(Item.objects.get(pk=old.pk).status, Status.TRASHED)
        self.assertEqual(
            Item.objects.filter(answer__author=self.cleo, status=Status.ACTIVE).count(),
            1,
        )
