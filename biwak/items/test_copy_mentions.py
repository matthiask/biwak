"""Mentions in a copy's title (decided 2026-12-11 by the user,
verification round 25): one picked in the copy form, or written in the
API's title, that the list's own title didn't have is told as in a new
list's title, to whoever sees the copy; the copied ones aren't told.
And " (copy)" never cuts a mention's syntax."""

from django.test import TestCase
from django.urls import reverse

from biwak.accounts.models import APIToken
from biwak.activity.models import Action, Event, Mention
from biwak.items import operations as ops
from biwak.items.models import Item, Kind
from biwak.projects.models import Project
from biwak.test_utils import person, project, tags


def mention(user):
    return f"[@{user.get_short_name()}](person:{user.pk})"


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.zed = person("Zed")
        self.cleo = person("Cleo", client=True)
        self.dan = person("Dan", client=True, organization="Example Shop Ltd")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.zed])
        self.website = project("Website", members=[self.ada, self.dan])
        self.list = ops.create_list(
            project=self.pitch,
            title=f"Launch with {mention(self.bob)}",
            creator=self.ada,
        )

    def told(self, copy):
        event = Event.objects.get(item=copy, action=Action.CREATED)
        return event.data.get("mentioned", [])


class CopyListTest(Fixture, TestCase):
    def test_new_mentions_told_copied_ones_not(self):
        copy = ops.copy_list(
            self.list,
            project=self.pitch,
            title=f"Launch with {mention(self.bob)} and {mention(self.zed)}",
            actor=self.ada,
        )
        self.assertEqual(self.told(copy), [self.zed.pk])
        self.assertEqual(
            list(Mention.objects.filter(item=copy).values_list("user", flat=True)),
            [self.zed.pk],
        )

    def test_only_who_sees_the_copy(self):
        """Dan sees the copy in the website only when it's shown to
        clients; Cleo isn't in it"""
        title = f"Launch for {mention(self.dan)} and {mention(self.cleo)}"
        internal = ops.copy_list(
            self.list, project=self.website, title=title, actor=self.ada
        )
        self.assertEqual(self.told(internal), [])
        shown = ops.copy_list(
            self.list, project=self.website, title=title, actor=self.ada, visible=True
        )
        self.assertEqual(self.told(shown), [self.dan.pk])

    def test_copying_a_template_tells_nobody_again(self):
        template = Project.objects.create(name="Web project", is_template=True)
        source = ops.create_list(
            project=template, title=f"Ask {mention(self.zed)}", creator=self.ada
        )
        copy = ops.copy_list(
            source, project=self.pitch, title=source.title, actor=self.ada
        )
        self.assertEqual(self.told(copy), [])

    def test_into_a_template_nobody(self):
        template = Project.objects.create(name="Web project", is_template=True)
        copy = ops.copy_list(
            self.list,
            project=template,
            title=f"Launch with {mention(self.zed)}",
            actor=self.ada,
        )
        self.assertFalse(Mention.objects.filter(item=copy).exists())


class CopyTitleTest(Fixture, TestCase):
    def test_not_cut_inside_a_mention(self):
        """Found 2026-12-11, verification round 25: the cut for " (copy)"
        left half of the syntax"""
        limit = Item._meta.get_field("title").max_length
        tail = f" {mention(self.bob)}"
        title = "x" * (limit - len(tail)) + tail
        self.assertEqual(len(title), limit)
        ops.create_list(project=self.website, title=title, creator=self.ada)
        copied = ops.copy_title(title, self.website)
        self.assertEqual(copied, "x" * (limit - len(tail)) + " (copy)")
        self.assertLessEqual(len(copied), limit)

    def test_compares_shown_titles(self):
        """Mentions by person, not label (decided 2026-12-11 by the user,
        verification round 26): a label written before a rename is the
        same list's name"""
        ops.create_list(
            project=self.website,
            title=f"Ask [@Bob](person:{self.bob.pk})",
            creator=self.ada,
        )
        title = f"Ask [@Robert](person:{self.bob.pk})"
        self.assertEqual(ops.copy_title(title, self.website), f"{title} (copy)")
        # Somebody else, or the name as text, is another name
        self.assertEqual(
            ops.copy_title(f"Ask [@Bob](person:{self.zed.pk})", self.website),
            f"Ask [@Bob](person:{self.zed.pk})",
        )
        self.assertEqual(ops.copy_title("Ask @Bob", self.website), "Ask @Bob")


class CopyFormTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ada)

    def test_told_from_the_form(self):
        response = self.client.post(
            reverse("list_copy", args=[self.list.pk]),
            {
                "project": self.pitch.pk,
                "title": f"Launch with {mention(self.bob)} and {mention(self.zed)}",
                "dates": "keep",
            },
        )
        self.assertEqual(response.status_code, 302, response.content)
        copy = Item.objects.filter(kind=Kind.LIST).latest("pk")
        self.assertEqual(self.told(copy), [self.zed.pk])

    def test_from_a_template_offers_the_projects_people(self):
        """The project is known there: who will see the new list, following
        its switch, as a new list's"""
        template = Project.objects.create(name="Web project", is_template=True)
        source = ops.create_list(project=template, title="Onboarding", creator=self.ada)
        response = self.client.post(
            reverse("list_from_template", args=[self.website.pk]),
            {"source": source.pk},
        )
        (field,) = tags(response.content.decode(), cls="form-control", name="title")
        self.assertEqual(
            field["data-mentions"],
            reverse("mentionable_new", args=[self.website.pk]),
        )
        self.assertEqual(field["data-mentions-visible"], "#id_visible")


class CopyAPITest(Fixture, TestCase):
    def copy(self, **data):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        return self.client.post(
            f"/api/v1/lists/{self.list.pk}/copy/",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_title_mentions_resolved_and_told(self):
        response = self.copy(
            project_id=self.website.pk,
            visible_to_clients=True,
            title=f"Launch with {mention(self.bob)} for @Dan",
        )
        self.assertEqual(response.status_code, 201, response.content)
        copy = Item.objects.get(pk=response.json()["id"])
        self.assertEqual(
            copy.title, f"Launch with {mention(self.bob)} for {mention(self.dan)}"
        )
        self.assertEqual(self.told(copy), [self.dan.pk])

    def test_the_lists_own_title_tells_nobody(self):
        response = self.copy(project_id=self.pitch.pk)
        self.assertEqual(response.status_code, 201, response.content)
        copy = Item.objects.get(pk=response.json()["id"])
        self.assertEqual(self.told(copy), [])
