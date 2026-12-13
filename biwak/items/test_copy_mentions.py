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
        # Both stored, the copied one silently (decided 2026-12-13 by the
        # user, verification round 27)
        self.assertEqual(
            set(Mention.objects.filter(item=copy).values_list("user", flat=True)),
            {self.bob.pk, self.zed.pk},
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


class CopiedMentionsStoredTest(Fixture, TestCase):
    """Copies get the mentions of what they copy stored silently, so that
    search finds them by the current names their pages show; nobody told
    (decided 2026-12-13 by the user, verification round 27)"""

    def mentioned(self, item):
        return set(
            Mention.objects.filter(item=item, comment=None).values_list(
                "user", flat=True
            )
        )

    def test_a_copied_list(self):
        source = ops.create_list(
            project=self.pitch,
            title=f"Plan with {mention(self.bob)}",
            description=f"Ask {mention(self.zed)}",
            creator=self.ada,
        )
        todo = ops.create_todo(
            todolist=source,
            title=f"Call {mention(self.bob)}",
            notes=f"Then {mention(self.zed)}",
            creator=self.ada,
        )
        copy = ops.copy_list(
            source, project=self.pitch, title=source.title, actor=self.ada
        )
        (copied,) = copy.children.all()
        self.assertNotEqual(copied, todo)
        self.assertEqual(self.mentioned(copy), {self.bob.pk, self.zed.pk})
        self.assertEqual(self.mentioned(copied), {self.bob.pk, self.zed.pk})
        # Nobody told
        self.assertEqual(self.told(copy), [])

    def test_only_who_sees_the_copy(self):
        source = ops.create_list(
            project=self.website,
            title="Shop",
            description=f"Ask {mention(self.dan)}",
            creator=self.ada,
            visible=True,
        )
        self.assertEqual(self.mentioned(source), {self.dan.pk})
        internal = ops.copy_list(
            source, project=self.website, title="Shop", actor=self.ada
        )
        self.assertEqual(self.mentioned(internal), set())

    def test_a_project_from_a_template(self):
        from biwak.projects import operations as project_ops

        template = project_ops.create_template(name="Web project", actor=self.ada)
        bob, zed = mention(self.bob), mention(self.zed)
        source = ops.create_list(
            project=template,
            title=f"Plan with {bob}",
            description=f"Ask {zed}",
            creator=self.ada,
        )
        ops.create_todo(
            todolist=source, title=f"Call {bob}", notes=zed, creator=self.ada
        )
        ops.create_message(
            project=template, title=f"Hello {bob}", content=zed, creator=self.ada
        )
        ops.create_doc(
            project=template, title=f"Brief {bob}", content=zed, creator=self.ada
        )
        folder = ops.create_folder(project=template, title="Design", creator=self.ada)
        from django.core.files.base import ContentFile

        ops.create_upload(
            project=template,
            file=ContentFile(b"logo", name="logo.svg"),
            title=f"Logo {bob}",
            description=zed,
            creator=self.ada,
            parent=folder,
        )
        self.assertFalse(Mention.objects.filter(item__project=template).exists())
        new = project_ops.create_from_template(
            template, actor=self.ada, name="Shop", members=[self.bob, self.zed]
        )
        items = Item.objects.filter(project=new).exclude(kind=Kind.FOLDER)
        self.assertEqual(
            {item.kind for item in items},
            {Kind.LIST, Kind.TODO, Kind.MESSAGE, Kind.DOC, Kind.FILE},
        )
        for item in items:
            with self.subTest(kind=item.kind):
                self.assertEqual(self.mentioned(item), {self.bob.pk, self.zed.pk})
        self.assertFalse(
            Event.objects.filter(project=new, data__has_key="mentioned").exists()
        )


class TypedIntoACopyTest(Fixture, TestCase):
    """A mention typed into a copy of a person whose mention there was
    only copied tells them: copied mentions don't count as known (decided
    2026-12-13 by the user, verification round 28)"""

    def setUp(self):
        super().setUp()
        self.source = ops.create_list(
            project=self.pitch,
            title="Plan",
            description=f"Ask {mention(self.bob)}",
            creator=self.ada,
        )
        self.copy = ops.copy_list(
            self.source, project=self.pitch, title="Plan (copy)", actor=self.ada
        )

    def edited(self, item):
        event = Event.objects.filter(item=item, action=Action.EDITED).latest("pk")
        return event.data.get("mentioned", [])

    def test_typed_again_tells(self):
        ops.update_list(
            self.copy,
            actor=self.ada,
            description=f"Ask {mention(self.bob)}, then {mention(self.bob)}",
        )
        self.assertEqual(self.edited(self.copy), [self.bob.pk])
        # Told now: known from here on, as in originals
        self.assertFalse(Mention.objects.get(item=self.copy, user=self.bob).copied)

    def test_an_edit_not_typing_it_tells_nobody(self):
        ops.update_list(
            self.copy, actor=self.ada, description=f"Please ask {mention(self.bob)}"
        )
        self.assertEqual(self.edited(self.copy), [])

    def test_the_original_stays_silent(self):
        ops.update_list(
            self.source,
            actor=self.ada,
            description=f"Ask {mention(self.bob)}, then {mention(self.bob)}",
        )
        self.assertEqual(self.edited(self.source), [])

    def test_a_copied_message_from_a_template(self):
        from biwak.files import operations as file_ops
        from biwak.projects import operations as project_ops

        template = project_ops.create_template(name="Web project", actor=self.ada)
        ops.create_message(
            project=template,
            title="Hello",
            content=f"Ask {mention(self.bob)}",
            creator=self.ada,
        )
        new = project_ops.create_from_template(
            template, actor=self.ada, name="Shop", members=[self.bob]
        )
        message = Item.objects.get(project=new, kind=Kind.MESSAGE)
        file_ops.update_message(
            message,
            actor=self.ada,
            content=f"Ask {mention(self.bob)} and {mention(self.bob)}",
        )
        self.assertEqual(self.edited(message), [self.bob.pk])
