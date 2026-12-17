"""What an integration reaches and where it's left out
(specs/integrations.md): its projects as staff, through every entry point
of the API; never picked, told, mailed or counted as staff; no sign-in"""

import datetime as dt

from django.test import TestCase
from django.utils import timezone

from biwak.accounts.models import APIToken, User
from biwak.activity import mentions, notify
from biwak.activity.models import Notification, Subscription
from biwak.checkins import operations as checkin_ops
from biwak.checkins.support import MONDAY_9, at
from biwak.items import operations as ops, stale
from biwak.items.models import Item
from biwak.organizations import activation
from biwak.projects.all_projects import all_projects
from biwak.teams import operations as team_ops
from biwak.test_utils import integration, person, project


class Base(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.tool = integration()
        # Its project, all-access, with a client
        self.website = project("Website", members=[self.ada, self.cleo, self.tool])
        # An all-access project it isn't in, and a limited one
        self.shop = project("Shop", members=[self.ada])
        self.payroll = project("Payroll", members=[self.ada], all_access=False)
        self.internal = ops.create_list(
            project=self.website, title="Internal", creator=self.ada
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Giraffe secret", creator=self.ada
        )
        self.elsewhere = [
            ops.create_todo(
                todolist=ops.create_list(project=p, title="List", creator=self.ada),
                title=f"Giraffe in {p.name}",
                creator=self.ada,
            )
            for p in (self.shop, self.payroll)
        ]
        _token, secret = APIToken.create_for(
            user=self.tool, title="Workbench", access="write"
        )
        self.headers = {"authorization": f"Bearer {secret}"}

    def get(self, path, **params):
        return self.client.get(f"/api/v1/{path}", params, headers=self.headers)

    def send(self, method, path, data=None):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers=self.headers,
        )


class ReachTest(Base):
    def test_its_projects_internal_items_too_nothing_else(self):
        self.assertEqual({p["name"] for p in self.get("projects/").json()}, {"Website"})
        self.assertEqual(self.get(f"todos/{self.secret.pk}/").status_code, 200)
        for todo in self.elsewhere:
            with self.subTest(todo.project.name):
                self.assertEqual(self.get(f"todos/{todo.pk}/").status_code, 404)
                self.assertEqual(
                    self.get(f"projects/{todo.project_id}/").status_code, 404
                )
                self.assertEqual(
                    self.get(f"projects/{todo.project_id}/members/").status_code, 404
                )
        self.assertEqual(
            list(
                Item.objects.visible_to(self.tool).filter(title__startswith="Giraffe")
            ),
            [self.secret],
        )

    def test_the_feed_and_search(self):
        titles = {
            event["item"]["title"]
            for event in self.get("feed/").json()["results"]
            if event.get("item")
        }
        self.assertIn("Giraffe secret", titles)
        self.assertFalse({"Giraffe in Shop", "Giraffe in Payroll"} & titles)
        found = {r["title"] for r in self.get("search/", q="giraffe").json()["results"]}
        self.assertEqual(found, {"Giraffe secret"})

    def test_people_and_members(self):
        members = {
            m["name"] for m in self.get(f"projects/{self.website.pk}/members/").json()
        }
        self.assertEqual(
            members, {"Ada Example", "Cleo Example", "Newsletter outreach"}
        )
        # Not the own staff's list of everybody
        self.assertEqual(self.get("people/").status_code, 403)
        # The people of its project, nobody else
        stranger = person("Zed", client=True, organization="Other Ltd")
        self.assertEqual(self.get(f"people/{stranger.pk}/feed/").status_code, 404)
        self.assertEqual(self.get(f"people/{self.ada.pk}/feed/").status_code, 200)

    def test_it_works_as_staff_in_its_projects(self):
        response = self.send(
            "post",
            f"lists/{self.internal.pk}/todos/",
            {"title": "Call Example Ltd"},
        )
        self.assertEqual(response.status_code, 201)
        out = response.json()
        self.assertTrue(out["creator"]["is_integration"])
        todo = Item.objects.get(pk=out["id"])
        # Not subscribed to what it made
        self.assertFalse(Subscription.objects.filter(user=self.tool).exists())
        response = self.send("post", f"items/{todo.pk}/comments/", {"content": "Hello"})
        self.assertEqual(response.status_code, 201)
        response = self.send("post", f"todos/{todo.pk}/complete/")
        self.assertEqual(response.status_code, 200)
        actors = {
            event["actor"]["name"]
            for event in self.get(f"projects/{self.website.pk}/feed/").json()["results"]
            if event["actor"]
        }
        self.assertIn("Newsletter outreach", actors)
        # A to-do of another staff member, changed as staff do
        response = self.send("patch", f"todos/{self.secret.pk}/", {"title": "Renamed"})
        self.assertEqual(response.status_code, 200)

    def test_but_doesnt_manage_people_or_projects(self):
        stranger = person("Stranger")
        response = self.send(
            "post",
            f"projects/{self.website.pk}/members/",
            {"person_id": stranger.pk},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.send("post", "projects/", {"name": "Mine"}).status_code, 403
        )
        self.assertEqual(
            self.send("post", "teams/", {"name": "Mine", "members": []}).status_code,
            403,
        )

    def test_a_token_revoked_meanwhile(self):
        """Refused at its first lock (``locks.check_actor()``): 401"""
        from biwak.projects import locks

        original = locks.check_actor

        def revoke_first():
            APIToken.objects.filter(user=self.tool).delete()
            return original()

        from unittest import mock

        with mock.patch.object(locks, "check_actor", side_effect=revoke_first):
            response = self.send(
                "post", f"lists/{self.internal.pk}/todos/", {"title": "Late"}
            )
        self.assertEqual(response.status_code, 401)
        self.assertFalse(Item.objects.filter(title="Late").exists())


class LeftOutTest(Base):
    def test_never_told(self):
        """No notification row, so no mail, push, digest or lantern"""
        Subscription.objects.create(user=self.tool, item=self.secret)
        Subscription.objects.create(user=self.root, item=self.secret)
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_comment(self.secret, author=self.ada, content="For everybody")
        # The other subscribers are told
        self.assertTrue(Notification.objects.filter(user=self.root).exists())
        self.assertFalse(Notification.objects.filter(user=self.tool).exists())
        self.assertEqual(self.get("lantern/").json()["results"], [])

    def test_its_changes_tell_the_subscribers(self):
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_comment(self.secret, author=self.tool, content="Done by the tool")
        self.assertTrue(Notification.objects.filter(user=self.ada).exists())

    def test_not_assigned(self):
        self.assertNotIn(self.tool, ops.assignable_people(self.secret, self.ada))
        with self.assertRaisesMessage(
            ops.AssignRefused,
            "Newsletter outreach is an integration: it can't be assigned.",
        ):
            ops.assign(self.secret, [self.tool], actor=self.ada)
        headers = self.headers
        self.headers = {}
        self.client.force_login(self.ada)
        response = self.send(
            "patch", f"todos/{self.secret.pk}/", {"assignees": [self.tool.pk]}
        )
        self.headers = headers
        self.assertEqual(response.status_code, 400)
        self.assertIn("integration", response.json()["detail"])
        # It assigns people
        response = self.send(
            "patch", f"todos/{self.secret.pk}/", {"assignees": [self.ada.pk]}
        )
        self.assertEqual(response.status_code, 200)

    def test_not_mentioned_or_picked(self):
        names = [
            p["name"]
            for p in mentions.candidates(self.secret, "news", for_user=self.ada)
        ]
        self.assertEqual(names, [])
        self.assertNotIn(self.tool, mentions.mentionable_people(self.secret))
        self.assertNotIn(self.tool, notify.told_by_default(self.website, visible=False))
        self.client.force_login(self.ada)
        response = self.client.get(f"/todos/{self.secret.pk}/edit/")
        self.assertNotContains(response, "Newsletter outreach")
        response = self.client.get(f"/items/{self.secret.pk}/subscribers/")
        self.assertNotContains(response, f'value="{self.tool.pk}"')

    def test_not_in_teams(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            team_ops.create_team(name="Tools", members=[self.tool], actor=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get("/teams/new/")
        self.assertNotContains(response, "Newsletter outreach")

    def test_not_asked_by_check_ins(self):
        with self.assertRaisesMessage(
            ValueError, "Newsletter outreach is an integration: it can't be asked."
        ):
            checkin_ops.create_question(
                project=self.website,
                title="What did you do?",
                creator=self.ada,
                people=[self.tool],
                now=at("2027-03-19 12:00"),
                **MONDAY_9,
            )
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{self.website.pk}/checkins/new/")
        self.assertNotContains(response, "Newsletter outreach")

    def test_not_counted_as_staff(self):
        tools = project("Tools", members=[self.tool])
        [row] = [p for p in all_projects(self.root) if p.pk == tools.pk]
        self.assertEqual(row.active_staff, 0)
        self.assertIn(tools, all_projects(self.root, no_staff=True))
        # Ada is the only active staff member of Website, whatever the tool
        left = activation.what_is_left(self.ada, viewer=self.root)
        self.assertIn(self.website, left.only_staff_in)

    def test_not_warned_about_stale_todos(self):
        Subscription.objects.filter(item=self.secret).delete()
        Subscription.objects.create(user=self.tool, item=self.secret)
        self.assertEqual(stale.recipients(self.secret), [self.ada])

    def test_no_sign_in(self):
        self.assertFalse(self.tool.emailaddress_set.exists())
        self.assertFalse(User.objects.filter(email__iexact="").exists())
        # The admin's login refuses it like everybody without is_admin
        self.client.force_login(self.tool)
        self.assertEqual(self.client.get("/admin/").status_code, 302)


class ClientTest(Base):
    def test_a_client_sees_its_name_as_the_actor(self):
        visible = ops.create_list(
            project=self.website, title="Shared", creator=self.ada, visible=True
        )
        ops.create_todo(todolist=visible, title="By the tool", creator=self.tool)
        self.client.force_login(self.cleo)
        response = self.client.get(f"/projects/{self.website.pk}/feed/")
        self.assertContains(response, "Newsletter outreach")
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        response = self.client.get(
            f"/api/v1/lists/{visible.pk}/todos/",
            headers={"authorization": f"Bearer {secret}"},
        )
        [todo] = response.json()
        self.assertTrue(todo["creator"]["is_integration"])
        self.assertEqual(todo["creator"]["name"], "Newsletter outreach")
        # Not on the client's People page
        response = self.client.get("/people/")
        self.assertNotContains(response, "Newsletter outreach")


class ExpiryTest(Base):
    def test_old_and_unused_still_works(self):
        APIToken.objects.filter(user=self.tool).update(
            created_at=timezone.now() - dt.timedelta(days=400), last_used_on=None
        )
        self.assertEqual(self.get("me/").status_code, 200)
