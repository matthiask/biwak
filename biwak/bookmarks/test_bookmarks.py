from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from biwak.accounts.models import APIToken
from biwak.activity.models import Notification
from biwak.activity.operations import subscribe
from biwak.audit.models import LoggedAction
from biwak.bookmarks import operations as ops
from biwak.bookmarks.models import Bookmark
from biwak.items import operations as ops_items
from biwak.projects import operations as project_ops
from biwak.test_utils import check_in_answers, person, project


class BookmarkBase(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.internal = ops_items.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.shared = ops_items.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.secret = ops_items.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        self.todo = ops_items.create_todo(
            todolist=self.shared, title="Open point", creator=self.ada
        )


class BookmarkTest(BookmarkBase):
    def test_operations(self):
        self.assertTrue(ops.add_bookmark(self.ada, item=self.todo))
        self.assertFalse(ops.add_bookmark(self.ada, item=self.todo))
        self.assertTrue(ops.add_bookmark(self.ada, project=self.project))
        self.assertTrue(ops.is_bookmarked(self.ada, item=self.todo))
        self.assertFalse(ops.is_bookmarked(self.bob, item=self.todo))
        self.assertTrue(ops.remove_bookmark(self.ada, item=self.todo))
        self.assertFalse(ops.remove_bookmark(self.ada, item=self.todo))
        with self.assertRaises(ValueError):
            ops.add_bookmark(self.ada)
        with self.assertRaises(ValueError):
            ops.add_bookmark(self.ada, item=self.todo, project=self.project)

    def test_constraints(self):
        for kwargs in [
            {},
            {"item": self.todo, "project": self.project},
        ]:
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                Bookmark.objects.create(user=self.ada, **kwargs)
        Bookmark.objects.create(user=self.ada, item=self.todo)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Bookmark.objects.create(user=self.ada, item=self.todo)

    def test_pages(self):
        self.client.force_login(self.ada)
        url = f"/todos/{self.todo.pk}/"
        self.assertContains(self.client.get(url), 'bi-bookmark"')
        response = self.client.post(
            f"/items/{self.todo.pk}/bookmark/", {"bookmark": "1", "next": url}
        )
        self.assertRedirects(response, url)
        self.assertContains(self.client.get(url), "bi-bookmark-fill")
        self.client.post(f"/projects/{self.project.pk}/bookmark/", {"bookmark": "1"})
        response = self.client.get("/bookmarks/")
        self.assertContains(response, "Open point")
        self.assertContains(response, "Website")
        # Projects first, then the items under their project's heading
        content = response.content.decode()
        self.assertContains(response, "To-do")
        self.assertLess(content.index(">Projects<"), content.index("Open point"))
        self.assertEqual(response.context["groups"][0][0], self.project)
        self.client.post(f"/items/{self.todo.pk}/bookmark/")
        self.assertNotContains(self.client.get("/bookmarks/"), "Open point")
        # Private
        ops.add_bookmark(self.ada, item=self.shared)
        self.client.force_login(self.bob)
        self.assertNotContains(self.client.get("/bookmarks/"), "Shared")

    def test_bookmarks_of_what_became_invisible_are_hidden(self):
        ops.add_bookmark(self.cleo, item=self.todo)
        ops.add_bookmark(self.cleo, project=self.project)
        self.client.force_login(self.cleo)
        self.assertContains(self.client.get("/bookmarks/"), "Open point")
        # Switched off, trashed, and removed from the project
        ops_items.set_visibility(self.shared, visible=False, actor=self.ada)
        self.assertNotContains(self.client.get("/bookmarks/"), "Open point")
        self.assertContains(self.client.get("/bookmarks/"), "Website")
        ops_items.set_visibility(self.shared, visible=True, actor=self.ada)
        self.assertContains(self.client.get("/bookmarks/"), "Open point")
        ops_items.trash(self.todo, actor=self.ada)
        self.assertNotContains(self.client.get("/bookmarks/"), "Open point")
        ops_items.restore(self.todo, actor=self.ada)
        project_ops.remove_member(self.project, self.cleo, actor=self.ada)
        self.assertNotContains(self.client.get("/bookmarks/"), "Website")
        # Not deleted: back when they see it again
        self.assertEqual(Bookmark.objects.filter(user=self.cleo).count(), 2)
        project_ops.add_member(self.project, self.cleo, actor=self.ada)
        self.assertContains(self.client.get("/bookmarks/"), "Open point")

    def test_cant_bookmark_what_you_cant_see(self):
        self.client.force_login(self.cleo)
        response = self.client.post(
            f"/items/{self.secret.pk}/bookmark/", {"bookmark": "1"}
        )
        self.assertEqual(response.status_code, 404)
        hidden = project("Hidden", members=[self.bob], all_access=False)
        response = self.client.post(
            f"/projects/{hidden.pk}/bookmark/", {"bookmark": "1"}
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(Bookmark.objects.exists())

    def test_audit_log(self):
        LoggedAction.objects.all().delete()
        ops.add_bookmark(self.ada, item=self.todo)
        self.assertTrue(
            LoggedAction.objects.filter(table_name="bookmarks_bookmark", action="I")
        )

    def test_api(self):
        def call(method, path, user=self.ada, data=None):
            _token, secret = APIToken.create_for(user=user, title="T", access="write")
            return getattr(self.client, method)(
                f"/api/v1/{path}",
                data,
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

        self.assertEqual(
            call("put", f"items/{self.todo.pk}/bookmark/").json(), {"bookmarked": True}
        )
        call("put", f"projects/{self.project.pk}/bookmark/")
        data = call("get", "bookmarks/").json()
        self.assertEqual([b["project"] is not None for b in data], [True, False])
        self.assertEqual(data[1]["item"]["title"], "Open point")
        self.assertTrue(data[1]["item"]["visible_to_clients"])
        self.assertEqual(
            call("delete", f"items/{self.todo.pk}/bookmark/").json(),
            {"bookmarked": False},
        )
        self.assertEqual(len(call("get", "bookmarks/").json()), 1)
        # What you can't see isn't there
        response = call("put", f"items/{self.secret.pk}/bookmark/", user=self.cleo)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(call("get", "bookmarks/", user=self.cleo).json(), [])


class QueryCountTest(BookmarkBase):
    def test_answers_cost_no_query_each(self):
        self.client.force_login(self.ada)

        def count(url):
            with CaptureQueriesContext(connection) as queries_:
                response = self.client.get(url, headers=self.api(self.ada))
            self.assertEqual(response.status_code, 200)
            return len(queries_)

        def counts():
            return count("/bookmarks/"), count("/api/v1/bookmarks/")

        answers = check_in_answers(self.project, [self.ada])
        ops.add_bookmark(self.ada, item=answers[0])
        one = counts()
        for answer in check_in_answers(self.project, [self.ada, self.bob]):
            ops.add_bookmark(self.ada, item=answer)
        self.assertEqual(counts(), one)

    def api(self, user):
        _token, secret = APIToken.create_for(user=user, title="T", access="read")
        return {"authorization": f"Bearer {secret}"}


class BookmarksPageTest(BookmarkBase):
    """Projects as the projects page's cards, items as Home's rows, each
    with the button removing the bookmark (decided 2026-11-30 by the user)"""

    def setUp(self):
        super().setUp()
        self.project.color = "lake"
        self.project.save()

    def page(self, user):
        self.client.force_login(user)
        response = self.client.get("/bookmarks/")
        self.assertEqual(response.status_code, 200)
        return response

    def test_projects_are_cards(self):
        ops.add_bookmark(self.ada, project=self.project)
        response = self.page(self.ada)
        self.assertEqual(response.context["cards"], [self.project])
        card = response.context["cards"][0]
        self.assertTrue(card.is_bookmarked)
        self.assertTrue(card.has_clients)
        self.assertContains(response, "wb-project-grid")
        self.assertContains(response, 'class="card wb-project-card"', count=1)
        self.assertContains(response, 'data-project-color="lake"')
        self.assertContains(response, "Remove the bookmark")
        # Without JavaScript the card's button comes back here
        self.assertContains(response, 'name="next" value="/bookmarks/"')

    def test_removing_a_card_without_javascript_comes_back(self):
        ops.add_bookmark(self.ada, project=self.project)
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/projects/{self.project.pk}/bookmark/",
            {"card": "1", "next": "/bookmarks/"},
        )
        self.assertRedirects(response, "/bookmarks/")
        self.assertEqual(self.page(self.ada).context["cards"], [])

    def test_archived_projects_and_templates_are_rows(self):
        old = project("Old brochure", members=[self.ada])
        template = project_ops.create_template(name="Campaign", actor=self.ada)
        for p in (self.project, old, template):
            ops.add_bookmark(self.ada, project=p)
        project_ops.archive_project(old, actor=self.ada)
        response = self.page(self.ada)
        self.assertEqual(response.context["cards"], [self.project])
        self.assertEqual(response.context["others"], [template, old])
        self.assertContains(response, ">Archived<")
        self.assertContains(response, ">Template<")
        self.assertContains(response, "Remove the bookmark", count=6)

    def test_items_are_rows_under_their_project_with_its_color(self):
        ops.add_bookmark(self.ada, item=self.todo)
        response = self.page(self.ada)
        self.assertContains(
            response, 'class="wb-project-dot" data-project-color="lake"'
        )
        self.assertContains(response, "bi-check-circle")
        self.assertContains(response, "Open point")
        self.assertContains(response, "wb-client-badge")
        self.assertContains(response, "To-do")
        self.assertContains(
            response, f'action="/items/{self.todo.pk}/bookmark/"', count=1
        )
        self.assertContains(response, 'name="next" value="/bookmarks/"')
        self.assertNotContains(response, "wb-project-card")

    def test_removing_an_item_comes_back(self):
        ops.add_bookmark(self.ada, item=self.todo)
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/items/{self.todo.pk}/bookmark/", {"next": "/bookmarks/"}
        )
        self.assertRedirects(response, "/bookmarks/")
        response = self.page(self.ada)
        self.assertNotContains(response, "Open point")
        self.assertContains(response, "Nothing bookmarked yet.")

    def test_unread_items_are_marked(self):
        ops.add_bookmark(self.ada, item=self.todo)
        subscribe(self.ada, self.todo)
        with self.captureOnCommitCallbacks(execute=True):
            ops_items.add_comment(self.todo, author=self.bob, content="Done?")
        notification = Notification.objects.get(
            user=self.ada, event__item=self.todo, read_at__isnull=True
        )
        response = self.page(self.ada)
        self.assertContains(response, "wb-lantern-unread")
        self.assertContains(
            response, f'data-lantern-read="/lantern/{notification.pk}/item/"'
        )

    def test_a_client_sees_cards_and_visible_items_only(self):
        ops.add_bookmark(self.cleo, project=self.project)
        ops.add_bookmark(self.cleo, item=self.todo)
        # Bookmarked while it was visible: hidden, not deleted
        Bookmark.objects.create(user=self.cleo, item=self.secret)
        response = self.page(self.cleo)
        self.assertEqual(response.context["cards"], [self.project])
        self.assertFalse(response.context["cards"][0].has_clients)
        self.assertContains(response, "Open point")
        self.assertContains(response, 'class="wb-project-dot"')
        self.assertNotContains(response, "Secret")
        self.assertEqual(Bookmark.objects.filter(user=self.cleo).count(), 3)
