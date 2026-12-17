"""Merging projects: the modal, the project's menu and page, the archive,
the palette (specs/merging-projects.md)"""

import datetime

from django.test import TestCase

from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.palette.test_actions import palette_data
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.test_utils import (
    MODAL,
    assert_modal,
    assert_modal_redirect,
    assert_page,
    external,
    integration,
    person,
    project,
)


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.dora = person("Dora", client=True, organization="Example Shop Ltd")
        self.pia = external("Pia")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.cleo, self.pia])
        self.website = project("Website", members=[self.ada, self.dora])
        self.secret = project("Secret", members=[self.bob], all_access=False)
        self.old = project("Old", members=[self.ada])
        project_ops.archive_project(self.old, actor=self.ada)
        self.template = Project.objects.create(name="Template", is_template=True)
        self.list = ops.create_list(
            project=self.pitch, title="Launch", creator=self.ada, visible=True
        )
        ops.create_message(project=self.pitch, title="Hello", creator=self.ada)
        self.url = f"/projects/{self.pitch.pk}/merge/"
        self.client.force_login(self.ada)

    def key(self, target=None):
        target = target or self.website
        return f"{target.pk}:{project_ops.merge_plan(self.pitch, target).key()}"


class ModalTest(Fixture, TestCase):
    def test_the_menu(self):
        response = self.client.get(self.pitch.get_absolute_url())
        self.assertContains(response, self.url)
        self.assertContains(response, "Merge into another project…")
        # Not on templates and archived projects
        for other in [self.template, self.old]:
            response = self.client.get(other.get_absolute_url())
            self.assertNotContains(response, f"/projects/{other.pk}/merge/")

    def test_the_modal_and_the_page(self):
        response = self.client.get(self.url, headers=MODAL)
        assert_modal(self, response, title="Merge into another project")
        self.assertContains(response, "data-combobox")
        self.assertContains(response, f'<option value="{self.website.pk}">Website')
        # Not itself, archived projects, templates or what Ada can't open
        for name in ["Old", "Template", "Secret"]:
            self.assertNotContains(response, f">{name}</option>")
        self.assertNotContains(response, f'<option value="{self.pitch.pk}"')
        self.assertContains(response, "btn-destructive")
        assert_page(self, self.client.get(self.url), title="Merge into another project")

    def test_says_first_what_it_does(self):
        response = self.client.post(
            self.url, {"project": self.website.pk}, headers=MODAL
        )
        assert_modal(self, response, title="Merge into another project")
        self.assertContains(response, "Moves 1 list and 1 message to Website.")
        # Externals named apart, like clients (decided 2026-11-29 by the
        # user, verification round 9)
        self.assertContains(response, "Bob Example will be added to Website.")
        self.assertContains(
            response,
            "Cleo Example (client) will see Website&#x27;s visible items.",
        )
        self.assertContains(
            response, "Pia Example (external) will see Website&#x27;s items."
        )
        self.assertContains(
            response, "Dora Example (client) will see Pitch&#x27;s visible items."
        )
        self.assertContains(
            response, "Pitch will be archived, marked as merged into Website."
        )
        self.assertContains(response, f'name="confirmed" value="{self.key()}"')
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_the_targets_externals_and_all_staff(self):
        """Website's external Xia will see Pitch's items; Secret, limited,
        merged into the all-access Website: all staff will see its items
        there (decided 2026-11-29 by the user, verification round 9)"""
        xia = external("Xia")
        Membership.objects.create(project=self.website, user=xia)
        ops.create_list(project=self.secret, title="Raises", creator=self.bob)
        Membership.objects.create(project=self.secret, user=self.ada)
        response = self.client.post(
            f"/projects/{self.secret.pk}/merge/",
            {"project": self.website.pk},
            headers=MODAL,
        )
        self.assertContains(
            response, "Xia Example (external) will see Secret&#x27;s items."
        )
        self.assertContains(
            response, "Secret is limited: all staff will see its items in Website."
        )
        response = self.client.post(
            self.url, {"project": self.website.pk}, headers=MODAL
        )
        self.assertContains(
            response, "Xia Example (external) will see Pitch&#x27;s items."
        )
        self.assertNotContains(response, "is limited")

    def test_integrations_named_as_such(self):
        """Both ways, never "(external)" (decided 2026-12-17 by the user,
        verification round 34)"""
        Membership.objects.create(project=self.pitch, user=integration())
        Membership.objects.create(project=self.website, user=integration("Shop sync"))
        response = self.client.post(
            self.url, {"project": self.website.pk}, headers=MODAL
        )
        self.assertContains(
            response,
            "Newsletter outreach (integration) will see Website&#x27;s items.",
        )
        self.assertContains(
            response, "Shop sync (integration) will see Pitch&#x27;s items."
        )
        self.assertNotContains(response, "Shop sync (external)")

    def test_merges_once_confirmed(self):
        response = self.client.post(
            self.url,
            {"project": self.website.pk, "confirmed": self.key()},
            headers=MODAL,
        )
        assert_modal_redirect(self, response, self.website.get_absolute_url())
        self.assertFalse(Item.objects.filter(project=self.pitch).exists())
        self.pitch.refresh_from_db()
        self.assertEqual(self.pitch.merged_into, self.website)
        response = self.client.get(self.website.get_absolute_url())
        self.assertContains(response, "Merged Pitch into Website.")
        self.assertContains(response, "merged Pitch into Website")

    def test_asks_again_when_it_changed(self):
        key = self.key()
        ops.create_list(project=self.pitch, title="New", creator=self.ada)
        response = self.client.post(
            self.url, {"project": self.website.pk, "confirmed": key}, headers=MODAL
        )
        assert_modal(self, response, title="Merge into another project")
        self.assertContains(response, "Moves 2 lists and 1 message to Website.")
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_refused_meanwhile(self):
        """Archived after the request read it: the form says so"""
        from unittest import mock

        from biwak.items import operations as item_ops

        lock = item_ops.lock_projects

        def archiving(*pks):
            # Another request committing meanwhile
            with locks.meanwhile():
                Project.objects.filter(pk=self.website.pk).update(
                    archived_at=self.pitch.created_at
                )
            return lock(*pks)

        with mock.patch.object(item_ops, "lock_projects", side_effect=archiving):
            response = self.client.post(
                self.url,
                {"project": self.website.pk, "confirmed": self.key()},
                headers=MODAL,
            )
        self.assertContains(
            response, "Nothing moves into or out of an archived project."
        )
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_not_for_clients_and_externals(self):
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                self.client.force_login(user)
                response = self.client.get(self.pitch.get_absolute_url())
                self.assertNotContains(response, self.url)
                self.assertEqual(self.client.get(self.url).status_code, 403)
                response = self.client.post(
                    self.url, {"project": self.website.pk, "confirmed": self.key()}
                )
                self.assertEqual(response.status_code, 403)
        # Who can't open it gets a 404
        self.client.force_login(self.dora)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_not_templates_and_archived(self):
        for other in [self.template, self.old]:
            with self.subTest(project=other.name):
                url = f"/projects/{other.pk}/merge/"
                self.assertEqual(self.client.get(url).status_code, 404)


class MergedTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        project_ops.merge_project(self.pitch, into=self.website, actor=self.ada)

    def test_the_merged_project(self):
        response = self.client.get(self.pitch.get_absolute_url())
        self.assertContains(response, "data-merged-into")
        self.assertContains(
            response, f'Merged into <a href="{self.website.get_absolute_url()}">'
        )
        self.assertNotContains(response, "Everything stays readable.")
        # Its history stays readable
        self.assertContains(response, "merged Pitch into Website")

    def test_the_target_named_only_where_it_opens(self):
        Project.objects.filter(pk=self.website.pk).update(is_all_access=False)
        Membership.objects.filter(project=self.website, user=self.bob).delete()
        self.client.force_login(self.bob)
        response = self.client.get(self.pitch.get_absolute_url())
        self.assertContains(response, "Merged into another project")
        self.assertNotContains(response, self.website.get_absolute_url())
        response = self.client.get("/projects/?archived=1")
        self.assertContains(response, "merged into another project")

    def test_the_archive(self):
        response = self.client.get("/projects/?archived=1")
        self.assertContains(response, "merged into Website")

    def test_brought_back_from_the_archive(self):
        """It says when it was merged (found 2026-11-29 in verification
        round 9: "Merged into Website ." took the date from archiving)"""
        self.pitch.refresh_from_db()
        project_ops.unarchive_project(self.pitch, actor=self.ada)
        Project.objects.filter(pk=self.pitch.pk).update(
            merged_at=datetime.datetime(2026, 3, 1, 12, tzinfo=datetime.UTC)
        )
        response = self.client.get(self.pitch.get_absolute_url())
        self.assertContains(response, '<time datetime="2026-03-01T12:00:00+00:00"')


class PaletteTest(Fixture, TestCase):
    def labels(self, user):
        self.client.force_login(user)
        response = self.client.get(self.pitch.get_absolute_url())
        return {a["label"]: a for a in palette_data(response)["actions"]}

    def test_where_the_menu_has_it(self):
        action = self.labels(self.ada)["Merge into another project…"]
        self.assertEqual(action["url"], self.url)
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user):
                self.assertNotIn("Merge into another project…", self.labels(user))

    def test_not_on_other_pages(self):
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{self.pitch.pk}/people/")
        labels = {a["label"] for a in palette_data(response)["actions"]}
        self.assertNotIn("Merge into another project…", labels)
