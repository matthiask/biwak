"""Deactivated people stay assigned and show as inactive wherever assignees
show; the to-dos page lists their open to-dos (specs/handover.md)"""

from django.test import TestCase
from django.urls import reverse

from biwak.activity.models import Subscription
from biwak.checkins import operations as checkin_ops
from biwak.checkins.support import MONDAY_9, on_the_checkins_day
from biwak.items import operations as ops
from biwak.items.models import Item, Kind
from biwak.organizations import activation
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.test_utils import external, person, project


class InactiveAssigneesTest(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.gil = person("Gil")
        self.cleo = person("Cleo", client=True)
        self.website = project("Website", members=[self.ada, self.gil, self.cleo])
        self.todolist = ops.create_list(
            project=self.website, title="Launch", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.todolist,
            title="Write the copy",
            creator=self.ada,
            assignees=[self.gil],
        )
        activation.deactivate([self.gil], actor=self.root)
        self.gil.refresh_from_db()

    def test_rows_and_page(self):
        self.client.force_login(self.ada)
        for url in [
            self.todolist.get_absolute_url(),
            f"{self.todolist.get_absolute_url()}?view=board",
            self.todo.get_absolute_url(),
            "/todos/?assignee=anybody",
        ]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "wb-avatar-inactive")
                self.assertContains(
                    response, 'Gil <span class="text-body-secondary">(inactive)</span>'
                )

    def test_clients_see_it_too(self):
        self.client.force_login(self.cleo)
        response = self.client.get(self.todo.get_absolute_url())
        self.assertContains(response, "(inactive)")

    def test_the_timeline(self):
        other = ops.create_todo(todolist=self.todolist, title="Other", creator=self.ada)
        ops.assign(other, [self.ada], actor=self.ada)
        # An assignment from before somebody left
        bob = person("Bob")
        ops.assign(other, [bob], actor=self.ada)
        activation.deactivate([bob], actor=self.root)
        self.client.force_login(self.ada)
        response = self.client.get(other.get_absolute_url())
        self.assertContains(response, "Bob (inactive)")

    def test_not_offered_but_kept_in_the_picker(self):
        self.assertNotIn(self.gil, ops.assignable_people(self.todo, self.ada))
        self.client.force_login(self.ada)
        response = self.client.get(f"{self.todo.get_absolute_url()}edit/")
        self.assertContains(response, f'value="{self.gil.pk}" selected')
        self.assertContains(response, "Gil (inactive)")
        self.assertContains(response, "&quot;inactive&quot;: true")
        # Not offered when adding a to-do (the list's filter lists them, as
        # the to-dos page does, specs/todos.md, "Filters on a list")
        response = self.client.get(self.todolist.get_absolute_url())
        picker = response.context["form"]["assignees"]
        self.assertNotIn(f'<option value="{self.gil.pk}"', str(picker))
        self.assertIn(
            f'<option value="{self.gil.pk}"', str(response.context["filter_form"])
        )

    def test_the_todos_page_lists_them(self):
        self.client.force_login(self.ada)
        response = self.client.get("/todos/")
        self.assertContains(response, '<optgroup label="Inactive">')
        self.assertContains(response, f'<option value="{self.gil.pk}">Gil</option>')
        response = self.client.get(f"/todos/?assignee={self.gil.pk}")
        self.assertContains(response, "Write the copy")
        # Still nobody active's
        response = self.client.get("/todos/?assignee=nobody")
        self.assertContains(response, "Write the copy")

    def test_the_todos_page_lists_them_after_their_projects_are_archived(self):
        """Offered while assigned to open to-dos the person sees, also when
        they're in no active project any more: a copied list keeps them
        assigned without making them a member (verification round 37)"""
        shop = project("Shop", members=[self.ada])
        copy = ops.copy_list(
            self.todolist, project=shop, title="Launch", actor=self.ada
        )
        self.assertTrue(
            Item.objects.filter(parent=copy, todo__assignees=self.gil).exists()
        )
        project_ops.archive_project(self.website, actor=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get(f"/todos/?assignee={self.gil.pk}")
        self.assertContains(
            response, f'<option value="{self.gil.pk}" selected>Gil</option>'
        )
        self.assertContains(response, "Write the copy")
        self.assertNotContains(response, "not one of the available choices")
        # Not for somebody who sees none of them
        self.client.force_login(external("Pia"))
        response = self.client.get(f"/todos/?assignee={self.gil.pk}")
        self.assertNotContains(response, f'value="{self.gil.pk}"')

    def test_the_todos_page_leaves_out_those_it_wouldnt_list(self):
        """Not offered for to-dos the page doesn't list across projects: in
        a template, an archived project or an archived list (found
        2026-12-21, verification round 38: offered under "Inactive" for
        good, listing nothing)"""
        self.client.force_login(self.ada)
        option = f'value="{self.gil.pk}"'
        self.assertContains(self.client.get("/todos/"), option)
        for change, undo in [
            (
                lambda: Project.objects.filter(pk=self.website.pk).update(
                    is_template=True
                ),
                lambda: Project.objects.filter(pk=self.website.pk).update(
                    is_template=False
                ),
            ),
            (
                lambda: project_ops.archive_project(self.website, actor=self.ada),
                lambda: project_ops.unarchive_project(self.website, actor=self.ada),
            ),
        ]:
            change()
            response = self.client.get("/todos/")
            self.assertNotContains(response, option)
            # The project's own page still offers them
            response = self.client.get(f"/projects/{self.website.pk}/todos/")
            self.assertContains(response, option)
            undo()

    def test_api(self):
        self.client.force_login(self.ada)
        data = self.client.get(f"/api/v1/todos/{self.todo.pk}/").json()
        [gil] = data["assignees"]
        self.assertEqual((gil["id"], gil["is_active"]), (self.gil.pk, False))
        data = self.client.get(f"/api/v1/todos/?assignee={self.gil.pk}").json()
        self.assertEqual([t["id"] for t in data["results"]], [self.todo.pk])

    def test_the_api_keeps_them_when_changing_assignees(self):
        # Like the edit form (``assignable_or_assigned()``): sending the
        # assignees back with somebody added doesn't need Gil taken out
        self.client.force_login(self.ada)
        response = self.client.patch(
            f"/api/v1/todos/{self.todo.pk}/",
            {"assignees": [self.gil.pk, self.ada.pk]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self.todo.todo.assignees.all()), {self.gil, self.ada})
        # Not added where they aren't assigned
        other = ops.create_todo(todolist=self.todolist, title="Other", creator=self.ada)
        response = self.client.patch(
            f"/api/v1/todos/{other.pk}/",
            {"assignees": [self.gil.pk]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(other.todo.assignees.exists())

    def test_assigning_several_keeps_them_with_replace(self):
        # The handover skill repeats co-assignees with ``--replace``
        bob = person("Bob")
        self.website.memberships.create(user=bob)
        other = ops.create_todo(
            todolist=self.todolist,
            title="Other",
            creator=self.ada,
            assignees=[self.ada],
        )
        self.client.force_login(self.ada)
        response = self.client.post(
            "/api/v1/todos/assign/",
            {"ids": [self.todo.pk], "people": [bob.pk, self.gil.pk], "replace": True},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(self.todo.todo.assignees.all()), {self.gil, bob})
        # The page too
        response = self.client.post(
            f"{reverse('todos_assign')}?items={self.todo.pk}",
            {"people": [self.ada.pk, self.gil.pk], "replace": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(set(self.todo.todo.assignees.all()), {self.gil, self.ada})
        # Not added to to-dos they aren't assigned to: all or nothing
        response = self.client.post(
            "/api/v1/todos/assign/",
            {"ids": [self.todo.pk, other.pk], "people": [self.gil.pk]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(other.todo.assignees.all()), {self.ada})

    def test_copying_the_list(self):
        """The copy keeps them assigned, without subscribing them (decided
        2026-11-28)"""
        self.client.force_login(self.ada)
        pk = self.website.pk
        response = self.client.post(
            f"/lists/{self.todolist.pk}/copy/",
            {
                "project": pk,
                "title": "Launch",
                "dates": "keep",
                "visible": "on",
                "confirmed": f"{pk}:1",
            },
        )
        self.assertEqual(response.status_code, 302)
        copy = Item.objects.get(
            parent__project=self.website, title="Write the copy", pk__gt=self.todo.pk
        )
        self.assertEqual(list(copy.todo.assignees.all()), [self.gil])
        self.assertFalse(Subscription.objects.filter(item=copy, user=self.gil).exists())

    def test_where_they_acted(self):
        """ "(inactive)" after the names of people who left where they
        acted too: the to-do peek's comments, the project page's docs and
        files, a doc's versions (decided 2026-12-21 by the user,
        verification round 38)"""
        hal = person("Hal")
        self.website.memberships.create(user=hal)
        ops.add_comment(self.todo, author=hal, content="Zebra")
        doc = ops.create_doc(project=self.website, title="Notes", creator=hal)
        activation.deactivate([hal], actor=self.root)
        self.client.force_login(self.ada)
        for url in [
            reverse("todo_peek", args=[self.todo.pk]),
            self.website.get_absolute_url(),
            reverse("doc_versions", args=[doc.pk]),
        ]:
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "Hal (inactive)")


class MovedIntoALimitedProjectTest(TestCase):
    """Gil, deactivated, assigned in the all-access Website without being a
    member: moved or merged into the limited Shop he's added as an
    inactive member and stays assigned, for the handover (decided
    2026-11-29 by the user, verification round 9: unassigned, while
    active ones were added)"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.gil = person("Gil")
        self.website = project("Website", members=[self.ada])
        self.shop = project("Shop", members=[self.ada], all_access=False)
        self.todolist = ops.create_list(
            project=self.website, title="Launch", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.todolist,
            title="Write the copy",
            creator=self.ada,
            assignees=[self.gil],
        )
        # Assigning made him a member; he isn't one anymore
        Membership.objects.filter(project=self.website, user=self.gil).delete()
        activation.deactivate([self.gil], actor=self.root)
        self.gil.refresh_from_db()

    def check(self):
        self.assertTrue(self.shop.is_member(self.gil))
        self.assertEqual(list(self.todo.todo.assignees.all()), [self.gil])

    def test_moved(self):
        added, dropped = ops.move_people(self.todolist, self.shop)
        self.assertEqual((list(added), list(dropped)), ([self.gil], []))
        ops.move_to_project(self.todolist, project=self.shop, actor=self.ada)
        self.check()

    def test_merged(self):
        plan = project_ops.merge_plan(self.website, self.shop)
        self.assertEqual((plan.added, plan.dropped), ([self.gil], []))
        project_ops.merge_project(
            self.website, into=self.shop, actor=self.ada, key=plan.key()
        )
        self.check()

    def test_todos_moved(self):
        orders = ops.create_list(project=self.shop, title="Orders", creator=self.ada)
        ops.move_todos_to([self.todo], todolist=orders, actor=self.ada)
        self.check()

    def test_not_into_an_all_access_project(self):
        """There he stays assigned without being added"""
        pitch = project("Pitch", members=[self.ada])
        ops.move_to_project(self.todolist, project=pitch, actor=self.ada)
        self.assertFalse(pitch.is_member(self.gil))
        self.assertEqual(list(self.todo.todo.assignees.all()), [self.gil])


@on_the_checkins_day
class InactiveInTemplatesTest(TestCase):
    """A template's assignees and people asked who were deactivated stay on
    the new project's to-dos and questions (decided 2026-11-28), not
    subscribed to the to-dos, subscribed to the questions (decided
    2026-11-29 by the user, verification round 5)"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.gil = person("Gil")
        self.template = project_ops.create_template(name="Web", actor=self.ada)
        todolist = ops.create_list(
            project=self.template, title="Launch", creator=self.ada
        )
        ops.create_todo(
            todolist=todolist,
            title="Write the copy",
            creator=self.ada,
            assignees=[self.gil],
        )
        checkin_ops.create_question(
            project=self.template,
            title="What are you working on?",
            creator=self.ada,
            people=[self.gil, self.ada],
            **MONDAY_9,
        )
        activation.deactivate([self.gil], actor=self.root)

    def test_api(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            "/api/v1/projects/",
            {"name": "Website", "template": self.template.pk},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        website = Project.objects.get(pk=response.json()["id"])
        todo = Item.objects.get(project=website, kind=Kind.TODO)
        self.assertEqual(list(todo.todo.assignees.all()), [self.gil])
        question = Item.objects.get(project=website, kind=Kind.QUESTION)
        self.assertEqual(set(question.question.people.all()), {self.ada, self.gil})
        self.assertFalse(Subscription.objects.filter(item=todo, user=self.gil).exists())
        # Subscribed to the question, judged as if active (decided
        # 2026-11-29 by the user, verification round 5)
        self.assertTrue(
            Subscription.objects.filter(item=question, user=self.gil).exists()
        )
        # Not asked: only active people are
        self.assertEqual(checkin_ops._recipients(question.question), [self.ada])
