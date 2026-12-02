"""Filtering by a team (specs/teams.md, "Filtering by a team"): the
activity by what the members did, through the pages, the API and the CLI;
own staff, externals (the members they may know) and clients (no filter,
nothing about teams)"""

import json

from django.test import TestCase

from biwak import test_cli
from biwak.activity.models import Action, Event
from biwak.activity.operations import record
from biwak.items import operations as ops
from biwak.items.models import Assignment
from biwak.projects.models import Membership
from biwak.teams import operations as team_ops
from biwak.test_utils import external, person, project


class TeamBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ada = person("Ada")
        cls.bob = person("Bob")
        cls.cleo = person("Cleo", client=True)
        cls.dora = person("Dora", client=True, organization="Other Client Ltd")
        cls.pia = external("Pia")
        cls.project = project(members=[cls.ada, cls.bob, cls.cleo, cls.pia, cls.dora])
        cls.shared = ops.create_list(
            project=cls.project, title="Shared", creator=cls.ada, visible=True
        )
        cls.team = team_ops.create_team(
            name="Design team", members=[cls.bob, cls.cleo, cls.dora], actor=cls.ada
        )

    def api(self, user, path, **params):
        self.client.force_login(user)
        return self.client.get(f"/api/v1/{path}", params)


class FeedTest(TeamBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        Event.objects.all().delete()
        for who, title in [
            (cls.ada, "By Ada"),
            (cls.bob, "By Bob"),
            (cls.cleo, "By Cleo"),
            (cls.dora, "By Dora"),
        ]:
            todo = ops.create_todo(todolist=cls.shared, title=title, creator=cls.ada)
            record(actor=who, action=Action.EDITED, project=cls.project, item=todo)
        Event.objects.exclude(action=Action.EDITED).delete()
        # Dora left the project: Pia doesn't share one with her any more
        Membership.objects.filter(user=cls.dora).delete()

    def titles(self, user, url="/feed/", **params):
        self.client.force_login(user)
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return {
            title
            for title in ["By Ada", "By Bob", "By Cleo", "By Dora"]
            if title in response.text
        }

    def test_own_staff_see_what_the_members_did(self):
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk), {"By Bob", "By Cleo", "By Dora"}
        )
        self.assertEqual(
            self.titles(
                self.ada, f"/projects/{self.project.pk}/feed/", team=self.team.pk
            ),
            {"By Bob", "By Cleo", "By Dora"},
        )
        # With the person filter: both
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk, person=self.bob.pk), {"By Bob"}
        )
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk, person=self.ada.pk), set()
        )
        response = self.client.get("/feed/")
        self.assertContains(response, "All teams")
        self.assertContains(
            response, f'<option value="{self.team.pk}">Design team</option>'
        )
        # Counted on phones' "Filters"
        response = self.client.get("/feed/", {"team": self.team.pk})
        self.assertContains(response, 'wb-tone-neutral">1</span>')
        # An unknown team is ignored, the field says so
        self.assertEqual(
            self.titles(self.ada, team=999999),
            {"By Ada", "By Bob", "By Cleo", "By Dora"},
        )

    def test_externals_filter_by_the_members_they_may_know(self):
        # Dora's event is in Pia's project, but Pia may not know her now
        self.assertEqual(
            self.titles(self.pia), {"By Ada", "By Bob", "By Cleo", "By Dora"}
        )
        self.assertEqual(
            self.titles(self.pia, team=self.team.pk), {"By Bob", "By Cleo"}
        )
        response = self.api(self.pia, "feed/", team_id=self.team.pk)
        self.assertEqual(
            {event["actor"]["id"] for event in response.json()["results"]},
            {self.bob.pk, self.cleo.pk},
        )

    def test_clients_get_no_filter(self):
        self.client.force_login(self.cleo)
        response = self.client.get("/feed/", {"team": self.team.pk})
        self.assertNotContains(response, "Design team")
        self.assertNotContains(response, 'name="team"')
        self.assertNotContains(response, "All teams")
        # Ignored, like the fields clients don't have
        self.assertEqual(
            self.titles(self.cleo, team=self.team.pk),
            {"By Ada", "By Bob", "By Cleo", "By Dora"},
        )
        for path in ["feed/", f"projects/{self.project.pk}/feed/"]:
            response = self.api(self.cleo, path, team_id=self.team.pk)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("Design", response.text)

    def test_no_teams_no_field(self):
        self.team.delete()
        self.client.force_login(self.ada)
        self.assertNotContains(self.client.get("/feed/"), 'name="team"')

    def test_last_team_deleted(self):
        """A remembered team after the last one was deleted (verification
        round 12): the field comes back with its error, so the remembered
        filter is dropped (frontend/filters.js)"""
        pk = self.team.pk
        self.team.delete()
        self.client.force_login(self.ada)
        response = self.client.get("/feed/", {"team": pk})
        self.assertContains(response, 'name="team"')
        self.assertContains(response, 'aria-invalid="true"')

    def test_api(self):
        response = self.api(self.ada, "feed/", team_id=self.team.pk)
        self.assertEqual(
            {event["actor"]["id"] for event in response.json()["results"]},
            {self.bob.pk, self.cleo.pk, self.dora.pk},
        )
        response = self.api(
            self.ada, f"projects/{self.project.pk}/feed/", team_id=self.team.pk
        )
        self.assertEqual(len(response.json()["results"]), 3)
        response = self.api(
            self.ada, f"people/{self.bob.pk}/feed/", team_id=self.team.pk
        )
        self.assertEqual(len(response.json()["results"]), 1)
        # Unknown teams are a 404, like unknown people
        self.assertEqual(self.api(self.ada, "feed/", team_id=999999).status_code, 400)


class FeedCLITest(test_cli.CLITest):
    def test_feed_by_team(self):
        bob = person("Bob")
        Membership.objects.create(project=self.project, user=bob)
        team = team_ops.create_team(name="Design team", members=[bob], actor=self.ada)
        for who, title in [(self.ada, "By Ada"), (bob, "By Bob")]:
            todo = ops.create_todo(todolist=self.list, title=title, creator=who)
            record(actor=who, action=Action.EDITED, project=self.project, item=todo)
        data = json.loads(self.biwak("feed", "--team", team.pk, "--json").stdout)
        self.assertEqual({event["actor"]["id"] for event in data}, {bob.pk})
        output = self.biwak("feed", "--team", team.pk).output
        self.assertIn("By Bob", output)
        self.assertNotIn("By Ada", output)


class TodosTest(TeamBase):
    """To-dos with at least one of the team's members assigned"""

    TITLES = ["For Ada", "For Bob", "For Cleo and Ada", "For Dora", "Unassigned"]
    TEAM = {"For Bob", "For Cleo and Ada", "For Dora"}

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for title, people in [
            ("For Ada", [cls.ada]),
            ("For Bob", [cls.bob]),
            ("For Cleo and Ada", [cls.cleo, cls.ada]),
            ("For Dora", [cls.dora]),
            ("Unassigned", []),
        ]:
            ops.create_todo(
                todolist=cls.shared, title=title, creator=cls.ada, assignees=people
            )
        # Dora left the project and stays assigned: Pia may not know her
        Membership.objects.filter(user=cls.dora).delete()

    def titles(self, user, url="/todos/", **params):
        self.client.force_login(user)
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return {title for title in self.TITLES if title in response.text}

    def test_own_staff(self):
        list_url = self.shared.get_absolute_url()
        # Across projects a team means anybody's, not only mine
        self.assertEqual(self.titles(self.ada, team=self.team.pk), self.TEAM)
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk, assignee="me"),
            {"For Cleo and Ada"},
        )
        self.assertEqual(
            self.titles(
                self.ada, f"/projects/{self.project.pk}/todos/", team=self.team.pk
            ),
            self.TEAM,
        )
        self.assertEqual(self.titles(self.ada, list_url, team=self.team.pk), self.TEAM)
        self.assertEqual(
            self.titles(self.ada, list_url, team=self.team.pk, view="board"),
            self.TEAM,
        )
        # Assigned by me to one of them
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk, assigned_by="me"), self.TEAM
        )
        response = self.client.get("/todos/")
        self.assertContains(response, "All teams")
        self.assertContains(
            response, f'<option value="{self.team.pk}">Design team</option>'
        )
        response = self.client.get(list_url, {"team": self.team.pk})
        self.assertContains(response, "Team: Design team")
        # Unknown teams show an error and no to-dos
        self.assertEqual(self.titles(self.ada, team=999999), set())
        self.assertEqual(self.titles(self.ada, list_url, team=999999), set())

    def test_last_team_deleted(self):
        """A remembered team after the last one was deleted (verification
        round 12) shows an error and no to-dos, never everybody's"""
        pk = self.team.pk
        self.team.delete()
        list_url = self.shared.get_absolute_url()
        for url in ["/todos/", f"/projects/{self.project.pk}/todos/", list_url]:
            self.assertEqual(self.titles(self.ada, url, team=pk), set())
            response = self.client.get(url, {"team": pk})
            self.assertContains(response, 'name="team"')
            self.assertContains(response, 'aria-invalid="true"')
        # Without a team in the query, no field
        self.assertNotContains(self.client.get("/todos/"), 'name="team"')

    def test_assigned_by_me_to_the_assignee_and_one_of_the_team(self):
        """With an assignee: assigned by me to them, and one of the team
        assigned, by anybody (decided 2026-12-02 by the user, verification
        round 12: one assignment by me to both found nothing)"""
        cleo = Assignment.objects.get(
            todo__item__title="For Cleo and Ada", user=self.cleo
        )
        cleo.assigned_by = self.bob
        cleo.save()
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk, assigned_by="me", assignee="me"),
            {"For Cleo and Ada"},
        )
        self.assertEqual(
            self.titles(
                self.ada, team=self.team.pk, assigned_by="me", assignee=self.ada.pk
            ),
            {"For Cleo and Ada"},
        )
        # Not assigned by me to the assignee
        self.assertEqual(
            self.titles(
                self.ada, team=self.team.pk, assigned_by="me", assignee=self.cleo.pk
            ),
            set(),
        )
        response = self.api(
            self.ada, "todos/", team_id=self.team.pk, assigned_by="me", assignee="me"
        )
        self.assertEqual(
            {t["title"] for t in response.json()["results"]}, {"For Cleo and Ada"}
        )

    def test_assigned_by_me_counts_assignments_to_the_team(self):
        Assignment.objects.filter(user=self.bob).update(assigned_by=self.cleo)
        self.assertEqual(
            self.titles(self.ada, team=self.team.pk, assigned_by="me"),
            {"For Cleo and Ada", "For Dora"},
        )

    def test_externals_filter_by_the_members_they_may_know(self):
        known = {"For Bob", "For Cleo and Ada"}
        self.assertEqual(self.titles(self.pia, team=self.team.pk), known)
        self.assertEqual(
            self.titles(self.pia, self.shared.get_absolute_url(), team=self.team.pk),
            known,
        )
        response = self.api(self.pia, "todos/", team_id=self.team.pk)
        self.assertEqual({t["title"] for t in response.json()["results"]}, known)

    def test_clients_get_no_filter(self):
        list_url = self.shared.get_absolute_url()
        for url in ["/todos/", list_url]:
            self.client.force_login(self.cleo)
            response = self.client.get(url, {"team": self.team.pk})
            self.assertNotContains(response, "Design team")
            self.assertNotContains(response, 'name="team"')
            self.assertNotContains(response, "All teams")
        # Ignored, like the fields clients don't have: theirs across projects
        self.assertEqual(
            self.titles(self.cleo, team=self.team.pk), {"For Cleo and Ada"}
        )
        self.assertEqual(
            self.titles(self.cleo, list_url, team=self.team.pk), set(self.TITLES)
        )
        for path in [
            "todos/",
            f"lists/{self.shared.pk}/todos/",
            f"lists/{self.shared.pk}/todos/completed/",
        ]:
            response = self.api(self.cleo, path, team_id=self.team.pk)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("Design", response.text)

    def test_api(self):
        response = self.api(self.ada, "todos/", team_id=self.team.pk)
        self.assertEqual({t["title"] for t in response.json()["results"]}, self.TEAM)
        path = f"lists/{self.shared.pk}/todos/"
        response = self.api(self.ada, path, team_id=self.team.pk)
        self.assertEqual({t["title"] for t in response.json()}, self.TEAM)
        response = self.api(self.ada, path, team_id=self.team.pk, assignee="me")
        self.assertEqual({t["title"] for t in response.json()}, {"For Cleo and Ada"})
        self.assertEqual(self.api(self.ada, "todos/", team_id=999999).status_code, 400)


class TodosCLITest(test_cli.CLITest):
    def test_todos_by_team(self):
        bob = person("Bob")
        Membership.objects.create(project=self.project, user=bob)
        team = team_ops.create_team(name="Design team", members=[bob], actor=self.ada)
        for title, people in [("For Ada", [self.ada]), ("For Bob", [bob])]:
            ops.create_todo(
                todolist=self.list, title=title, creator=self.ada, assignees=people
            )
        for args in [[], ["--list", self.list.pk]]:
            output = self.biwak("todos", "--team", team.pk, *args).output
            self.assertIn("For Bob", output)
            self.assertNotIn("For Ada", output)
        data = json.loads(self.biwak("todos", "--team", team.pk, "--json").stdout)
        self.assertEqual([todo["title"] for todo in data], ["For Bob"])
