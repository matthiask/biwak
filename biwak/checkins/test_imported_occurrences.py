"""Occurrences brought from Basecamp (``Occurrence.imported``) aren't
missing anybody and aren't the default to answer: no summary ever goes
out for them (decided 2026-11-29 by the user, verification round 6)"""

import datetime as dt

from biwak.accounts.models import APIToken
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, Occurrence
from biwak.checkins.support import CheckinTestCase, at
from biwak.items import operations as items_ops
from biwak.test_cli import CLITest
from biwak.test_utils import person


class ImportedOccurrencesTest(CheckinTestCase):
    """The question was asked in Biwak on 22 March; Basecamp's last time,
    imported, is newer (the import ran later) and the only one at first"""

    def setUp(self):
        super().setUp()
        self.imported = ops.add_occurrence(
            self.item,
            date=dt.date(2027, 3, 29),
            asked_at=at("2027-03-29 09:00"),
            people=[self.ada, self.bob],
        )
        _token, self.secret = APIToken.create_for(
            user=self.ada, title="T", access="write"
        )

    def api(self, method, path, data=None):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {self.secret}"},
        )

    def test_nobody_missing(self):
        trashed = ops.create_answer(self.item, self.bob, "Old", self.imported)
        items_ops.trash(trashed, actor=self.bob)
        self.assertEqual(ops.missing(self.imported), [])
        self.client.force_login(self.ada)
        page = self.client.get(f"/questions/{self.item.pk}/")
        self.assertNotContains(page, "answered yet")
        occurrences = self.api("get", f"checkins/{self.item.pk}/occurrences/").json()
        self.assertEqual([o["missing"] for o in occurrences["results"]], [None])

    def test_not_the_default_to_answer(self):
        with self.assertRaises(ValueError):
            ops.answer(self.item, user=self.ada, content="Fine")
        self.client.force_login(self.ada)
        page = self.client.get(f"/questions/{self.item.pk}/")
        self.assertNotContains(
            page, f'/answer/?occurrence={self.imported.pk}">Answer</a>'
        )
        self.assertEqual(
            self.client.get(f"/questions/{self.item.pk}/answer/").status_code, 404
        )
        response = self.api(
            "post", f"checkins/{self.item.pk}/answer/", {"content": "Fine"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(
            self.api("get", f"checkins/{self.item.pk}/").json()["latest_occurrence_id"]
        )
        # Chosen, it's answered
        answer = ops.answer(
            self.item, user=self.ada, content="Late", occurrence=self.imported
        )
        self.assertEqual(Answer.objects.get(item=answer).occurrence, self.imported)

    def test_asked_in_biwak(self):
        self.run_at("2027-03-22 09:00")
        asked = ops.latest_occurrence(self.item)
        self.assertNotEqual(asked, self.imported)
        answer = ops.answer(self.item, user=self.ada, content="Fine")
        self.assertEqual(Answer.objects.get(item=answer).occurrence, asked)
        self.assertEqual(
            self.api("get", f"checkins/{self.item.pk}/").json()["latest_occurrence_id"],
            asked.pk,
        )
        self.assertEqual(ops.missing(asked), [self.bob])

    def test_a_newer_imported_one_doesnt_hide_biwaks(self):
        """Biwak's latest stays due and shows who hasn't answered (found
        2026-11-29, verification round 7: the imported one, newer, hid it
        from "due" and from "Hasn't answered yet")"""
        self.run_at("2027-03-22 09:00")
        asked = ops.latest_occurrence(self.item)
        self.assertEqual([o.pk for o in ops.due(self.ada)], [asked.pk])
        self.assertEqual(
            [o["occurrence_id"] for o in self.api("get", "me/checkins/due/").json()],
            [asked.pk],
        )
        self.client.force_login(self.ada)
        page = self.client.get(f"/questions/{self.item.pk}/")
        self.assertContains(page, "answered yet", count=1)
        occurrences = self.api("get", f"checkins/{self.item.pk}/occurrences/").json()
        self.assertEqual(
            [
                (o["id"], o["missing"] and [p["name"] for p in o["missing"]])
                for o in occurrences["results"]
            ],
            [(self.imported.pk, None), (asked.pk, ["Ada Example", "Bob Example"])],
        )


class ImportedOccurrenceCLITest(CLITest):
    def test_answer_without_occurrence(self):
        bob = person("Bob")
        self.project.memberships.create(user=bob)
        item = ops.create_question(
            project=self.project,
            title="How are you?",
            creator=bob,
            people=[self.ada],
            now=at("2027-03-19 12:00"),
            rule="FREQ=WEEKLY;BYDAY=MO",
            starts_on=dt.date(2027, 3, 15),
            time_of_day=dt.time(9, 0),
        )
        ops.add_occurrence(
            item, date=dt.date(2027, 3, 22), asked_at=at("2027-03-22 09:00")
        )
        result = self.biwak("checkins", "answer", item.pk, "Fine")
        self.assertNotEqual(result.exit_code, 0, result.output)
        self.assertIn("hasn't been asked yet", result.output)
        self.assertFalse(Answer.objects.exists())

    def test_show_includes_biwaks_latest(self):
        """``--limit 1`` showed only the imported round, newer than
        Biwak's latest, without who hasn't answered (found 2026-11-29,
        verification round 7)"""
        item = ops.create_question(
            project=self.project,
            title="How are you?",
            creator=self.ada,
            people=[self.ada],
            now=at("2027-03-19 12:00"),
            rule="FREQ=WEEKLY;BYDAY=MO",
            starts_on=dt.date(2027, 3, 15),
            time_of_day=dt.time(9, 0),
        )
        asked = Occurrence.objects.create(
            question=item.question,
            date=dt.date(2027, 3, 22),
            asked_at=at("2027-03-22 09:00"),
        )
        asked.asked.add(self.ada)
        imported = ops.add_occurrence(
            item, date=dt.date(2027, 3, 29), asked_at=at("2027-03-29 09:00")
        )
        result = self.biwak("checkins", "show", item.pk)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(f"(#{imported.pk})", result.output)
        self.assertIn(f"(#{asked.pk})", result.output)
        self.assertIn("Hasn't answered yet: Ada", result.output)
