import re

from django.core import mail
from django.test import TestCase

from biwak.accounts.models import APIToken, User
from biwak.activity.models import Action, Event, Subscription
from biwak.items import operations as ops
from biwak.organizations.models import Organization
from biwak.outbox.models import OutgoingMail
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership
from biwak.test_utils import external, invite_data, organization, person, project


class MembersTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.root = person("Root", is_admin=True)
        self.project = project(members=[self.ada, self.cleo])
        self.url = f"/projects/{self.project.pk}/people/"
        self.add_url = f"{self.url}add/"
        self.invite_url = f"{self.url}invite/"

    def test_add_existing_person(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.add_url)
        self.assertContains(response, "Bob Example")  # offered
        self.client.post(self.add_url, {"notify": "default", "user": self.bob.pk})
        self.assertTrue(self.project.is_member(self.bob))
        event = Event.objects.get(action=Action.ADDED)
        self.assertEqual(event.data["name"], "Bob Example")
        self.assertFalse(Subscription.objects.filter(user=self.bob).exists())
        self.assertContains(
            self.client.get(self.project.get_absolute_url()), "Bob Example"
        )

    def test_add_offers_a_combobox_saying_who_people_are(self):
        # specs/ui.md, "Forms": the plain select without JavaScript,
        # data-combobox for combobox.js, the organization in the label and
        # the address to find people by
        dora = person("Dora", client=True)
        self.client.force_login(self.ada)
        response = self.client.get(self.add_url)
        self.assertContains(response, "data-combobox")
        self.assertContains(
            response,
            f'<option value="{dora.pk}" data-search="dora@example.org">'
            "Dora Example · Example Client Ltd</option>",
            html=True,
        )
        self.assertContains(response, "Bob Example · Our organization")

    def test_invite_client(self):
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                self.invite_url,
                invite_data(
                    [self.project],
                    {
                        "email": "Dora@Example.org",
                        "full_name": "Dora Example",
                        "organization": "Example Client Ltd",
                    },
                    notify="default",
                ),
            )
        dora = User.objects.get(email__iexact="dora@example.org")
        self.assertTrue(dora.is_client)
        self.assertTrue(self.project.is_member(dora))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.project.get_absolute_url(), mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, [dora.email])
        # Inviting again adds nothing and mails nobody
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                self.invite_url,
                invite_data(
                    [self.project], {"email": "dora@example.org"}, notify="default"
                ),
            )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            User.objects.filter(email__iexact="dora@example.org").count(), 1
        )

    def test_only_admins_invite_own_staff(self):
        # Staff choose too and invite externals; own staff are admins'
        # (decided 2026-12-02 by the user, verification round 12)
        own = Organization.objects.own()
        self.client.force_login(self.ada)
        self.assertContains(
            self.client.get(self.invite_url), 'name="person-0-is_client"'
        )
        response = self.client.post(
            self.invite_url,
            invite_data(
                [self.project],
                {"email": "gus@example.org", "is_client": "", "organization": own.name},
                notify="default",
            ),
        )
        self.assertContains(response, "Only admins add people to your own")
        self.assertFalse(User.objects.filter(email="gus@example.org").exists())
        self.client.post(
            self.invite_url,
            invite_data(
                [self.project],
                {"email": "eve@example.org", "is_client": ""},
                notify="default",
            ),
        )
        eve = User.objects.get(email="eve@example.org")
        self.assertTrue(eve.is_external)

        self.client.force_login(self.root)
        self.client.post(
            self.invite_url,
            invite_data(
                [self.project],
                {
                    "email": "finn@example.org",
                    "is_client": "",
                    "organization": own.name,
                },
                notify="default",
            ),
        )
        finn = User.objects.get(email="finn@example.org")
        self.assertTrue(finn.sees_all_access)

    def test_clients_dont_manage(self):
        self.client.force_login(self.cleo)
        response = self.client.get(self.url)
        self.assertContains(response, "Ada Example")
        self.assertNotContains(response, "ada@example.org")
        self.assertNotContains(response, 'value="invite"')
        self.client.post(self.add_url, {"notify": "default", "user": self.bob.pk})
        self.client.post(
            self.invite_url,
            invite_data([self.project], {"email": "x@example.org"}, notify="default"),
        )
        self.assertFalse(self.project.is_member(self.bob))
        self.assertFalse(User.objects.filter(email="x@example.org").exists())
        response = self.client.post(f"{self.url}{self.ada.pk}/remove/")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.project.is_member(self.ada))
        # Nor themselves (decided 2026-11-22, specs/organizations.md)
        remove_self = f"{self.url}{self.cleo.pk}/remove/"
        self.assertEqual(self.client.get(remove_self).status_code, 403)
        self.assertEqual(self.client.post(remove_self).status_code, 403)
        self.assertTrue(self.project.is_member(self.cleo))
        response = self.client.get(self.url)
        self.assertNotContains(response, "/remove/")
        self.assertNotContains(response, "Leave")

    def test_externals_dont_remove_themselves(self):
        pia = person("Pia", organization="Example Agency")
        Membership.objects.create(project=self.project, user=pia)
        self.client.force_login(pia)
        response = self.client.post(f"{self.url}{pia.pk}/remove/")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.project.is_member(pia))
        self.assertNotContains(self.client.get(self.url), "/remove/")

    def test_removing_asks_first(self):
        """GET is the question (a modal, or a page without JavaScript),
        POST removes"""
        self.client.force_login(self.ada)
        url = f"{self.url}{self.cleo.pk}/remove/"
        response = self.client.get(self.url)
        # In the row (decided 2026-11-22), the question in a modal
        self.assertContains(
            response,
            f'<a class="btn btn-sm btn-quiet" href="{url}"'
            ' title="Remove Cleo Example from the project"'
            ' aria-label="Remove Cleo Example from the project" data-modal>'
            "Remove</a>",
            html=True,
        )
        response = self.client.get(url)
        self.assertContains(response, "Remove Cleo Example from Website?")
        self.assertContains(
            response, "won&#x27;t see the project or hear about it any more"
        )
        self.assertContains(
            response, "Cleo Example is unassigned from its open to-dos."
        )
        self.assertTrue(self.project.is_member(self.cleo))
        response = self.client.get(url, headers={"HX-Modal": "true"})
        self.assertNotContains(response, "<html")
        self.assertContains(response, "Remove")
        response = self.client.post(url)
        self.assertRedirects(response, self.url)
        self.assertFalse(self.project.is_member(self.cleo))

    def test_removing_staff_from_an_all_access_project(self):
        Membership.objects.create(project=self.project, user=self.bob)
        self.client.force_login(self.ada)
        response = self.client.get(f"{self.url}{self.bob.pk}/remove/")
        self.assertContains(response, "still sees the project")
        self.assertNotContains(response, "won&#x27;t see")

    def test_staff_remove_themselves(self):
        self.client.force_login(self.ada)
        url = f"{self.url}{self.ada.pk}/remove/"
        response = self.client.get(url)
        self.assertContains(response, "Remove yourself from Website?")
        self.assertContains(response, "You still see it")
        self.assertRedirects(self.client.post(url), "/projects/")
        self.assertFalse(self.project.is_member(self.ada))
        limited = project("Salaries", members=[self.ada], all_access=False)
        url = f"/projects/{limited.pk}/people/{self.ada.pk}/remove/"
        response = self.client.get(url)
        self.assertContains(response, "You won&#x27;t see it any more")
        self.client.post(url)
        self.assertFalse(limited.is_member(self.ada))

    def test_removing_says_nothing_about_who_exists(self):
        """Non-members answer 404 like IDs nobody has, as in the API"""
        self.client.force_login(self.cleo)
        for pk in [self.bob.pk, 0]:
            response = self.client.post(f"{self.url}{pk}/remove/")
            self.assertEqual(response.status_code, 404, pk)

    def test_removing_drops_subscriptions_without_access(self):
        visible = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        todo = ops.create_todo(todolist=visible, title="Visible", creator=self.ada)
        ops.assign(todo, [self.cleo], actor=self.ada)
        self.assertTrue(Subscription.objects.filter(user=self.cleo).exists())
        self.client.force_login(self.ada)
        self.client.post(f"{self.url}{self.cleo.pk}/remove/")
        self.assertFalse(self.project.is_member(self.cleo))
        self.assertFalse(Subscription.objects.filter(user=self.cleo).exists())
        self.assertTrue(
            Event.objects.filter(
                action=Action.REMOVED, data__name__icontains="cleo"
            ).exists()
        )

    def test_staff_keep_subscriptions_in_all_access_projects(self):
        visible = ops.create_list(project=self.project, title="L", creator=self.ada)
        todo = ops.create_todo(todolist=visible, title="T", creator=self.ada)
        ops.assign(todo, [self.ada], actor=self.ada)
        Membership.objects.create(project=self.project, user=self.bob)
        self.client.force_login(self.bob)
        self.client.post(f"{self.url}{self.ada.pk}/remove/")
        self.assertTrue(Subscription.objects.filter(user=self.ada).exists())

    def test_limited_project_hidden(self):
        limited = project("Salaries", members=[self.ada], all_access=False)
        self.client.force_login(self.bob)
        url = f"/projects/{limited.pk}/people/"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.ada)
        self.client.post(f"{url}add/", {"notify": "default", "user": self.bob.pk})
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(limited.get_absolute_url()).status_code, 200)


class ClientsSeeTheirOrganizationsAddressesTest(TestCase):
    """As on the People page: the project's people page and the API
    (decided 2026-11-29 by the user, verification)"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.dora = person("Dora", client=True)
        self.olga = person("Olga", client=True, organization="Other Client Ltd")
        self.project = project(members=[self.ada, self.cleo, self.dora, self.olga])

    def test_page(self):
        self.client.force_login(self.cleo)
        response = self.client.get(f"/projects/{self.project.pk}/people/")
        self.assertContains(response, "dora@example.org")
        self.assertContains(response, "cleo@example.org")
        self.assertNotContains(response, "olga@example.org")
        self.assertNotContains(response, "ada@example.org")
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{self.project.pk}/people/")
        self.assertContains(response, "olga@example.org")

    def test_api(self):
        self.client.force_login(self.cleo)
        emails = {
            m["name"]: m["email"]
            for m in self.client.get(
                f"/api/v1/projects/{self.project.pk}/members/"
            ).json()
        }
        self.assertEqual(
            emails,
            {
                "Ada Example": None,
                "Cleo Example": "cleo@example.org",
                "Dora Example": "dora@example.org",
                "Olga Example": None,
            },
        )


class LimitingTest(TestCase):
    """Making a project limited takes access from staff who aren't members:
    their subscriptions go and they're unassigned from its open to-dos, as
    when they're removed (``update_project()``; unassigning decided
    2026-11-29 by the user, verification round 5)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada])
        self.list = ops.create_list(project=self.project, title="L", creator=self.ada)
        self.todo = ops.create_todo(todolist=self.list, title="T", creator=self.bob)
        # Assigned without being a member (moved there before verification
        # round 5); a completed one is history and keeps them
        self.todo.todo.assignees.add(self.bob)
        self.done = ops.create_todo(todolist=self.list, title="D", creator=self.ada)
        self.done.todo.assignees.add(self.bob)
        ops.complete(self.done, actor=self.ada)

    def test_unassigned(self):
        from biwak.projects import operations as project_ops

        project_ops.update_project(self.project, actor=self.ada, is_all_access=False)
        self.assertEqual(list(self.todo.todo.assignees.all()), [])
        self.assertEqual(list(self.done.todo.assignees.all()), [self.bob])
        self.assertTrue(
            Event.objects.filter(item=self.todo, action=Action.UNASSIGNED).exists()
        )

    def subscribers(self):
        return set(
            Subscription.objects.filter(item__project=self.project).values_list(
                "user__full_name", flat=True
            )
        )

    def test_web(self):
        self.assertEqual(self.subscribers(), {"Ada Example", "Bob Example"})
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/projects/{self.project.pk}/edit/",
            {"name": "Website", "description": "", "is_all_access": ""},
        )
        self.assertRedirects(response, self.project.get_absolute_url())
        self.assertEqual(self.subscribers(), {"Ada Example"})
        self.assertEqual(Event.objects.filter(action=Action.EDITED_PROJECT).count(), 1)

    def test_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.patch(
            f"/api/v1/projects/{self.project.pk}/",
            {"is_all_access": False},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.subscribers(), {"Ada Example"})

    def test_an_unchanged_form_records_nothing(self):
        self.client.force_login(self.ada)
        self.client.post(
            f"/projects/{self.project.pk}/edit/",
            {"name": "Website", "description": "", "is_all_access": "1"},
        )
        self.assertFalse(Event.objects.filter(action=Action.EDITED_PROJECT).exists())
        self.assertEqual(self.subscribers(), {"Ada Example", "Bob Example"})


class MemberModalsTest(TestCase):
    """Adding, inviting, creating and editing projects as modals"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.project = project(members=[self.ada])
        self.client.force_login(self.ada)
        self.headers = {"HTTP_HX_MODAL": "true"}

    def test_forms_render_without_the_page(self):
        for url in (
            f"/projects/{self.project.pk}/people/add/",
            f"/projects/{self.project.pk}/people/invite/",
            f"/projects/{self.project.pk}/edit/",
            "/projects/new/",
        ):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, "<nav")
                response = self.client.get(url, **self.headers)
                self.assertContains(response, 'id="modal-title"')
                self.assertContains(response, "data-modal-close")
                self.assertNotContains(response, "<nav")

    def test_saving_redirects_through_htmx(self):
        response = self.client.post(
            f"/projects/{self.project.pk}/people/add/",
            {"notify": "default", "user": self.bob.pk},
            **self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["HX-Redirect"], f"/projects/{self.project.pk}/people/"
        )
        self.assertTrue(self.project.is_member(self.bob))

    def test_errors_stay_in_the_dialog(self):
        response = self.client.post(
            f"/projects/{self.project.pk}/people/invite/",
            {"notify": "default", "email": "nope"},
            **self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("HX-Redirect", response)
        self.assertContains(response, "wb-form-title")
        response = self.client.post("/projects/new/", {"name": ""}, **self.headers)
        self.assertContains(response, "invalid-feedback")

    def test_create_as_a_modal(self):
        response = self.client.post(
            "/projects/new/", {"name": "Fresh", "color": ""}, **self.headers
        )
        self.assertIn("HX-Redirect", response)

    def test_clients_get_no_forms(self):
        cleo = person("Cleo", client=True)
        Membership.objects.create(project=self.project, user=cleo)
        self.client.force_login(cleo)
        for url in (
            f"/projects/{self.project.pk}/people/add/",
            f"/projects/{self.project.pk}/edit/",
            "/projects/new/",
        ):
            self.assertEqual(self.client.get(url, **self.headers).status_code, 403)


class MembersBoxTest(TestCase):
    def box(self, viewer, p):
        self.client.force_login(viewer)
        page = self.client.get(f"/projects/{p.pk}/").content.decode()
        return page[page.index("data-member-groups") :].split("<h2", 1)[0]

    def test_avatars_by_organization(self):
        """The "Members" box: each organization's name once, with a row of
        avatars linked to the people (decided 2026-11-28, GitHub issue #4),
        in the order of the project's people page (own staff, clients,
        externals, without one), by name within a group"""
        organization("Example Team", is_own=True)
        zoe = person("zoe")
        ada = person("Ada")
        cleo = person("Cleo", client=True, organization="Zebra Clients")
        dora = person(
            "Dora", client=True, organization="Zebra Clients", is_active=False
        )
        pia = external("Pia", organization_name="Alpine Agency")
        finn = person("Finn", organization=None)
        p = project(members=[zoe, cleo, finn, dora, ada, pia])
        box = self.box(ada, p)
        names = re.findall(r'<div class="wb-member-org">([^<]*)</div>', box)
        self.assertEqual(
            [n.strip() for n in names],
            [
                "Example Team",
                "Zebra Clients",
                "Alpine Agency",
                "Without an organization",
            ],
        )
        self.assertEqual(box.count("Zebra Clients"), 1)
        people = re.findall(r'href="/people/(\d+)/"', box)
        # Inactive people are hidden (decided 2026-11-29, GitHub issue #6)
        self.assertEqual(people, [str(u.pk) for u in (ada, zoe, cleo, pia, finn)])
        # Named by the avatar's title
        self.assertIn('title="Cleo Example"', box)
        self.assertNotIn("Dora", box)
        self.assertNotIn("wb-avatar-inactive", box)
        self.assertNotIn("Cleo Example, Zebra Clients", box)

    def test_an_organization_of_inactive_people_only_is_left_out(self):
        """Inactive people are hidden from the box (decided 2026-11-29 by the
        user, GitHub issue #6), so is an organization with nobody else, for
        staff and clients alike"""
        ada = person("Ada")
        cleo = person("Cleo", client=True, organization="Alpine Clients")
        gil = person("Gil", client=True, organization="Zebra Clients", is_active=False)
        p = project(members=[ada, cleo, gil])
        for viewer in [ada, cleo]:
            with self.subTest(viewer=viewer):
                box = self.box(viewer, p)
                self.assertIn(f'href="/people/{cleo.pk}/"', box)
                self.assertNotIn(f'href="/people/{gil.pk}/"', box)
                self.assertNotIn("Zebra Clients", box)

    def test_a_client_sees_the_same(self):
        ada = person("Ada")
        cleo = person("Cleo", client=True, organization="Zebra Clients")
        p = project(members=[ada, cleo])
        box = self.box(cleo, p)
        self.assertIn(f'href="/people/{ada.pk}/"', box)
        self.assertIn('title="Ada Example"', box)


class MemberEventNamesTest(TestCase):
    """A project's "added" and "removed" events show the person's current
    name, "Someone" to readers who may not know them (decided 2026-11-29 by
    the user, verification round 5)"""

    def setUp(self):
        from biwak.projects import operations as project_ops

        self.ada = person("Ada")
        self.quentin = person("Quentin")
        self.pia = external("Pia")
        self.project = project(members=[self.ada, self.pia], all_access=False)
        project_ops.add_member(self.project, self.quentin, actor=self.ada)
        project_ops.remove_member(self.project, self.quentin, actor=self.ada)
        User.objects.filter(pk=self.quentin.pk).update(full_name="Quinn Example")

    def feed(self, user):
        self.client.force_login(user)
        page = self.client.get(f"/projects/{self.project.pk}/feed/")
        _token, secret = APIToken.create_for(user=user, title="T", access="read")
        api = self.client.get(
            f"/api/v1/projects/{self.project.pk}/feed/",
            headers={"authorization": f"Bearer {secret}"},
        )
        data = [
            event["data"]
            for event in api.json()["results"]
            if event["action"] in {"added", "removed"}
        ]
        return page.content.decode(), data

    def test_externals_dont_learn_who(self):
        page, data = self.feed(self.pia)
        self.assertNotIn("Quentin", page)
        self.assertNotIn("Quinn", page)
        self.assertIn("removed Someone", page)
        self.assertIn("added Someone", page)
        self.assertEqual(data, [{"name": "Someone"}, {"name": "Someone"}])

    def test_staff_see_the_current_name(self):
        page, data = self.feed(self.ada)
        self.assertNotIn("Quentin", page)
        self.assertIn("Quinn", page)
        self.assertEqual([d["name"] for d in data], ["Quinn", "Quinn"])
        self.assertEqual({d["user"] for d in data}, {self.quentin.pk})


class DeactivatedMeanwhileTest(TestCase):
    """Somebody deactivated after the request read them is refused like
    somebody read inactive, and not told (decided 2026-11-29 by the user,
    verification round 11: added and mailed)"""

    def test_refused(self):
        ada = person("Ada")
        cleo = person("Cleo", client=True)
        p = project(members=[ada])
        stale = User.objects.get(pk=cleo.pk)
        with locks.meanwhile():
            User.objects.filter(pk=cleo.pk).update(is_active=False)
        with self.assertRaisesMessage(ops.Gone, "This person has been deactivated"):
            project_ops.add_member(p, stale, actor=ada)
        self.assertFalse(Membership.objects.filter(project=p, user=cleo).exists())
        self.assertFalse(OutgoingMail.objects.exists())

    def test_deleted(self):
        """An account deleted meanwhile (its invitation withdrawn) says so,
        not "deactivated" (found 2026-12-03, the risks of verification
        round 14)"""
        from biwak.organizations import operations as org_ops

        ada = person("Ada")
        cleo = person("Cleo", client=True)
        p = project(members=[ada])
        stale = User.objects.get(pk=cleo.pk)
        with locks.meanwhile():
            User.objects.filter(pk=cleo.pk).delete()
        with self.assertRaisesMessage(ops.Gone, org_ops.deleted_meanwhile(stale)):
            project_ops.add_member(p, stale, actor=ada)
        self.assertFalse(OutgoingMail.objects.exists())
