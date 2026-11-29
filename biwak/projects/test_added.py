"""People added to a project by somebody else are told by mail
(specs/notifications.md, "Added to a project"; found 2026-11-29,
verification round 9: nobody was told)"""

import datetime as dt
import zoneinfo

import time_machine
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from biwak.accounts.models import MailDelivery
from biwak.items import operations as ops
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind, OutgoingMail
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class AddedTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada], all_access=False)

    def told(self):
        return [(m.to, m.subject) for m in mail.outbox]

    def test_an_existing_account_invited(self):
        """activation.md: people who already have an account are added and
        told, no invitation"""
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people(
                [self.website],
                [{"email": self.bob.email, "full_name": "Bob Example"}],
                actor=self.ada,
            )
        self.assertEqual(
            self.told(), [([self.bob.email], "[Website] Ada Example added you")]
        )
        (message,) = mail.outbox
        self.assertEqual(
            message.from_email, '"Ada Example (Biwak)" <biwak@example.org>'
        )
        self.assertIn("Ada Example added you to the project “Website”.", message.body)
        self.assertIn(
            f"https://biwak.example.org{self.website.get_absolute_url()}",
            message.body,
        )
        self.assertEqual(OutgoingMail.objects.get().kind, Kind.NOTIFICATION)

    def test_one_mail_for_one_round(self):
        shop = project("Shop", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people(
                [self.website, shop],
                [{"email": self.bob.email, "full_name": "Bob Example"}],
                actor=self.ada,
            )
        (message,) = mail.outbox
        self.assertEqual(message.subject, "[Biwak] Ada Example added you")
        self.assertIn("Ada Example added you to these projects:", message.body)
        self.assertIn(
            f"- Shop: https://biwak.example.org/projects/{shop.pk}/", message.body
        )

    def test_somebody_new_gets_the_invitation_only(self):
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people(
                [self.website],
                [{"email": "dora@example.net", "full_name": "Dora Example"}],
                actor=self.ada,
            )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("invited you", mail.outbox[0].subject)

    def test_add_someone(self):
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("member_add", args=[self.website.pk]),
                {"user": self.cleo.pk, "notify": "tagged"},
            )
        self.assertEqual(
            self.told(), [([self.cleo.email], "[Website] Ada Example added you")]
        )

    def test_in_their_language(self):
        self.cleo.language = "de"
        self.cleo.save()
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.add_member(self.website, self.cleo, actor=self.ada)
        self.assertEqual(
            self.told(),
            [([self.cleo.email], "[Website] Ada Example hat dich hinzugefügt")],
        )

    def test_staff_added_by_assigning(self):
        # All staff see an all-access project's internal items
        shop = project("Shop", members=[self.ada])
        todolist = ops.create_list(project=shop, title="Launch", creator=self.ada)
        todo = ops.create_todo(todolist=todolist, title="Tent", creator=self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            ops.assign(todo, [self.bob], actor=self.ada)
        self.assertTrue(shop.is_member(self.bob))
        self.assertIn(([self.bob.email], "[Shop] Ada Example added you"), self.told())

    def test_not_oneself_nor_who_gets_no_mails(self):
        open_project = project("Open", members=[self.ada])
        self.bob.mail_delivery = MailDelivery.NONE
        self.bob.save()
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.add_member(open_project, self.cleo, actor=self.cleo)
            project_ops.add_member(self.website, self.bob, actor=self.ada)
        self.assertEqual(mail.outbox, [])

    def test_waits_for_their_working_time(self):
        self.bob.quiet_hours = True
        self.bob.working_days = [0, 1, 2, 3, 4]
        self.bob.working_from = dt.time(8)
        self.bob.working_until = dt.time(18)
        self.bob.save()
        # A Friday evening
        evening = dt.datetime(2026, 12, 4, 19, 0, tzinfo=ZURICH)
        with (
            time_machine.travel(evening, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            project_ops.add_member(self.website, self.bob, actor=self.ada)
        self.assertEqual(mail.outbox, [])
        monday = dt.datetime(2026, 12, 7, 8, 0, tzinfo=ZURICH)
        self.assertEqual(OutgoingMail.objects.get().next_attempt_at, monday)
        self.assertEqual(outbox.retry(now=monday - dt.timedelta(minutes=1)), {})
        self.assertEqual(outbox.retry(now=monday), {outbox.SENT: 1})
        self.assertEqual(
            self.told(), [([self.bob.email], "[Website] Ada Example added you")]
        )
