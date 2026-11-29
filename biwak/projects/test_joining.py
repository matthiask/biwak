"""The projects page lists one's own projects, "Discover projects" the
all-access ones to join (specs/projects-overview.md, decided 2026-11-29 by
the user): as staff, as a client and as an external"""

from django.test import TestCase
from django.urls import reverse

from biwak.accounts.models import APIToken
from biwak.bookmarks import operations as bookmarks
from biwak.items import operations as ops
from biwak.projects import operations as project_ops
from biwak.projects.models import Project
from biwak.test_utils import external, person, project, tags


class JoiningBase(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.pia = external("Pia")
        self.mine = project("Mine", members=[self.ada, self.cleo, self.pia])
        self.other = project("Other")
        self.marked = project("Marked")
        bookmarks.add_bookmark(self.ada, project=self.marked)
        self.limited = project("Payroll", all_access=False)
        self.archived = project("Old")
        Project.objects.filter(pk=self.archived.pk).update(
            archived_at="2026-11-01T10:00Z"
        )
        self.template = Project.objects.create(name="Template", is_template=True)

    def page(self, user, **params):
        self.client.force_login(user)
        response = self.client.get(reverse("projects"), params)
        self.assertEqual(response.status_code, 200)
        return response

    def names(self, user, **params):
        return [p.name for p in self.page(user, **params).context["projects"]]


class ProjectsPageTest(JoiningBase):
    def test_staff_see_their_own_and_bookmarked_projects(self):
        """A bookmark is explicit interest: it stays without joining"""
        self.assertEqual(sorted(self.names(self.ada)), ["Marked", "Mine"])

    def test_admins_too(self):
        admin = person("Root", is_admin=True)
        self.assertEqual(self.names(admin), [])
        self.assertEqual(self.names(admin, discover=1), ["Marked", "Mine", "Other"])

    def test_clients_and_externals_see_their_projects(self):
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                self.assertEqual(self.names(user), ["Mine"])

    def test_the_link_to_discover(self):
        response = self.page(self.ada)
        (link,) = tags(
            response.content.decode(), cls="btn", href="/projects/?discover=1"
        )
        self.assertEqual(link["hx-get"], "/projects/?discover=1")
        self.assertEqual(link["hx-target"], "#projects-page")
        self.assertContains(response, "Discover projects")

    def test_no_link_for_clients_and_externals(self):
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                self.assertNotContains(self.page(user), "?discover=1")

    def test_nothing_yet_points_to_discover(self):
        bob = person("Bob")
        response = self.page(bob)
        self.assertContains(response, "not in a project yet.")
        self.assertContains(response, 'href="/projects/?discover=1"')
        cara = person("Cara", client=True)
        response = self.page(cara)
        self.assertContains(response, "No projects yet.")
        self.assertNotContains(response, "?discover=1")


class DiscoverTest(JoiningBase):
    def test_the_active_all_access_projects_one_isnt_in_and_didnt_bookmark(self):
        """Not limited, archived ones or templates"""
        response = self.page(self.ada, discover=1)
        self.assertEqual([p.name for p in response.context["projects"]], ["Other"])
        self.assertContains(response, "<h1>Discover projects</h1>", html=True)
        self.assertContains(
            response,
            f'<form method="post" action="/projects/{self.other.pk}/join/">',
            count=1,
        )
        # And the archived one below
        self.assertContains(response, "/join/", count=2)
        # Back to the active ones, no order, no "All projects"
        self.assertContains(response, ">Active projects</a>")
        self.assertNotContains(response, 'name="order"')

    def test_by_name(self):
        project("Alpha")
        project("beta")
        self.assertEqual(self.names(self.ada, discover=1), ["Alpha", "beta", "Other"])

    def test_empty(self):
        project_ops.add_member(self.other, self.ada, actor=self.ada)
        response = self.page(self.ada, discover=1)
        self.assertEqual(list(response.context["projects"]), [])
        self.assertContains(response, "No projects to discover.")

    def test_joining_from_the_list_opens_the_project(self):
        self.client.force_login(self.ada)
        response = self.client.post(reverse("project_join", args=[self.other.pk]))
        self.assertRedirects(response, self.other.get_absolute_url())
        self.assertTrue(self.other.is_member(self.ada))
        self.assertEqual(sorted(self.names(self.ada)), ["Marked", "Mine", "Other"])
        self.assertEqual(self.names(self.ada, discover=1), [])

    def test_never_for_clients_and_externals(self):
        """They see the projects they're members of"""
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                response = self.page(user, discover=1)
                self.assertEqual(
                    [p.name for p in response.context["projects"]], ["Mine"]
                )
                self.assertNotContains(response, "Discover projects")

    def test_archived_ones_below(self):
        """Archived all-access projects one isn't in are to discover too, in
        a part of their own (decided 2026-11-29 by the user)"""
        response = self.page(self.ada, discover=1)
        self.assertEqual(
            [p.name for p in response.context["archived_to_discover"]], ["Old"]
        )
        self.assertContains(response, f"/projects/{self.archived.pk}/join/")

    def test_archived_wins(self):
        self.assertEqual(self.names(self.ada, archived=1, discover=1), [])


class ArchiveTest(JoiningBase):
    def test_ones_own_and_bookmarked_archived_projects(self):
        """The others are to discover (decided 2026-11-29 by the user)"""
        self.assertEqual(self.names(self.ada, archived=1), [])
        project_ops.add_member(self.archived, self.ada, actor=self.ada)
        self.assertEqual(self.names(self.ada, archived=1), ["Old"])
        gone = project("Gone")
        Project.objects.filter(pk=gone.pk).update(archived_at="2026-11-01T10:00Z")
        bookmarks.add_bookmark(self.ada, project=gone)
        self.assertEqual(self.names(self.ada, archived=1), ["Gone", "Old"])


class CardTest(JoiningBase):
    def test_a_bookmarked_project_one_isnt_in_says_so(self):
        response = self.page(self.ada)
        self.assertContains(response, "Not a member", count=1)
        project_ops.add_member(self.marked, self.ada, actor=self.ada)
        self.assertNotContains(self.page(self.ada), "Not a member")

    def test_home_too(self):
        self.client.force_login(self.ada)
        self.assertContains(self.client.get("/"), "Not a member", count=1)


class HomeTest(JoiningBase):
    def test_nothing_yet_points_to_discover(self):
        self.client.force_login(person("Bob"))
        response = self.client.get("/")
        self.assertContains(response, "not in a project yet.")
        self.assertContains(response, 'href="/projects/?discover=1"')

    def test_not_for_clients(self):
        self.client.force_login(person("Cara", client=True))
        self.assertNotContains(self.client.get("/"), "?discover=1")


class APITest(JoiningBase):
    def api(self, user, **params):
        _token, secret = APIToken.create_for(user=user, title="T", access="read")
        response = self.client.get(
            "/api/v1/projects/", params, headers={"authorization": f"Bearer {secret}"}
        )
        self.assertEqual(response.status_code, 200)
        return [p["name"] for p in response.json()]

    def test_the_list_is_the_pages(self):
        self.assertEqual(self.api(self.ada, order="name"), ["Marked", "Mine"])
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                self.assertEqual(self.api(user), ["Mine"])

    def test_discover(self):
        self.assertEqual(self.api(self.ada, discover="true"), ["Other"])
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                self.assertEqual(self.api(user, discover="true"), [])

    def test_archived_ones_as_on_the_page(self):
        self.assertEqual(self.api(self.ada, archived="true"), [])
        self.assertEqual(self.api(self.ada, archived="true", discover="true"), ["Old"])
        project_ops.add_member(self.archived, self.ada, actor=self.ada)
        self.assertEqual(self.api(self.ada, archived="true"), ["Old"])
        self.assertEqual(self.api(self.ada, archived="true", discover="true"), [])


class MarkerTest(JoiningBase):
    """On every page of a project one isn't a member of, "Join" back to the
    same page"""

    def setUp(self):
        super().setUp()
        self.list = ops.create_list(
            project=self.other, title="Launch", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(todolist=self.list, title="Tent", creator=self.ada)
        self.message = ops.create_message(
            project=self.other, title="Hello", creator=self.ada, visible=True
        )
        self.doc = ops.create_doc(
            project=self.other, title="Plan", creator=self.ada, visible=True
        )

    def get(self, user, url):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response

    def markers(self, response):
        return tags(response.content.decode(), cls="wb-join-marker")

    def pages(self, p):
        return [
            p.get_absolute_url(),
            reverse("project_people", args=[p.pk]),
            reverse("project_messages", args=[p.pk]),
            reverse("project_feed", args=[p.pk]),
        ]

    def test_on_the_project_page_and_every_page_in_it(self):
        urls = [
            *self.pages(self.other),
            self.list.get_absolute_url(),
            self.todo.get_absolute_url(),
            self.message.get_absolute_url(),
            self.doc.get_absolute_url(),
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.get(self.ada, url)
                self.assertEqual(len(self.markers(response)), 1)
                self.assertContains(response, "You're not a member of this project.")
                self.assertContains(
                    response, f'<input type="hidden" name="next" value="{url}">'
                )
                # The one "Join": the header has none of its own
                self.assertContains(
                    response, reverse("project_join", args=[self.other.pk]), count=1
                )

    def test_not_for_members(self):
        for url in self.pages(self.mine):
            with self.subTest(url=url):
                response = self.get(self.ada, url)
                self.assertEqual(self.markers(response), [])
                self.assertNotContains(response, "/join/")

    def test_never_for_clients_and_externals(self):
        """They're members of every project they open"""
        for user in [self.cleo, self.pia]:
            for url in self.pages(self.mine):
                with self.subTest(user=user, url=url):
                    self.assertEqual(self.markers(self.get(user, url)), [])

    def test_not_for_templates(self):
        response = self.get(self.ada, self.template.get_absolute_url())
        self.assertEqual(self.markers(response), [])
        self.assertNotContains(response, "/join/")

    def test_archived_projects_as_the_join_button_always_did(self):
        """``projects_to_join()`` has the archived projects one can open"""
        response = self.get(self.ada, self.archived.get_absolute_url())
        self.assertEqual(len(self.markers(response)), 1)

    def test_joining_goes_back_to_the_page(self):
        self.client.force_login(self.ada)
        url = self.todo.get_absolute_url()
        response = self.client.post(
            reverse("project_join", args=[self.other.pk]), {"next": url}, follow=True
        )
        self.assertRedirects(response, url)
        self.assertTrue(self.other.is_member(self.ada))
        self.assertEqual(self.markers(response), [])
        # Said, not only the marker gone (decided 2026-11-29 by the user)
        self.assertContains(response, "You joined Other.")

    def test_joining_twice(self):
        # A second tab: said as it is (decided 2026-11-29 by the user,
        # verification round 7)
        self.client.force_login(self.ada)
        url = reverse("project_join", args=[self.other.pk])
        self.client.post(url, follow=True)
        response = self.client.post(url, follow=True)
        self.assertContains(response, "You&#x27;re already a member of Other.")
        self.assertNotContains(response, "You joined Other.")

    def test_not_elsewhere(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("project_join", args=[self.other.pk]),
            {"next": "https://example.com/"},
        )
        self.assertRedirects(response, self.other.get_absolute_url())

    def test_clients_and_externals_cant_join(self):
        self.client.force_login(self.cleo)
        response = self.client.post(reverse("project_join", args=[self.other.pk]))
        self.assertEqual(response.status_code, 403)
        self.client.force_login(self.pia)
        response = self.client.post(reverse("project_join", args=[self.other.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertFalse(self.other.is_member(self.pia))
