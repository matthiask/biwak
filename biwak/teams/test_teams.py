"""Managing teams (specs/teams.md): the operations, the People page's
section, a team's page and its modals, the palette; own staff manage,
externals see, clients never do"""

import json
import re
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from biwak.accounts.models import User
from biwak.audit.models import LoggedAction
from biwak.items.test_lock_order import Race
from biwak.projects import locks
from biwak.teams import operations as team_ops
from biwak.teams.models import Team, TeamMember
from biwak.test_utils import external, person, project


class OperationsTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.pia = external("Pia")

    def test_create_update_delete(self):
        LoggedAction.objects.all().delete()
        team = team_ops.create_team(
            name="  Design   team ", members=[self.ada, self.cleo.pk], actor=self.ada
        )
        self.assertEqual(team.name, "Design team")
        self.assertEqual(set(team.members.all()), {self.ada, self.cleo})
        team_ops.update_team(
            team, name="Designers", members=[self.cleo, self.pia], actor=self.bob
        )
        team.refresh_from_db()
        self.assertEqual(team.name, "Designers")
        self.assertEqual(set(team.members.all()), {self.cleo, self.pia})
        # None leaves either alone
        team_ops.update_team(team, actor=self.bob)
        self.assertEqual(set(team.members.all()), {self.cleo, self.pia})
        team_ops.delete_team(team, actor=self.bob)
        self.assertFalse(Team.objects.exists())
        self.assertFalse(TeamMember.objects.exists())
        # In the audit log, both tables
        logged = {(a.table_name, a.action) for a in LoggedAction.objects.all()}
        self.assertLessEqual(
            {
                ("teams_team", "I"),
                ("teams_team", "U"),
                ("teams_team", "D"),
                ("teams_teammember", "I"),
                ("teams_teammember", "D"),
            },
            logged,
        )

    def test_names_are_unique_ignoring_case(self):
        team_ops.create_team(name="Design", actor=self.ada)
        with self.assertRaises(ValidationError):
            team_ops.create_team(name="design ", actor=self.ada)
        with self.assertRaises(ValidationError):
            team_ops.create_team(name="  ", actor=self.ada)
        other = team_ops.create_team(name="Other", actor=self.ada)
        with self.assertRaises(ValidationError):
            team_ops.update_team(other, name="DESIGN", actor=self.ada)
        # Keeping its own name is fine
        team_ops.update_team(other, name="other", actor=self.ada)

    def test_unknown_people_are_refused(self):
        with self.assertRaises(ValidationError):
            team_ops.create_team(name="Design", members=[999999], actor=self.ada)
        self.assertFalse(Team.objects.exists())

    def test_only_own_staff_manage(self):
        team = team_ops.create_team(name="Design", actor=self.ada)
        for actor in (self.pia, self.cleo):
            with self.assertRaises(PermissionError):
                team_ops.create_team(name="Other", actor=actor)
            with self.assertRaises(PermissionError):
                team_ops.update_team(team, name="Other", actor=actor)
            with self.assertRaises(PermissionError):
                team_ops.delete_team(team, actor=actor)

    def test_deleting_a_person_removes_them(self):
        team = team_ops.create_team(
            name="Design", members=[self.ada, self.bob], actor=self.ada
        )
        self.bob.is_active = False
        self.bob.save()
        # Deactivating keeps them
        self.assertEqual(set(team.members.all()), {self.ada, self.bob})
        self.bob.delete()
        self.assertEqual(set(team.members.all()), {self.ada})


def palette_data(response):
    match = re.search(
        r'<script id="wb-palette-data" type="application/json">(.*?)</script>',
        response.content.decode(),
        re.DOTALL,
    )
    return json.loads(match[1])


def page_labels(response):
    return [
        a["label"] for a in palette_data(response)["actions"] if a["group"] == "page"
    ]


class PagesTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.dora = person("Dora", client=True, organization="Other Client Ltd")
        self.pia = external("Pia")
        project(members=[self.pia, self.cleo])
        self.team = team_ops.create_team(
            name="Design team", members=[self.bob, self.cleo, self.dora], actor=self.ada
        )

    def test_people_page_as_own_staff(self):
        self.client.force_login(self.ada)
        response = self.client.get(reverse("people"))
        self.assertContains(response, 'id="teams"')
        self.assertContains(response, "Design team")
        self.assertContains(response, reverse("team_create"))
        self.assertIn("New team", page_labels(response))
        # Not under the filters
        response = self.client.get(reverse("people") + "?inactive=1")
        self.assertNotContains(response, "Design team")

    def test_people_page_marks_people_who_left(self):
        """ "(inactive)" after them, as everywhere people show
        (specs/handover.md, verification round 37)"""
        self.bob.is_active = False
        self.bob.save()
        self.client.force_login(self.ada)
        response = self.client.get(reverse("people"))
        section = response.content.decode().split('id="teams"')[1]
        self.assertRegex(section, r"Bob Example</a>\s*<span[^>]*>\(inactive\)</span>")
        self.assertNotRegex(section, r"Cleo Example</a>\s*<span[^>]*>\(inactive\)")

    def test_people_page_as_external(self):
        """Externals see the teams with the members they may know, and can't
        manage them"""
        self.client.force_login(self.pia)
        response = self.client.get(reverse("people"))
        self.assertContains(response, "Design team")
        self.assertNotContains(response, reverse("team_create"))
        self.assertNotIn("New team", page_labels(response))
        section = response.content.decode().split('id="teams"')[1]
        self.assertIn("Cleo", section)
        self.assertNotIn("Dora", section)
        response = self.client.get(self.team.get_absolute_url())
        self.assertContains(response, "Cleo Example")
        self.assertNotContains(response, "Dora")
        self.assertNotContains(response, reverse("team_edit", args=[self.team.pk]))
        for url in (
            reverse("team_create"),
            reverse("team_edit", args=[self.team.pk]),
            reverse("team_delete", args=[self.team.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("team_delete", args=[self.team.pk])).status_code,
            403,
        )
        self.assertTrue(Team.objects.exists())

    def test_clients_never_see_teams(self):
        self.client.force_login(self.cleo)
        response = self.client.get(reverse("people"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Design team")
        self.assertNotContains(response, 'id="teams"')
        for url in (
            self.team.get_absolute_url(),
            reverse("team_create"),
            reverse("team_edit", args=[self.team.pk]),
            reverse("team_delete", args=[self.team.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(
            self.client.post(reverse("team_delete", args=[self.team.pk])).status_code,
            404,
        )

    def test_team_page_and_palette(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.team.get_absolute_url())
        self.assertContains(response, "Design team")
        self.assertContains(response, "Dora Example")
        self.assertContains(response, reverse("team_edit", args=[self.team.pk]))
        self.assertEqual(page_labels(response), ["Edit", "Delete"])
        # No "Team" badge in the heading (decided 2026-12-13 by the user)
        self.assertContains(response, '<h1 class="wb-title">Design team</h1>')

    def test_create_in_a_modal(self):
        self.client.force_login(self.ada)
        response = self.client.get(reverse("team_create"), headers={"HX-Modal": "1"})
        self.assertContains(response, "data-people-picker")
        # No teams in the team's own picker
        self.assertNotContains(response, "data-teams")
        response = self.client.post(
            reverse("team_create"),
            {"name": "Writers", "members": [self.ada.pk, self.dora.pk]},
        )
        team = Team.objects.get(name="Writers")
        self.assertRedirects(response, team.get_absolute_url())
        self.assertEqual(set(team.members.all()), {self.ada, self.dora})
        # A taken name is the form's error
        response = self.client.post(
            reverse("team_create"), {"name": "design TEAM", "members": []}
        )
        self.assertContains(response, "There is a team called")

    def test_edit_and_delete(self):
        self.client.force_login(self.bob)
        response = self.client.post(
            reverse("team_edit", args=[self.team.pk]),
            {"name": "Designers", "members": [self.ada.pk]},
        )
        self.assertRedirects(response, self.team.get_absolute_url())
        self.team.refresh_from_db()
        self.assertEqual(self.team.name, "Designers")
        self.assertEqual(list(self.team.members.all()), [self.ada])
        response = self.client.get(reverse("team_delete", args=[self.team.pk]))
        self.assertContains(response, "Delete Designers?")
        response = self.client.post(reverse("team_delete", args=[self.team.pk]))
        self.assertRedirects(response, reverse("people") + "#teams")
        self.assertFalse(Team.objects.exists())

    def test_a_member_deleted_meanwhile(self):
        """The form's error on the members, naming them (found 2026-12-04,
        the risks of verification round 15)"""
        nina = person("Nina", client=True)
        real = team_ops._people

        def deleted(members):
            User.objects.filter(pk=nina.pk).delete()
            return real(members)

        self.client.force_login(self.bob)
        with mock.patch.object(team_ops, "_people", deleted):
            response = self.client.post(
                reverse("team_edit", args=[self.team.pk]),
                {"name": "Designers", "members": [self.ada.pk, nina.pk]},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].errors,
            {
                "members": [
                    (
                        "The account of Nina Example, Example Client Ltd"
                        " was deleted meanwhile."
                    )
                ]
            },
        )
        self.team.refresh_from_db()
        self.assertEqual(self.team.name, "Design team")


class NameRaceTest(TransactionTestCase):
    """Found 2026-12-04, the risks of verification round 16: the name was
    checked without a lock, one name twice at the same moment was a 500
    (the constraint)"""

    def test_one_name_twice(self):
        ada = person("Ada")
        other = team_ops.create_team(name="Other", actor=ada)
        for second in [
            lambda: team_ops.create_team(name="design", actor=ada),
            lambda: team_ops.update_team(
                Team.objects.get(pk=other.pk), name="DESIGN", actor=ada
            ),
        ]:
            Team.objects.filter(name="Design").delete()
            race = Race(lambda: team_ops.create_team(name="Design", actor=ada), second)
            self.assertNotIn("first", race.errors)
            self.assertIsInstance(race.errors["second"], ValidationError)
            self.assertIn("There is a team called", race.errors["second"].messages[0])
        other.refresh_from_db()
        self.assertEqual(other.name, "Other")


class DeletedMeanwhileTest(TestCase):
    """A team deleted after the request read it: renaming saved nothing
    (``NotUpdated``), changing only its members failed at the commit, both
    500s (found 2026-12-04, verification round 17). Now gone, a 410
    saying so."""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.team = team_ops.create_team(name="Design", members=[], actor=self.ada)
        self.client.force_login(self.ada)
        real = team_ops.update_team

        def update_team(team, **kwargs):
            with locks.meanwhile():
                Team.objects.filter(pk=team.pk).delete()
            return real(team, **kwargs)

        self.deleted = mock.patch.object(team_ops, "update_team", update_team)

    def test_renaming_on_the_page(self):
        with self.deleted:
            response = self.client.post(
                reverse("team_edit", args=[self.team.pk]),
                {"name": "Design 2", "members": [self.bob.pk]},
            )
        self.assertContains(response, "Design was deleted meanwhile.", status_code=410)

    def test_members_in_the_api(self):
        with self.deleted:
            response = self.client.patch(
                f"/api/v1/teams/{self.team.pk}/",
                {"members": [self.bob.pk]},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json(), {"detail": "Design was deleted meanwhile."})
        self.assertFalse(TeamMember.objects.filter(team_id=self.team.pk))


class DeletingMeanwhileTest(TestCase):
    """Deleting a team deleted after the request read it: two deletes at
    once both "succeeded", the API's read twice was a 500 in between
    (found 2026-12-05, the risks of verification round 18). Now gone, a
    410 saying so, as for changing it."""

    def setUp(self):
        self.ada = person("Ada")
        self.team = team_ops.create_team(name="Design", members=[], actor=self.ada)
        self.client.force_login(self.ada)
        real = team_ops.delete_team

        def delete_team(team, **kwargs):
            with locks.meanwhile():
                Team.objects.filter(pk=team.pk).delete()
            return real(team, **kwargs)

        self.deleted = mock.patch.object(team_ops, "delete_team", delete_team)

    def test_on_the_page(self):
        with self.deleted:
            response = self.client.post(reverse("team_delete", args=[self.team.pk]))
        self.assertContains(response, "Design was deleted meanwhile.", status_code=410)

    def test_in_the_api(self):
        with self.deleted:
            response = self.client.delete(f"/api/v1/teams/{self.team.pk}/")
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json(), {"detail": "Design was deleted meanwhile."})


class DeleteWhileChangingTest(TransactionTestCase):
    """Deleting a team while its members are saved was a 500 at the commit:
    the delete didn't lock the team's row (found 2026-12-05, verification
    round 18)"""

    def test_deleting_a_team_whose_members_change_at_once(self):
        ada = person("Ada")
        bob = person("Bob")
        team = team_ops.create_team(name="Design", members=[ada], actor=ada)
        race = Race(
            lambda: team_ops.update_team(
                Team.objects.get(pk=team.pk), members=[ada, bob], actor=ada
            ),
            lambda: team_ops.delete_team(Team.objects.get(pk=team.pk), actor=ada),
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(Team.objects.filter(pk=team.pk))
