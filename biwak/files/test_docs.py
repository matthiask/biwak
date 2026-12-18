import datetime as dt
import json
from unittest import mock

import time_machine
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken, NotificationLevel
from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import subscribe
from biwak.collab import live, ytext
from biwak.files import operations
from biwak.items import operations as ops
from biwak.items.models import DocVersion, Item
from biwak.projects import locks
from biwak.projects.operations import archive_project, unarchive_project
from biwak.test_utils import (
    assert_modal,
    assert_modal_redirect,
    bare_doc,
    person,
    project,
)


POST_ONLY = {"doc_read_only", "doc_version_restore", "item_move"}


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.public = ops.create_folder(
            project=self.project, title="Public", creator=self.ada, visible=True
        )
        self.private = ops.create_folder(
            project=self.project, title="Private", creator=self.ada
        )
        self.shared = bare_doc(
            project=self.project,
            title="Shared doc",
            content="Shared **text**",
            creator=self.ada,
            visible=True,
        )
        self.secret = bare_doc(
            project=self.project,
            title="Secret doc",
            content="Internal",
            creator=self.ada,
        )
        self.nested = bare_doc(
            project=self.project,
            title="Nested",
            content="In a folder",
            creator=self.ada,
            parent=self.public,
        )

    def url(self, name, item, *args):
        return reverse(name, args=[item.pk, *args])

    def latest(self, item):
        return item.doc.versions.first()


class DocPageTest(Fixture, TestCase):
    def test_the_content_is_in_a_card(self):
        self.client.force_login(self.ada)
        html = self.client.get(self.shared.get_absolute_url()).content.decode()
        card = html.index('<div class="card mb-4">')
        self.assertLess(card, html.index('id="live-text"'))
        self.assertLess(
            html.index("<strong>text</strong>"), html.index("</div>", card) + 200
        )

    def text(self, user, doc):
        self.client.force_login(user)
        html = self.client.get(doc.get_absolute_url()).content.decode()
        start = html.index('id="live-text"')
        return html[start : html.index("</div>\n", start)]

    def test_the_first_line_as_a_heading_is_the_title_only(self):
        """The header shows it: the text leaves it out, also for people who
        may tick its task list (the boxes keep their numbers)"""
        doc = bare_doc(
            project=self.project,
            title="Plan",
            content="# Plan\n\n- [ ] One\n- [x] Two\n\n## Next",
            creator=self.ada,
            visible=True,
        )
        for user in [self.ada, self.cleo, self.bob]:
            with self.subTest(user=user):
                text = self.text(user, doc)
                self.assertNotIn("Plan", text)
                self.assertIn("<h2>Next</h2>", text)
                self.assertIn('data-index="0" aria-label="One"', text)
                self.assertIn('data-index="1" aria-label="Two"', text)

    def test_a_heading_after_the_first_line_stays(self):
        for content in ["Intro\n\n# Plan", "[ref]: https://example.com\n# Plan"]:
            with self.subTest(content=content):
                doc = bare_doc(
                    project=self.project,
                    title="Intro",
                    content=content,
                    creator=self.ada,
                    visible=True,
                )
                self.assertIn("<h1>Plan</h1>", self.text(self.ada, doc))

    def test_staff_and_clients_read_visible_docs(self):
        for user in [self.ada, self.cleo]:
            self.client.force_login(user)
            for doc in [self.shared, self.nested]:
                response = self.client.get(doc.get_absolute_url())
                # The tab for staff only (decided 2026-12-13 by the user)
                self.assertEqual(
                    "Clients can see this" in response.content.decode(),
                    not user.is_client,
                )
                # Clients edit only docs they created, and watch the others
                self.assertContains(response, self.url("doc_edit", doc))
                if user.is_client:
                    self.assertContains(response, "Watch live")
                    self.assertNotContains(response, "Make read-only")
                else:
                    self.assertContains(response, "Edit")
                    self.assertContains(response, "Make read-only")
        self.assertContains(
            self.client.get(self.shared.get_absolute_url()), "<strong>text</strong>"
        )

    def test_internal_docs_are_404_for_clients_through_every_entry(self):
        self.client.force_login(self.cleo)
        version = self.latest(self.secret)
        for name, args in [
            ("doc", []),
            ("doc_edit", []),
            ("doc_read_only", []),
            ("doc_versions", []),
            ("doc_version", [version.pk]),
            ("doc_version_restore", [version.pk]),
            ("item_move", []),
        ]:
            url = self.url(name, self.secret, *args)
            with self.subTest(name=name):
                if name not in POST_ONLY:
                    self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url, {"title": "x"}).status_code, 404)
        self.assertEqual(self.latest(self.secret).content, "Internal")

    def test_a_visible_doc_in_an_internal_folder_is_not_possible_but_moving_works(self):
        moved = bare_doc(
            project=self.project, title="Moved", creator=self.ada, parent=self.private
        )
        self.client.force_login(self.cleo)
        self.assertEqual(self.client.get(moved.get_absolute_url()).status_code, 404)
        ops.move_item(moved, parent=self.public, actor=self.ada)
        self.assertEqual(self.client.get(moved.get_absolute_url()).status_code, 200)
        ops.move_item(moved, parent=self.private, actor=self.ada)
        self.assertEqual(self.client.get(moved.get_absolute_url()).status_code, 404)

    def test_hiding_a_doc_hides_it_from_clients(self):
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        self.client.force_login(self.cleo)
        self.assertEqual(
            self.client.get(self.shared.get_absolute_url()).status_code, 404
        )

    def test_comments(self):
        self.client.force_login(self.cleo)
        self.client.post(
            self.shared.get_absolute_url(), {"form": "comment", "content": "Nice doc"}
        )
        self.assertContains(self.client.get(self.shared.get_absolute_url()), "Nice doc")
        self.client.force_login(self.ada)
        self.assertEqual(self.shared.comments.count(), 1)

    def test_non_members_get_404(self):
        self.client.force_login(person("Dan", client=True))
        self.assertEqual(
            self.client.get(self.shared.get_absolute_url()).status_code, 404
        )

    def test_the_trash(self):
        self.client.force_login(self.ada)
        self.client.post(reverse("item_trash", args=[self.secret.pk]))
        self.assertEqual(
            self.client.get(self.secret.get_absolute_url()).status_code, 404
        )

    def test_moving(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("item_move", args=[self.secret.pk]),
            {"folder": self.public.pk, "confirmed": self.public.pk},
        )
        self.assertRedirects(response, self.secret.get_absolute_url())
        self.secret.refresh_from_db()
        self.assertTrue(self.secret.is_client_visible)


class NewDocTest(Fixture, TestCase):
    """New docs are drafts opening the editor at once, nobody's business
    until they have text (specs/files.md, "Docs")"""

    def new_url(self, folder=None):
        url = reverse("doc_new", args=[self.project.pk])
        return f"{url}?folder={folder.pk}" if folder else url

    def new(self, user=None, folder=None):
        self.client.force_login(user or self.ada)
        response = self.client.get(self.new_url(folder))
        self.assertEqual(response.status_code, 200)
        return response, Item.objects.filter(is_draft=True).latest("pk")

    def type(self, item, text, user=None):
        with self.captureOnCommitCallbacks(execute=True):
            live.apply_text(item.doc, text, user=user or self.ada)
            operations.save_live(item.pk)
        item.refresh_from_db()
        return item

    def test_a_templates_doc_asks_nobody(self):
        """Nothing in a template tells anybody (specs/templates.md; found
        2026-11-28, verification round 2: "Done" asked whom to tell)"""
        from biwak.projects import operations as project_ops

        template = project_ops.create_template(name="Kickoff", actor=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get(reverse("doc_new", args=[template.pk]))
        self.assertFalse(response.context["ask_to_tell"])

    def test_the_editor_opens_with_a_draft(self):
        response, draft = self.new(folder=self.private)
        self.assertEqual(draft.doc.content, "# ")
        self.assertEqual(draft.parent, self.private)
        self.assertContains(response, f'data-collab="/ws/docs/{draft.pk}"')
        self.assertContains(
            response, f'data-collab-draft="{self.url("doc_edit", draft)}"'
        )
        # "Done" asks whom to tell
        self.assertContains(response, f'href="{self.url("doc_tell", draft)}"')
        self.assertEqual(live.access(self.ada, draft.pk), live.WRITE)
        # No event, no version; its creator the only subscriber
        self.assertFalse(Event.objects.filter(item=draft).exists())
        self.assertEqual(draft.doc.versions.count(), 0)
        self.assertEqual([s.user for s in draft.subscriptions.all()], [self.ada])
        # Every visit is a new one
        _response, other = self.new(folder=self.private)
        self.assertNotEqual(other, draft)

    def test_a_draft_is_nobodys_business(self):
        _response, draft = self.new(folder=self.public)
        self.assertTrue(draft.is_client_visible)  # as the folder says
        for user in [self.ada, self.bob, self.cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                for url in [
                    self.public.get_absolute_url(),
                    reverse("project", args=[self.project.pk]),
                    reverse("feed"),
                    reverse("search") + "?q=Untitled",
                ]:
                    self.assertNotContains(self.client.get(url), f"/docs/{draft.pk}/")
                self.assertNotIn(
                    draft.pk,
                    [
                        e["id"]
                        for e in self.client.get(
                            f"/api/v1/projects/{self.project.pk}/files/",
                            {"folder_id": self.public.pk},
                        ).json()["entries"]
                    ],
                )
        # Others don't get it at all, its creator only its editor
        for user in [self.bob, self.cleo]:
            self.client.force_login(user)
            for name in ["doc", "doc_edit", "doc_tell", "item_subscribers"]:
                self.assertEqual(
                    self.client.get(self.url(name, draft)).status_code, 404, name
                )
            self.assertIsNone(live.access(user, draft.pk))
        self.client.force_login(self.ada)
        self.assertEqual(self.client.get(f"/api/v1/docs/{draft.pk}/").status_code, 404)
        # "Done" before writing: back to the folder
        self.assertRedirects(
            self.client.get(draft.get_absolute_url()),
            self.public.get_absolute_url(),
        )

    def test_it_becomes_a_doc_with_text(self):
        subscribe(self.bob, self.private)
        _response, draft = self.new(folder=self.private)
        draft = self.type(draft, "#  \n")
        self.assertTrue(draft.is_draft)
        self.assertFalse(Event.objects.filter(item=draft).exists())
        before = draft.created_at
        draft = self.type(draft, "# Minutes\n\nWe met, @Bob too")
        self.assertFalse(draft.is_draft)
        self.assertEqual(draft.title, "Minutes")
        self.assertGreater(draft.created_at, before)
        self.assertEqual(draft.doc.versions.count(), 1)
        event = Event.objects.get(item=draft)
        self.assertEqual(event.action, Action.CREATED)
        # Quiet: the folder's subscribers aren't told
        self.assertFalse(Notification.objects.filter(event=event).exists())
        self.client.force_login(self.bob)
        self.assertContains(self.client.get(self.private.get_absolute_url()), "Minutes")

    def test_mentions_in_the_first_text_tell(self):
        _response, draft = self.new()
        draft = self.type(draft, f"# Minutes\n\n[@Bob](person:{self.bob.pk})")
        event = Event.objects.get(item=draft)
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )

    def test_clients_dont_create_docs(self):
        """Clients create to-dos, comments and messages (specs/access.md)"""
        self.client.force_login(self.cleo)
        self.assertEqual(self.client.get(self.new_url()).status_code, 403)
        self.assertEqual(self.client.get(self.new_url(self.public)).status_code, 403)
        # Internal folders stay 404
        self.assertEqual(self.client.get(self.new_url(self.private)).status_code, 404)
        self.assertFalse(Item.objects.filter(is_draft=True).exists())

    def test_a_folder_of_another_project_is_404(self):
        other = project("Other", members=[self.ada])
        folder = ops.create_folder(project=other, title="Elsewhere", creator=self.ada)
        self.client.force_login(self.ada)
        self.assertEqual(self.client.get(self.new_url(folder)).status_code, 404)

    def old_draft(self):
        _response, draft = self.new()
        Item.objects.filter(pk=draft.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        return draft

    def test_a_draft_with_typing_not_saved_yet_stays(self):
        """Typed but not merged yet (``save_pending`` failed, or it arrived
        after it ran): not deleted with what's in it"""
        draft = self.old_draft()
        live.apply_text(draft.doc, "# Notes", user=self.ada)
        self.assertEqual(ops.delete_drafts(), 0)
        self.assertTrue(Item.objects.filter(pk=draft.pk, is_draft=True).exists())

    def test_a_draft_published_after_listing_stays(self):
        """Checked again under its lock: published in the meantime, it's a
        doc and stays"""
        draft = self.old_draft()
        real = ops.lock_projects_of

        def publish(*items):
            # Published by its editor right after delete_drafts() read it
            with locks.meanwhile():
                Item.objects.filter(pk=draft.pk).update(is_draft=False)
            return real(*items)

        with mock.patch.object(ops, "lock_projects_of", publish):
            self.assertEqual(ops.delete_drafts(), 0)
        self.assertTrue(Item.objects.filter(pk=draft.pk, is_draft=False).exists())

    def test_a_draft_moved_meanwhile(self):
        """Moved to another project after the run read it: it isn't
        stopped there, the others go (found 2026-11-29, verification
        round 11: ``MovedAway`` stopped the run; decided by the user:
        skipped quietly where it can't be locked)"""
        first, second = self.old_draft(), self.old_draft()
        other = project("Other", members=[self.ada])
        real = ops.lock_projects_of

        def moving(*items):
            if getattr(items[0], "pk", items[0]) == first.pk:
                with locks.meanwhile():
                    Item.objects.filter(pk=first.pk).update(project=other)
            return real(*items)

        with mock.patch.object(ops, "lock_projects_of", moving):
            self.assertEqual(ops.delete_drafts(), 2)
        self.assertFalse(Item.objects.filter(pk__in=[first.pk, second.pk]).exists())

    def test_deleting_a_draft_tells_its_open_editor(self):
        from unittest import mock

        draft = self.old_draft()
        with (
            mock.patch.object(live, "check_access") as check_access,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(ops.delete_drafts(), 1)
        check_access.assert_called_once_with(doc=draft.pk)

    def test_empty_drafts_go_after_a_day(self):
        _response, empty = self.new()
        _response, written = self.new()
        _response, fresh = self.new()
        Item.objects.filter(pk__in=[empty.pk, written.pk]).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        # Typed, not saved yet (the server stopped): saved first, a doc
        live.apply_text(written.doc, "# Notes", user=self.ada)
        call_command("fairy_tasks")
        self.assertFalse(Item.objects.filter(pk=empty.pk).exists())
        self.assertTrue(Item.objects.filter(pk=fresh.pk, is_draft=True).exists())
        written.refresh_from_db()
        self.assertFalse(written.is_draft)
        self.assertEqual(written.title, "Notes")


class TellFixture(Fixture):
    """A draft of Ada's"""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.ada)
        self.client.get(reverse("doc_new", args=[self.project.pk]))
        self.doc = Item.objects.get(is_draft=True)
        self.tell = self.url("doc_tell", self.doc)

    def write(self):
        with self.captureOnCommitCallbacks(execute=True):
            live.apply_text(self.doc.doc, "# Plan\n\nText", user=self.ada)


class TellTest(TellFixture, TestCase):
    """Telling people about a new doc, asked once at the first "Done"
    (specs/files.md, "Docs")"""

    def test_how_to_tell_clients(self):
        """An internal doc at the top level: clients come in after the first
        "Done", and the dialog says how (decided 2026-11-23)"""
        from biwak.items import operations as ops

        how = "Clients can’t see it yet"
        self.write()
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        self.assertContains(response, how)
        ops.set_visibility(self.doc, visible=True, actor=self.ada)
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        self.assertNotContains(response, how)
        ops.set_visibility(self.doc, visible=False, actor=self.ada)
        self.project.memberships.filter(user__is_client=True).delete()
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        self.assertNotContains(response, how)

    def test_done_on_an_empty_draft_goes_back(self):
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        assert_modal_redirect(
            self, response, reverse("project_files", args=[self.project.pk])
        )

    def test_no_one_else(self):
        """Nobody else: those who want to hear are told anyway (decided
        2026-11-21: additive)"""
        self.write()
        # What was typed is saved first
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        assert_modal(self, response, title="Tell people about it?")
        self.assertContains(response, "No one else")
        self.assertContains(response, "Tell them too")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.tell, {"not_now": "1"}, headers={"HX-Modal": "true"}
            )
        assert_modal_redirect(self, response, self.doc.get_absolute_url())
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)
        # Never again
        response = self.client.get(self.url("doc_edit", self.doc))
        self.assertNotContains(response, self.tell)
        self.assertRedirects(self.client.get(self.tell), self.doc.get_absolute_url())
        event = Event.objects.get(item=self.doc, action=Action.SHARED)
        self.assertNotIn("note", event.data)
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )

    def test_tell_them(self):
        """Those who want to hear and those added, with the note"""
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        self.write()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.tell, {"people": [self.bob.pk], "note": "Have a look"}
            )
        self.assertRedirects(response, self.doc.get_absolute_url())
        event = Event.objects.get(item=self.doc, action=Action.SHARED)
        self.assertEqual(event.data["note"], "Have a look")
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)

    def test_people_on_concerns_me_are_told_too(self):
        """Told whatever their level (specs/notifications.md): those added
        and a folder's subscribers on "Only what concerns me" alike, at
        "Done" and after the hour without an answer"""
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        self.write()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.tell, {"people": [self.bob.pk]})
        event = Event.objects.get(item=self.doc, action=Action.SHARED)
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )
        # In a folder Bob follows, nobody answering
        subscribe(self.bob, self.private)
        doc = ops.create_draft(
            project=self.project, creator=self.ada, parent=self.private
        )
        live.apply_text(doc.doc, "# Minutes\n\nText", user=self.ada)
        operations.save_live(doc.pk)
        self.assertEqual(self.unanswered(61), 1)
        event = Event.objects.get(item=doc, action=Action.SHARED)
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )

    def test_nobody_to_tell(self):
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        self.write()
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        self.assertContains(response, "Nobody is told unless you add people.")
        response = self.client.post(self.tell, {"note": "x"})
        self.assertRedirects(response, self.doc.get_absolute_url())
        self.assertFalse(Event.objects.filter(action=Action.SHARED).exists())

    def test_who_is_told_and_also_tell(self):
        """Who is told (not Cleo: internal; not Ada: its creator, a pill
        all the same), "Subscribers" offering the others, nothing
        preselected"""
        self.write()
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        self.assertContains(response, "Bob will be told.")
        self.assertContains(response, ">Subscribers</label>")
        fixed = json.loads(
            response.context["form"].fields["people"].widget.attrs["data-fixed"]
        )
        self.assertEqual([pill["name"] for pill in fixed["all"]], ["Ada", "Bob"])
        form = response.context["form"]
        self.assertEqual(form["people"].value(), None)
        self.assertNotIn(self.bob, form.fields["people"].queryset)

    def test_also_tell_offers_members_only(self):
        """The same control as posting (``NotifyForm``): own staff who
        aren't members of the project aren't offered"""
        dan = person("Dan")
        self.write()
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        self.assertNotIn(dan, response.context["form"].fields["people"].queryset)
        self.client.post(self.tell, {"people": [dan.pk]})
        self.assertFalse(Event.objects.filter(action=Action.SHARED).exists())

    def test_only_its_creator_is_asked(self):
        self.write()
        self.client.get(self.tell)  # saves
        self.client.force_login(self.bob)
        response = self.client.get(self.url("doc_edit", self.doc))
        self.assertNotContains(response, self.tell)
        self.assertRedirects(self.client.get(self.tell), self.doc.get_absolute_url())
        self.doc.refresh_from_db()
        self.assertTrue(self.doc.doc.tell_pending)

    def unanswered(self, minutes):
        with self.captureOnCommitCallbacks(execute=True):
            return operations.tell_unanswered(
                now=timezone.now() + dt.timedelta(minutes=minutes)
            )

    def published(self):
        """Written and saved, the question not answered"""
        self.write()
        operations.save_live(self.doc.pk)
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.is_draft)

    def test_unanswered_tells_after_an_hour(self):
        """No "Done" (decided 2026-11-21): an hour without a change tells
        those who want to hear, as "No one else" would, once"""
        self.published()
        self.assertEqual(self.unanswered(59), 0)
        self.assertFalse(Event.objects.filter(action=Action.SHARED).exists())
        self.assertEqual(self.unanswered(61), 1)
        event = Event.objects.get(item=self.doc, action=Action.SHARED)
        self.assertEqual(event.actor, self.ada)
        self.assertNotIn("note", event.data)
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)
        # Once
        self.assertEqual(self.unanswered(120), 0)
        self.assertEqual(Event.objects.filter(action=Action.SHARED).count(), 1)
        # A later "Done" asks nothing
        response = self.client.get(self.url("doc_edit", self.doc))
        self.assertNotContains(response, self.tell)
        self.assertRedirects(self.client.get(self.tell), self.doc.get_absolute_url())
        self.assertEqual(Event.objects.filter(action=Action.SHARED).count(), 1)

    def test_done_before_the_hour_still_asks(self):
        self.published()
        self.unanswered(30)
        response = self.client.get(self.tell, headers={"HX-Modal": "true"})
        assert_modal(self, response, title="Tell people about it?")
        # Answered: nothing told again after the hour
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.tell, {"not_now": "1"})
        self.assertEqual(self.unanswered(61), 0)
        self.assertEqual(Event.objects.filter(action=Action.SHARED).count(), 1)

    def test_unanswered_counts_from_the_last_change(self):
        self.published()
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=50)):
            with self.captureOnCommitCallbacks(execute=True):
                live.apply_text(self.doc.doc, "# Plan\n\nMore", user=self.ada)
            operations.save_live(self.doc.pk)
        self.assertEqual(self.unanswered(70), 0)
        self.assertEqual(self.unanswered(111), 1)

    def test_unanswered_waits_for_typing_and_skips_drafts_and_the_trash(self):
        # Typing not merged yet: the next run
        self.published()
        with self.captureOnCommitCallbacks(execute=True):
            live.apply_text(self.doc.doc, "# Plan\n\nMore", user=self.ada)
        self.assertEqual(self.unanswered(61), 0)
        operations.save_live(self.doc.pk)
        ops.trash(Item.objects.get(pk=self.doc.pk), actor=self.ada)
        self.assertEqual(self.unanswered(61), 0)
        # An empty draft isn't a doc yet
        self.client.get(reverse("doc_new", args=[self.project.pk]))
        self.assertEqual(self.unanswered(61), 0)
        self.assertFalse(Event.objects.filter(action=Action.SHARED).exists())

    def test_archived_project_tells_nobody(self):
        """Its project archived meanwhile: the question goes, nobody told,
        also once it's brought back (decided 2026-12-18 by the user,
        verification round 36)"""
        self.published()
        archive_project(self.project, actor=self.ada)
        self.assertEqual(self.unanswered(61), 0)
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)
        unarchive_project(self.project, actor=self.ada)
        self.assertEqual(self.unanswered(120), 0)
        self.assertFalse(Event.objects.filter(action=Action.SHARED).exists())

    def test_restoring_counts_as_a_change(self):
        """Trash is trash, but not a way around telling (decided
        2026-11-21): restored, the hour starts again"""
        self.published()
        ops.trash(Item.objects.get(pk=self.doc.pk), actor=self.ada)
        self.assertEqual(self.unanswered(61), 0)
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=120)):
            ops.restore(Item.objects.get(pk=self.doc.pk), actor=self.ada)
        self.assertEqual(self.unanswered(150), 0)
        self.assertEqual(self.unanswered(181), 1)

    def test_restoring_its_folder_counts_as_a_change(self):
        """Trashed with its folder and restored with it: the hour starts
        again too"""
        doc = ops.create_draft(
            project=self.project, creator=self.ada, parent=self.private
        )
        live.apply_text(doc.doc, "# Minutes\n\nText", user=self.ada)
        operations.save_live(doc.pk)
        ops.trash(self.private, actor=self.ada)
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=120)):
            ops.restore(Item.objects.get(pk=self.private.pk), actor=self.ada)
        self.assertEqual(self.unanswered(150), 0)
        self.assertEqual(self.unanswered(181), 1)

    def test_telling_is_claimed_once(self):
        """The creator's answer and the run every minute lock and check the
        doc: the second one tells nobody"""
        self.published()
        self.assertEqual(operations.tell(self.doc, actor=self.ada), [])
        self.assertIsNone(operations.tell(self.doc, actor=self.ada))
        self.assertEqual(Event.objects.filter(action=Action.SHARED).count(), 1)

    def test_send_mails_tells(self):
        self.published()
        with (
            time_machine.travel(timezone.now() + dt.timedelta(minutes=61)),
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command("send_mails")
        self.assertTrue(
            Event.objects.filter(item=self.doc, action=Action.SHARED).exists()
        )

    def test_docs_made_otherwise_dont_ask(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.url("doc_edit", self.shared))
        self.assertNotContains(response, self.url("doc_tell", self.shared))


class TellHiddenMeanwhileTest(TellFixture, TestCase):
    """Decided 2026-11-29 by the user (verification round 8): "Tell people
    about it?" tells whoever still sees the doc, skipping the others like
    a new post, the page saying who was left out. A folder hidden between
    deciding whom to tell and telling aborted ``tell_unanswered()`` (a
    ``ValueError`` from ``share()``) and was a 500 on the page."""

    def setUp(self):
        super().setUp()
        self.doc = ops.create_draft(
            project=self.project, creator=self.ada, parent=self.public
        )
        self.tell = self.url("doc_tell", self.doc)
        self.write()
        operations.save_live(self.doc.pk)

    def hide(self):
        ops.set_visibility(
            Item.objects.get(pk=self.public.pk), visible=False, actor=self.ada
        )

    def told(self):
        event = Event.objects.filter(item=self.doc, action=Action.SHARED).first()
        return set(event.data["people"]) if event else set()

    def hidden_first(self):
        real = operations.tell

        def tell(*args, **kwargs):
            self.hide()
            return real(*args, **kwargs)

        return mock.patch.object(operations, "tell", tell)

    def test_unanswered(self):
        self.assertIn(self.cleo, operations.default_told(self.doc, self.ada))
        with self.hidden_first():
            self.assertEqual(self.unanswered(61), 1)
        self.assertEqual(self.told(), {self.bob.pk})
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)

    def unanswered(self, minutes):
        with self.captureOnCommitCallbacks(execute=True):
            return operations.tell_unanswered(
                now=timezone.now() + dt.timedelta(minutes=minutes)
            )

    def test_the_page_says_who_was_left_out(self):
        for user in [self.bob, self.cleo]:
            user.notification_level = NotificationLevel.CONCERNS_ME
            user.save()
        with self.hidden_first():
            response = self.client.post(
                self.tell, {"people": [self.bob.pk, self.cleo.pk]}, follow=True
            )
        self.assertRedirects(response, self.doc.get_absolute_url())
        self.assertContains(response, "Not told, they can’t see it anymore: Cleo.")
        self.assertEqual(self.told(), {self.bob.pk})


class TellCreatorGoneTest(TellFixture, TestCase):
    """specs/files.md: "The creator stays the actor also when they were
    deactivated or removed from the project meanwhile (decided
    2026-11-28)"; ``tell_unanswered()`` told nobody then and the question
    was gone (found 2026-11-29, verification round 9)"""

    def setUp(self):
        super().setUp()
        self.write()
        operations.save_live(self.doc.pk)

    def check_told(self):
        with self.captureOnCommitCallbacks(execute=True):
            count = operations.tell_unanswered(
                now=timezone.now() + dt.timedelta(minutes=61)
            )
        self.assertEqual(count, 1)
        event = Event.objects.get(item=self.doc, action=Action.SHARED)
        self.assertEqual(event.actor, self.ada)
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )

    def test_the_creator_deactivated(self):
        self.ada.is_active = False
        self.ada.save()
        self.check_told()

    def test_the_creator_removed_from_a_limited_project(self):
        self.project.is_all_access = False
        self.project.save()
        self.project.memberships.filter(user=self.ada).delete()
        self.check_told()

    def test_who_cant_see_it_tells_nobody_themselves(self):
        self.project.is_all_access = False
        self.project.save()
        self.project.memberships.filter(user=self.ada).delete()
        self.assertEqual(operations.tell(self.doc, actor=self.ada), [self.bob])
        self.assertFalse(Event.objects.filter(action=Action.SHARED).exists())


class TellAPITest(TellFixture, TestCase):
    """ "Tell people about it?" through the API (decided 2026-11-28 by the
    user, verification round 2)"""

    def post(self, user, data, doc=None):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                f"/api/v1/docs/{(doc or self.doc).pk}/tell/",
                data,
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

    def test_tell_them(self):
        self.write()
        response = self.post(self.ada, {"also": [self.bob.pk], "note": "Have a look"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["ask_to_tell"])
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)
        event = Event.objects.get(item=self.doc, action=Action.SHARED)
        self.assertEqual(event.data["note"], "Have a look")
        self.assertEqual(
            [n.user for n in Notification.objects.filter(event=event)], [self.bob]
        )
        # Never again
        response = self.post(self.ada, {})
        self.assertEqual(response.status_code, 409)

    def test_no_one_else_and_who_is_asked(self):
        self.write()
        operations.save_live(self.doc.pk)
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="read")
        data = self.client.get(
            f"/api/v1/docs/{self.doc.pk}/",
            headers={"authorization": f"Bearer {secret}"},
        ).json()
        self.assertTrue(data["ask_to_tell"])
        self.assertEqual(self.post(self.bob, {}).status_code, 403)
        self.assertEqual(
            self.post(self.ada, {"also": [person("Dan").pk]}).status_code, 400
        )
        response = self.post(self.ada, {})
        self.assertEqual(response.status_code, 200, response.content)
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.doc.tell_pending)

    def test_an_empty_draft(self):
        response = self.post(self.ada, {})
        self.assertEqual(response.status_code, 400)
        self.doc.refresh_from_db()
        self.assertTrue(self.doc.doc.tell_pending)
        # Somebody else's draft isn't there
        self.assertEqual(self.post(self.bob, {}).status_code, 404)

    def test_a_client_gets_404_for_an_internal_doc(self):
        doc = ops.create_doc(project=self.project, title="Secret", creator=self.ada)
        self.assertEqual(self.post(self.cleo, {}, doc=doc).status_code, 404)


class EditTest(Fixture, TestCase):
    """The editor page; what's typed goes through the websocket
    (biwak/collab/test_consumers.py)"""

    def test_staff_edit_live(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.url("doc_edit", self.shared))
        self.assertContains(response, f'data-collab="/ws/docs/{self.shared.pk}"')
        self.assertContains(response, "data-attachments=")
        self.assertContains(response, "Save as a version")
        self.assertContains(response, "Clients can see this")

    def test_no_title_form_and_no_title_next_to_the_text(self):
        """The title is the text's first line (specs/doc-titles.md): the
        header's heading, for screen readers only in the editor"""
        self.client.force_login(self.ada)
        response = self.client.get(self.url("doc_edit", self.shared))
        self.assertNotContains(response, "Rename")
        self.assertNotContains(response, 'name="title"')
        self.assertContains(response, '<h1 class="visually-hidden">Shared doc</h1>')
        self.assertContains(response, "Shared doc", html=False)  # crumbs, <title>
        response = self.client.get(self.shared.get_absolute_url())
        self.assertContains(response, '<h1 class="wb-title">')
        self.assertContains(response, 'class="wb-markdown" id="live-text"')

    def test_save_as_a_version_sets_the_title_from_the_typed_text(self):
        live.apply_text(self.shared.doc, "# Renamed\n\nText", user=self.bob)
        self.client.force_login(self.bob)
        response = self.client.post(
            self.url("doc_edit", self.shared), {"new_version": "1"}
        )
        self.assertRedirects(response, self.url("doc_edit", self.shared))
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.title, "Renamed")
        latest = self.latest(self.shared)
        self.assertEqual((latest.title, latest.created_by), ("Renamed", self.bob))
        self.assertTrue(
            Event.objects.filter(item=self.shared, actor=self.bob, action="edited")
        )

    def test_save_as_a_version(self):
        live.apply_text(self.shared.doc, "Typed", user=self.ada)
        self.client.force_login(self.ada)
        response = self.client.post(
            self.url("doc_edit", self.shared), {"new_version": "1"}, follow=True
        )
        self.assertContains(response, "Saved as a version.")
        self.assertEqual(
            [v.content for v in self.shared.doc.versions.all()],
            ["Typed", "Shared **text**"],
        )

    def test_save_as_a_version_of_an_empty_draft(self):
        """Nothing saved, and it says so (decided 2026-11-29 by the user,
        verification round 4: it said "Saved as a version.")"""
        doc = ops.create_draft(project=self.project, creator=self.ada)
        self.client.force_login(self.ada)
        response = self.client.post(
            self.url("doc_edit", doc), {"new_version": "1"}, follow=True
        )
        self.assertContains(response, "Nothing to save yet.")
        self.assertNotContains(response, "Saved as a version.")
        self.assertFalse(doc.doc.versions.exists())

    def test_clients_watch_docs_staff_created(self):
        """Clients change only what they created (specs/access.md); the
        others they watch (decided 2026-11-20)"""
        self.client.force_login(self.cleo)
        response = self.client.get(self.url("doc_edit", self.shared))
        self.assertContains(response, f'data-collab="/ws/docs/{self.shared.pk}"')
        self.assertNotContains(response, "Save as a version")
        self.assertNotContains(response, "data-attachments=")
        for data in [{"title": "Scope doubled"}, {"new_version": "1"}]:
            response = self.client.post(self.url("doc_edit", self.shared), data)
            self.assertEqual(response.status_code, 403)
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.title, "Shared doc")
        self.assertEqual(self.shared.doc.versions.count(), 1)

    def test_clients_edit_docs_they_created(self):
        doc = bare_doc(
            project=self.project,
            title="Notes",
            content="Ours",
            creator=self.cleo,
            visible=True,
        )
        self.client.force_login(self.cleo)
        self.assertContains(
            self.client.get(self.url("doc_edit", doc)), "Save as a version"
        )
        self.client.post(self.url("doc_edit", doc), {"new_version": "1"})
        self.assertEqual(self.latest(doc).created_by, self.cleo)

    def test_read_only_docs_are_watched_by_everybody(self):
        operations.set_read_only(self.shared, read_only=True, actor=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get(self.shared.get_absolute_url())
        self.assertContains(response, "This doc is read-only.")
        self.assertContains(response, "Watch live")
        response = self.client.get(self.url("doc_edit", self.shared))
        self.assertNotContains(response, "Save as a version")
        response = self.client.post(
            self.url("doc_edit", self.shared), {"new_version": "1"}
        )
        self.assertEqual(response.status_code, 403)

    def test_mentions_in_docs_notify(self):
        with self.captureOnCommitCallbacks(execute=True):
            operations.update_doc(
                self.shared, actor=self.ada, content=f"Hi [@Bob](person:{self.bob.pk})"
            )
        event = Event.objects.filter(item=self.shared, action="edited").get()
        self.assertEqual(event.data["mentioned"], [self.bob.pk])
        # Cleo was told about it when it was posted (subscribed)
        self.assertEqual(
            {n.user for n in event.notifications.all()}, {self.bob, self.cleo}
        )

    def test_the_titles_mentions(self):
        """The title keeps a mention's syntax and escapes what isn't one
        (decided 2026-12-10 by the user, verification round 24: an escaped
        mention became one in the title and told, a real one was stored as
        the one saving read the name)"""
        syntax = f"[@Bob](person:{self.bob.pk})"
        operations.update_doc(
            self.nested,
            actor=self.ada,
            content=f"# Ask \\[@Bob\\](person:{self.bob.pk})\n\nText",
        )
        self.nested.refresh_from_db()
        self.assertEqual(self.nested.title, f"Ask \\{syntax}")
        self.assertFalse(self.nested.mentions.exists())
        operations.update_doc(self.shared, actor=self.ada, content=f"# Ask {syntax}")
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.title, f"Ask {syntax}")
        self.assertEqual({m.user for m in self.shared.mentions.all()}, {self.bob})
        # Each reader sees the current name
        self.bob.full_name = "Robert Example"
        self.bob.short_name = "Rob"
        self.bob.save()
        self.client.force_login(self.cleo)
        response = self.client.get(self.shared.get_absolute_url())
        self.assertContains(response, "Ask @Rob")

    def test_internal_docs_cannot_be_saved_by_clients(self):
        self.client.force_login(self.cleo)
        response = self.client.post(self.url("doc_edit", self.secret), {"title": "x"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.latest(self.secret).title, "Secret doc")


class ReadOnlyTest(Fixture, TestCase):
    def test_staff_switch_it(self):
        self.client.force_login(self.bob)
        url = self.url("doc_read_only", self.shared)
        response = self.client.post(url, {"read_only": "1"})
        self.assertRedirects(response, self.shared.get_absolute_url())
        self.assertTrue(Item.objects.get(pk=self.shared.pk).doc.read_only)
        self.assertContains(self.client.get(response.url), "Make editable")
        self.client.post(url)
        self.assertFalse(Item.objects.get(pk=self.shared.pk).doc.read_only)

    def test_clients_dont(self):
        doc = bare_doc(
            project=self.project, title="Notes", creator=self.cleo, visible=True
        )
        self.client.force_login(self.cleo)
        for item in [self.shared, doc]:
            response = self.client.post(
                self.url("doc_read_only", item), {"read_only": "1"}
            )
            self.assertEqual(response.status_code, 403)
            self.assertFalse(Item.objects.get(pk=item.pk).doc.read_only)

    def test_get_is_not_allowed(self):
        self.client.force_login(self.ada)
        url = self.url("doc_read_only", self.shared)
        self.assertEqual(self.client.get(url).status_code, 405)


class VersionsTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        # Versions of their own: one per window, whoever types (decided
        # 2026-11-28)
        operations.update_doc(
            self.shared, actor=self.bob, content="Two", new_version=True
        )
        operations.update_doc(
            self.shared, actor=self.ada, content="Three", new_version=True
        )
        self.versions = list(self.shared.doc.versions.all())  # newest first

    def test_staff_see_the_list_and_the_versions(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.url("doc_versions", self.shared))
        self.assertContains(response, "Current")
        self.assertEqual(len(response.context["versions"]), 3)
        oldest = self.versions[-1]
        response = self.client.get(self.url("doc_version", self.shared, oldest.pk))
        self.assertContains(response, "<strong>text</strong>")
        self.assertContains(response, "The first version")
        middle = self.versions[1]
        response = self.client.get(self.url("doc_version", self.shared, middle.pk))
        self.assertContains(response, "wb-diff-add")  # what changed
        self.assertContains(response, "Restore this version")
        latest = self.client.get(
            self.url("doc_version", self.shared, self.versions[0].pk)
        )
        self.assertNotContains(latest, "Restore this version")

    def test_clients_may_not_read_older_versions(self):
        """Older versions can hold what was internal before the doc was shown"""
        self.client.force_login(self.cleo)
        self.assertEqual(
            self.client.get(self.url("doc_versions", self.shared)).status_code, 403
        )
        url = self.url("doc_version", self.shared, self.versions[-1].pk)
        self.assertEqual(self.client.get(url).status_code, 403)
        restore = self.url("doc_version_restore", self.shared, self.versions[-1].pk)
        self.assertEqual(self.client.post(restore).status_code, 403)
        self.assertNotContains(
            self.client.get(self.shared.get_absolute_url()), "Versions"
        )

    def test_an_unknown_version_leads_to_the_list(self):
        """The newest version is made again within its window, with a new
        ID: an old link leads to the versions (decided 2026-11-28), also one
        to a version of another doc"""
        other = bare_doc(
            project=self.project, title="Other", creator=self.ada, visible=True
        )
        operations.update_doc(self.shared, actor=self.ada, content="Four")
        gone = self.latest(self.shared).pk
        operations.update_doc(self.shared, actor=self.ada, content="Five")
        self.assertFalse(DocVersion.objects.filter(pk=gone).exists())
        self.client.force_login(self.ada)
        versions = self.url("doc_versions", self.shared)
        for pk in [gone, other.doc.versions.get().pk]:
            with self.subTest(pk=pk):
                url = self.url("doc_version", self.shared, pk)
                self.assertRedirects(self.client.get(url), versions)
                url = self.url("doc_version_restore", self.shared, pk)
                self.assertRedirects(self.client.post(url), versions)
        self.shared.doc.refresh_from_db()
        self.assertEqual(self.shared.doc.content, "Five")

    def test_restoring_saves_the_old_content_as_a_new_version(self):
        self.client.force_login(self.ada)
        oldest = self.versions[-1]
        response = self.client.post(
            self.url("doc_version_restore", self.shared, oldest.pk)
        )
        self.assertRedirects(response, self.shared.get_absolute_url())
        self.shared.doc.refresh_from_db()
        self.assertEqual(self.shared.doc.content, "Shared **text**")
        self.assertEqual(
            [v.content for v in self.shared.doc.versions.all()],
            ["Shared **text**", "Three", "Two", "Shared **text**"],
        )

    def test_restoring_warns_of_unsaved_typing(self):
        """Typing not saved yet is saved as a version before the restored
        one; the page says so (decided 2026-11-29 by the user, verification
        round 6)"""
        self.client.force_login(self.ada)
        url = self.url("doc_version", self.shared, self.versions[-1].pk)
        self.assertNotContains(self.client.get(url), "is editing")
        live.prepare(self.shared.pk)
        typed = ytext.edit(live.load(self.shared.pk), "Three, typed")
        live.append(self.shared.pk, typed, self.ada)
        # Her own typing she knows about
        self.assertNotContains(self.client.get(url), "is editing")
        live.append(self.shared.pk, typed, self.bob)
        response = self.client.get(url)
        self.assertEqual(
            response.context["typing"],
            "Bob is editing. Their latest changes stay in the previous version.",
        )
        self.assertContains(response, "Bob is editing")
        # Cleo's typing is dropped: she can't change Ada's doc (found
        # 2026-11-29, verification round 6: she was named)
        live.append(self.shared.pk, typed, self.cleo)
        self.assertContains(self.client.get(url), "Bob is editing")
        dora = person("Dora")
        self.project.memberships.create(user=dora)
        live.append(self.shared.pk, typed, dora)
        self.assertContains(self.client.get(url), "Several people are editing")
        # Not where nothing can be restored
        latest = self.url("doc_version", self.shared, self.versions[0].pk)
        self.assertNotContains(self.client.get(latest), "is editing")

    def test_restoring_a_read_only_doc_is_refused(self):
        operations.set_read_only(self.shared, read_only=True, actor=self.ada)
        self.client.force_login(self.ada)
        # No button (found 2026-11-29, verification round 6: refused on
        # press)
        page = self.client.get(
            self.url("doc_version", self.shared, self.versions[-1].pk)
        )
        self.assertNotContains(page, "Restore this version")
        response = self.client.post(
            self.url("doc_version_restore", self.shared, self.versions[-1].pk),
            follow=True,
        )
        self.assertContains(response, "The doc is read-only.")
        self.shared.doc.refresh_from_db()
        self.assertEqual(self.shared.doc.content, "Three")

    def test_restoring_the_current_version_is_refused(self):
        """The page has no button for it; a post says so (decided
        2026-11-29 by the user, verification round 6: the API's)"""
        self.client.force_login(self.ada)
        response = self.client.post(
            self.url("doc_version_restore", self.shared, self.versions[0].pk),
            follow=True,
        )
        self.assertContains(response, "the doc&#x27;s current version.")
        self.assertEqual(len(self.shared.doc.versions.all()), len(self.versions))

    def test_internal_docs_versions_are_staff_only_and_404_for_clients(self):
        self.client.force_login(self.bob)
        self.assertEqual(
            self.client.get(self.url("doc_versions", self.secret)).status_code, 200
        )


class HistoryTest(Fixture, TestCase):
    def test_the_history_of_docs_messages_and_files_is_for_staff(self):
        message = ops.create_message(
            project=self.project, title="Hi", creator=self.ada, visible=True
        )
        upload = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="a.txt"),
            creator=self.ada,
            visible=True,
        )
        operations.update_doc(self.shared, actor=self.ada, content="Two")
        operations.update_upload(upload, actor=self.ada, description="About it")
        for item in [self.shared, message, upload]:
            url = reverse("item_history", args=[item.pk])
            self.client.force_login(self.ada)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.client.force_login(self.cleo)
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.ada)
        response = self.client.get(reverse("item_history", args=[self.shared.pk]))
        self.assertContains(response, "Two")
        response = self.client.get(reverse("item_history", args=[upload.pk]))
        self.assertContains(response, "About it")

    def test_a_client_gets_404_for_internal_items_first(self):
        self.client.force_login(self.cleo)
        url = reverse("item_history", args=[self.secret.pk])
        self.assertEqual(self.client.get(url).status_code, 404)


class BookmarkTest(Fixture, TestCase):
    def test_bookmarks_follow_visibility_for_the_new_kinds(self):
        message = ops.create_message(
            project=self.project, title="Hi", creator=self.ada, visible=True
        )
        upload = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="a.txt"),
            creator=self.ada,
            visible=True,
        )
        items = [self.shared, message, upload, self.public]
        self.client.force_login(self.cleo)
        for item in items:
            self.client.post(
                reverse("item_bookmark", args=[item.pk]), {"bookmark": "1"}
            )
        response = self.client.get(reverse("bookmarks"))
        for item in items:
            self.assertContains(response, item.get_absolute_url())
        # Internal items cannot be bookmarked by a client
        response = self.client.post(
            reverse("item_bookmark", args=[self.secret.pk]), {"bookmark": "1"}
        )
        self.assertEqual(response.status_code, 404)
        # What is hidden again disappears from their bookmarks
        ops.set_visibility(self.shared, visible=False, actor=self.ada)
        response = self.client.get(reverse("bookmarks"))
        self.assertNotContains(response, self.shared.get_absolute_url())
        self.assertContains(response, message.get_absolute_url())


class UpdatedAtTest(Fixture, TestCase):
    def test_editing_the_text_counts_as_a_change(self):
        later = timezone.now() + dt.timedelta(hours=1)
        with time_machine.travel(later, tick=False):
            operations.update_doc(self.shared, actor=self.bob, content="New text")
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.updated_at, later)
