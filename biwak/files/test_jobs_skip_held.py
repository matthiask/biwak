"""``send_mails``' jobs skip a project somebody else holds (an import, a
merge, a long change) instead of waiting for it: the next run gets it
(decided 2026-11-29 by the user, verification round 10: they waited, and
every minute's run queued behind)"""

import datetime as dt
import time

from django.core.files.base import ContentFile
from django.test import TransactionTestCase
from django.utils import timezone

from biwak.checkins import operations as checkin_ops
from biwak.checkins.models import HeldSummary, Occurrence
from biwak.checkins.support import at
from biwak.files import attachments, operations
from biwak.files.test_attachments import PNG
from biwak.items import operations as ops
from biwak.items.models import Doc, Item
from biwak.items.test_lock_order import Race
from biwak.projects import locks
from biwak.test_utils import check_in_answers, person, project


class SkipsHeldProjectTest(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.pitch = project("Pitch", members=[self.ada])

    def while_held(self, job):
        """``job()`` while another transaction holds the project's lock:
        how long it took, its result"""
        took = {}

        def second():
            start = time.monotonic()
            took["result"] = job()
            took["seconds"] = time.monotonic() - start

        race = Race(
            lambda: locks.lock_projects(self.pitch),
            second,
            then=lambda: time.sleep(2),
        )
        self.assertEqual(race.errors, {})
        self.assertLess(took["seconds"], 1.0, "it waited for the lock")
        return took["result"]

    def test_tell_unanswered(self):
        doc = ops.create_doc(project=self.pitch, title="Plan", creator=self.ada)
        Doc.objects.filter(item=doc).update(tell_pending=True)
        Item.objects.filter(pk=doc.pk).update(
            updated_at=timezone.now() - dt.timedelta(days=1)
        )
        self.assertEqual(self.while_held(operations.tell_unanswered), 0)
        self.assertTrue(Doc.objects.get(item=doc).tell_pending)
        # The next run
        self.assertEqual(operations.tell_unanswered(), 1)

    def test_summarize_due(self):
        check_in_answers(self.pitch, [self.ada])
        later = at("2027-03-24 09:00")
        self.assertEqual(
            self.while_held(lambda: checkin_ops.summarize_due(now=later)), []
        )
        self.assertEqual(len(checkin_ops.summarize_due(now=later)), 1)

    def test_send_held_summaries(self):
        check_in_answers(self.pitch, [self.ada])
        occurrence = Occurrence.objects.get()
        HeldSummary.objects.create(occurrence=occurrence, user=self.ada)
        later = at("2027-03-24 09:00")
        self.assertEqual(
            self.while_held(lambda: checkin_ops.send_held_summaries(now=later)), 0
        )
        self.assertTrue(HeldSummary.objects.exists())

    def test_mark_unused_docs(self):
        """fairy_tasks' marking of docs' unused files: the next night"""
        doc = ops.create_doc(project=self.pitch, title="Plan", creator=self.ada)
        attachments.upload(
            project=self.pitch,
            file=ContentFile(PNG, name="photo.png"),
            uploaded_by=self.ada,
            item=doc,
        )
        operations.update_doc(doc, actor=self.ada, content="# Plan")
        later = timezone.now() + operations.VERSION_WINDOW + dt.timedelta(minutes=1)
        self.assertEqual(
            self.while_held(lambda: operations.mark_unused_docs(now=later)), 0
        )
        self.assertEqual(operations.mark_unused_docs(now=later), 1)
