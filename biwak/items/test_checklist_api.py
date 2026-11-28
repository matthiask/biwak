"""Task lists in the API (specs/editor.md): disabled checkboxes in
``*_html``, the counts next to them"""

from django.core.files.base import ContentFile
from django.test import TestCase

from biwak.accounts.models import APIToken
from biwak.files import operations as file_ops
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.richtext import checklists
from biwak.test_utils import person, project


TEXT = "- [x] tent\n- [ ] stove\n- [ ] rope"


class ChecklistAPITest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        todolist = ops.create_list(
            project=self.project, title="Camp", creator=self.ada, visible=True
        )
        self.items = {
            "todos": ops.create_todo(
                todolist=todolist, title="Pack", creator=self.ada, notes=TEXT
            ),
            "messages": ops.create_message(
                project=self.project,
                title="News",
                creator=self.ada,
                content=TEXT,
                visible=True,
            ),
            "docs": ops.create_doc(
                project=self.project,
                title="Plan",
                creator=self.ada,
                content=TEXT,
                visible=True,
            ),
            "files": ops.create_upload(
                project=self.project,
                file=ContentFile(b"x", name="a.txt"),
                creator=self.ada,
                description=TEXT,
                visible=True,
            ),
        }

    def get(self, user, path):
        _token, secret = APIToken.create_for(user=user, title="T", access="read")
        return self.client.get(
            f"/api/v1/{path}", headers={"authorization": f"Bearer {secret}"}
        )

    def test_counts_and_html(self):
        for user in [self.ada, self.cleo]:
            for kind, item in self.items.items():
                response = self.get(user, f"{kind}/{item.pk}/")
                self.assertEqual(response.status_code, 200, (user, kind))
                data = response.json()
                self.assertEqual(
                    (data["checklist_done"], data["checklist_total"]), (1, 3), kind
                )
                html = next(v for k, v in data.items() if k.endswith("_html"))
                self.assertIn('type="checkbox"', html)
                self.assertEqual(html.count("disabled"), 3)

    def test_no_checklist(self):
        ops.update_todo(self.items["todos"], actor=self.ada, notes="Plain")
        data = self.get(self.ada, f"todos/{self.items['todos'].pk}/").json()
        self.assertEqual((data["checklist_done"], data["checklist_total"]), (0, 0))


class TickAPITest(ChecklistAPITest):
    """Ticking a box in place, as the pages do (``items/<id>/tick/``),
    with the same version check (decided 2026-11-28 by the user,
    verification round 2)"""

    def call(self, user, method, path, data=None):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_counts_and_html(self):
        """The base class's"""

    def test_the_boxes_and_ticking(self):
        for kind, item in self.items.items():
            with self.subTest(kind=kind):
                # Docs start with their title
                text = ops.text_of(item)
                version = checklists.text_hash(text)
                data = self.call(self.ada, "get", f"items/{item.pk}/checklist/").json()
                self.assertEqual(data["version"], version)
                self.assertEqual(
                    data["boxes"],
                    [
                        {"index": 0, "checked": True, "text": "tent"},
                        {"index": 1, "checked": False, "text": "stove"},
                        {"index": 2, "checked": False, "text": "rope"},
                    ],
                )
                path = f"items/{item.pk}/tick/"
                body = {"index": 1, "checked": True, "version": version}
                response = self.call(self.ada, "post", path, body)
                self.assertEqual(response.status_code, 200, response.content)
                data = response.json()
                new = text.replace("- [ ] stove", "- [x] stove")
                self.assertEqual(data["version"], checklists.text_hash(new))
                self.assertEqual(
                    (data["checklist_done"], data["checklist_total"]), (2, 3)
                )
                self.assertEqual(ops.text_of(Item.objects.get(pk=item.pk)), new)
                # The same version again: the text changed since
                response = self.call(self.ada, "post", path, body)
                self.assertEqual(response.status_code, 409)
                self.assertIn("Changed by you", response.json()["detail"])
                # No such box
                response = self.call(
                    self.ada,
                    "post",
                    path,
                    body | {"index": 9, "version": data["version"]},
                )
                self.assertEqual(response.status_code, 400)

    def test_who_may_tick(self):
        """Clients tick visible to-dos (shared work), not others' texts, and
        get 404 for internal items"""
        version = checklists.text_hash(TEXT)
        body = {"index": 2, "version": version}
        todo, message = self.items["todos"], self.items["messages"]
        response = self.call(self.cleo, "post", f"items/{todo.pk}/tick/", body)
        self.assertEqual(response.status_code, 200, response.content)
        response = self.call(self.cleo, "post", f"items/{message.pk}/tick/", body)
        self.assertEqual(response.status_code, 403)
        internal = ops.create_message(
            project=self.project, title="Secret", creator=self.ada, content=TEXT
        )
        for method, path, data in [
            ("get", f"items/{internal.pk}/checklist/", None),
            ("post", f"items/{internal.pk}/tick/", body),
        ]:
            with self.subTest(method=method):
                response = self.call(self.cleo, method, path, data)
                self.assertEqual(response.status_code, 404)

    def test_read_only_docs_and_comments(self):
        doc = self.items["docs"]
        file_ops.set_read_only(doc, read_only=True, actor=self.ada)
        response = self.call(
            self.ada,
            "post",
            f"items/{doc.pk}/tick/",
            {"index": 1, "version": checklists.text_hash(TEXT)},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "The doc is read-only.")
        todo = self.items["todos"]
        comment = ops.add_comment(todo, author=self.cleo, content="- [ ] call")
        path = f"items/{todo.pk}/checklist/?comment_id={comment.pk}"
        data = self.call(self.ada, "get", path).json()
        self.assertEqual(
            data["boxes"], [{"index": 0, "checked": False, "text": "call"}]
        )
        response = self.call(
            self.cleo,
            "post",
            f"items/{todo.pk}/tick/",
            {"index": 0, "version": data["version"], "comment_id": comment.pk},
        )
        self.assertEqual(response.status_code, 200, response.content)
        comment.refresh_from_db()
        self.assertEqual(comment.content, "- [x] call")
