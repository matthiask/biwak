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


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class HeldAddedTest(TestCase):
    """A held "added you" mail is checked when it goes, like a retry, and
    isn't sent to somebody no longer in the project (found 2026-12-03,
    verification round 14; decided 2026-12-03 by the user)"""

    def setUp(self):
        self.ada = person("Ada")
        self.dora = person("Dora")
        self.dora.quiet_hours = True
        self.dora.working_days = [0, 1, 2, 3, 4]
        self.dora.working_from = dt.time(8)
        self.dora.working_until = dt.time(18)
        self.dora.save()
        self.garden = project("Garden", members=[self.ada], all_access=False)
        self.monday = dt.datetime(2026, 12, 7, 8, 0, tzinfo=ZURICH)

    def add(self, *projects):
        evening = dt.datetime(2026, 12, 4, 19, 0, tzinfo=ZURICH)
        with (
            time_machine.travel(evening, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            for p in projects:
                project_ops.add_member(p, self.dora, actor=self.ada)
        self.assertEqual(mail.outbox, [])

    def test_switched_to_no_mails(self):
        self.add(self.garden)
        self.dora.mail_delivery = MailDelivery.NONE
        self.dora.save()
        self.assertEqual(outbox.retry(now=self.monday), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_deactivated(self):
        self.add(self.garden)
        self.dora.is_active = False
        self.dora.save()
        self.assertEqual(outbox.retry(now=self.monday), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_address_undeliverable(self):
        self.add(self.garden)
        self.dora.mail_undeliverable_at = self.monday
        self.dora.save()
        self.assertEqual(outbox.retry(now=self.monday), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_removed_from_the_project(self):
        self.add(self.garden)
        project_ops.remove_member(self.garden, self.dora, actor=self.ada)
        self.assertEqual(outbox.retry(now=self.monday), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])
        self.assertEqual(
            OutgoingMail.objects.get().last_error,
            "Not sent: the recipient isn't in the project any more.",
        )

    def test_still_in_the_project(self):
        self.add(self.garden)
        self.assertEqual(outbox.retry(now=self.monday), {outbox.SENT: 1})
        self.assertEqual(len(mail.outbox), 1)

    def test_removed_from_one_of_the_projects(self):
        """Goes as built, naming both (decided 2026-12-17 by the user,
        review of the notification code: no narrowing)"""
        orchard = project("Orchard", members=[self.ada], all_access=False)
        evening = dt.datetime(2026, 12, 4, 19, 0, tzinfo=ZURICH)
        with (
            time_machine.travel(evening, tick=False),
            self.captureOnCommitCallbacks(execute=True),
        ):
            project_ops.invite_people(
                [self.garden, orchard],
                [{"email": self.dora.email, "full_name": "Dora Example"}],
                actor=self.ada,
                message="Welcome aboard!",
            )
        project_ops.remove_member(orchard, self.dora, actor=self.ada)
        self.assertEqual(outbox.retry(now=self.monday), {outbox.SENT: 1})
        (message,) = mail.outbox
        self.assertIn("Orchard", message.body)

    def test_removed_and_added_again(self):
        """Two mails (decided 2026-12-17 by the user, review of the
        notification code: no replacing)"""
        self.add(self.garden)
        project_ops.remove_member(self.garden, self.dora, actor=self.ada)
        self.add(self.garden)
        self.assertEqual(outbox.retry(now=self.monday), {outbox.SENT: 2})

    def test_another_person_or_project(self):
        orchard = project("Orchard", members=[self.ada], all_access=False)
        self.add(self.garden)
        self.add(orchard)
        self.assertEqual(outbox.retry(now=self.monday), {outbox.SENT: 2})

    def test_away_meanwhile(self):
        """Goes at the working time it waited for (decided 2026-12-17 by
        the user, review of the notification code: not held again)"""
        self.add(self.garden)
        self.dora.away_until = dt.date(2026, 12, 9)
        self.dora.save()
        self.assertEqual(outbox.retry(now=self.monday), {outbox.SENT: 1})

    def test_address_changed_and_removed(self):
        """Checked though its person's address changed meanwhile (found
        2026-12-04, verification round 15)"""
        self.add(self.garden)
        self.dora.email = "dora.new@example.com"
        self.dora.save()
        project_ops.remove_member(self.garden, self.dora, actor=self.ada)
        self.assertEqual(outbox.retry(now=self.monday), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_address_changed(self):
        """Sent to the address now"""
        self.add(self.garden)
        self.dora.email = "dora.new@example.com"
        self.dora.save()
        self.assertEqual(outbox.retry(now=self.monday), {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [["dora.new@example.com"]])

    def test_deleted(self):
        self.add(self.garden)
        self.dora.delete()
        self.assertEqual(outbox.retry(now=self.monday), {outbox.DROPPED: 1})
        self.assertEqual(
            OutgoingMail.objects.get().last_error,
            "Not sent: the recipient was deleted.",
        )
