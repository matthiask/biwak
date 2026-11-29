"""Check-ins move to another project like lists and messages, with their
occurrences and answers (decided 2026-11-29 by the user,
specs/merging-projects.md)"""

from biwak.accounts.models import APIToken
from biwak.activity.models import Action, Event, Subscription
from biwak.activity.operations import subscribe
from biwak.checkins.models import Occurrence
from biwak.checkins.support import CheckinTestCase, on_the_checkins_day
from biwak.items import operations as items_ops, visibility
from biwak.items.models import Item
from biwak.test_utils import MODAL, assert_modal_redirect, person, project


@on_the_checkins_day
class MovingTest(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.answer = self.ada_answers()
        self.dora = person("Dora", client=True, organization="Example Shop Ltd")
        # Limited: Bob, asked, isn't in it
        self.intranet = project("Intranet", members=[self.ada], all_access=False)

    def ada_answers(self):
        from biwak.checkins import operations as ops

        return ops.answer(self.item, user=self.ada, content="Fine")

    def test_with_occurrences_and_answers(self):
        items_ops.move_to_project(self.item, project=self.intranet, actor=self.ada)
        self.item.refresh_from_db()
        self.assertEqual(self.item.project, self.intranet)
        self.answer.refresh_from_db()
        self.assertEqual(self.answer.project, self.intranet)
        self.assertEqual(
            list(Occurrence.objects.filter(question=self.item.question)),
            [self.answer.answer.occurrence],
        )
        # Its events came along, the moved one named both projects
        self.assertFalse(
            Event.objects.filter(item=self.answer, project=self.project).exists()
        )
        moved = Event.objects.get(item=self.item, action=Action.MOVED)
        self.assertEqual(moved.data["from_project_id"], self.project.pk)
        self.assertEqual(visibility.check(), [])

    def test_people_asked_like_assignees(self):
        """Staff asked who wouldn't see it there are added as members, like
        assignees of open to-dos; they stay asked and subscribed"""
        self.assertEqual(
            [list(p) for p in items_ops.move_people(self.item, self.intranet)],
            [[self.bob], []],
        )
        items_ops.move_to_project(self.item, project=self.intranet, actor=self.ada)
        self.assertTrue(self.intranet.is_member(self.bob))
        self.assertEqual(set(self.item.question.people.all()), {self.ada, self.bob})
        self.assertTrue(
            Subscription.objects.filter(item=self.item, user=self.bob).exists()
        )

    def test_clients_asked_who_wont_see_it(self):
        """Cleo, asked on a visible question, isn't in the other project:
        unsubscribed, still listed among the people asked, not asked"""
        from biwak.checkins import operations as ops

        items_ops.set_visibility(self.item, visible=True, actor=self.ada)
        ops.update_question(
            self.item, actor=self.ada, people=[self.ada, self.bob, self.cleo]
        )
        subscribe(self.cleo, self.item)
        shop = project("Shop", members=[self.ada, self.bob, self.dora])
        self.assertEqual(
            [list(p) for p in items_ops.move_people(self.item, shop)],
            [[], [self.cleo]],
        )
        # Not "unassigned" (decided 2026-11-29 by the user, verification
        # round 9)
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/items/{self.item.pk}/move-to-project/",
            {"project": shop.pk},
            headers=MODAL,
        )
        self.assertContains(
            response,
            "Cleo Example won&#x27;t see it in Shop: they won&#x27;t be asked and"
            " they&#x27;ll be unsubscribed.",
        )
        items_ops.move_to_project(self.item, project=shop, actor=self.ada)
        self.assertFalse(
            Subscription.objects.filter(item=self.item, user=self.cleo).exists()
        )
        self.assertIn(self.cleo, self.item.question.people.all())
        self.item.refresh_from_db()
        self.assertNotIn(self.cleo.pk, ops.asked_ids(self.item.question))

    def test_the_menu_and_the_modal(self):
        self.client.force_login(self.ada)
        url = f"/items/{self.item.pk}/move-to-project/"
        response = self.client.get(self.item.get_absolute_url())
        self.assertContains(response, url)
        response = self.client.post(
            url,
            {
                "project": self.intranet.pk,
                "confirmed": f"{self.intranet.pk}:"
                + items_ops.move_key(self.item, self.intranet),
            },
            headers=MODAL,
        )
        assert_modal_redirect(self, response, self.item.get_absolute_url())
        self.assertEqual(Item.objects.get(pk=self.item.pk).project, self.intranet)

    def test_not_for_clients(self):
        self.client.force_login(self.cleo)
        items_ops.set_visibility(self.item, visible=True, actor=self.ada)
        url = f"/items/{self.item.pk}/move-to-project/"
        self.assertNotContains(self.client.get(self.item.get_absolute_url()), url)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_the_api(self):
        _token, secret = APIToken.create_for(
            user=self.ada, title="Test", access="write"
        )
        headers = {"authorization": f"Bearer {secret}"}
        response = self.client.post(
            f"/api/v1/items/{self.item.pk}/move/",
            {"project_id": self.intranet.pk},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Bob Example will be added to Intranet.", response.json()["detail"]
        )
        response = self.client.post(
            f"/api/v1/items/{self.item.pk}/move/",
            {
                "project_id": self.intranet.pk,
                "confirm": response.json()["send"][0]["value"],
            },
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Item.objects.get(pk=self.item.pk).project, self.intranet)


@on_the_checkins_day
class MovedMeanwhileTest(CheckinTestCase):
    """The request read the question before it moved to Intranet (found
    2026-11-29, verification round 9)"""

    def setUp(self):
        super().setUp()
        self.intranet = project("Intranet", members=[self.ada, self.bob])

    def move(self):
        stale = Item.objects.get(pk=self.item.pk)
        items_ops.move_to_project(
            Item.objects.get(pk=self.item.pk), project=self.intranet, actor=self.ada
        )
        return stale

    def test_an_answer_is_created_where_the_question_is(self):
        """Cleo, a client of Website only, saw Bob's answer to Intranet's
        question: it was created in Website. Refused now (decided
        2026-11-29 by the user, verification round 10)"""
        from biwak.checkins import operations as ops

        items_ops.set_visibility(self.item, visible=True, actor=self.ada)
        self.run_at("2027-03-22 09:00")
        stale = self.move()
        with self.assertRaises(items_ops.MovedAway):
            ops.answer(stale, user=self.bob, content="Fine")
        self.assertFalse(Item.objects.filter(parent=self.item).exists())
        self.assertEqual(visibility.check(), [])

    def test_a_mail_reply_with_an_attachment(self):
        """The reply's attachment goes with the answer, into Intranet (the
        token's question read again: the mail's reply reads it fresh)"""
        from biwak.files.models import Attachment
        from biwak.inbound import receive
        from biwak.inbound.models import InboundMessage, ReplyToken

        self.run_at("2027-03-22 09:00")
        occurrence = Occurrence.objects.get(question=self.item.question)
        token = ReplyToken.objects.create(
            user=self.bob, item=self.item, occurrence=occurrence
        )
        self.move()
        token.item = Item.objects.get(pk=self.item.pk)

        class Mail:
            name = "notes.txt"
            content = b"Notes"

        message = InboundMessage(token=token)
        receive._post_content(message, token, "Fine", [Mail()], [])
        answer = message.answer
        answer.refresh_from_db()
        self.assertEqual(answer.project, self.intranet)
        attachment = Attachment.objects.get(name="notes.txt")
        self.assertEqual((attachment.item, attachment.project), (answer, self.intranet))

    def test_a_mail_reply_racing_the_move(self):
        """The token's question read before it moved: the answer follows it
        into Intranet, where Bob sees it (decided 2026-11-29 by the user,
        after verification round 10; refused "no access" before)"""
        from biwak.inbound import receive
        from biwak.inbound.models import InboundMessage, InboundStatus, ReplyToken

        self.run_at("2027-03-22 09:00")
        occurrence = Occurrence.objects.get(question=self.item.question)
        token = ReplyToken.objects.create(
            user=self.bob, item=self.item, occurrence=occurrence
        )
        token.item = self.move()
        message = InboundMessage(token=token)
        status = receive._post_content(message, token, "Fine", [], [])
        self.assertEqual(status, InboundStatus.POSTED)
        message.answer.refresh_from_db()
        self.assertEqual(message.answer.project, self.intranet)

    def test_people_asked_checked_against_where_it_is(self):
        """Editing "People asked" with the question read before it moved:
        Cleo, a client of Website only, can't see it in Intranet"""
        from biwak.checkins import operations as ops

        items_ops.set_visibility(self.item, visible=True, actor=self.ada)
        stale = self.move()
        with self.assertRaises(ValueError):
            ops.update_question(
                stale, actor=self.ada, people=[self.ada, self.bob, self.cleo]
            )
        self.assertNotIn(self.cleo, self.item.question.people.all())


@on_the_checkins_day
class LeftAndMovedTest(CheckinTestCase):
    """People asked who don't see the check-in anymore aren't counted as
    assignees: moving or merging it adds them nowhere (decided 2026-11-29
    by the user, verification round 9: Bob, who left Pitch, became a
    member of Intranet); they stay listed, not asked"""

    def setUp(self):
        super().setUp()
        from biwak.checkins import operations as ops
        from biwak.checkins.support import MONDAY_9, at
        from biwak.projects import operations as project_ops

        self.pitch = project("Pitch", members=[self.ada, self.bob], all_access=False)
        self.asked = ops.create_question(
            project=self.pitch,
            title="Status?",
            creator=self.ada,
            people=[self.ada, self.bob],
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        project_ops.remove_member(self.pitch, self.bob, actor=self.ada)
        self.intranet = project("Intranet", members=[self.ada], all_access=False)

    def check(self):
        self.assertFalse(self.intranet.is_member(self.bob))
        self.assertIn(self.bob, self.asked.question.people.all())

    def test_moved(self):
        self.assertEqual(
            [list(p) for p in items_ops.move_people(self.asked, self.intranet)],
            [[], []],
        )
        items_ops.move_to_project(self.asked, project=self.intranet, actor=self.ada)
        self.check()

    def test_merged(self):
        from biwak.projects import operations as project_ops

        plan = project_ops.merge_plan(self.pitch, self.intranet)
        self.assertEqual((plan.added, plan.dropped), ([], []))
        project_ops.merge_project(
            self.pitch, into=self.intranet, actor=self.ada, key=plan.key()
        )
        self.check()

    def test_now_external(self):
        """Bob, own staff asked on Shop's all-access check-in without being
        a member, moved to an external agency: he doesn't see it anymore"""
        from biwak.accounts.models import User
        from biwak.checkins import operations as ops
        from biwak.checkins.support import MONDAY_9, at
        from biwak.organizations import operations as org_ops
        from biwak.test_utils import organization

        shop = project("Shop", members=[self.ada])
        asked = ops.create_question(
            project=shop,
            title="Status?",
            creator=self.ada,
            people=[self.ada, self.bob],
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        agency = organization("Example Agency", kind="external")
        User.objects.filter(pk=self.ada.pk).update(is_admin=True)
        self.ada.refresh_from_db()
        org_ops.set_organization(self.bob, agency, actor=self.ada)
        items_ops.move_to_project(asked, project=self.intranet, actor=self.ada)
        self.assertFalse(self.intranet.is_member(self.bob))

    def test_deactivated_ones_still_count(self):
        """Deactivated, Bob would see it: added as an inactive member, as
        assignees (handover)"""
        from biwak.accounts.models import User

        User.objects.filter(pk=self.bob.pk).update(is_active=False)
        items_ops.move_to_project(self.item, project=self.intranet, actor=self.ada)
        self.assertTrue(self.intranet.is_member(self.bob))
