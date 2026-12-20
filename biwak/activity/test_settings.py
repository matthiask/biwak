"""Notification settings, overrides and the @ list through the pages and the
API, as staff, as a client and as a person without access
(specs/notifications.md)"""

from django.test import TestCase

from biwak.accounts.models import APIToken, MailDelivery, NotificationLevel
from biwak.activity import mentions
from biwak.activity.models import LevelOverride
from biwak.activity.operations import set_level_override
from biwak.items import operations as ops
from biwak.test_utils import person, project, watching_unseen


class SettingsBase(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        # Staff, but not a member of the limited project
        self.dora = person("Dora")
        # A client of another project
        self.eve = person("Eve", client=True)
        self.project = project(
            members=[self.ada, self.bob, self.cleo], all_access=False
        )
        self.other = project("Other", members=[self.eve])
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Order the tent", creator=self.ada
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Secret plan", creator=self.ada
        )


class SettingsPagesTest(SettingsBase):
    def test_settings_page(self):
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                response = self.client.get("/accounts/settings/")
                self.assertContains(response, "Only what concerns me")
                self.assertContains(response, "A daily digest")
                response = self.client.post(
                    "/accounts/settings/notifications/",
                    {"notification_level": "concerns_me", "mail_delivery": "digest"},
                )
                self.assertRedirects(response, "/accounts/settings/")
                user.refresh_from_db()
                self.assertEqual(user.notification_level, NotificationLevel.CONCERNS_ME)
                self.assertEqual(user.mail_delivery, MailDelivery.DIGEST)
                # Invalid values change nothing
                response = self.client.post(
                    "/accounts/settings/notifications/",
                    {"notification_level": "nothing", "mail_delivery": "each"},
                )
                self.assertEqual(response.status_code, 200)
                user.refresh_from_db()
                self.assertEqual(user.mail_delivery, MailDelivery.DIGEST)

    def test_settings_page_lists_visible_overrides_only(self):
        set_level_override(self.cleo, "concerns_me", project=self.project)
        set_level_override(self.cleo, "everything", item=self.shared)
        # Set while it was visible, e.g.; never shown now
        watching_unseen(self.cleo, self.internal)
        self.client.force_login(self.cleo)
        response = self.client.get("/accounts/settings/")
        self.assertContains(response, "Website")
        self.assertContains(response, f"/items/{self.shared.pk}/notifications/")
        self.assertNotContains(response, f"/items/{self.internal.pk}/notifications/")

    def test_settings_page_lists_accessible_projects_only(self):
        """An override of a project one has left stays out of the page"""
        set_level_override(self.bob, "concerns_me", project=self.project)
        self.project.memberships.filter(user=self.bob).delete()
        self.client.force_login(self.bob)
        response = self.client.get("/accounts/settings/")
        self.assertNotContains(response, "Website")
        self.assertNotContains(response, f"/projects/{self.project.pk}/")

    def test_project_override(self):
        url = f"/projects/{self.project.pk}/notifications/"
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                self.assertContains(self.client.get(url), "As usual (Everything)")
                response = self.client.post(url, {"level": "concerns_me"})
                self.assertRedirects(response, self.project.get_absolute_url())
                self.assertEqual(
                    LevelOverride.objects.get(user=user, project=self.project).level,
                    NotificationLevel.CONCERNS_ME,
                )
                self.client.post(url, {"level": ""})
                self.assertFalse(LevelOverride.objects.filter(user=user).exists())
                # "nothing" is gone (decided 2026-11-22)
                for level in ["always", "nothing"]:
                    self.assertEqual(
                        self.client.post(url, {"level": level}).status_code, 400
                    )
        # Linked from the project page's More menu, for everybody
        self.assertContains(self.client.get(self.project.get_absolute_url()), url)

    def test_project_override_without_access(self):
        url = f"/projects/{self.project.pk}/notifications/"
        for user in [self.dora, self.eve]:
            with self.subTest(user=user):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(
                    self.client.post(url, {"level": "concerns_me"}).status_code, 404
                )
        self.assertFalse(LevelOverride.objects.exists())

    def test_only_lists_have_a_level(self):
        """Subscribing is the switch (specs/notifications.md, "Subscriptions"): a to-do
        (message, doc, file, folder) has no level, nor "Notifications…" in
        its "More" menu"""
        message = ops.create_message(
            project=self.project, title="News", creator=self.ada, visible=True
        )
        for item in [self.todo, message]:
            url = f"/items/{item.pk}/notifications/"
            for user in [self.ada, self.cleo]:
                with self.subTest(user=user, item=item):
                    self.client.force_login(user)
                    page = self.client.get(item.get_absolute_url())
                    self.assertNotContains(page, url)
                    self.assertNotContains(page, "Notifications…")
                    self.assertContains(page, "Subscribers…")
                    self.assertEqual(self.client.get(url).status_code, 404)
                    self.assertEqual(
                        self.client.post(url, {"level": "concerns_me"}).status_code, 404
                    )
        self.assertFalse(LevelOverride.objects.exists())

    def test_list_override_on_the_list_page(self):
        url = f"/items/{self.shared.pk}/notifications/"
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                self.assertContains(
                    self.client.get(self.shared.get_absolute_url()), url
                )
                response = self.client.post(url, {"level": "concerns_me"})
                self.assertRedirects(response, self.shared.get_absolute_url())
                self.assertEqual(
                    LevelOverride.objects.get(user=user, item=self.shared).level,
                    NotificationLevel.CONCERNS_ME,
                )
                self.client.post(url, {"level": ""})
                self.assertFalse(LevelOverride.objects.filter(user=user).exists())

    def test_item_override_of_internal_items(self):
        url = f"/items/{self.internal.pk}/notifications/"
        for user in [self.cleo, self.dora, self.eve]:
            with self.subTest(user=user):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.post(url, {"level": "concerns_me"}).status_code, 404
                )
        self.assertFalse(LevelOverride.objects.exists())

    def test_user_menu_links_the_settings(self):
        self.client.force_login(self.cleo)
        self.assertContains(self.client.get("/"), 'href="/accounts/settings/"')

    def test_the_old_address_redirects(self):
        self.client.force_login(self.cleo)
        response = self.client.get("/accounts/notifications/")
        self.assertRedirects(
            response, "/accounts/settings/", status_code=301, target_status_code=200
        )


class MentionableTest(SettingsBase):
    def names(self, response):
        return {p["name"]: (p["available"], p["reason"]) for p in response.json()}

    def test_only_who_can_see_is_available(self):
        self.client.force_login(self.ada)
        # The internal to-do: the client listed, but not available
        found = self.names(
            self.client.get(f"/items/{self.secret.pk}/mentionable/", {"q": "ex"})
        )
        self.assertEqual(
            found,
            {
                "Ada Example": (True, ""),
                "Bob Example": (True, ""),
                "Cleo Example": (False, "can't see internal items"),
                "Dora Example": (False, "not a member of this project"),
            },
        )
        # The visible to-do: the client too; Eve is nobody's business here
        found = self.names(
            self.client.get(f"/items/{self.todo.pk}/mentionable/", {"q": "ex"})
        )
        self.assertEqual(found["Cleo Example"], (True, ""))
        self.assertNotIn("Eve Example", found)
        # To-dos not created yet: who can see the list
        found = self.names(
            self.client.get(f"/lists/{self.internal.pk}/mentionable/", {"q": "cleo"})
        )
        self.assertEqual(found, {"Cleo Example": (False, "can't see internal items")})
        self.assertEqual(
            self.client.get(f"/lists/{self.todo.pk}/mentionable/").status_code, 404
        )

    def test_clients(self):
        self.client.force_login(self.cleo)
        result = self.client.get(f"/items/{self.todo.pk}/mentionable/").json()
        self.assertEqual(
            {p["name"] for p in result}, {"Ada Example", "Bob Example", "Cleo Example"}
        )
        # Clients see their own organization's addresses only (decided
        # 2026-11-29 by the user, verification round 6)
        self.assertEqual(
            {p["name"]: p["email"] for p in result},
            {"Ada Example": "", "Bob Example": "", "Cleo Example": "cleo@example.org"},
        )
        for url in [
            f"/items/{self.secret.pk}/mentionable/",
            f"/lists/{self.internal.pk}/mentionable/",
        ]:
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_without_access(self):
        for user in [self.dora, self.eve]:
            self.client.force_login(user)
            self.assertEqual(
                self.client.get(f"/items/{self.todo.pk}/mentionable/").status_code,
                404,
            )

    def test_fields_have_the_list(self):
        self.client.force_login(self.cleo)
        response = self.client.get(self.todo.get_absolute_url())
        self.assertContains(
            response, f'data-mentions="/items/{self.todo.pk}/mentionable/"'
        )
        response = self.client.get(self.shared.get_absolute_url())
        self.assertContains(
            response, f'data-mentions="/lists/{self.shared.pk}/mentionable/"'
        )


class SettingsAPITest(SettingsBase):
    def headers(self, user, access="write"):
        _token, secret = APIToken.create_for(user=user, title="T", access=access)
        return {"authorization": f"Bearer {secret}"}

    def call(self, method, user, path, data=None, access="write"):
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers=self.headers(user, access),
        )

    def test_me(self):
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                response = self.call("get", user, "me/notifications/")
                self.assertEqual(
                    response.json(),
                    {
                        "level": "everything",
                        "delivery": "each",
                        "lantern_in_favicon": True,
                        "quiet_hours": False,
                        "working_days": [0, 1, 2, 3, 4],
                        "working_from": "08:00:00",
                        "working_until": "18:00:00",
                        "time_zone": "Europe/Zurich",
                    },
                )
                response = self.call(
                    "put",
                    user,
                    "me/notifications/",
                    {"delivery": "digest", "lantern_in_favicon": True},
                )
                self.assertEqual(
                    response.json(),
                    {
                        "level": "everything",
                        "delivery": "digest",
                        "lantern_in_favicon": True,
                        "quiet_hours": False,
                        "working_days": [0, 1, 2, 3, 4],
                        "working_from": "08:00:00",
                        "working_until": "18:00:00",
                        "time_zone": "Europe/Zurich",
                    },
                )
                response = self.call(
                    "put", user, "me/notifications/", {"level": "concerns_me"}
                )
                self.assertEqual(
                    response.json(),
                    {
                        "level": "concerns_me",
                        "delivery": "digest",
                        "lantern_in_favicon": True,
                        "quiet_hours": False,
                        "working_days": [0, 1, 2, 3, 4],
                        "working_from": "08:00:00",
                        "working_until": "18:00:00",
                        "time_zone": "Europe/Zurich",
                    },
                )
                response = self.call(
                    "put", user, "me/notifications/", {"delivery": "none"}
                )
                self.assertEqual(response.json()["delivery"], "none")
                # The weekly to-dos are gone: accepted from older CLIs and
                # ignored (specs/stale-todos.md)
                response = self.call(
                    "put", user, "me/notifications/", {"weekly_todos": True}
                )
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("weekly_todos", response.json())
                # "nothing" is gone (decided 2026-11-22)
                for level in ["always", "nothing"]:
                    response = self.call(
                        "put", user, "me/notifications/", {"level": level}
                    )
                    self.assertEqual(response.status_code, 422)
        # Read-only tokens only read
        response = self.call(
            "put", self.ada, "me/notifications/", {"level": "everything"}, "read"
        )
        self.assertEqual(response.status_code, 403)

    def test_working_times_without_an_offset(self):
        """Found 2026-12-20 (verification round 37): an offset was dropped;
        strict like the dates, ninja's 422"""
        for field in ["working_from", "working_until"]:
            for time in ["09:00+05:00", "9:00", 32400]:
                with self.subTest(field=field, time=time):
                    response = self.call(
                        "put", self.ada, "me/notifications/", {field: time}
                    )
                    self.assertEqual(response.status_code, 422, response.content)
        response = self.call(
            "put",
            self.ada,
            "me/notifications/",
            {"working_from": "07:30", "working_until": "17:00:00"},
        )
        self.assertEqual(response.json()["working_from"], "07:30:00")
        self.assertEqual(response.json()["working_until"], "17:00:00")

    def test_project_override(self):
        path = f"projects/{self.project.pk}/notifications/"
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                self.assertEqual(
                    self.call("get", user, path).json(),
                    {"project_id": self.project.pk, "level": None},
                )
                response = self.call("put", user, path, {"level": "concerns_me"})
                self.assertEqual(response.json()["level"], "concerns_me")
                self.assertEqual(
                    self.call("get", user, path).json()["level"], "concerns_me"
                )
                self.assertIsNone(self.call("delete", user, path).json()["level"])
                self.assertFalse(LevelOverride.objects.filter(user=user).exists())

    def test_project_override_without_access(self):
        path = f"projects/{self.project.pk}/notifications/"
        for user in [self.dora, self.eve]:
            with self.subTest(user=user):
                self.assertEqual(self.call("get", user, path).status_code, 404)
                self.assertEqual(
                    self.call("put", user, path, {"level": "concerns_me"}).status_code,
                    404,
                )
                self.assertEqual(self.call("delete", user, path).status_code, 404)
        self.assertFalse(LevelOverride.objects.exists())

    def test_item_override(self):
        path = f"items/{self.shared.pk}/notifications/"
        for user in [self.ada, self.cleo]:
            with self.subTest(user=user):
                response = self.call("put", user, path, {"level": "concerns_me"})
                self.assertEqual(
                    response.json(), {"item_id": self.shared.pk, "level": "concerns_me"}
                )
                self.assertEqual(
                    self.call("get", user, path).json()["level"], "concerns_me"
                )
                self.call("delete", user, path)
                self.assertFalse(LevelOverride.objects.filter(user=user).exists())
        # Other items have none (specs/notifications.md, "Subscriptions")
        path = f"items/{self.todo.pk}/notifications/"
        for method in ["get", "put", "delete"]:
            response = self.call(method, self.ada, path, {"level": "concerns_me"})
            self.assertEqual(response.status_code, 400, method)
        self.assertFalse(LevelOverride.objects.exists())

    def test_item_override_of_internal_items(self):
        path = f"items/{self.internal.pk}/notifications/"
        self.assertEqual(self.call("get", self.ada, path).status_code, 200)
        for user in [self.cleo, self.dora, self.eve]:
            with self.subTest(user=user):
                self.assertEqual(self.call("get", user, path).status_code, 404)
                self.assertEqual(
                    self.call("put", user, path, {"level": "concerns_me"}).status_code,
                    404,
                )
                self.assertEqual(self.call("delete", user, path).status_code, 404)
        self.assertFalse(LevelOverride.objects.exists())

    def test_mentionable(self):
        response = self.call(
            "get", self.ada, f"items/{self.secret.pk}/mentionable/?q=cleo"
        )
        self.assertEqual(
            response.json(),
            [
                {
                    "id": self.cleo.pk,
                    "name": "Cleo Example",
                    "short_name": "Cleo",
                    "email": "cleo@example.org",
                    "available": False,
                    "reason": "can't see internal items",
                    "away_until": None,
                }
            ],
        )
        for user in [self.cleo, self.dora, self.eve]:
            with self.subTest(user=user):
                response = self.call(
                    "get", user, f"items/{self.secret.pk}/mentionable/"
                )
                self.assertEqual(response.status_code, 404)

    def test_mentions_written_through_the_api(self):
        """``@email`` and an unambiguous ``@Name`` become mentions, only of
        people who can see the item"""
        response = self.call(
            "post",
            self.ada,
            f"items/{self.secret.pk}/comments/",
            {"content": "@bob@example.org and @Cleo, look"},
        )
        self.assertEqual(response.status_code, 201)
        content = response.json()["content"]
        self.assertIn(mentions.syntax(self.bob), content)
        # Cleo can't see the internal to-do
        self.assertIn("@Cleo, look", content)
        self.assertNotIn(f"person:{self.cleo.pk}", content)


class NoLevelNothingMigrationTest(SettingsBase):
    """The level "nothing" is gone (decided 2026-11-22): the data
    migrations put people and overrides on it on "only what concerns me"
    """

    def test_nothing_becomes_concerns_me(self):
        from importlib import import_module

        from django.apps import apps

        from biwak.accounts.models import User

        set_level_override(self.ada, "everything", project=self.project)
        set_level_override(self.bob, "everything", project=self.project)
        # Stored before the migration: the database has no choices
        User.objects.filter(pk=self.bob.pk).update(notification_level="nothing")
        LevelOverride.objects.filter(user=self.bob).update(level="nothing")
        for module in [
            "biwak.accounts.migrations.0018_no_level_nothing",
            "biwak.activity.migrations.0016_no_level_nothing",
        ]:
            import_module(module).forward(apps, None)
        self.assertEqual(
            dict(User.objects.values_list("email", "notification_level")),
            {
                u.email: "concerns_me" if u == self.bob else "everything"
                for u in User.objects.all()
            },
        )
        self.assertEqual(
            dict(LevelOverride.objects.values_list("user", "level")),
            {self.ada.pk: "everything", self.bob.pk: "concerns_me"},
        )
