"""Folders' titles get ``Mention`` rows, as other items' titles do: told
on create and rename, stored silently in copies (decided 2026-12-13 by
the user, verification round 28), so search finds them by the current
names their pages show"""

from django.test import TestCase

from biwak.activity.models import Action, Event, Mention
from biwak.files import operations as file_ops
from biwak.items import operations as ops
from biwak.items.models import Item, Kind
from biwak.projects import operations as project_ops
from biwak.search.queries import search
from biwak.test_utils import person, project


def mention(user):
    return f"[@{user.get_short_name()}](person:{user.pk})"


class FolderMentionsTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.zed = person("Zed")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.zed])
        self.folder = ops.create_folder(
            project=self.pitch, title=f"Notes for {mention(self.bob)}", creator=self.ada
        )

    def rows(self, item):
        return dict(
            Mention.objects.filter(item=item, comment=None).values_list(
                "user", "copied"
            )
        )

    def told(self, item, action):
        event = Event.objects.filter(item=item, action=action).latest("pk")
        return event.data.get("mentioned", [])

    def test_a_new_folder(self):
        self.assertEqual(self.rows(self.folder), {self.bob.pk: False})
        self.assertEqual(self.told(self.folder, Action.CREATED), [self.bob.pk])

    def test_renaming(self):
        file_ops.update_folder(
            self.folder,
            actor=self.ada,
            title=f"Notes for {mention(self.bob)} and {mention(self.zed)}",
        )
        self.assertEqual(
            self.rows(self.folder), {self.bob.pk: False, self.zed.pk: False}
        )
        self.assertEqual(self.told(self.folder, Action.EDITED), [self.zed.pk])

    def test_a_project_from_a_template(self):
        template = project_ops.create_template(name="Web project", actor=self.ada)
        ops.create_folder(
            project=template, title=f"Notes for {mention(self.bob)}", creator=self.ada
        )
        new = project_ops.create_from_template(
            template, actor=self.ada, name="Shop", members=[self.bob]
        )
        copy = Item.objects.get(project=new, kind=Kind.FOLDER)
        self.assertEqual(self.rows(copy), {self.bob.pk: True})
        self.assertFalse(
            Event.objects.filter(project=new, data__has_key="mentioned").exists()
        )

    def test_found_by_the_current_name(self):
        self.bob.full_name = "Robert Example"
        self.bob.save()
        self.assertEqual(set(search(self.ada, "robert")), {self.folder})
