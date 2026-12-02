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
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("Design", response.text)

    def test_no_teams_no_field(self):
        self.team.delete()
        self.client.force_login(self.ada)
        self.assertNotContains(self.client.get("/feed/"), 'name="team"')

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
        self.assertEqual(self.api(self.ada, "feed/", team_id=999999).status_code, 404)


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
