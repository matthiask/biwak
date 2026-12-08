import datetime as dt

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from biwak.accounts.models import APIToken, User
from biwak.activity.models import Action, Event, Subscription
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_utils import person, project


class APITest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Visible", creator=self.ada
        )

    def api(self, user, access="write"):
        _token, secret = APIToken.create_for(user=user, title="Test", access=access)
        return {"authorization": f"Bearer {secret}"}

    def get(self, path, headers, **params):
        return self.client.get(f"/api/v1/{path}", params, headers=headers)

    def send(self, method, path, headers, data=None):
        return getattr(self.client, method)(
            f"/api/v1/{path}", data, content_type="application/json", headers=headers
        )

    def test_texts_stripped_like_the_forms(self):
        """Notes, descriptions and messages' texts are stripped as the
        pages' forms strip them: only whitespace is empty (decided
        2026-12-02 by the user, verification round 12)"""
        headers = self.api(self.ada)
        response = self.send(
            "patch", f"todos/{self.todo.pk}/", headers, {"notes": "  Feed them\n"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notes"], "Feed them")
        response = self.send(
            "patch", f"todos/{self.todo.pk}/", headers, {"notes": " \n"}
        )
        self.assertEqual(response.json()["notes"], "")
        response = self.send(
            "patch", f"lists/{self.shared.pk}/", headers, {"description": "\nZoo\n"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["description"], "Zoo")

    def test_authentication(self):
        self.assertEqual(self.client.get("/api/v1/me/").status_code, 401)
        bad = {"authorization": "Bearer biwak_nope"}
        self.assertEqual(self.get("me/", bad).status_code, 401)
        response = self.get("me/", self.api(self.ada, "read"))
        self.assertEqual(response.json()["access"], "read")
        # Sessions work too (the browser, the docs)
        self.client.force_login(self.ada)
        self.assertEqual(self.client.get("/api/v1/me/").json()["access"], "write")

    def test_tokens_expire_and_extend(self):
        token, secret = APIToken.create_for(user=self.ada, title="T", access="read")
        today = timezone.localdate()
        self.assertEqual(token.expires_on, today + dt.timedelta(days=30))
        APIToken.objects.filter(pk=token.pk).update(
            expires_on=today + dt.timedelta(days=1)
        )
        headers = {"authorization": f"Bearer {secret}"}
        self.assertEqual(self.get("me/", headers).status_code, 200)
        token.refresh_from_db()
        self.assertEqual(token.last_used_on, today)
        self.assertEqual(token.expires_on, today + dt.timedelta(days=30))
        # It works until the end of the day it expires on
        APIToken.objects.filter(pk=token.pk).update(
            expires_on=today, last_used_on=today - dt.timedelta(days=30)
        )
        self.assertEqual(self.get("me/", headers).status_code, 200)
        APIToken.objects.filter(pk=token.pk).update(
            expires_on=today - dt.timedelta(days=1)
        )
        self.assertEqual(self.get("me/", headers).status_code, 401)
        # Inactive people's tokens don't work
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="read")
        self.ada.is_active = False
        self.ada.save()
        self.assertEqual(
            self.get("me/", {"authorization": f"Bearer {secret}"}).status_code, 401
        )

    def test_tokens_written_once_a_day(self):
        """Decided 2026-12-08 by the user (verification round 21): the
        day's first use writes the token, the others don't lock its row"""
        token, secret = APIToken.create_for(user=self.ada, title="T", access="read")
        headers = {"authorization": f"Bearer {secret}"}
        self.get("me/", headers)
        tomorrow = timezone.localdate() + dt.timedelta(days=1)
        APIToken.objects.filter(pk=token.pk).update(expires_on=tomorrow)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.get("me/", headers).status_code, 200)
        self.assertFalse([
            q for q in queries if q["sql"].startswith('UPDATE "accounts_apitoken"')
        ])
        token.refresh_from_db()
        self.assertEqual(token.expires_on, tomorrow)

    def test_expired_tokens_pruned_after_another_lifetime(self):
        from biwak.accounts.models import prune_api_tokens

        today = timezone.localdate()
        tokens = {
            days: APIToken.create_for(user=self.ada, title=str(days), access="read")[0]
            for days in [30, 31]
        }
        for days, token in tokens.items():
            APIToken.objects.filter(pk=token.pk).update(
                expires_on=today - dt.timedelta(days=days)
            )
        prune_api_tokens()
        self.assertEqual(
            list(
                APIToken.objects.filter(user=self.ada).values_list("title", flat=True)
            ),
            ["30"],
        )

    def test_token_days_not_in_the_audit_log(self):
        # They change with use (accounts/0036 kept them out under their
        # new names)
        from biwak.audit.models import LoggedAction

        token, secret = APIToken.create_for(user=self.ada, title="T", access="read")
        LoggedAction.objects.all().delete()
        self.get("me/", {"authorization": f"Bearer {secret}"})
        token.refresh_from_db()
        self.assertIsNotNone(token.last_used_on)
        self.assertFalse(LoggedAction.objects.filter(table_name="accounts_apitoken"))

    def test_read_only(self):
        headers = self.api(self.ada, "read")
        response = self.send("post", f"todos/{self.todo.pk}/complete/", headers)
        self.assertEqual(response.status_code, 403)
        # But it may revoke itself
        self.assertEqual(
            self.send("delete", "tokens/current/", headers).status_code, 200
        )
        self.assertEqual(self.get("me/", headers).status_code, 401)

    def test_clients_dont_create_lists(self):
        response = self.send(
            "post",
            f"projects/{self.project.pk}/lists/",
            self.api(self.cleo),
            {"title": "Our wishes"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Item.objects.filter(title="Our wishes").exists())

    def test_client_sees_what_clients_see(self):
        headers = self.api(self.cleo)
        lists = self.get(f"projects/{self.project.pk}/lists/", headers).json()
        self.assertEqual([item["title"] for item in lists], ["Shared"])
        self.assertTrue(lists[0]["visible_to_clients"])
        for path in [
            f"lists/{self.internal.pk}/",
            f"lists/{self.internal.pk}/todos/",
            f"todos/{self.secret.pk}/",
            f"items/{self.secret.pk}/comments/",
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path, headers).status_code, 404)
        for method, path, data in [
            ("post", f"todos/{self.secret.pk}/complete/", None),
            ("patch", f"todos/{self.secret.pk}/", {"title": "x"}),
            ("post", f"items/{self.secret.pk}/comments/", {"content": "x"}),
            ("post", f"lists/{self.internal.pk}/todos/", {"title": "x"}),
            ("post", f"todos/{self.todo.pk}/move/", {"list_id": self.internal.pk}),
        ]:
            with self.subTest(path=path):
                self.assertEqual(
                    self.send(method, path, headers, data).status_code, 404
                )
        response = self.send(
            "put",
            f"items/{self.shared.pk}/visibility/",
            headers,
            {"visible_to_clients": False},
        )
        self.assertEqual(response.status_code, 403)
        # Members: clients see only their own organization's addresses
        # (decided 2026-11-29 by the user, verification)
        members = self.get(f"projects/{self.project.pk}/members/", headers).json()
        self.assertEqual(
            {m["email"] for m in members if m["email"]},
            {
                u.email
                for u in User.objects.filter(memberships__project=self.project)
                if u.organization_id == self.cleo.organization_id
            },
        )
        self.assertIn(None, {m["email"] for m in members})
        # What clients create is visible
        response = self.send(
            "post", f"lists/{self.shared.pk}/todos/", headers, {"title": "Wish"}
        )
        self.assertTrue(response.json()["visible_to_clients"])

    def test_todos(self):
        headers = self.api(self.ada)
        group = ops.create_group(todolist=self.shared.todolist, title="Later")
        response = self.send(
            "post",
            f"lists/{self.shared.pk}/todos/",
            headers,
            {
                "title": "From the API",
                "notes": "**Soon**",
                "due_on": "2026-12-01",
                "assignees": [self.cleo.pk],
                "group_id": group.pk,
            },
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["notes_html"], "<p><strong>Soon</strong></p>\n")
        self.assertEqual(data["group"]["title"], "Later")
        self.assertEqual([p["name"] for p in data["assignees"]], ["Cleo Example"])
        self.assertTrue(data["visible_to_clients"])
        self.assertTrue(data["url"].endswith(f"/todos/{data['id']}/"))
        self.assertTrue(
            Event.objects.filter(action=Action.CREATED, item_id=data["id"]).exists()
        )
        self.assertTrue(
            Subscription.objects.filter(user=self.cleo, item_id=data["id"]).exists()
        )
        # Ungrouped first, then by group
        todos = self.get(f"lists/{self.shared.pk}/todos/", headers).json()
        self.assertEqual([t["title"] for t in todos], ["Visible", "From the API"])

        # Changing only what's given
        response = self.send(
            "patch", f"todos/{data['id']}/", headers, {"due_on": None, "assignees": []}
        )
        data = response.json()
        self.assertIsNone(data["due_on"])
        self.assertEqual(data["assignees"], [])
        self.assertEqual(data["notes"], "**Soon**")

        # Clients can't be assigned to internal to-dos
        response = self.send(
            "patch", f"todos/{self.secret.pk}/", headers, {"assignees": [self.cleo.pk]}
        )
        self.assertEqual(response.status_code, 400)

        self.send("post", f"todos/{data['id']}/complete/", headers)
        page = self.get(f"lists/{self.shared.pk}/todos/completed/", headers).json()
        self.assertEqual([t["title"] for t in page["results"]], ["From the API"])
        self.assertEqual(
            [
                t["title"]
                for t in self.get(f"lists/{self.shared.pk}/todos/", headers).json()
            ],
            ["Visible"],
        )

    def test_titles_are_checked(self):
        """Empty and long titles reached the model's full_clean(): a 500"""
        headers = self.api(self.ada)
        targets = [
            ("post", f"lists/{self.shared.pk}/todos/"),
            ("patch", f"todos/{self.todo.pk}/"),
            ("post", f"projects/{self.project.pk}/lists/"),
            ("patch", f"lists/{self.shared.pk}/"),
        ]
        for method, path in targets:
            for title in ["", "   ", "x" * 501]:
                with self.subTest(path=path, title=title):
                    response = self.send(method, path, headers, {"title": title})
                    self.assertEqual(response.status_code, 422)
        self.assertEqual(Item.objects.count(), 4)
        response = self.send(
            "post", f"lists/{self.shared.pk}/todos/", headers, {"title": " Tea "}
        )
        self.assertEqual(response.json()["title"], "Tea")

    def test_todo_overview_queries(self):
        """A query per to-do for its group, who completed it and reactions"""
        headers = self.api(self.ada)
        # The day's first use writes the token, the others don't
        self.get("me/", headers)
        group = ops.create_group(todolist=self.shared.todolist, title="G")

        def queries(**params):
            with CaptureQueriesContext(connection) as context:
                response = self.get("todos/", headers, **params)
            self.assertEqual(response.status_code, 200)
            return len(context)

        def add(count):
            for n in range(count):
                todo = ops.create_todo(
                    todolist=self.shared, title=f"T{n}", creator=self.ada, group=group
                )
                if n % 2:
                    ops.complete(todo, actor=self.ada)

        add(4)
        few = queries(), queries(completed="true")
        add(8)
        self.assertEqual((queries(), queries(completed="true")), few)

    def test_group_titles_are_checked(self):
        """Empty titles were taken (or ignored), long ones cut silently"""
        headers = self.api(self.ada)
        group = ops.create_group(todolist=self.shared.todolist, title="G")
        for title in ["", "  ", "x" * 201]:
            with self.subTest(title=title):
                response = self.send(
                    "post", f"lists/{self.shared.pk}/groups/", headers, {"title": title}
                )
                self.assertEqual(response.status_code, 422)
                response = self.send(
                    "patch", f"groups/{group.pk}/", headers, {"title": title}
                )
                self.assertEqual(response.status_code, 422)
        response = self.send("patch", f"groups/{group.pk}/", headers, {"title": None})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.shared.todolist.groups.get().title, "G")

    def test_comments_paginate(self):
        headers = self.api(self.ada)
        for n in range(3):
            self.send(
                "post", f"items/{self.todo.pk}/comments/", headers, {"content": f"#{n}"}
            )
        page = self.get(f"items/{self.todo.pk}/comments/", headers, page_size=2).json()
        self.assertEqual([c["content"] for c in page["results"]], ["#0", "#1"])
        self.assertTrue(page["results"][0]["visible_to_clients"])
        cursor = page["next"].split("cursor=")[1].split("&")[0]
        page = self.get(
            f"items/{self.todo.pk}/comments/", headers, page_size=2, cursor=cursor
        ).json()
        self.assertEqual([c["content"] for c in page["results"]], ["#2"])
        self.assertIsNone(page["next"])
        # No comments on lists
        response = self.send(
            "post", f"items/{self.shared.pk}/comments/", headers, {"content": "x"}
        )
        self.assertEqual(response.status_code, 400)

    def test_visibility_switch(self):
        headers = self.api(self.ada)
        response = self.send(
            "put",
            f"items/{self.internal.pk}/visibility/",
            headers,
            {"visible_to_clients": True, "show_to_clients": True},
        )
        self.assertTrue(response.json()["visible_to_clients"])
        self.assertIn(self.secret, Item.objects.visible_to(self.cleo))
        response = self.send(
            "put",
            f"items/{self.secret.pk}/visibility/",
            headers,
            {"visible_to_clients": False},
        )
        self.assertEqual(response.status_code, 400)
        # Files and check-ins have switches too
        self.assertIn("files and check-ins", response.json()["detail"])

    def test_showing_asks_first(self):
        """Like the page's "Show to clients…", which says what clients will
        see; hiding, and showing what clients see already, doesn't ask
        (decided 2026-11-28 by the user, verification round 3)"""
        headers = self.api(self.ada)
        path = f"items/{self.internal.pk}/visibility/"
        response = self.send("put", path, headers, {"visible_to_clients": True})
        self.assertEqual(response.status_code, 400)
        reason = "Makes this list, 1 to-do and 0 comments visible to 1 client."
        self.assertEqual(
            response.json(),
            {
                "detail": f"{reason} Send “show_to_clients”: true to show it anyway.",
                "send": [{"field": "show_to_clients", "value": True, "reason": reason}],
            },
        )
        self.internal.refresh_from_db()
        self.assertFalse(self.internal.is_client_visible)
        response = self.send(
            "put", path, headers, {"visible_to_clients": True, "show_to_clients": True}
        )
        self.assertTrue(response.json()["visible_to_clients"])
        # Visible already: nothing to ask
        response = self.send("put", path, headers, {"visible_to_clients": True})
        self.assertEqual(response.status_code, 200)
        # Hiding never asks
        response = self.send("put", path, headers, {"visible_to_clients": False})
        self.assertFalse(response.json()["visible_to_clients"])
        # Clients can't, asked or not
        response = self.send(
            "put",
            f"items/{self.shared.pk}/visibility/",
            self.api(self.cleo),
            {"visible_to_clients": True, "show_to_clients": True},
        )
        self.assertEqual(response.status_code, 403)

    def test_subscription(self):
        headers = self.api(self.ada)
        path = f"items/{self.secret.pk}/subscription/"
        self.assertTrue(self.get(path, headers).json()["subscribed"])  # creator
        self.assertFalse(self.send("delete", path, headers).json()["subscribed"])
        self.assertTrue(self.send("put", path, headers).json()["subscribed"])

    def test_tokens_page_and_cli_login(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            "/accounts/api-tokens/", {"title": "Script", "access": "read"}
        )
        self.assertContains(response, "biwak_")
        token = APIToken.objects.get(title="Script")
        self.client.post(f"/accounts/api-tokens/{token.pk}/delete/")
        self.assertFalse(APIToken.objects.filter(pk=token.pk).exists())

        url = "/accounts/cli-login/?port=4321&state=abcdefghijklmnopq&name=laptop"
        self.assertEqual(self.client.get(url).status_code, 400)  # no access
        self.assertContains(self.client.get(url + "&access=write"), "laptop")
        response = self.client.post(url + "&access=write")
        self.assertContains(response, "http://127.0.0.1:4321/")
        self.assertEqual(APIToken.objects.get().title, "biwak (laptop)")

    def test_cli_version(self):
        headers = self.api(self.ada)
        response = self.get("me/", headers | {"x-biwak-cli": "0.0.1"})
        self.assertEqual(response.status_code, 426)
        response = self.get("me/", headers | {"x-biwak-cli": "0.19.0"})
        self.assertEqual(response.status_code, 426, "no doc locks since 0.20.0")
        response = self.get("me/", headers | {"x-biwak-cli": "0.29.0"})
        self.assertEqual(response.status_code, 426, "links on projects only in 0.30")
        response = self.get("me/", headers | {"x-biwak-cli": "0.45.1"})
        self.assertEqual(response.status_code, 426, "questions without zones in 0.46")
        response = self.get("me/", headers | {"x-biwak-cli": "0.59.0"})
        self.assertEqual(response.status_code, 426, "the commands renamed in 0.60")
        response = self.get("me/", headers | {"x-biwak-cli": "0.65.0"})
        self.assertEqual(response.status_code, 426, "the domains' question in 0.66")
        response = self.get("me/", headers | {"x-biwak-cli": "0.82.0"})
        self.assertEqual(response.status_code, 426, "short names kept in 0.83")
        response = self.get("me/", headers | {"x-biwak-cli": "0.86.0"})
        self.assertEqual(response.status_code, 426, "projects to discover in 0.87")
        response = self.get("me/", headers | {"x-biwak-cli": "0.93.0"})
        self.assertEqual(response.status_code, 426, "the merge's key in 0.94")
        response = self.get("me/", headers | {"x-biwak-cli": "0.94.0"})
        self.assertIn("x-biwak-cli-latest", response.headers)

    def test_openapi_schema(self):
        self.client.force_login(self.ada)
        schema = self.client.get("/api/v1/openapi.json").json()
        self.assertIn("/api/v1/lists/{list_id}/todos/", schema["paths"])
        self.assertEqual(self.client.get("/api/v1/docs").status_code, 200)

    # Found 2026-11-28, verification round 2 -------------------------------

    def test_a_refused_request_changes_nothing(self):
        """ninja answers errors inside the view, so ``ATOMIC_REQUESTS``
        alone committed what was done before the refusal: a doc's
        read-only option was lifted by a save answered with 409"""
        from biwak.files import operations as file_ops

        bob = person("Bob")
        self.project.memberships.create(user=bob)
        doc = ops.create_doc(
            project=self.project, title="Contract", content="v1", creator=self.ada
        )
        base = doc.doc.versions.first().pk
        file_ops.update_doc(doc, actor=bob, content="# Contract\n\nv2")
        file_ops.set_read_only(doc, read_only=True, actor=bob)
        response = self.send(
            "patch",
            f"docs/{doc.pk}/",
            self.api(self.ada),
            {"read_only": False, "content": "# Contract\n\nmine", "base_version": base},
        )
        self.assertEqual(response.status_code, 409, response.content)
        doc.doc.refresh_from_db()
        self.assertEqual(doc.doc.content, "# Contract\n\nv2")
        self.assertTrue(doc.doc.read_only)

    def test_archived_null_is_refused(self):
        headers = self.api(self.ada)
        for path in [f"projects/{self.project.pk}/", f"lists/{self.shared.pk}/"]:
            with self.subTest(path=path):
                response = self.send("patch", path, headers, {"archived": None})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Event.objects.filter(action=Action.UNARCHIVED).exists())

    def test_a_nul_character_is_a_400(self):
        self.client.raise_request_exception = False
        headers = self.api(self.ada)
        for path, data in [
            (f"lists/{self.shared.pk}/todos/", {"title": "a\x00b"}),
            (f"items/{self.todo.pk}/comments/", {"content": "a\x00b"}),
        ]:
            with self.subTest(path=path):
                response = self.send("post", path, headers, data)
                self.assertEqual(response.status_code, 400)

    def test_invitations_dont_name_projects_the_reader_cant_open(self):
        from biwak.projects import operations as project_ops

        root = person("Root", is_admin=True)
        limited = project("Hidden", all_access=False, members=[root])
        project_ops.invite(self.project, email="dora@example.org", actor=root)
        project_ops.invite(limited, email="dora@example.org", actor=root)
        [invitation] = self.get("invitations/", self.api(self.ada)).json()
        self.assertEqual(invitation["project_ids"], [self.project.pk])
        [invitation] = self.get("invitations/", self.api(root)).json()
        self.assertEqual(
            sorted(invitation["project_ids"]), sorted([self.project.pk, limited.pk])
        )

    def test_a_refusal_without_a_text_says_so(self):
        """Operations raising a bare ``PermissionDenied`` answered
        ``{"detail": ""}`` (decided 2026-11-28 by the user, verification
        round 2)"""
        response = self.send(
            "put",
            f"people/{self.cleo.pk}/away/",
            self.api(self.ada),
            {"until": "2099-01-01"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "You may not do this."})

    def test_what_to_send_is_named_apart(self):
        """The refusals saying what to send name the field, its value and
        why, so that the CLI can name its own options (decided 2026-11-28
        by the user, verification round 2)"""
        headers = self.api(self.ada)
        response = self.send(
            "post",
            "todos/move/",
            headers,
            {"ids": [self.secret.pk], "list_id": self.shared.pk},
        )
        self.assertEqual(response.status_code, 400)
        reason = "Makes 1 to-do and 0 comments visible to 1 client."
        self.assertEqual(
            response.json(),
            {
                "detail": f"{reason} Send “show_to_clients”: true to move them anyway.",
                "send": [{"field": "show_to_clients", "value": True, "reason": reason}],
            },
        )
        lonely = project("Lonely", members=[self.ada])
        response = self.send(
            "post",
            f"projects/{lonely.pk}/lists/",
            headers,
            {"title": "Plans", "visible_to_clients": True},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["send"],
            [
                {
                    "field": "visible_to_clients",
                    "value": False,
                    "reason": "This project has no clients: what's created in it"
                    " is internal.",
                }
            ],
        )

    # Found 2026-11-28, verification round 3 -------------------------------

    def test_the_schema_documents_each_endpoint_with_its_own_fields(self):
        """Two schemas named ``MoveIn``: the OpenAPI schema documented
        ``todos/{id}/move/`` with the files' fields"""
        from biwak.api import api

        schema = api.get_openapi_schema()
        body = schema["paths"]["/api/v1/todos/{todo_id}/move/"]["post"]
        ref = body["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        name = ref.rsplit("/", 1)[-1]
        self.assertIn("list_id", schema["components"]["schemas"][name]["properties"])

    def test_no_two_schemas_share_a_name(self):
        """The OpenAPI schema's components are named by the classes: one of
        two with the same name documents both endpoints"""
        import typing
        from collections import defaultdict

        from pydantic import BaseModel

        from biwak.api import api

        models = set()

        def walk(annotation):
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                if annotation in models:
                    return
                models.add(annotation)
                for field in annotation.model_fields.values():
                    walk(field.annotation)
            for argument in typing.get_args(annotation):
                walk(argument)

        for _prefix, router in api._routers:
            for path_view in router.path_operations.values():
                for operation in path_view.operations:
                    for model in operation.models:
                        walk(model)
                    for response in (operation.response_models or {}).values():
                        walk(response)
        names = defaultdict(set)
        for model in models:
            names[model.__name__].add(f"{model.__module__}.{model.__qualname__}")
        self.assertEqual({k: v for k, v in names.items() if len(v) > 1}, {})
