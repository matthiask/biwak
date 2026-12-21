"""Docs after losing access, checked under the doc's lock (found
2026-11-29, verification round 9): a tick dropped by ``live.merge()``
while the page was told it worked, a PATCH answering 404 after it was
rolled back; and the API's "Tell people" saying who was left out, 409
when answered meanwhile (specs/files.md, specs/api-cli.md)"""

from django.test import TestCase

from biwak.accounts.models import APIToken, NotificationLevel
from biwak.activity.models import Action, Event
from biwak.files import operations
from biwak.files.test_docs import TellFixture
from biwak.items import operations as ops
from biwak.items.models import Comment, Item
from biwak.items.test_checked_under_locks import meanwhile
from biwak.projects import operations as project_ops
from biwak.richtext import checklists
from biwak.test_utils import person, project


class LostAccessMeanwhileTest(TestCase):
    """Eve, own staff but not a member, sees the doc while its project is
    for all staff; it's made limited after her request read it"""

    def setUp(self):
        self.ada = person("Ada")
        self.eve = person("Eve")
        self.project = project(members=[self.ada])
        self.doc = ops.create_doc(
            project=self.project, title="Plan", content="- [ ] Tent", creator=self.ada
        )

    def limit(self):
        project_ops.update_project(self.project, is_all_access=False, actor=self.ada)

    def content(self):
        return Item.objects.select_related("doc").get(pk=self.doc.pk).doc.content

    def api(self, method, path, data):
        _token, secret = APIToken.create_for(user=self.eve, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/{path}",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_ticking_on_the_page(self):
        self.client.force_login(self.eve)
        version = checklists.text_hash(self.content())
        with meanwhile(ops, "tick", self.limit):
            response = self.client.post(
                f"/items/{self.doc.pk}/tick/",
                {"index": 0, "version": version, "checked": "1"},
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertTrue(response.json()["reload"])
        self.assertIn("This isn’t here anymore", response.json()["message"])
        self.assertNotIn("[x]", self.content())

    def test_ticking_through_the_api(self):
        from biwak.items import api

        version = checklists.text_hash(self.content())
        with meanwhile(api.ops, "tick", self.limit):
            response = self.api(
                "post",
                f"items/{self.doc.pk}/tick/",
                {"index": 0, "version": version, "checked": True},
            )
        self.assertEqual(response.status_code, 410, response.content)

    def test_ticking_a_comment(self):
        comment = ops.add_comment(self.doc, author=self.ada, content="- [ ] Poles")
        stale = Item.objects.select_related("doc").get(pk=self.doc.pk)
        self.limit()
        with self.assertRaises(ops.Gone):
            ops.tick(
                stale,
                actor=self.eve,
                index=0,
                version=checklists.text_hash(comment.content),
                comment=comment,
            )
        self.assertEqual(Comment.objects.get().content, "- [ ] Poles")

    def test_saving_through_the_api(self):
        before = self.content()
        with meanwhile(operations, "update_doc", self.limit):
            response = self.api(
                "patch", f"docs/{self.doc.pk}/", {"content": "Plan\n\nMine"}
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertEqual(self.content(), before)


class TellAPIMeanwhileTest(TellFixture, TestCase):
    def post(self, also):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                f"/api/v1/docs/{self.doc.pk}/tell/",
                {"also": [user.pk for user in also]},
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

    def test_says_who_was_left_out(self):
        # Told only when chosen
        for user in [self.bob, self.cleo]:
            user.notification_level = NotificationLevel.CONCERNS_ME
            user.save()
        self.doc = ops.create_draft(
            project=self.project, creator=self.ada, parent=self.public
        )
        self.write()
        operations.save_live(self.doc.pk)
        with meanwhile(
            operations,
            "tell",
            lambda: ops.set_visibility(
                Item.objects.get(pk=self.public.pk), visible=False, actor=self.ada
            ),
        ):
            response = self.post([self.bob, self.cleo])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([p["id"] for p in response.json()["left_out"]], [self.cleo.pk])

    def test_answered_meanwhile(self):
        self.write()
        operations.save_live(self.doc.pk)
        with meanwhile(
            operations, "tell", lambda: operations.tell(self.doc, actor=self.ada)
        ):
            response = self.post([self.bob])
        self.assertEqual(response.status_code, 409, response.content)
        # Told once, by the answer meanwhile
        self.assertLessEqual(
            Event.objects.filter(item=self.doc, action=Action.SHARED).count(), 1
        )


class TrashedMeanwhileVersionsTest(TestCase):
    """Restoring a version and "Save as a version" of a doc trashed after
    the request read it (found 2026-12-21, verification round 38: saved in
    the trash, an ``edited`` event on the trashed doc): ``Gone``, 410"""

    def setUp(self):
        self.ada = person("Ada")
        self.project = project(members=[self.ada])
        self.doc = ops.create_doc(
            project=self.project, title="Plan", content="One", creator=self.ada
        )
        operations.update_doc(self.doc, actor=self.ada, content="Two", new_version=True)
        self.old = self.doc.doc.versions.last()
        self.client.force_login(self.ada)

    def trash(self):
        ops.trash(Item.objects.get(pk=self.doc.pk), actor=self.ada)

    def edits(self):
        return Event.objects.filter(item=self.doc, action=Action.EDITED).count()

    def assertUnchanged(self, before):
        self.assertEqual(Item.objects.get(pk=self.doc.pk).doc.versions.count(), 2)
        self.assertEqual(self.edits(), before)

    def test_restoring_on_the_page(self):
        before = self.edits()
        with meanwhile(operations, "restore_doc_version", self.trash):
            response = self.client.post(
                f"/docs/{self.doc.pk}/versions/{self.old.pk}/restore/"
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertUnchanged(before)

    def test_restoring_through_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        before = self.edits()
        with meanwhile(operations, "restore_doc_version", self.trash):
            response = self.client.post(
                f"/api/v1/docs/{self.doc.pk}/versions/{self.old.pk}/restore/",
                headers={"authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 410, response.content)
        self.assertUnchanged(before)

    def test_saving_a_version_on_the_page(self):
        with meanwhile(operations, "save_version", self.trash):
            response = self.client.post(f"/docs/{self.doc.pk}/edit/")
        self.assertEqual(response.status_code, 410, response.content)
