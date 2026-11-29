import datetime as dt

from django.core import mail

from biwak.checkins import operations as ops
from biwak.checkins.models import Occurrence
from biwak.checkins.support import CheckinTestCase, at
from biwak.items import operations as items_ops


class AddOccurrenceTest(CheckinTestCase):
    """The past occurrences the importer adds (specs/import-basecamp.md)"""

    def test_adds_one_without_asking_anybody(self):
        day = dt.date(2027, 1, 4)
        occurrence = ops.add_occurrence(
            self.item, date=day, asked_at=at("2027-01-04 09:00"), people=[self.ada]
        )
        self.assertEqual(occurrence.date, day)
        self.assertEqual(list(occurrence.asked.all()), [self.ada])
        self.assertEqual(mail.outbox, [])

    def test_again_for_the_date_is_the_same_occurrence(self):
        args = {"date": dt.date(2027, 1, 4), "asked_at": at("2027-01-04 09:00")}
        first = ops.add_occurrence(self.item, **args)
        self.assertEqual(ops.add_occurrence(self.item, **args), first)
        self.assertEqual(Occurrence.objects.count(), 1)

    def test_answers_are_created_for_anybody(self):
        # The importer answers for people who aren't asked (anymore)
        occurrence = ops.add_occurrence(
            self.item, date=dt.date(2027, 1, 4), asked_at=at("2027-01-04 09:00")
        )
        answer = ops.create_answer(self.item, self.cleo, "Hello", occurrence)
        self.assertEqual(answer.answer.author, self.cleo)

    def test_never_due(self):
        """Not even after "Resume" with its imported answer trashed (decided
        2026-11-29 by the user, verification round 6: Basecamp's last
        occurrence, from months ago, was due then)"""
        item = self.question("Weekly", visible=True, people=[self.ada, self.cleo])
        ops.pause(item, actor=self.ada)  # as the importer leaves it
        occurrence = ops.add_occurrence(
            item, date=dt.date(2027, 1, 4), asked_at=at("2027-01-04 09:00")
        )
        occurrence.asked.add(self.cleo)
        self.assertTrue(occurrence.imported)
        answer = ops.create_answer(item, self.cleo, "Fine", occurrence)
        items_ops.trash(answer, actor=self.ada)
        ops.resume(item, actor=self.ada, now=at("2027-03-19 12:00"))
        self.assertEqual(ops.due(self.cleo), [])
        # Asked by Biwak, the next one is
        self.run_at("2027-03-22 09:00")
        self.assertEqual([o.question.item for o in ops.due(self.cleo)], [item])
