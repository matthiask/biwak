"""A person's two active answers to one occurrence (staff restored the
older one next to the newer): each has its own "Edit" (page, API, CLI),
and their answers page pages by date (decided 2026-11-29 by the user,
verification round 5)"""

import re

from biwak.accounts.models import APIToken
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer
from biwak.checkins.support import MONDAY_9, CheckinTestCase, at
from biwak.items import operations as items_ops
from biwak.items.models import Item
from biwak.test_cli import CLITest
from biwak.test_utils import person


def content(answer):
    return Answer.objects.get(item=answer).content


class TwoActiveAnswersTest(CheckinTestCase):
    """Cleo answered, her answer went to the trash, she answered anew,
    staff restored the old one next to it: both show"""

    def setUp(self):
        super().setUp()
        self.item = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-22 09:00")
        self.old = ops.answer(self.item, user=self.cleo, content="Old text")
        items_ops.trash(self.old, actor=self.cleo)
        self.new = ops.answer(self.item, user=self.cleo, content="New text")
        items_ops.restore(Item.objects.get(pk=self.old.pk), actor=self.ada)

    def test_editing_the_older_answer(self):
        ops.answer(self.item, user=self.cleo, content="Older, edited", answer=self.old)
        self.assertEqual(content(self.old), "Older, edited")
        self.assertEqual(content(self.new), "New text")
        # Answering anew still changes the newer
        ops.answer(self.item, user=self.cleo, content="Newer, edited")
        self.assertEqual(content(self.old), "Older, edited")
        self.assertEqual(content(self.new), "Newer, edited")

    def test_only_own_active_answers(self):
        ada = ops.answer(self.item, user=self.ada, content="Ada's")
        for answer in [ada, self.item]:
            with self.assertRaises(ValueError):
                ops.answer(self.item, user=self.cleo, content="No", answer=answer)
        items_ops.trash(Item.objects.get(pk=self.old.pk), actor=self.cleo)
        with self.assertRaises(ValueError):
            ops.answer(self.item, user=self.cleo, content="No", answer=self.old)
        self.assertEqual(content(ada), "Ada's")
        self.assertEqual(content(self.old), "Old text")

    def test_the_older_answers_edit_link_edits_the_older_answer(self):
        self.client.force_login(self.cleo)
        page = self.client.get(f"/questions/{self.item.pk}/").content.decode()
        old_card = page[page.index(f'id="answer-{self.old.pk}"') :]
        edit_url = re.search(r'data-edit-url="([^"]+)"', old_card).group(1)
        edit_url = edit_url.replace("&amp;", "&")
        region = re.search(r'data-edit-region="([^"]+)"', old_card).group(1)
        self.assertEqual(region, f"answer-{self.old.pk}-text")
        form = self.client.get(edit_url)
        self.assertContains(form, f'id="answer-{self.old.pk}-text"')
        self.assertContains(form, "Old text")
        self.assertNotContains(form, "New text")
        response = self.client.post(edit_url, {"content": "Older, edited"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(content(self.old), "Older, edited")
        self.assertEqual(content(self.new), "New text")

    def test_the_form_of_somebody_elses_answer(self):
        ada = ops.answer(self.item, user=self.ada, content="Ada's")
        self.client.force_login(self.cleo)
        url = f"/questions/{self.item.pk}/answer/?answer={ada.pk}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"content": "No"}).status_code, 404)
        self.assertEqual(content(ada), "Ada's")

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="write")
        url = f"/api/v1/checkins/{self.item.pk}/answer/"
        headers = {"authorization": f"Bearer {secret}"}
        response = self.client.post(
            url,
            {"content": "Older, edited", "answer_id": self.old.pk},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], self.old.pk)
        self.assertEqual(content(self.old), "Older, edited")
        self.assertEqual(content(self.new), "New text")
        ada = ops.answer(self.item, user=self.ada, content="Ada's")
        response = self.client.post(
            url,
            {"content": "No", "answer_id": ada.pk},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(content(ada), "Ada's")

    def test_api_another_occurrence(self):
        """``occurrence_id`` and ``answer_id`` naming different occurrences:
        a 400, not the occurrence silently ignored (decided 2026-11-29 by
        the user, verification round 7)"""
        self.run_at("2027-03-29 09:00")
        latest = ops.latest_occurrence(self.item)
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="write")
        response = self.client.post(
            f"/api/v1/checkins/{self.item.pk}/answer/",
            {"content": "No", "answer_id": self.old.pk, "occurrence_id": latest.pk},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(
            (response.status_code, response.json()["detail"]),
            (400, "The answer belongs to another occurrence."),
        )
        self.assertEqual(content(self.old), "Old text")
        self.assertFalse(Answer.objects.filter(occurrence=latest).exists())


class PlainFormTest(CheckinTestCase):
    """The plain answer form (no ``?answer=``) saves the answer it showed,
    also when another one became active meanwhile (found 2026-11-29,
    verification round 6: it edited the newest, and the stale edit check
    then blamed the person)"""

    def setUp(self):
        super().setUp()
        self.item = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-03-22 09:00")
        # Cleo's old answer trashed, a new one, the old one restored by
        # staff, the new one trashed by staff: the old one is her active one
        self.old = ops.answer(self.item, user=self.cleo, content="Old text")
        items_ops.trash(self.old, actor=self.cleo)
        self.new = ops.answer(self.item, user=self.cleo, content="New text")
        items_ops.restore(Item.objects.get(pk=self.old.pk), actor=self.ada)
        items_ops.trash(Item.objects.get(pk=self.new.pk), actor=self.ada)

    def test_the_plain_form_saves_the_answer_it_showed(self):
        self.client.force_login(self.cleo)
        url = f"/questions/{self.item.pk}/answer/"
        form = self.client.get(url)
        self.assertContains(form, "Old text")
        self.assertContains(form, f'name="answer" value="{self.old.pk}"')
        base = re.search(r'name="base" value="([^"]+)"', form.content.decode())[1]
        # Meanwhile staff bring the newer one back next to it
        items_ops.restore(Item.objects.get(pk=self.new.pk), actor=self.ada)
        response = self.client.post(
            url, {"content": "Old, edited", "base": base, "answer": self.old.pk}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(content(self.old), "Old, edited")
        self.assertEqual(content(self.new), "New text")

    def test_no_answer_yet(self):
        self.client.force_login(self.ada)
        form = self.client.get(f"/questions/{self.item.pk}/answer/")
        self.assertNotContains(form, 'name="answer"')


class TwoActiveAnswersCLITest(CLITest):
    def test_answer_option(self):
        bob = person("Bob")
        self.project.memberships.create(user=bob)
        item = ops.create_question(
            project=self.project,
            title="How are you?",
            creator=bob,
            people=[self.ada],
            now=at("2027-03-19 12:00"),
            **MONDAY_9,
        )
        ops.run(now=at("2027-03-22 09:00"))
        occurrence = ops.latest_occurrence(item)
        # Two active answers (as a client gets them; staff answering again
        # restores theirs)
        old = ops.create_answer(item, self.ada, "Old text", occurrence)
        new = ops.create_answer(item, self.ada, "New text", occurrence)
        result = self.biwak(
            "checkins", "answer", item.pk, "Older, edited", "--answer", old.pk
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(content(old), "Older, edited")
        self.assertEqual(content(new), "New text")


class PersonPageTest(CheckinTestCase):
    """A person's answers over time, five dates per page: Cleo answered
    five Mondays; on the first her old answer was restored next to her
    new one"""

    def test_every_answer_shows_on_some_page(self):
        item = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        for day in ["03-22", "03-29", "04-05", "04-12", "04-19"]:
            self.run_at(f"2027-{day} 09:00")
        occurrences = list(item.question.occurrences.order_by("date"))
        old = ops.answer(
            item, user=self.cleo, content="First old", occurrence=occurrences[0]
        )
        items_ops.trash(old, actor=self.cleo)
        ops.answer(item, user=self.cleo, content="First new", occurrence=occurrences[0])
        items_ops.restore(Item.objects.get(pk=old.pk), actor=self.ada)
        for index, occurrence in enumerate(occurrences[1:], start=2):
            ops.answer(
                item, user=self.cleo, content=f"Answer {index}", occurrence=occurrence
            )
        self.client.force_login(self.ada)
        url = f"/questions/{item.pk}/people/{self.cleo.pk}/"
        response = self.client.get(url)
        # Five dates, six answers, on one page
        for text in ["First new", "First old", "Answer 2", "Answer 5"]:
            self.assertContains(response, text)
        self.assertNotContains(response, "?before=")
        # The sixth date goes to the next page
        self.run_at("2027-04-26 09:00")
        ops.answer(item, user=self.cleo, content="Answer 6")
        response = self.client.get(url)
        self.assertContains(response, "Answer 6")
        self.assertNotContains(response, "First old")
        self.assertContains(response, "?before=2027-03-29")
        response = self.client.get(f"{url}?before=2027-03-29")
        self.assertContains(response, "First new")
        self.assertContains(response, "First old")
        self.assertNotContains(response, "Answer 2")
