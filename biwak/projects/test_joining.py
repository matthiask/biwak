"""The projects page lists one's own projects, "Discover projects" the
all-access ones to join (specs/projects-overview.md, decided 2026-11-29 by
the user): as staff, as a client and as an external"""

from django.test import TestCase
from django.urls import reverse

from biwak.accounts.models import APIToken
from biwak.bookmarks import operations as bookmarks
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
        self.assertContains(response, "/join/", count=1)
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

    def test_archived_wins(self):
        self.assertEqual(self.names(self.ada, archived=1, discover=1), ["Old"])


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

    def test_archived_ones_are_all_one_can_open(self):
        self.assertEqual(self.api(self.ada, archived="true"), ["Old"])
        self.assertEqual(self.api(self.ada, archived="true", discover="true"), ["Old"])
