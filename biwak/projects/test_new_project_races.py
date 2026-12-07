"""'New project' with people and invitations meeting other changes of the
same people and organizations (found 2026-12-05, verification round 18)"""

from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import User
from biwak.items.test_lock_order import Race
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects.models import Project
from biwak.test_utils import organization, person, project


def new_project(organizations, *rows):
    """The second step of "New project" with ``rows`` to invite"""
    data = {
        "name": "Camp",
        "is_all_access": "on",
        "color": "",
        "step": "people",
        "organizations": [org.pk for org in organizations],
        "people": [],
        "invite-TOTAL_FORMS": str(len(rows)),
        "invite-INITIAL_FORMS": "0",
    }
    for index, row in enumerate(rows):
        for field, value in row.items():
            data[f"invite-{index}-{field}"] = value
    return data


@override_settings(CHECK_LOCK_ORDER=False)
class NewProjectRowsWhileMergedTest(TransactionTestCase):
    def test_a_new_and_an_existing_person_while_their_organization_is_merged(self):
        """Each row was its own ``invite()``: a new person's row took the
        organization's row (``FOR KEY SHARE``) before the next row locked
        an existing person's; the merge locks its people's rows, then the
        organization's: a deadlock. All the rows are one invitation now,
        the existing people's rows locked before any organization's."""
        ada = person("Ada", is_admin=True)
        ltd = organization("Example Ltd", domains=["ltd.example"])
        ag = organization("Example AG")
        person("Cleo", client=True, organization=ltd)
        client = Client()
        client.force_login(ada)
        responses = []
        race = Race(
            lambda: responses.append(
                client.post(
                    "/projects/new/",
                    new_project(
                        [ltd],
                        {
                            "email": "dora@ltd.example",
                            "full_name": "Dora Example",
                            "organization": ltd.pk,
                        },
                        {"email": "cleo@example.org", "full_name": "Cleo Example"},
                    ),
                )
            ),
            lambda: org_ops.merge(Organization.objects.get(pk=ltd.pk), ag, actor=ada),
            # Dora created, her organization locked
            pause="biwak.accounts.models.UserManager.create_user",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 302)
        self.assertEqual(User.objects.get(email="dora@ltd.example").organization, ag)

    def test_a_member_and_an_existing_person_while_their_organization_is_merged(self):
        """The people picked were added before the rows were invited, each
        locking its row: a member's row before a lower one of the rows
        while the merge locks them in id order, a deadlock. All the
        people's rows are locked at the start, in one id order."""
        ada = person("Ada", is_admin=True)
        ltd = organization("Example Ltd")
        ag = organization("Example AG")
        person("Cleo", client=True, organization=ltd)
        bob = person("Bob", client=True, organization=ltd)
        client = Client()
        client.force_login(ada)
        data = new_project(
            [ltd], {"email": "cleo@example.org", "full_name": "Cleo Example"}
        )
        responses = []
        race = Race(
            lambda: responses.append(
                client.post("/projects/new/", {**data, "people": [bob.pk]})
            ),
            lambda: org_ops.merge(Organization.objects.get(pk=ltd.pk), ag, actor=ada),
            # Bob added
            pause="biwak.projects.operations.tell_added",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(responses[0].status_code, 302)
        camp = Project.objects.get(name="Camp")
        self.assertEqual(
            {m.user.email for m in camp.memberships.all()},
            {ada.email, bob.email, "cleo@example.org"},
        )


class NewProjectInvitesWaitingTest(TestCase):
    def test_a_waiting_person_in_a_new_projects_rows(self):
        ada = person("Ada", is_admin=True)
        example = organization("Example Ltd", domains=["example.com"])
        wanda = User.objects.create_user(
            "wanda@example.com",
            full_name="Wanda Example",
            is_client=True,
            organization=example,
            is_active=False,
        )
        project("Old", members=[wanda], all_access=False)
        self.client.force_login(ada)
        response = self.client.post(
            "/projects/new/",
            new_project(
                [example],
                {"email": "wanda@example.com", "full_name": "Wanda Example"},
            ),
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Project.objects.get(name="Camp").memberships.filter(user=wanda))


class RowErrorsTest(TestCase):
    def test_a_refused_row(self):
        """All the rows are one invitation: a refused row says so on the
        row, as on the invite page, and nothing is created"""
        ada = person("Ada", is_admin=True)
        example = organization("Example Ltd", domains=["example.com"])
        User.objects.create_user(
            "lea@example.com",
            full_name="Lea Example",
            is_client=True,
            organization=example,
            is_active=False,
            left_at=timezone.now(),
        )
        self.client.force_login(ada)
        response = self.client.post(
            "/projects/new/",
            new_project(
                [example],
                {"email": "dora@example.com", "full_name": "Dora Example"},
                {"email": "lea@example.com", "full_name": "Lea Example"},
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Nobody has been invited: correct the rows marked below."
        )
        self.assertContains(
            response, "This person has been deactivated: activate them first."
        )
        self.assertFalse(Project.objects.filter(name="Camp"))
        self.assertFalse(User.objects.filter(email="dora@example.com"))


class PickedGoneMeanwhileTest(TestCase):
    """A person picked, deactivated or their invitation withdrawn between
    the form and the save, is an error on the people picked, nothing
    created (decided 2026-12-07 by the user, verification round 19: the
    whole request was a 410)"""

    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        self.ltd = organization("Example Ltd")
        self.cleo = person("Cleo", client=True, organization=self.ltd)
        self.client.force_login(self.ada)

    def post(self, meanwhile):
        from unittest import mock

        from biwak.projects import locks, operations as project_ops

        original = project_ops.lock_invitation

        def locking(*args, **kwargs):
            with locks.meanwhile():
                meanwhile()
            return original(*args, **kwargs)

        with mock.patch.object(project_ops, "lock_invitation", locking):
            return self.client.post(
                "/projects/new/",
                {**new_project([self.ltd]), "people": [self.cleo.pk]},
            )

    def test_deactivated(self):
        from biwak.organizations import activation

        response = self.post(lambda: activation.deactivate([self.cleo], actor=self.ada))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].errors["people"],
            ["Cleo Example, Example Ltd has been deactivated meanwhile."],
        )
        self.assertFalse(Project.objects.filter(name="Camp"))

    def test_withdrawn(self):
        response = self.post(lambda: User.objects.filter(pk=self.cleo.pk).delete())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].errors["people"],
            ["The account of Cleo Example, Example Ltd was deleted meanwhile."],
        )
        self.assertFalse(Project.objects.filter(name="Camp"))
