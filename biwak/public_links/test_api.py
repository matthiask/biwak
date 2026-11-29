"""Public links (specs/public-links.md): the API"""

import datetime as dt
import json

from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from biwak.items import operations as ops
from biwak.public_links.models import PublicLink
from biwak.public_links.test_operations import Fixture


class APITest(Fixture, TestCase):
    def test_create_show_stop(self):
        url = f"/api/v1/items/{self.todo.pk}/public-link/"
        self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.post(
            url, json.dumps({"days": 3}), content_type="application/json"
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        link = PublicLink.objects.get()
        self.assertEqual(data["url"], f"{settings.BASE_URL}/p/{link.token}/")
        self.assertEqual(data["item"]["id"], self.todo.pk)
        self.assertEqual(data["created_by"]["name"], "Ada Example")
        self.assertEqual(self.client.get(url).json()["url"], data["url"])
        listed = self.client.get("/api/v1/public-links/").json()
        self.assertEqual([entry["url"] for entry in listed], [data["url"]])
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PublicLink.objects.exists())
        self.assertEqual(self.client.delete(url).status_code, 404)

    def test_only_the_days_offered(self):
        url = f"/api/v1/items/{self.todo.pk}/public-link/"
        for days in (2, 31):
            response = self.client.post(
                url, json.dumps({"days": days}), content_type="application/json"
            )
            self.assertEqual(response.status_code, 422)
        response = self.client.post(url, "{}", content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.assertGreater(
            PublicLink.objects.get().expires_at,
            timezone.now() + dt.timedelta(days=6),
        )

    def test_containers(self):
        url = f"/api/v1/items/{self.todolist.pk}/public-link/"
        response = self.client.post(url, "{}", content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"],
            "Only to-dos, messages, docs and files can be shared.",
        )

    def test_archived_lists_and_projects_say_why(self):
        """Decided 2026-11-29 by the user, verification: it said only
        to-dos, messages, docs and files can be shared"""
        from biwak.projects import operations as project_ops

        message = ops.create_message(project=self.project, title="Hi", creator=self.ada)
        ops.archive(self.todolist, actor=self.ada)
        for item in [self.todo, message]:
            if item == message:
                project_ops.archive_project(self.project, actor=self.ada)
            url = f"/api/v1/items/{item.pk}/public-link/"
            with self.subTest(item.title):
                response = self.client.post(url, "{}", content_type="application/json")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["detail"],
                    "Nothing in an archived project or list can be shared.",
                )

    def test_archived_meanwhile_says_why(self):
        """Not a bare 403 "You may not do this." (found 2026-11-29,
        verification round 7)"""
        from unittest.mock import patch

        from biwak.projects import operations as project_ops
        from biwak.public_links import api as links_api

        original = links_api._shareable

        def meanwhile(request, item_id):
            item = original(request, item_id)
            project_ops.archive_project(self.project, actor=self.ada)
            return item

        with patch.object(links_api, "_shareable", meanwhile):
            response = self.client.post(
                f"/api/v1/items/{self.todo.pk}/public-link/",
                {"days": 7},
                content_type="application/json",
            )
        self.assertEqual(
            (response.status_code, response.json()["detail"]),
            (400, "Nothing in an archived project or list can be shared."),
        )

    def test_trashed_meanwhile_is_gone(self):
        """410 Gone with its message (decided 2026-11-29 by the user,
        verification round 8; a bare 403 before)"""
        from unittest.mock import patch

        from biwak.public_links import api as links_api

        original = links_api._shareable

        def meanwhile(request, item_id):
            item = original(request, item_id)
            ops.trash(ops.Item.objects.get(pk=self.todo.pk), actor=self.ada)
            return item

        with patch.object(links_api, "_shareable", meanwhile):
            response = self.client.post(
                f"/api/v1/items/{self.todo.pk}/public-link/",
                {"days": 7},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 410)
        self.assertIn("isn’t here anymore", response.json()["detail"])
        self.assertFalse(PublicLink.objects.exists())

    def test_clients(self):
        visible = ops.create_message(
            project=self.project, title="Hello", creator=self.ada, visible=True
        )
        self.share(visible)
        self.client.force_login(self.cleo)
        for item, status in [(visible, 403), (self.todo, 404)]:
            url = f"/api/v1/items/{item.pk}/public-link/"
            with self.subTest(item.title):
                self.assertEqual(self.client.get(url).status_code, status)
                response = self.client.post(url, "{}", content_type="application/json")
                self.assertEqual(response.status_code, status)
                self.assertEqual(self.client.delete(url).status_code, status)
        self.assertEqual(self.client.get("/api/v1/public-links/").status_code, 403)
        self.assertEqual(PublicLink.objects.count(), 1)
