"""Inviting several people at once, and invitations visible
(specs/activation.md, "Inviting"): the operation, both entry points of the form,
the marks, resending, the filter, withdrawing, the API"""

import datetime as dt
import json
import re
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken, User
from biwak.activity.models import Action, Event, LevelOverride
from biwak.items import operations as ops
from biwak.organizations.models import Organization
from biwak.projects import operations as project_ops
from biwak.projects.invitations import known_person
from biwak.projects.models import Membership
from biwak.test_utils import external, organization, person, project


def row(email, **kwargs):
    return {"email": email, **kwargs}


class OperationTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.root = person("Root", is_admin=True)
        self.website = project("Website", members=[self.ada])
        self.shop = project("Shop", members=[self.ada])

    def invite(self, people, *, actor=None, projects=None, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return project_ops.invite_people(
                projects or [self.website, self.shop],
                people,
                actor=actor or self.ada,
                **kwargs,
            )

    def test_several_people_and_projects(self):
        bob = person("Bob")
        organization("Example Client Ltd", domains=["client.example"])
        invited = self.invite(
            [
                row("dora@client.example", full_name="Dora Example"),
                row("bob@example.org"),
                row("eve@example.net", full_name="Eve Example"),
            ],
            notify="tagged",
        )
        self.assertEqual([i.created for i in invited], [True, False, True])
        dora = User.objects.get(email="dora@client.example")
        # The domain's organization, a client, who invited and when
        self.assertEqual(dora.organization.name, "Example Client Ltd")
        self.assertTrue(dora.is_client)
        self.assertEqual(dora.invited_by, self.ada)
        self.assertIsNotNone(dora.invited_at)
        self.assertTrue(dora.is_invited)
        # Bob had an account: added, not invited
        self.assertIsNone(bob.invited_at)
        for user in [dora, bob]:
            self.assertTrue(self.website.is_member(user))
            self.assertTrue(self.shop.is_member(user))
            # The choice for every project
            self.assertEqual(project_ops.notify_choice(user, self.shop), "tagged")
        self.assertEqual(
            Event.objects.filter(action=Action.ADDED, project=self.shop).count(), 3
        )
        # One mail per new person, naming both projects; Bob is told he
        # was added to both, once (verification round 9)
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox),
            ["bob@example.org", "dora@client.example", "eve@example.net"],
        )
        (added,) = [m for m in mail.outbox if m.to == [bob.email]]
        self.assertEqual(added.subject, "[Biwak] Ada Example added you")
        self.assertIn(self.shop.get_absolute_url(), added.body)
        mail.outbox = [m for m in mail.outbox if m.to != [bob.email]]
        body = mail.outbox[0].body
        self.assertIn("Website", body)
        self.assertIn("Shop", body)
        self.assertIn(self.shop.get_absolute_url(), body)
        self.assertEqual(mail.outbox[0].subject, "Ada Example invited you to Biwak")

    def test_one_project_names_it(self):
        self.invite([row("dora@example.net")], projects=[self.website])
        self.assertEqual(mail.outbox[0].subject, "Ada Example invited you to Website")
        self.assertIn(self.website.get_absolute_url(), mail.outbox[0].body)

    def test_mails_after_the_commit(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            project_ops.invite_people(
                [self.website], [row("dora@example.net")], actor=self.ada
            )
        self.assertEqual(len(mail.outbox), 0)
        for callback in callbacks:
            callback()
        self.assertEqual(len(mail.outbox), 1)

    def test_all_or_nothing_with_each_rows_error(self):
        gone = person("Gone", client=True, is_active=False, left_at=dt.date(2026, 3, 1))
        ours = organization("Ours", is_own=True, domains=["ours.example"])
        with self.assertRaises(project_ops.InvitationErrors) as cm:
            self.invite([
                row("dora@example.net"),
                row(gone.email),
                row("staff@ours.example", is_client=False),
                row("own@example.net", organization=ours),
                row("Dora@example.net"),
            ])
        self.assertEqual(
            cm.exception.errors,
            {
                1: "This person has been deactivated: activate them first.",
                2: "Only admins invite your own staff.",
                3: "Only admins add people to your own organization.",
                4: "This address is in another row too.",
            },
        )
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())
        self.assertFalse(Event.objects.filter(action=Action.ADDED).exists())
        self.assertEqual(mail.outbox, [])

    def test_people_waiting_to_be_activated(self):
        """Decided 2026-11-28: inviting somebody an import created inactive
        activates them and sends the invitation, naming the projects
        they're in; waiting own staff only by admins, like activating, and
        waiting externals by staff too (decided 2026-12-02 by the user,
        verification round 12)"""
        dora = person("Dora", client=True, is_active=False)
        archive = project("Archive", members=[])
        Membership.objects.create(project=archive, user=dora)
        [invited] = self.invite([row(dora.email)], projects=[self.website])
        dora.refresh_from_db()
        self.assertTrue(dora.is_active)
        self.assertFalse(invited.created)
        self.assertEqual(invited.added_to, [self.website])
        self.assertEqual(dora.invited_by, self.ada)
        self.assertTrue(dora.is_invited)
        [message] = mail.outbox
        self.assertEqual(message.to, [dora.email])
        self.assertIn("Website", message.body)
        self.assertIn("Archive", message.body)
        finn = person("Finn", is_active=False)
        with self.assertRaises(project_ops.InvitationErrors) as cm:
            self.invite([row(finn.email)])
        self.assertEqual(cm.exception.errors, {0: "Only admins invite your own staff."})
        self.invite([row(finn.email)], actor=self.root)
        finn.refresh_from_db()
        self.assertTrue(finn.is_active)
        paul = external("Paul", is_active=False)
        self.invite([row(paul.email)])
        paul.refresh_from_db()
        self.assertTrue(paul.is_active)

    def test_admins_invite_staff(self):
        [invited] = self.invite(
            [row("staff@example.net", is_client=False)], actor=self.root
        )
        self.assertFalse(invited.user.is_client)

    def test_staff_invite_externals(self):
        # Admins manage staff, staff manages externals, and staff manages
        # clients (decided 2026-12-02 by the user, verification round 12)
        agency = organization(
            "Example Agency", kind="external", domains=["agency.example"]
        )
        [by_domain, alone] = [
            invited.user
            for invited in self.invite([
                row("finn@agency.example", is_client=False),
                row("gus@example.net", is_client=False),
            ])
        ]
        self.assertEqual(by_domain.organization, agency)
        self.assertIsNone(alone.organization)
        for user in [by_domain, alone]:
            self.assertTrue(user.is_external)
            self.assertFalse(user.is_client)

    def test_clients_and_externals_dont_invite(self):
        cleo = person("Cleo", client=True)
        pia = external()
        for actor in [cleo, pia]:
            with self.assertRaises(PermissionError):
                self.invite([row("dora@example.net")], actor=actor)

    def test_the_single_invite_calls_the_same_operation(self):
        user, changed = project_ops.invite(
            self.website, email="dora@example.net", actor=self.ada
        )
        self.assertTrue(changed)
        self.assertEqual(user.invited_by, self.ada)
        organization("Ours", is_own=True, domains=["ours.example"])
        with self.assertRaisesMessage(
            project_ops.InvitationError, "Only admins invite your own staff."
        ):
            project_ops.invite(
                self.website, email="eve@ours.example", is_client=False, actor=self.ada
            )
        # Staff elsewhere: an external (decided 2026-12-02)
        eve, _changed = project_ops.invite(
            self.website, email="eve@example.net", is_client=False, actor=self.ada
        )
        self.assertTrue(eve.is_external)


class FormTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.root = person("Root", is_admin=True)
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada, self.cleo])
        self.shop = project("Shop", members=[self.ada])
        self.hidden = project("Hidden", all_access=False)
        self.url = reverse("invite_people")
        self.project_url = reverse("member_invite", args=[self.website.pk])

    def data(self, *rows, projects=None, notify="default"):
        data = {
            "projects": projects or [self.website.pk],
            "notify": notify,
            "person-TOTAL_FORMS": str(len(rows)),
            "person-INITIAL_FORMS": "0",
            "person-MIN_NUM_FORMS": "1",
            "person-MAX_NUM_FORMS": "50",
        }
        for index, values in enumerate(rows):
            named = values
            if values.get("email") and "full_name" not in values:
                # Names are required (verification round 9)
                named = {**named, "full_name": "Somebody Example"}
            if "is_client" not in values:
                # What a browser sends, preselected
                named = {**named, "is_client": "1"}
            for key, value in named.items():
                data[f"person-{index}-{key}"] = value
        return data

    def post(self, url, data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, data)

    def test_staff_who_arent_admins_invite_externals(self):
        """Their "Staff" is an external, and the choice says so (decided
        2026-12-02 by the user, verification round 12)"""
        self.client.force_login(self.ada)
        response = self.client.get(self.url)
        self.assertContains(response, "Staff (external)")
        self.client.force_login(self.root)
        response = self.client.get(self.url)
        self.assertNotContains(response, "Staff (external)")
        self.assertContains(response, ">Staff<")

    def test_a_name_is_required(self):
        """Decided 2026-11-29 by the user (verification round 9; optional
        since round 6 before)"""
        self.client.force_login(self.ada)
        response = self.post(
            self.url, self.data({"email": "dora@example.net", "full_name": ""})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())

    def test_an_address_too_long(self):
        # Longer than the column: the row's error (verification round 7)
        address = f"{'a' * 60}.{'b' * 60}@{'c' * 60}.{'d' * 60}.example.org"
        self.client.force_login(self.ada)
        response = self.post(self.url, self.data({"email": address}))
        self.assertContains(response, "at most 254 characters")
        self.assertFalse(User.objects.filter(email=address).exists())

    def test_a_name_for_somebody_with_an_account(self):
        # Filled in when they have none, else kept and said (decided
        # 2026-11-29 by the user, verification round 7)
        nina = person("Nina", client=True)
        nina.full_name = ""
        nina.save()
        carl = person("Carl", client=True)
        self.client.force_login(self.ada)
        response = self.post(
            self.url,
            self.data(
                {"email": nina.email, "full_name": "Nina Example"},
                {"email": carl.email, "full_name": "Charles Example"},
            ),
        )
        self.assertEqual(response.status_code, 302)
        nina.refresh_from_db()
        carl.refresh_from_db()
        self.assertEqual(nina.full_name, "Nina Example")
        self.assertEqual(carl.full_name, "Carl Example")
        response = self.client.get(response.url)
        self.assertContains(response, "Kept Carl Example&#x27;s name.")
        self.assertNotContains(response, "Kept Nina")

    def test_no_name_for_staff_from_staff(self):
        # Without a name, saying why (decided 2026-11-29 by the user,
        # verification round 8: "Kept …'s name." for no name)
        sam = person("Sam")
        sam.full_name = ""
        sam.email = "sam.private@agency.example"
        sam.save()
        self.client.force_login(self.ada)
        response = self.post(
            self.url, self.data({"email": sam.email, "full_name": "Sam Example"})
        )
        self.assertEqual(response.status_code, 302)
        sam.refresh_from_db()
        self.assertEqual(sam.full_name, "")
        response = self.client.get(response.url)
        self.assertContains(
            response,
            "Only admins name your own staff: sam.private@agency.example stays"
            " without a name.",
        )
        self.assertNotContains(response, "Kept")

    def test_from_the_people_page(self):
        self.client.force_login(self.ada)
        response = self.client.get(reverse("people"))
        self.assertContains(response, f'href="{self.url}"')
        response = self.client.get(self.url)
        self.assertContains(response, "Invite people")
        # Three rows without JavaScript, "Add another" for the script
        self.assertContains(response, 'name="person-2-email"')
        self.assertContains(response, "data-invite-add")
        # Staff choose staff (externals) or client too (decided 2026-12-02
        # by the user, verification round 12)
        self.assertContains(response, 'name="person-0-is_client"')
        # The projects Ada can open, not the limited one
        self.assertContains(response, "Shop")
        self.assertNotContains(response, "Hidden")
        response = self.post(
            self.url,
            self.data(
                {"email": "dora@example.net", "full_name": "Dora Example"},
                {"email": "eve@example.net", "organization": "Example Client Ltd"},
                {},
                projects=[self.website.pk, self.shop.pk],
            ),
        )
        self.assertRedirects(response, reverse("people") + "?invited=1")
        dora = User.objects.get(email="dora@example.net")
        eve = User.objects.get(email="eve@example.net")
        self.assertEqual(eve.organization.name, "Example Client Ltd")
        self.assertTrue(self.shop.is_member(dora))
        self.assertTrue(self.website.is_member(eve))
        self.assertEqual(len(mail.outbox), 2)
        # A project the inviter can't open isn't accepted
        response = self.post(
            self.url,
            self.data({"email": "fay@example.net"}, projects=[self.hidden.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email="fay@example.net").exists())

    def test_the_everything_new_help_says_what_it_does(self):
        """The default, "Only when tagged", needs no explaining; the other
        choice does (specs/notifications.md, "Levels"), in the invite and
        the add form"""
        self.client.force_login(self.ada)
        for url in [self.url, reverse("member_add", args=[self.website.pk])]:
            response = self.client.get(url)
            self.assertContains(
                response,
                "Everything new: every new message, doc or file tells the"
                " person and subscribes them to its comments.",
            )
            self.assertNotContains(response, "held back")

    def test_palette(self):
        from biwak.palette.test_actions import palette_data

        self.client.force_login(self.ada)
        labels = {
            (a["label"], a["group"])
            for a in palette_data(self.client.get(reverse("people")))["actions"]
        }
        self.assertIn(("Invite people", "page"), labels)
        self.client.force_login(self.cleo)
        labels = {
            a["label"]
            for a in palette_data(self.client.get(reverse("people")))["actions"]
        }
        self.assertNotIn("Invite people", labels)

    def test_from_a_projects_people_page(self):
        self.client.force_login(self.ada)
        response = self.client.get(reverse("project_people", args=[self.website.pk]))
        self.assertContains(response, f'href="{self.project_url}"')
        response = self.client.get(self.project_url)
        self.assertContains(
            response,
            f'<input type="checkbox" name="projects" value="{self.website.pk}"'
            f' class="form-check-input" id="id_projects_1" checked>',
            html=True,
        )
        response = self.post(
            self.project_url,
            self.data({"email": "dora@example.net"}, notify="tagged"),
        )
        self.assertRedirects(
            response, reverse("project_people", args=[self.website.pk])
        )
        dora = User.objects.get(email="dora@example.net")
        self.assertEqual(project_ops.notify_choice(dora, self.website), "tagged")

    def test_errors_per_row_and_nothing_saved(self):
        self.client.force_login(self.ada)
        response = self.post(
            self.url,
            self.data(
                {"email": "dora@example.net"},
                {"email": "staff@example.net", "is_client": ""},
                {"email": "own@example.net", "organization": "Our organization"},
                {"email": "dora@example.net"},
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nobody has been invited")
        # Staff can't choose: the field isn't there, they're clients
        self.assertContains(
            response, "Only admins add people to your own organization."
        )
        self.assertContains(response, "This address is in another row too.")
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())
        self.assertEqual(mail.outbox, [])
        # An address is needed in the first row; a name without one errs
        response = self.post(self.url, self.data({}, {"full_name": "Nobody"}))
        self.assertContains(response, "This field is required.")

    def test_new_organizations_only_with_the_invitations(self):
        self.client.force_login(self.ada)
        data = self.data(
            {
                "email": "dora@example.net",
                "organization": "Brand New Ltd",
                "create_organization": "on",
            },
            {"email": "staff@example.net", "organization": "Our organization"},
        )
        self.post(self.url, data)
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())
        from biwak.organizations.models import Organization

        self.assertFalse(Organization.objects.filter(name="Brand New Ltd").exists())

    def test_two_rows_creating_the_same_organization(self):
        """Both go into the one new organization (verification round 4,
        2026-11-29: a 500)"""
        from biwak.organizations.models import Organization

        self.client.force_login(self.ada)
        row = {"organization": "Brand New Ltd", "create_organization": "on"}
        response = self.post(
            self.url,
            self.data(
                {"email": "dora@example.net", **row},
                {"email": "eve@example.net", **row | {"organization": "brand new ltd"}},
            ),
        )
        self.assertEqual(response.status_code, 302)
        org = Organization.objects.get(name="Brand New Ltd")
        self.assertEqual(
            sorted(org.people.values_list("email", flat=True)),
            ["dora@example.net", "eve@example.net"],
        )

    def test_rows_giving_a_new_organization_clients_and_staff(self):
        """The rows disagree: nothing is saved (decided 2026-11-29 by the
        user, verification round 5)"""
        from biwak.organizations.models import Organization

        self.client.force_login(self.root)
        row = {"organization": "Brand New Ltd", "create_organization": "on"}
        response = self.post(
            self.url,
            self.data(
                {"email": "dora@example.net", "is_client": "1", **row},
                {"email": "finn@example.net", "is_client": "", **row},
                projects=[self.shop.pk],
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Brand New Ltd can&#x27;t have both clients and staff.", count=2
        )
        self.assertFalse(
            User.objects.filter(
                email__in=["dora@example.net", "finn@example.net"]
            ).exists()
        )
        self.assertFalse(Organization.objects.filter(name="Brand New Ltd").exists())

    def test_existing_people_keep_their_organization(self):
        """A row naming a new organization for somebody with an account
        creates nothing, and says they keep theirs (decided 2026-11-29 by
        the user, verification: it was created, empty)"""
        from biwak.organizations.models import Organization

        self.client.force_login(self.ada)
        response = self.post(
            self.url,
            self.data(
                {
                    "email": self.cleo.email,
                    "organization": "Brand New Ltd",
                    "create_organization": "on",
                },
                projects=[self.shop.pk],
            ),
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.shop.is_member(self.cleo))
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.organization.name, "Example Client Ltd")
        self.assertFalse(Organization.objects.filter(name="Brand New Ltd").exists())
        self.assertContains(
            self.client.get(response.url),
            "Cleo Example has an account already and stays with Example Client Ltd.",
        )
        # A new person in another row still gets the new organization
        response = self.post(
            self.url,
            self.data(
                {
                    "email": self.cleo.email,
                    "organization": "Brand New Ltd",
                    "create_organization": "on",
                },
                {
                    "email": "dora@example.net",
                    "organization": "Brand New Ltd",
                    "create_organization": "on",
                },
                projects=[self.shop.pk],
            ),
        )
        org = Organization.objects.get(name="Brand New Ltd")
        self.assertEqual(
            list(org.people.values_list("email", flat=True)), ["dora@example.net"]
        )

    def test_admins_choose_staff(self):
        self.client.force_login(self.root)
        self.assertContains(self.client.get(self.url), 'name="person-0-is_client"')
        self.post(
            self.url,
            self.data(
                {"email": "staff@example.net", "is_client": ""},
                projects=[self.shop.pk],
            ),
        )
        self.assertFalse(User.objects.get(email="staff@example.net").is_client)

    def test_clients_and_externals_cant(self):
        pia = external()
        Membership.objects.create(project=self.website, user=pia)
        for user in [self.cleo, pia]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.client.get(self.project_url).status_code, 403)
            self.assertEqual(
                self.client.post(
                    self.url, self.data({"email": "x@example.net"})
                ).status_code,
                403,
            )
            self.assertNotContains(self.client.get(reverse("people")), self.url)
        self.assertFalse(User.objects.filter(email="x@example.net").exists())


class FilledInFromTheAddressTest(TestCase):
    """What a row fills in from its address (specs/activation.md, "Filled in
    from the address"): the organization the inviter may put people into,
    the role (the own organization's for admins only, decided 2026-12-02);
    nothing for those who can't open the form"""

    def setUp(self):
        self.ada = person("Ada")
        self.root = person("Root", is_admin=True)
        organization("Our organization", is_own=True, domains=["ours.example"])
        organization("Example Client Ltd", domains=["client.example"])
        self.pia = external(organization_name="Example External Agency")
        self.pia.organization.domains = ["agency.example"]
        self.pia.organization.save()
        self.url = reverse("invite_address")

    def lookup(self, email):
        response = self.client.get(self.url, {"email": email})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_admins_get_the_organization_and_the_role(self):
        self.client.force_login(self.root)
        client = organization("Example Client Ltd")
        self.assertEqual(
            self.lookup("dora@client.example"),
            {
                "organization": {"id": client.pk, "name": "Example Client Ltd"},
                "role": "client",
                "name": None,
            },
        )
        self.assertEqual(
            self.lookup("bob@ours.example"),
            {
                "organization": {
                    "id": organization("Our organization").pk,
                    "name": "Our organization",
                },
                "role": "staff",
                "name": None,
            },
        )
        self.assertEqual(
            self.lookup("Paul@Agency.example"),
            {
                "organization": {
                    "id": self.pia.organization_id,
                    "name": "Example External Agency",
                },
                "role": "staff",
                "name": None,
            },
        )
        # Free mail and unknown domains: no organization, a client
        for email in ["eve@gmail.com", "eve@unknown.example"]:
            self.assertEqual(
                self.lookup(email),
                {"organization": None, "role": "client", "name": None},
            )
        # Not an address (yet): nothing
        for email in ["", "eve", "eve@"]:
            self.assertEqual(
                self.lookup(email), {"organization": None, "role": None, "name": None}
            )

    def test_staff_get_client_and_external_organizations(self):
        # Staff invite externals too (decided 2026-12-02 by the user,
        # verification round 12)
        self.client.force_login(self.ada)
        self.assertEqual(
            self.lookup("dora@client.example"),
            {
                "organization": {
                    "id": organization("Example Client Ltd").pk,
                    "name": "Example Client Ltd",
                },
                "role": "client",
                "name": None,
            },
        )
        self.assertEqual(
            self.lookup("paul@agency.example"),
            {
                "organization": {
                    "id": self.pia.organization_id,
                    "name": "Example External Agency",
                },
                "role": "staff",
                "name": None,
            },
        )
        self.assertEqual(
            self.lookup("eve@gmail.com"),
            {"organization": None, "role": "client", "name": None},
        )
        # Not the own organization: they can't put people there
        # (org_ops.can_touch()), its staff are admins'
        self.assertEqual(
            self.lookup("bob@ours.example"),
            {"organization": None, "role": None, "name": None},
        )

    def test_clients_and_externals_cant(self):
        cleo = person("Cleo", client=True)
        for user in [cleo, self.pia]:
            self.client.force_login(user)
            response = self.client.get(self.url, {"email": "dora@client.example"})
            self.assertEqual(response.status_code, 403)
            self.assertNotContains(response, "Example Client Ltd", status_code=403)
        self.client.logout()
        response = self.client.get(self.url, {"email": "dora@client.example"})
        self.assertNotEqual(response.status_code, 200)

    def test_a_known_person_fills_in_name_and_organization(self):
        """Somebody the inviter may know (decided 2026-11-29 by the user,
        "Filled in from a person"): their name, their organization, not
        the domain's; exact address, ignoring case"""
        cleo = User.objects.create_user(
            "cleo@other.example",
            full_name="Cleo Example",
            is_client=True,
            organization=organization("Example Client Ltd"),
        )
        bob = person("Bob")
        expected = {
            "organization": {
                "id": cleo.organization_id,
                "name": "Example Client Ltd",
            },
            "role": "client",
            "staff_label": None,
            "name": "Cleo Example",
        }
        self.client.force_login(self.ada)
        self.assertEqual(self.lookup("Cleo@Other.example"), expected)
        # Their organization even where staff can't put people (they stay
        # in it): own staff, externals
        self.assertEqual(
            self.lookup("bob@example.org"),
            {
                "organization": {
                    "id": bob.organization_id,
                    "name": bob.organization.name,
                },
                "role": "staff",
                "staff_label": "Staff",
                "name": "Bob Example",
            },
        )
        self.assertEqual(self.lookup("pia@example.org")["name"], "Pia Example")
        # Not a part of an address
        self.assertEqual(self.lookup("leo@other.example")["name"], None)
        self.assertEqual(self.lookup("cleo@other.exampl")["name"], None)
        # Admins too
        self.client.force_login(self.root)
        self.assertEqual(self.lookup("cleo@other.example"), expected)
        self.assertEqual(self.lookup("bob@example.org")["role"], "staff")
        # Without a name: nothing to fill in but their organization
        cleo.full_name = ""
        cleo.save()
        self.assertEqual(
            self.lookup("cleo@other.example"),
            {**expected, "role": "client", "name": None},
        )
        # Who may not invite learns nothing about them either
        self.client.force_login(self.pia)
        response = self.client.get(self.url, {"email": "cleo@other.example"})
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, "Cleo", status_code=403)
        self.assertNotContains(response, "Client Ltd", status_code=403)

    def test_a_known_colleague_says_staff(self):
        """A known colleague's role is "Staff", not "Staff (external)",
        which the form says for staff who aren't admins (decided 2026-12-02
        by the user, verification round 13): ``staff_label``, the staff
        choice's label for them, null where the form's own fits"""
        person("Bob")
        self.client.force_login(self.ada)
        self.assertEqual(self.lookup("bob@example.org")["staff_label"], "Staff")
        self.assertEqual(self.lookup("pia@example.org")["staff_label"], None)
        self.assertNotIn("staff_label", self.lookup("paul@agency.example"))
        # Sent back with an error in another row: the same
        project_ = project("Website", members=[self.ada])
        response = self.client.post(
            reverse("invite_people"),
            {
                "projects": [project_.pk],
                "notify": "default",
                "person-TOTAL_FORMS": "2",
                "person-INITIAL_FORMS": "0",
                "person-MIN_NUM_FORMS": "1",
                "person-MAX_NUM_FORMS": "50",
                "person-0-email": "bob@example.org",
                "person-0-full_name": "Bob Example",
                "person-0-is_client": "",
                "person-1-email": "not an address",
                "person-1-full_name": "Eve Example",
                "person-1-is_client": "1",
            },
        )
        self.assertContains(response, "Enter a valid email address.")
        [first, second] = re.findall(
            r'<select name="person-[01]-is_client".*?</select>',
            response.text,
            re.DOTALL,
        )
        self.assertIn(">Staff</option>", first)
        self.assertNotIn("Staff (external)", first)
        self.assertIn("Staff (external)", second)

    def test_unknown_and_not_to_be_known_answer_the_same(self):
        """Somebody the inviter may not know reads like an unknown address,
        so the lookup can't probe addresses. Only own staff invite, who know
        everybody: an external stands in (the rule, ``known_person()``)."""
        User.objects.create_user(
            "dora@client.example",
            full_name="Dora Example",
            is_client=True,
            organization=organization("Example Client Ltd"),
        )
        self.assertEqual(known_person(self.pia, "dora@client.example"), None)
        self.assertEqual(known_person(self.pia, "pia@example.org"), self.pia)
        self.assertEqual(
            known_person(self.ada, "dora@client.example").full_name, "Dora Example"
        )
        self.client.force_login(self.pia)
        with mock.patch.object(project_ops, "can_manage_members", return_value=True):
            hidden = self.lookup("dora@client.example")
            unknown = self.lookup("nobody@client.example")
        self.assertEqual(hidden, unknown)
        self.assertEqual(hidden["name"], None)
        # A client sees only the addresses of their own organization
        # (``shows_email()``): a member of their project by name, not by
        # address
        cleo = person("Cleo", client=True, organization="Other Client Ltd")
        project("Website", members=[cleo, self.ada])
        self.assertEqual(known_person(cleo, "ada@example.org"), None)
        self.assertEqual(known_person(cleo, "cleo@example.org"), cleo)

    def test_the_form_takes_the_domains_organization_when_empty(self):
        self.client.force_login(self.ada)
        project_ = project("Website", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("invite_people"),
                {
                    "projects": [project_.pk],
                    "notify": "default",
                    "person-TOTAL_FORMS": "1",
                    "person-INITIAL_FORMS": "0",
                    "person-MIN_NUM_FORMS": "1",
                    "person-MAX_NUM_FORMS": "50",
                    "person-0-email": "dora@client.example",
                    "person-0-full_name": "Dora Example",
                    "person-0-organization": "",
                    "person-0-is_client": "1",
                },
            )
        self.assertEqual(
            User.objects.get(email="dora@client.example").organization.name,
            "Example Client Ltd",
        )


class InvitationsVisibleTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada, self.cleo])
        self.shop = project("Shop", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            [self.dora, self.eve] = [
                i.user
                for i in project_ops.invite_people(
                    [self.website],
                    [row("dora@example.net"), row("eve@example.net")],
                    actor=self.ada,
                )
            ]
        mail.outbox = []

    def test_marked_for_staff(self):
        self.client.force_login(self.bob)
        for url in [
            reverse("project_people", args=[self.website.pk]),
            reverse("people"),
            reverse("person", args=[self.dora.pk]),
        ]:
            response = self.client.get(url)
            self.assertContains(response, "Invited, not signed in yet")
            self.assertContains(response, "by Ada Example <time")
            self.assertContains(
                response, reverse("invitation_resend", args=[self.dora.pk])
            )
        # Not for clients
        self.client.force_login(self.cleo)
        for url in [
            reverse("project_people", args=[self.website.pk]),
            reverse("people"),
        ]:
            self.assertNotContains(self.client.get(url), "Invited, not signed in yet")
        # Signing in ends it
        self.dora.last_login = self.dora.invited_at
        self.dora.save()
        self.client.force_login(self.bob)
        response = self.client.get(reverse("person", args=[self.dora.pk]))
        self.assertNotContains(response, "Invited, not signed in yet")

    def test_the_invited_filter(self):
        # Oldest invitation first
        User.objects.filter(pk=self.eve.pk).update(
            invited_at=self.dora.invited_at.replace(year=2020)
        )
        self.client.force_login(self.bob)
        response = self.client.get(reverse("people") + "?invited=1")
        text = response.content.decode()
        self.assertLess(text.index("eve@example.net"), text.index("dora@example.net"))
        self.assertNotContains(response, "bob@example.org")
        # Clients get the people page as always
        self.client.force_login(self.cleo)
        response = self.client.get(reverse("people") + "?invited=1")
        self.assertNotContains(response, "data-invitations")

    def test_resend(self):
        url = reverse("invitation_resend", args=[self.dora.pk])
        Membership.objects.create(project=self.shop, user=self.dora)
        self.client.force_login(self.bob)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {"next": "/people/?invited=1"})
        self.assertRedirects(response, "/people/?invited=1")
        self.assertEqual(len(mail.outbox), 1)
        # The projects they're in now
        self.assertIn("Shop", mail.outbox[0].body)
        self.assertIn("Website", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].subject, "Bob Example invited you to Biwak")
        response = self.client.get(reverse("people"), follow=True)
        # No limit
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url)
        self.assertEqual(len(mail.outbox), 2)
        # Clients can't, and nobody once they signed in
        self.client.force_login(self.cleo)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.dora.last_login = self.dora.invited_at
        self.dora.save()
        self.client.force_login(self.bob)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(len(mail.outbox), 2)

    def test_withdraw_deletes_an_account_nothing_refers_to(self):
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.client.force_login(self.bob)
        response = self.client.get(url)
        self.assertContains(response, "Withdraw the invitation?")
        self.assertContains(response, "the account is deleted")
        response = self.client.post(url)
        self.assertRedirects(response, reverse("people") + "?invited=1")
        self.assertFalse(User.objects.filter(pk=self.dora.pk).exists())
        # The feed's "added" events stay
        self.assertTrue(
            Event.objects.filter(action=Action.ADDED, data__user=self.dora.pk).exists()
        )

    def test_withdrawing_gives_up_the_waiting_invitation(self):
        """The account deleted, the invitation waiting for a retry isn't
        sent (found 2026-11-28, verification)"""
        from biwak.outbox import sending as outbox
        from biwak.outbox.models import OutgoingMail
        from biwak.outbox.test_sending import failing

        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            fred, _created = project_ops.invite(
                self.website, email="fred@example.net", actor=self.ada
            )
        withdrawn = project_ops.withdraw_invitation(fred, actor=self.ada)
        self.assertTrue(withdrawn.deleted)
        mail.outbox.clear()
        outbox.retry(now=dt.datetime.now(dt.UTC) + dt.timedelta(minutes=2))
        self.assertEqual(mail.outbox, [])
        row = OutgoingMail.objects.get(recipients=["fred@example.net"])
        self.assertIsNotNone(row.given_up_at)
        self.assertEqual(
            row.last_error, "Not sent: the invitation was withdrawn. OSError: down"
        )

    def test_a_team_doesnt_keep_the_account(self):
        """Teams aren't among what keeps it (specs/activation.md; found
        2026-11-28, verification round 2)"""
        from biwak.teams import operations as team_ops

        team_ops.create_team(name="Client people", members=[self.dora], actor=self.ada)
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.client.force_login(self.bob)
        self.assertContains(self.client.get(url), "the account is deleted")
        self.client.post(url)
        self.assertFalse(User.objects.filter(pk=self.dora.pk).exists())

    def test_the_api_doesnt_invite_into_an_archived_project(self):
        """As the pages, which offer projects not archived (round 2)"""
        project_ops.archive_project(self.website, actor=self.ada)
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/api/v1/projects/{self.website.pk}/members/invite/",
                {"email": "eve@example.com"},
                content_type="application/json",
                headers={"Authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(User.objects.filter(email="eve@example.com").exists())

    def test_withdraw_keeps_an_account_something_refers_to(self):
        todolist = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=todolist, title="Copy", creator=self.ada)
        ops.update_todo(todo, actor=self.ada, assignees=[self.dora])
        # Completed to-dos keep their assignees
        ops.complete(todo, actor=self.ada)
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.client.force_login(self.bob)
        self.assertContains(self.client.get(url), "the account is deactivated")
        response = self.client.post(url, {"next": "/people/"})
        self.assertRedirects(response, "/people/")
        self.dora.refresh_from_db()
        self.assertFalse(self.website.is_member(self.dora))

    def test_withdraw_unassigns_before_deciding(self):
        """Consistent (2026-11-28): open assignments go with withdrawing
        (``remove_member()``), so they don't keep the account, in the
        question either"""
        todolist = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=todolist, title="Copy", creator=self.ada)
        ops.update_todo(todo, actor=self.ada, assignees=[self.dora])
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.client.force_login(self.bob)
        self.assertContains(self.client.get(url), "the account is deleted")
        self.client.post(url)
        self.assertFalse(User.objects.filter(pk=self.dora.pk).exists())
        self.assertEqual(list(todo.todo.assignees.all()), [])

    def test_withdraw_removes_from_projects_the_actor_cant_open(self):
        """Decided 2026-11-21: withdrawing is withdrawing, also from projects
        the withdrawing person can't open (counted, not named)"""
        secret = project("Secret", all_access=False, members=[self.dora])
        self.client.force_login(self.bob)
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        response = self.client.get(url)
        self.assertContains(
            response,
            "removed from Website, 1 project you can&#x27;t open and the account"
            " is deleted",
        )
        self.assertNotContains(response, "Secret")
        self.client.post(url)
        self.assertFalse(User.objects.filter(pk=self.dora.pk).exists())
        self.assertFalse(Membership.objects.filter(project=secret).exists())
        self.assertTrue(
            Event.objects.filter(
                action=Action.REMOVED, project=secret, data__user=self.dora.pk
            ).exists()
        )

    def test_withdraw_deactivates_in_projects_the_actor_cant_open(self):
        secret = project("Secret", all_access=False, members=[self.dora])
        todolist = ops.create_list(
            project=secret, title="Launch", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=todolist, title="Copy", creator=self.ada)
        ops.update_todo(todo, actor=self.ada, assignees=[self.dora])
        ops.complete(todo, actor=self.ada)
        self.client.force_login(self.bob)
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.assertContains(self.client.get(url), "the account is deactivated")
        self.client.post(url)
        self.dora.refresh_from_db()
        self.assertFalse(self.dora.is_active)
        self.assertFalse(secret.is_member(self.dora))
        self.assertFalse(self.website.is_member(self.dora))

    def test_withdraw_staff_only_and_before_signing_in(self):
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.client.force_login(self.cleo)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.bob)
        self.assertEqual(
            self.client.post(
                reverse("invitation_withdraw", args=[self.bob.pk])
            ).status_code,
            404,
        )
        self.dora.last_login = self.dora.invited_at
        self.dora.save()
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(self.website.is_member(self.dora))

    def test_staff_manage_clients_invitations_admins_everybodys(self):
        """The split of activation.can_change() (specs/activation.md)"""
        root = person("Root", is_admin=True)
        with self.captureOnCommitCallbacks(execute=True):
            [fay] = [
                i.user
                for i in project_ops.invite_people(
                    [self.website],
                    [
                        row(
                            "fay@example.org",
                            is_client=False,
                            organization=Organization.objects.own(),
                        )
                    ],
                    actor=root,
                )
            ]
        resend = reverse("invitation_resend", args=[fay.pk])
        withdraw = reverse("invitation_withdraw", args=[fay.pk])
        self.client.force_login(self.bob)
        # Marked, without the buttons
        response = self.client.get(reverse("person", args=[fay.pk]))
        self.assertContains(response, "Invited, not signed in yet")
        self.assertNotContains(response, resend)
        self.assertNotContains(response, withdraw)
        self.assertContains(
            self.client.get(reverse("person", args=[self.dora.pk])),
            reverse("invitation_resend", args=[self.dora.pk]),
        )
        self.assertEqual(self.client.post(resend).status_code, 403)
        self.assertEqual(self.client.get(withdraw).status_code, 403)
        self.assertEqual(self.client.post(withdraw).status_code, 403)
        with self.assertRaises(PermissionError):
            project_ops.withdraw_invitation(fay, actor=self.bob)
        with self.assertRaises(PermissionError):
            project_ops.resend_invitation(fay, actor=self.bob)
        self.assertTrue(self.website.is_member(fay))
        # Admins may
        self.client.force_login(root)
        self.assertContains(self.client.get(reverse("person", args=[fay.pk])), withdraw)
        self.client.post(withdraw)
        self.assertFalse(User.objects.filter(pk=fay.pk).exists())

    def test_staff_manage_externals_invitations(self):
        # Admins manage staff, staff manages externals, and staff manages
        # clients (decided 2026-12-02 by the user, verification round 12)
        with self.captureOnCommitCallbacks(execute=True):
            gus, _created = project_ops.invite(
                self.website, email="gus@example.net", is_client=False, actor=self.bob
            )
        self.assertTrue(gus.is_external)
        resend = reverse("invitation_resend", args=[gus.pk])
        withdraw = reverse("invitation_withdraw", args=[gus.pk])
        self.client.force_login(self.bob)
        response = self.client.get(reverse("person", args=[gus.pk]))
        self.assertContains(response, resend)
        self.assertContains(response, withdraw)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(resend).status_code, 302)
        self.client.post(withdraw)
        self.assertFalse(User.objects.filter(pk=gus.pk).exists())

    def test_a_kept_account_is_deactivated(self):
        """Decided 2026-11-21: withdrawing an invitation whose account stays
        (something refers to it) deactivates it, ending its sessions, tokens
        and calendar links like deactivating does"""
        from biwak.accounts.models import CalendarToken

        todolist = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=todolist, title="Copy", creator=self.ada)
        ops.update_todo(todo, actor=self.ada, assignees=[self.dora])
        ops.complete(todo, actor=self.ada)
        APIToken.create_for(user=self.dora, title="T", access="write")
        CalendarToken.objects.create(user=self.dora)
        url = reverse("invitation_withdraw", args=[self.dora.pk])
        self.client.force_login(self.bob)
        self.assertContains(self.client.get(url), "deactivated")
        self.client.post(url)
        self.dora.refresh_from_db()
        self.assertFalse(self.dora.is_active)
        self.assertFalse(APIToken.objects.filter(user=self.dora).exists())
        self.assertFalse(CalendarToken.objects.filter(user=self.dora).exists())


class APITest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.root = person("Root", is_admin=True)
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada, self.cleo])
        self.shop = project("Shop", members=[self.ada])

    def call(self, user, method, path, data=None):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        with self.captureOnCommitCallbacks(execute=True):
            return getattr(self.client, method)(
                f"/api/v1/{path}",
                json.dumps(data) if data is not None else None,
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

    def test_inviting(self):
        bob = person("Bob")
        response = self.call(
            self.ada,
            "post",
            "invitations/",
            {
                "people": [
                    {"email": "dora@example.net", "name": "Dora Example"},
                    {"email": bob.email, "name": "Bob Example"},
                ],
                "projects": [self.website.pk, self.shop.pk],
                "notify": "tagged",
            },
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual([d["created"] for d in data], [True, False])
        self.assertEqual(data[0]["person"]["name"], "Dora Example")
        self.assertEqual(data[1]["added_to"], [self.website.pk, self.shop.pk])
        # Dora's invitation, Bob's "added you" (verification round 9)
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox), [bob.email, "dora@example.net"]
        )
        dora = User.objects.get(email="dora@example.net")
        self.assertEqual(project_ops.notify_choice(dora, self.shop), "tagged")

    def test_too_long(self):
        # Longer than the columns: a 400, not a 500 (found 2026-11-29,
        # verification round 7)
        address = f"{'a' * 60}.{'b' * 60}@{'c' * 60}.{'d' * 60}.example.org"
        self.assertEqual(len(address), 255)
        for row, error in [
            ({"email": "dora@example.net", "name": "x" * 201}, "at most 200"),
            ({"email": address, "name": "Dora Example"}, "at most 254"),
        ]:
            with self.subTest(error):
                response = self.call(
                    self.ada,
                    "post",
                    "invitations/",
                    {"people": [row], "projects": [self.shop.pk]},
                )
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(error, response.json()["errors"][0]["detail"])
                response = self.call(
                    self.ada, "post", f"projects/{self.shop.pk}/members/invite/", row
                )
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(error, response.json()["detail"])
        self.assertFalse(User.objects.filter(email__startswith="dora").exists())

    def test_a_name_for_somebody_with_an_account(self):
        # Decided 2026-11-29 by the user (verification round 7): an account
        # without a name gets it, one with a name keeps it, the answer says
        nina = person("Nina", client=True)
        nina.full_name = ""
        nina.save()
        bob = person("Bob")
        response = self.call(
            self.ada,
            "post",
            "invitations/",
            {
                "people": [
                    {"email": nina.email, "name": "Nina Example"},
                    {"email": bob.email, "name": "Robert Example"},
                    {"email": self.cleo.email, "name": "Cleo Example"},
                    {"email": "dora@example.net", "name": "Dora Example"},
                ],
                "projects": [self.shop.pk],
            },
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            [d["name_given"] for d in response.json()],
            ["set", "kept", "kept", None],
        )
        nina.refresh_from_db()
        bob.refresh_from_db()
        self.assertEqual(nina.full_name, "Nina Example")
        self.assertEqual(bob.full_name, "Bob Example")

    def test_a_name_only_by_who_may_change_it(self):
        # Staff name clients, admins everybody (``activation.can_change()``)
        sam = person("Sam")
        sam.full_name = ""
        sam.save()
        response = self.call(
            self.ada,
            "post",
            "invitations/",
            {
                "people": [{"email": sam.email, "name": "Sam"}],
                "projects": [self.shop.pk],
            },
        )
        # Saying why (verification round 8)
        self.assertEqual(response.json()[0]["name_given"], "refused")
        sam.refresh_from_db()
        self.assertEqual(sam.full_name, "")

    def changed_meanwhile(self, change):
        """``_invitee()`` finding the person, then ``change(pk)`` committed
        meanwhile"""
        from biwak.projects import locks

        real = project_ops._invitee

        def stale(*args, **kwargs):
            found = real(*args, **kwargs)
            with locks.meanwhile():
                change(found[0].pk)
            return found

        return mock.patch.object(project_ops, "_invitee", stale)

    def test_a_name_decided_on_the_person_as_they_are_now(self):
        """Under their row's lock, as "Edit the name…" (``set_name(actor=)``,
        found 2026-12-03, verification round 14)"""
        nina = person("Nina", client=True)
        sam = person("Sam", client=True)
        User.objects.filter(pk__in=[nina.pk, sam.pk]).update(full_name="")
        for who, change, given, name in [
            # Named meanwhile: kept
            (
                nina,
                lambda pk: User.objects.filter(pk=pk).update(full_name="Nina Own"),
                "kept",
                "Nina Own",
            ),
            # Made own staff meanwhile: refused
            (
                sam,
                lambda pk: User.objects.filter(pk=pk).update(
                    is_client=False, organization=Organization.objects.own()
                ),
                "refused",
                "",
            ),
        ]:
            with self.subTest(who=who.email), self.changed_meanwhile(change):
                [invited] = project_ops.invite_people(
                    [self.shop],
                    [{"email": who.email, "full_name": "Given Name"}],
                    actor=self.ada,
                )
                self.assertEqual(invited.name_given, given)
                self.assertEqual(User.objects.get(pk=who.pk).full_name, name)

    def test_a_name_for_an_account_deleted_meanwhile(self):
        """Refused, the row says so (verification round 14)"""
        nina = person("Nina", client=True)
        User.objects.filter(pk=nina.pk).update(full_name="")
        with (
            self.changed_meanwhile(lambda pk: User.objects.filter(pk=pk).delete()),
            self.assertRaises(project_ops.InvitationErrors) as caught,
        ):
            project_ops.invite_people(
                [self.shop],
                [{"email": nina.email, "full_name": "Given Name"}],
                actor=self.ada,
            )
        self.assertIn("was deleted meanwhile.", caught.exception.errors[0])

    def test_deactivated_meanwhile(self):
        """Refused, the row says so as for somebody read deactivated; not
        activated again (found 2026-12-04, the risks of verification round
        15)"""
        nina = person("Nina", client=True)

        def left(pk):
            User.objects.filter(pk=pk).update(
                is_active=False, left_at=timezone.localdate()
            )

        with self.changed_meanwhile(left):
            response = self.call(
                self.ada,
                "post",
                "invitations/",
                {
                    "people": [{"email": nina.email, "name": "N"}],
                    "projects": [self.shop.pk],
                },
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(
            response.json()["errors"][0]["detail"],
            "This person has been deactivated: activate them first.",
        )
        # The round rolled back (with the change "meanwhile", in a test)
        self.assertFalse(
            Membership.objects.filter(user=nina, project=self.shop).exists()
        )

    def test_members_invite_says_what_happened_to_the_name(self):
        """As ``invitations/`` (verification round 9), the name required"""
        nina = person("Nina", client=True)
        nina.full_name = ""
        nina.save()
        url = f"projects/{self.shop.pk}/members/invite/"
        for email, name, given in [
            (nina.email, "Nina Example", "set"),
            (self.cleo.email, "Cleopatra", "kept"),
            ("dora@example.net", "Dora Example", None),
        ]:
            with self.subTest(email):
                response = self.call(
                    self.ada, "post", url, {"email": email, "name": name}
                )
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(response.json()["name_given"], given)
        response = self.call(self.ada, "post", url, {"email": "eve@example.net"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "Enter a name.")
        response = self.call(
            self.ada, "post", url, {"email": "eve@example.net", "name": "  "}
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(email="eve@example.net").exists())

    def test_errors_per_row(self):
        response = self.call(
            self.ada,
            "post",
            "invitations/",
            {
                "people": [
                    {"email": "dora@example.net", "name": "Dora"},
                    {"email": "staff@example.net", "name": "S", "is_client": False},
                    {"email": "nope", "name": "Nope"},
                    {"email": "eve@example.net", "name": "Eve", "organization": "X"},
                    {"email": "fay@example.net"},
                ],
                "projects": [self.website.pk],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["errors"],
            [
                {"index": 2, "detail": "Enter a valid email address."},
                {"index": 3, "detail": "No such organization."},
                # Names are required (decided 2026-11-29 by the user,
                # verification round 9)
                {"index": 4, "detail": "Enter a name."},
            ],
        )
        # The own organization's staff: admins' (decided 2026-12-02 by the
        # user, verification round 12)
        Organization.objects.filter(pk=Organization.objects.own().pk).update(
            domains=["ours.example"]
        )
        response = self.call(
            self.ada,
            "post",
            "invitations/",
            {
                "people": [
                    {"email": "dora@example.net", "name": "Dora"},
                    {"email": "staff@ours.example", "name": "S", "is_client": False},
                ],
                "projects": [self.website.pk],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["errors"],
            [{"index": 1, "detail": "Only admins invite your own staff."}],
        )
        self.assertIn("staff@ours.example: Only admins", response.json()["detail"])
        self.assertFalse(User.objects.filter(email="dora@example.net").exists())
        self.assertEqual(mail.outbox, [])

    def test_projects_one_can_open(self):
        hidden = project("Hidden", all_access=False)
        response = self.call(
            self.ada,
            "post",
            "invitations/",
            {"people": [{"email": "dora@example.net"}], "projects": [hidden.pk]},
        )
        self.assertEqual(response.status_code, 404)

    def test_clients_and_externals_cant(self):
        pia = external()
        Membership.objects.create(project=self.website, user=pia)
        dora, _created = project_ops.invite(
            self.website, email="dora@example.net", actor=self.ada
        )
        for user in [self.cleo, pia]:
            for method, path in [
                ("post", "invitations/"),
                ("get", "invitations/"),
                ("post", f"invitations/{dora.pk}/resend/"),
                ("delete", f"invitations/{dora.pk}/"),
            ]:
                data = (
                    {
                        "people": [{"email": "x@example.net"}],
                        "projects": [self.website.pk],
                    }
                    if path == "invitations/" and method == "post"
                    else None
                )
                response = self.call(user, method, path, data)
                self.assertEqual(response.status_code, 403, (user, method, path))
        self.assertTrue(User.objects.filter(pk=dora.pk).exists())

    def test_staff_only_for_clients_and_externals_invitations(self):
        with self.captureOnCommitCallbacks(execute=True):
            fay, _created = project_ops.invite(
                self.website,
                email="fay@example.org",
                is_client=False,
                organization=Organization.objects.own(),
                actor=self.root,
            )
            # Externals: staff's (decided 2026-12-02, verification round 12)
            gus, _created = project_ops.invite(
                self.website, email="gus@example.org", is_client=False, actor=self.ada
            )
        self.assertEqual(
            self.call(self.ada, "post", f"invitations/{gus.pk}/resend/").status_code,
            200,
        )
        self.assertEqual(
            self.call(self.ada, "delete", f"invitations/{gus.pk}/").status_code, 200
        )
        self.assertFalse(User.objects.filter(pk=gus.pk).exists())
        self.assertEqual(
            self.call(self.ada, "post", f"invitations/{fay.pk}/resend/").status_code,
            403,
        )
        self.assertEqual(
            self.call(self.ada, "delete", f"invitations/{fay.pk}/").status_code, 403
        )
        self.assertTrue(User.objects.filter(pk=fay.pk).exists())
        # A kept account is deactivated
        ops.create_list(project=self.website, title="Launch", creator=fay, visible=True)
        response = self.call(self.root, "delete", f"invitations/{fay.pk}/")
        self.assertEqual(
            response.json(),
            {
                "removed_from": [self.website.pk],
                "removed_from_others": 0,
                "deleted": False,
                "deactivated": True,
            },
        )
        fay.refresh_from_db()
        self.assertFalse(fay.is_active)

    def test_list_resend_withdraw(self):
        with self.captureOnCommitCallbacks(execute=True):
            dora, _created = project_ops.invite(
                self.website, email="dora@example.net", actor=self.ada
            )
        mail.outbox = []
        data = self.call(self.root, "get", "invitations/").json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["email"], "dora@example.net")
        self.assertEqual(data[0]["invited_by"]["name"], "Ada Example")
        self.assertEqual(data[0]["project_ids"], [self.website.pk])
        response = self.call(self.root, "post", f"invitations/{dora.pk}/resend/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        response = self.call(self.root, "delete", f"invitations/{dora.pk}/")
        self.assertEqual(
            response.json(),
            {
                "removed_from": [self.website.pk],
                "removed_from_others": 0,
                "deleted": True,
                "deactivated": False,
            },
        )
        self.assertFalse(User.objects.filter(pk=dora.pk).exists())
        self.assertEqual(
            self.call(self.root, "delete", f"invitations/{dora.pk}/").status_code, 404
        )
        # LevelOverride rows went with the account
        self.assertFalse(LevelOverride.objects.filter(user_id=dora.pk).exists())


class WithdrawOnlyWhatInvitingCreatedTest(TestCase):
    """ "Withdraw" only for accounts inviting created; people activated with
    the mail (imported ones) get "Deactivate…" instead (decided 2026-11-28
    by the user, verification round 2)"""

    def setUp(self):
        from biwak.organizations import activation

        self.ada = person("Ada")
        self.website = project("Website", members=[self.ada])
        # Imported, waiting, then activated with the mail
        self.cleo = person("Cleo", client=True, is_active=False)
        Membership.objects.create(project=self.website, user=self.cleo)
        with self.captureOnCommitCallbacks(execute=True):
            activation.activate([self.cleo], actor=self.ada, mail=True)
            self.dora, _created = project_ops.invite(
                self.website, email="dora@example.net", actor=self.ada
            )
        self.cleo.refresh_from_db()
        mail.outbox = []

    def test_the_operation(self):
        self.assertTrue(self.cleo.is_invited)
        self.assertFalse(self.cleo.created_by_invitation)
        self.assertTrue(self.dora.created_by_invitation)
        self.assertTrue(project_ops.can_manage_invitation(self.ada, self.cleo))
        self.assertFalse(project_ops.can_withdraw_invitation(self.ada, self.cleo))
        self.assertTrue(project_ops.can_withdraw_invitation(self.ada, self.dora))
        with self.assertRaises(project_ops.InvitationError):
            project_ops.withdraw_invitation(self.cleo, actor=self.ada)
        self.assertTrue(self.website.is_member(self.cleo))

    def test_waiting_people_invited_again_arent_withdrawable(self):
        eve = person("Eve", client=True, is_active=False)
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite(self.website, email=eve.email, actor=self.ada)
        eve.refresh_from_db()
        self.assertTrue(eve.is_invited)
        self.assertFalse(project_ops.can_withdraw_invitation(self.ada, eve))

    def test_pages_offer_deactivate_instead(self):
        self.client.force_login(self.ada)
        withdraw = reverse("invitation_withdraw", args=[self.cleo.pk])
        deactivate = reverse("person_deactivate", args=[self.cleo.pk])
        for url in [
            reverse("person", args=[self.cleo.pk]),
            reverse("people") + "?invited=1",
            reverse("project_people", args=[self.website.pk]),
        ]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(
                    response, reverse("invitation_resend", args=[self.cleo.pk])
                )
                self.assertNotContains(response, withdraw)
                self.assertContains(response, deactivate)
        for url in [
            reverse("people") + "?invited=1",
            reverse("project_people", args=[self.website.pk]),
        ]:
            self.assertContains(
                self.client.get(url),
                reverse("invitation_withdraw", args=[self.dora.pk]),
            )
        self.assertEqual(self.client.get(withdraw).status_code, 404)
        self.assertEqual(self.client.post(withdraw).status_code, 404)
        self.assertTrue(self.website.is_member(self.cleo))

    def test_api(self):
        self.client.force_login(self.ada)
        response = self.client.delete(f"/api/v1/invitations/{self.cleo.pk}/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("deactivate", response.json()["detail"])
        self.assertTrue(self.website.is_member(self.cleo))
        data = self.client.get("/api/v1/invitations/").json()
        self.assertEqual(
            {row["person"]["id"]: row["withdrawable"] for row in data},
            {self.cleo.pk: False, self.dora.pk: True},
        )

    def test_api_follows_who_asks(self):
        """Like the pages' ``can_withdraw_invitation()``: staff withdraw
        clients' and externals' invitations, admins everybody's (decided
        2026-11-28 by the user, verification round 3; externals 2026-12-02)"""
        root = person("Root", is_admin=True)
        with self.captureOnCommitCallbacks(execute=True):
            erin, _created = project_ops.invite(
                self.website,
                email="erin@example.net",
                actor=root,
                is_client=False,
                organization=Organization.objects.own(),
            )
        self.assertTrue(erin.created_by_invitation)
        for user, withdrawable in [(self.ada, False), (root, True)]:
            with self.subTest(user=user):
                self.client.force_login(user)
                data = self.client.get("/api/v1/invitations/").json()
                rows = {row["person"]["id"]: row["withdrawable"] for row in data}
                self.assertEqual(rows[erin.pk], withdrawable)
                self.assertTrue(rows[self.dora.pk])

    def test_backfill(self):
        """Today's invitations stay withdrawable only when an invitation
        created the account: its insert in the audit log says so, and
        without one, the account isn't an import's"""
        import importlib

        from django.contrib.contenttypes.models import ContentType
        from django.db import connection
        from django.utils import timezone

        from biwak.audit.models import LoggedAction
        from biwak.importer.models import ImportedObject

        backfill = importlib.import_module(
            "biwak.accounts.migrations.0030_created_by_invitation"
        ).backfill

        def imported(user, basecamp_id):
            ImportedObject.objects.create(
                basecamp_id=basecamp_id,
                basecamp_type="Person",
                content_type=ContentType.objects.get_for_model(User),
                object_id=user.pk,
            )

        def no_audit_rows(user):
            LoggedAction.objects.filter(
                table_name="accounts_user", row_data__id=str(user.pk)
            ).delete()

        with self.captureOnCommitCallbacks(execute=True):
            fred, _created = project_ops.invite(
                self.website, email="fred@example.net", actor=self.ada
            )
        gina = person("Gina", client=True, invited_at=timezone.now())
        # Invited, met by the import later: the audit log's insert tells
        imported(self.dora, 1)
        # Invited, no audit log rows, not imported
        no_audit_rows(fred)
        # Imported and activated with the mail, no audit log rows
        imported(gina, 2)
        no_audit_rows(gina)
        User.objects.update(created_by_invitation=False)
        with connection.schema_editor() as schema_editor:
            backfill(None, schema_editor)
        self.assertEqual(
            set(
                User.objects.filter(created_by_invitation=True).values_list(
                    "email", flat=True
                )
            ),
            {"dora@example.net", "fred@example.net"},
        )


class ResendNowhereTest(TestCase):
    """Resending an invitation to somebody in no project (none that isn't
    archived) is refused, like activating with the mail (decided 2026-11-28
    by the user, verification round 2)"""

    def setUp(self):
        self.ada = person("Ada")
        self.website = project("Website", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            self.dora, _created = project_ops.invite(
                self.website, email="dora@example.net", actor=self.ada
            )
        Membership.objects.filter(user=self.dora).delete()
        mail.outbox = []

    def test_the_operation(self):
        with self.assertRaises(project_ops.InvitationError) as cm:
            project_ops.resend_invitation(self.dora, actor=self.ada)
        self.assertIn("isn't in any project", str(cm.exception))
        # An archived project counts as none
        archived = project("Old", members=[self.dora])
        archived.archived_at = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
        archived.save()
        with self.assertRaises(project_ops.InvitationError):
            project_ops.resend_invitation(self.dora, actor=self.ada)

    def test_the_page_hides_resend_and_refuses(self):
        self.client.force_login(self.ada)
        url = reverse("invitation_resend", args=[self.dora.pk])
        for page in [reverse("person", args=[self.dora.pk]), "/people/?invited=1"]:
            response = self.client.get(page)
            self.assertContains(response, "Invited, not signed in yet")
            self.assertNotContains(response, url)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, follow=True)
        self.assertContains(response, "isn&#x27;t in any project")
        self.assertEqual(len(mail.outbox), 0)

    def test_api(self):
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f"/api/v1/invitations/{self.dora.pk}/resend/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("isn't in any project", response.json()["detail"])
        self.assertEqual(len(mail.outbox), 0)


class ResendBouncedTest(TestCase):
    """Resending an invitation to an address that bounced says so, like
    activating with the mail, instead of "Sent again." (decided 2026-11-28
    by the user, verification round 3)"""

    def setUp(self):
        self.ada = person("Ada")
        self.website = project("Website", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            self.dora, _created = project_ops.invite(
                self.website, email="dora@example.net", actor=self.ada
            )
        User.objects.filter(pk=self.dora.pk).update(
            mail_undeliverable_at=dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
        )
        self.dora.refresh_from_db()
        mail.outbox = []
        self.bounced = "Mail to dora@example.net bounced: no invitation mail was sent."

    def test_the_operation(self):
        with (
            self.captureOnCommitCallbacks(execute=True),
            self.assertRaisesMessage(project_ops.InvitationError, self.bounced),
        ):
            project_ops.resend_invitation(self.dora, actor=self.ada)
        self.assertEqual(len(mail.outbox), 0)

    def test_the_page(self):
        self.client.force_login(self.ada)
        url = reverse("invitation_resend", args=[self.dora.pk])
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, follow=True)
        self.assertContains(response, "bounced: no invitation mail was sent.")
        self.assertNotContains(response, "Sent again.")
        self.assertEqual(len(mail.outbox), 0)

    def test_api(self):
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f"/api/v1/invitations/{self.dora.pk}/resend/")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], self.bounced)
        self.assertEqual(len(mail.outbox), 0)


class InvitationChangedMeanwhileTest(TestCase):
    """Withdrawing and resending decide on the person read again under
    their locks (found 2026-12-02, verification round 13: an account
    whose owner signed in meanwhile was deleted)"""

    def setUp(self):
        self.ada = person("Ada")
        self.website = project("Website", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people(
                [self.website],
                [{"email": "dora@example.net", "full_name": "Dora Example"}],
                actor=self.ada,
            )
        self.stale = User.objects.get(email="dora@example.net")
        mail.outbox = []

    def _signs_in_meanwhile(self):
        from django.utils import timezone

        from biwak.projects import locks

        with locks.meanwhile():
            User.objects.filter(pk=self.stale.pk).update(last_login=timezone.now())

    def test_withdrawing(self):
        self._signs_in_meanwhile()
        with self.assertRaisesMessage(
            project_ops.InvitationError, "Dora Example isn't invited anymore"
        ):
            project_ops.withdraw_invitation(self.stale, actor=self.ada)
        self.assertTrue(User.objects.filter(pk=self.stale.pk).exists())
        self.assertTrue(self.website.is_member(self.stale))

    def test_withdrawing_on_the_page(self):
        self.client.force_login(self.ada)
        url = reverse("invitation_withdraw", args=[self.stale.pk])
        with mock.patch(
            "biwak.projects.invitations.invitation_for", return_value=self.stale
        ):
            self._signs_in_meanwhile()
            response = self.client.post(url, follow=True)
        self.assertContains(response, "isn&#x27;t invited anymore")
        self.assertTrue(User.objects.filter(pk=self.stale.pk).exists())

    def test_resending(self):
        self._signs_in_meanwhile()
        with (
            self.captureOnCommitCallbacks(execute=True),
            self.assertRaisesMessage(
                project_ops.InvitationError, "Dora Example isn't invited anymore"
            ),
        ):
            project_ops.resend_invitation(self.stale, actor=self.ada)
        self.assertEqual(len(mail.outbox), 0)

    def test_made_own_staff_meanwhile(self):
        from biwak.projects import locks

        with locks.meanwhile():
            User.objects.filter(pk=self.stale.pk).update(
                is_client=False, organization=Organization.objects.own()
            )
        with self.assertRaisesMessage(
            project_ops.InvitationError, "Only admins manage invitations"
        ):
            project_ops.withdraw_invitation(self.stale, actor=self.ada)
        self.assertTrue(User.objects.filter(pk=self.stale.pk).exists())
