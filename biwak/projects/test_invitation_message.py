"""A personal message in the invitation mail (GitHub issue #5,
specs/activation.md, "Personal message"): the operation, the three forms,
the mails, resending, when it's cleared, the API"""

import json

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from biwak.accounts.models import APIToken, User
from biwak.organizations import activation
from biwak.projects import operations as project_ops
from biwak.projects.models import Project
from biwak.test_utils import organization, person, project


MESSAGE = "Hi Dora,\r\n\r\nwe're moving our to-dos here.\r\nSee you there!"
STORED = "Hi Dora,\n\nwe're moving our to-dos here.\nSee you there!"
QUOTED = """Ada Example wrote:

> Hi Dora,
>
> we're moving our to-dos here.
> See you there!

Ada Example invited you to the project “Website” on Biwak."""


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class OperationTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.root = person("Root", is_admin=True)
        self.website = project("Website", members=[self.ada])

    def invite(self, email, *, actor=None, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return project_ops.invite_people(
                [self.website],
                [{"email": email, "full_name": "Dora Example"}],
                actor=actor or self.ada,
                **kwargs,
            )

    def test_quoted_above_the_invitation(self):
        self.invite("dora@example.net", message=MESSAGE)
        dora = User.objects.get(email="dora@example.net")
        self.assertEqual(dora.invitation_message, STORED)
        (message,) = mail.outbox
        self.assertTrue(message.body.startswith(QUOTED), message.body)

    def test_plain_text_as_written(self):
        """No Markdown, nothing escaped in the plain-text mail"""
        self.invite("dora@example.net", message="**Hi** <b>Dora</b> & co")
        self.assertIn("> **Hi** <b>Dora</b> & co\n", mail.outbox[0].body)

    def test_without_a_message_as_before(self):
        self.invite("dora@example.net", message="  \n ")
        self.assertEqual(
            User.objects.get(email="dora@example.net").invitation_message, ""
        )
        self.assertNotIn("wrote:", mail.outbox[0].body)
        self.assertTrue(mail.outbox[0].body.startswith("Ada Example invited you"))

    def test_too_long(self):
        with self.assertRaises(ValueError):
            self.invite("dora@example.net", message="x" * 2001)
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())
        self.invite("dora@example.net", message="x" * 2000)
        self.assertEqual(len(mail.outbox), 1)

    def test_in_the_mail_telling_an_account_it_was_added(self):
        """Decided 2026-11-29: the same quoting, escaped in HTML"""
        self.invite(self.bob.email, message="Welcome <b>Bob</b>,\nsee you!")
        (message,) = mail.outbox
        self.assertEqual(message.subject, "[Website] Ada Example added you")
        self.assertIn(
            "Ada Example wrote:\n\n> Welcome <b>Bob</b>,\n> see you!\n\n"
            "Ada Example added you",
            message.body,
        )
        html = message.alternatives[0].content
        self.assertIn("Welcome &lt;b&gt;Bob&lt;/b&gt;,<br>see you!", html)
        self.assertNotIn("<b>Bob</b>", html)
        # Not stored: it isn't an invitation
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.invitation_message, "")

    def test_the_surrounding_words_in_the_mails_language(self):
        self.bob.language = "de"
        self.bob.save()
        self.invite(self.bob.email, message="Hallo Bob")
        self.assertTrue(
            mail.outbox[0].body.startswith(
                "Ada Example hat geschrieben:\n\n> Hallo Bob\n\n"
            )
        )

    def test_somebody_waiting_to_be_activated(self):
        """Activated and sent the invitation, with the message"""
        finn = person("Finn", client=True, is_active=False)
        self.invite(finn.email, message=MESSAGE)
        finn.refresh_from_db()
        self.assertTrue(finn.is_active)
        self.assertEqual(finn.invitation_message, STORED)
        (message,) = mail.outbox
        self.assertIn("Ada Example wrote:\n\n> Hi Dora,", message.body)

    def test_resend_sends_it_again_with_the_inviters_name(self):
        self.invite("dora@example.net", message=MESSAGE)
        dora = User.objects.get(email="dora@example.net")
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.resend_invitation(dora, actor=self.root)
        (message,) = mail.outbox
        self.assertEqual(message.subject, "Root Example invited you to Website")
        # Ada wrote it
        self.assertIn("Ada Example wrote:\n\n> Hi Dora,", message.body)

    def test_a_new_round_replaces_an_earlier_rounds_message(self):
        """Decided 2026-11-29 by the user, verification round 10: Resend
        sends the latest, named as its author's; a round without a message
        keeps the stored one"""
        self.invite("dora@example.net", message=MESSAGE)
        dora = User.objects.get(email="dora@example.net")
        other = project("Other", members=[self.bob])
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people([other], [{"email": dora.email}], actor=self.bob)
        dora.refresh_from_db()
        self.assertEqual(dora.invitation_message, STORED)
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people(
                [other], [{"email": dora.email}], actor=self.bob, message="Hi again"
            )
        dora.refresh_from_db()
        self.assertEqual(dora.invitation_message, "Hi again")
        self.assertEqual(dora.invited_by, self.bob)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.resend_invitation(dora, actor=self.root)
        (message,) = mail.outbox
        self.assertIn("Bob Example wrote:\n\n> Hi again\n", message.body)
        self.assertNotIn("Hi Dora", message.body)

    def test_cleared_on_signing_in(self):
        self.invite("dora@example.net", message=MESSAGE)
        dora = User.objects.get(email="dora@example.net")
        self.client.force_login(dora)
        dora.refresh_from_db()
        self.assertEqual(dora.invitation_message, "")

    def test_cleared_when_withdrawn_and_deactivated(self):
        self.invite("dora@example.net", message=MESSAGE)
        dora = User.objects.get(email="dora@example.net")
        activation.deactivate([dora], actor=self.ada)
        dora.refresh_from_db()
        self.assertEqual(dora.invitation_message, "")

    def test_cleared_when_activated_again(self):
        dora = person("Dora", client=True, is_active=False)
        dora.invitation_message = "An old one"
        dora.save()
        Project.objects.get(pk=self.website.pk).memberships.create(user=dora)
        with self.captureOnCommitCallbacks(execute=True):
            activation.activate([dora], actor=self.ada, mail=True)
        dora.refresh_from_db()
        self.assertEqual(dora.invitation_message, "")
        self.assertNotIn("An old one", mail.outbox[0].body)

    def test_the_audit_log_records_it(self):
        from biwak.audit.models import LoggedAction

        LoggedAction.objects.all().delete()
        self.invite("dora@example.net", message="Hello")
        row = LoggedAction.objects.get(table_name="accounts_user", action="I")
        self.assertEqual(row.row_data["invitation_message"], "Hello")


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class FormTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.website = project("Website", members=[self.ada])
        self.client.force_login(self.ada)

    def data(self, *emails, message=""):
        data = {
            "projects": [self.website.pk],
            "notify": "tagged",
            "message": message,
            "person-TOTAL_FORMS": str(len(emails)),
            "person-INITIAL_FORMS": "0",
            "person-MIN_NUM_FORMS": "1",
            "person-MAX_NUM_FORMS": "50",
        }
        for index, email in enumerate(emails):
            data[f"person-{index}-email"] = email
            data[f"person-{index}-full_name"] = "Somebody Example"
        return data

    def post(self, url, data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, data)

    def test_the_field_plain_text_after_the_rows(self):
        response = self.client.get(reverse("invite_people"))
        page = response.content.decode()
        self.assertContains(response, "Personal message")
        field = page.split('name="message"')[0].rsplit("<textarea", 1)[1]
        self.assertNotIn("data-toolbar", field)
        self.assertLess(page.index("data-invite-rows"), page.index('name="message"'))

    def test_one_message_for_every_row(self):
        response = self.post(
            reverse("invite_people"),
            self.data("dora@example.net", self.bob.email, message=MESSAGE),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            self.assertIn("Ada Example wrote:\n\n> Hi Dora,", message.body)
        self.assertEqual(
            User.objects.get(email="dora@example.net").invitation_message, STORED
        )

    def test_a_projects_invite(self):
        response = self.post(
            reverse("member_invite", args=[self.website.pk]),
            self.data("dora@example.net", message="Welcome!"),
        )
        self.assertRedirects(
            response, reverse("project_people", args=[self.website.pk])
        )
        self.assertIn("> Welcome!", mail.outbox[0].body)

    def test_too_long(self):
        response = self.post(
            reverse("invite_people"), self.data("dora@example.net", message="x" * 2001)
        )
        self.assertContains(response, "at most 2000 characters")
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())
        self.assertEqual(mail.outbox, [])

    def test_the_new_projects_rows(self):
        example = organization("Example Ltd", domains=["example.com"])
        data = {"name": "Camp", "is_all_access": "on", "color": ""}
        response = self.client.post(
            "/projects/new/",
            {**data, "step": "organizations", "organizations": [example.pk]},
        )
        self.assertContains(response, "Personal message")
        response = self.post(
            "/projects/new/",
            {
                **data,
                "step": "people",
                "organizations": [example.pk],
                "people": [],
                "message": "We're moving <here>.",
                "invite-TOTAL_FORMS": "3",
                "invite-INITIAL_FORMS": "0",
                "invite-0-email": "finn@example.com",
                "invite-0-full_name": "Finn Example",
                "invite-1-email": "gus@example.com",
                "invite-1-full_name": "Gus Example",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            self.assertIn("Ada Example wrote:\n\n> We're moving <here>.", message.body)

    def test_the_new_projects_people_ticked(self):
        """In their "added you" mail too (decided 2026-11-29 by the user,
        verification round 10)"""
        example = organization("Example Ltd", domains=["example.com"])
        cleo = person("Cleo", client=True, organization=example)
        data = {"name": "Camp", "is_all_access": "on", "color": ""}
        response = self.post(
            "/projects/new/",
            {
                **data,
                "step": "people",
                "organizations": [example.pk],
                "people": [cleo.pk],
                "staff": [self.bob.pk],
                "message": "We're moving here.",
                "invite-TOTAL_FORMS": "3",
                "invite-INITIAL_FORMS": "0",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            sorted(message.to[0] for message in mail.outbox),
            sorted([cleo.email, self.bob.email]),
        )
        for message in mail.outbox:
            self.assertIn("added you", message.subject)
            self.assertIn("Ada Example wrote:\n\n> We're moving here.", message.body)

    def test_the_new_projects_message_too_long(self):
        example = organization("Example Ltd", domains=["example.com"])
        response = self.post(
            "/projects/new/",
            {
                "name": "Camp",
                "is_all_access": "on",
                "color": "",
                "step": "people",
                "organizations": [example.pk],
                "people": [],
                "message": "x" * 2001,
                "invite-TOTAL_FORMS": "1",
                "invite-INITIAL_FORMS": "0",
                "invite-0-email": "finn@example.com",
                "invite-0-full_name": "Finn Example",
            },
        )
        self.assertContains(response, "at most 2000 characters")
        self.assertFalse(Project.objects.filter(name="Camp").exists())

    def test_resend_page(self):
        self.post(reverse("invite_people"), self.data("dora@example.net", message="Hi"))
        dora = User.objects.get(email="dora@example.net")
        mail.outbox.clear()
        self.post(reverse("invitation_resend", args=[dora.pk]), {})
        self.assertIn("Ada Example wrote:\n\n> Hi\n", mail.outbox[0].body)


class APITest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.website = project("Website", members=[self.ada])

    def call(self, path, data):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                f"/api/v1/{path}",
                json.dumps(data),
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

    def test_invitations(self):
        response = self.call(
            "invitations/",
            {
                "people": [{"email": "dora@example.net", "name": "Dora Example"}],
                "projects": [self.website.pk],
                "message": MESSAGE,
            },
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertIn("Ada Example wrote:\n\n> Hi Dora,", mail.outbox[0].body)
        self.assertEqual(
            User.objects.get(email="dora@example.net").invitation_message, STORED
        )

    def test_members_invite(self):
        response = self.call(
            f"projects/{self.website.pk}/members/invite/",
            {"email": "dora@example.net", "name": "Dora Example", "message": "Hi"},
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertIn("> Hi\n", mail.outbox[0].body)

    def test_too_long(self):
        for path, data in [
            (
                "invitations/",
                {
                    "people": [{"email": "dora@example.net", "name": "Dora Example"}],
                    "projects": [self.website.pk],
                },
            ),
            (
                f"projects/{self.website.pk}/members/invite/",
                {"email": "dora@example.net", "name": "Dora Example"},
            ),
        ]:
            with self.subTest(path=path):
                response = self.call(path, {**data, "message": "x" * 2001})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["detail"],
                    "The personal message has at most 2000 characters.",
                )
                self.assertFalse(User.objects.filter(email="dora@example.net").exists())
                self.assertEqual(mail.outbox, [])
