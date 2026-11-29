"""Inviting into a project archived after the request read it: refused
under the project's lock, nobody invited (found 2026-11-29, verification
round 9; specs/activation.md, "Inviting")"""

from django.test import TestCase

from biwak.accounts.models import APIToken, User
from biwak.items.test_checked_under_locks import meanwhile
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.test_utils import person, project


class InviteIntoArchivedMeanwhileTest(TestCase):
    def setUp(self):
        self.ada = person("Ada", is_admin=True)
        self.project = project(members=[self.ada])
        self.row = {"email": "dora@example.org", "full_name": "Dora Example"}

    def archive(self):
        project_ops.archive_project(
            Project.objects.get(pk=self.project.pk), actor=self.ada
        )

    def assertNobodyInvited(self):
        self.assertFalse(User.objects.filter(email="dora@example.org").exists())
        self.assertFalse(
            Membership.objects.filter(
                project=self.project, user__email="dora@example.org"
            ).exists()
        )

    def test_operation(self):
        stale = Project.objects.get(pk=self.project.pk)
        self.archive()
        with self.assertRaisesMessage(
            project_ops.InvitationErrors, "Website was archived meanwhile."
        ):
            project_ops.invite_people([stale], [self.row], actor=self.ada)
        self.assertNobodyInvited()

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        with meanwhile(project_ops, "invite_people", self.archive):
            response = self.client.post(
                "/api/v1/invitations/",
                {
                    "projects": [self.project.pk],
                    "people": [{"email": "dora@example.org", "name": "Dora Example"}],
                },
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("archived meanwhile", response.json()["detail"])
        self.assertNobodyInvited()
