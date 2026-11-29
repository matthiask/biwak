"""Public links (specs/public-links.md): the operations; the fixture of the
other tests"""

import datetime as dt

from django.core.management import call_command
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from biwak.activity.models import Action, Event, Notification
from biwak.activity.notify import notify
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.projects import operations as project_ops
from biwak.public_links import operations as link_ops
from biwak.public_links.models import PublicLink
from biwak.test_utils import (
    check_in_answers,
    person,
    project,
)


ARCHIVED = "Nothing in an archived project or list can be shared."


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")  # Staff, subscribed to everything below
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        self.todolist = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.todolist,
            title="Pitch the tent",
            creator=self.ada,
            notes="- [ ] pegs\n- [x] poles",
        )
        self.client.force_login(self.ada)

    def share(self, item=None, days=7, actor=None):
        return link_ops.create_public_link(
            item or self.todo, days=days, actor=actor or self.ada
        )


class OperationsTest(Fixture, TestCase):
    def test_create_replace_and_stop(self):
        link = self.share(days=3)
        self.assertEqual(len(link.token), 43)
        self.assertAlmostEqual(
            link.expires_at,
            timezone.now() + dt.timedelta(days=3),
            delta=dt.timedelta(seconds=10),
        )
        new = self.share(days=30)
        self.assertNotEqual(new.token, link.token)
        self.assertEqual(PublicLink.objects.get().token, new.token)
        link_ops.stop_public_link(self.todo, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())
        # Stopping again changes nothing
        self.assertIsNone(link_ops.stop_public_link(self.todo, actor=self.ada))
        self.assertEqual(
            list(
                Event.objects
                .filter(item=self.todo)
                .order_by("pk")
                .values_list("action", flat=True)[1:]
            ),
            [Action.SHARED_PUBLICLY, Action.SHARED_PUBLICLY, Action.STOPPED_SHARING],
        )
        event = (
            Event.objects.filter(action=Action.SHARED_PUBLICLY).order_by("pk").last()
        )
        self.assertEqual(event.data["days"], 30)

    def test_only_the_days_offered(self):
        for days in (0, 2, 31, 365):
            with self.subTest(days=days), self.assertRaises(ValueError):
                self.share(days=days)
        for days in (1, 3, 7, 30):
            self.share(days=days)

    def test_not_containers_and_not_by_clients(self):
        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.share(self.todolist)
        folder = ops.create_folder(project=self.project, title="F", creator=self.ada)
        with self.assertRaises(PermissionDenied):
            self.share(folder)
        with self.assertRaises(PermissionDenied):
            self.share(actor=self.cleo)
        # Nor check-in answers (decided 2026-11-22)
        answer = check_in_answers(self.project, [self.ada])[0]
        with self.assertRaises(PermissionDenied):
            self.share(answer)

    def test_the_events_notify_nobody(self):
        ops.assign(self.todo, [self.bob], actor=self.ada)
        Notification.objects.all().delete()
        self.share()
        link_ops.stop_public_link(self.todo, actor=self.ada)
        for event in Event.objects.filter(
            action__in=[Action.SHARED_PUBLICLY, Action.STOPPED_SHARING]
        ):
            self.assertEqual(notify(event.pk), [])
        self.assertFalse(Notification.objects.exists())

    def test_trashing_ends_it_for_good(self):
        link = self.share()
        ops.trash(self.todo, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())
        ops.restore(self.todo, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())
        self.assertEqual(self.client.get(f"/p/{link.token}/").status_code, 404)

    def test_trashing_the_container(self):
        self.share()
        ops.trash(self.todolist, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())
        ops.restore(self.todolist, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())

    def test_archiving_the_project(self):
        other = project("Other", members=[self.ada])
        message = ops.create_message(project=other, title="M", creator=self.ada)
        self.share()
        kept = self.share(message)
        project_ops.archive_project(self.project, actor=self.ada)
        self.assertEqual(list(PublicLink.objects.all()), [kept])
        project_ops.unarchive_project(self.project, actor=self.ada)
        self.assertEqual(list(PublicLink.objects.all()), [kept])

    def test_no_new_link_in_an_archived_project(self):
        """Its page would be a 404 until the project is unarchived (found
        2026-11-28, verification round 2)"""
        project_ops.archive_project(self.project, actor=self.ada)
        with self.assertRaisesMessage(link_ops.Archived, ARCHIVED):
            # As a request reads it
            self.share(Item.objects.get(pk=self.todo.pk))

    def test_the_project_archived_meanwhile(self):
        """Decided on the instance's ``archived_at``: a link made after
        archiving ended the others came back alive with the project (found
        2026-11-29, after verification round 6); with the reason (found
        2026-11-29, verification round 7: a bare 403)"""
        stale = Item.objects.select_related("project").get(pk=self.todo.pk)
        project_ops.archive_project(self.project, actor=self.ada)
        with self.assertRaisesMessage(link_ops.Archived, ARCHIVED):
            self.share(stale)
        project_ops.unarchive_project(self.project, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())

    def test_the_list_archived_or_the_item_trashed_meanwhile(self):
        """Trashed meanwhile: ``Gone`` (410 in the API, decided 2026-11-29,
        verification round 8; a bare 403 before)"""
        for name, close, refusal in [
            (
                "archived",
                lambda: ops.archive(self.todolist, actor=self.ada),
                link_ops.Archived,
            ),
            ("trashed", lambda: ops.trash(self.todo, actor=self.ada), ops.Gone),
        ]:
            with self.subTest(name):
                stale = Item.objects.select_related("project", "parent").get(
                    pk=self.todo.pk
                )
                close()
                with self.assertRaises(refusal):
                    self.share(stale)
                self.assertFalse(PublicLink.objects.exists())
            ops.unarchive(self.todolist, actor=self.ada)

    def test_archiving_the_list(self):
        """Ends its to-dos' links for good, and none can be made there
        (decided 2026-11-28 by the user, verification round 2), like an
        archived project"""
        message = ops.create_message(project=self.project, title="M", creator=self.ada)
        kept = self.share(message)
        link = self.share()
        share = f"/items/{self.todo.pk}/share/"
        self.assertContains(self.client.get(self.todo.get_absolute_url()), share)
        ops.archive(self.todolist, actor=self.ada)
        self.assertEqual(list(PublicLink.objects.all()), [kept])
        self.assertEqual(self.client.get(f"/p/{link.token}/").status_code, 404)
        self.todo.refresh_from_db()
        self.assertFalse(self.todo.is_shareable)
        with self.assertRaisesMessage(link_ops.Archived, ARCHIVED):
            self.share()
        # The page doesn't offer it
        response = self.client.get(self.todo.get_absolute_url())
        self.assertNotContains(response, share)
        ops.unarchive(self.todolist, actor=self.ada)
        self.assertEqual(list(PublicLink.objects.all()), [kept])
        self.todo.refresh_from_db()
        self.assertTrue(self.todo.is_shareable)

    def test_moving_to_another_project_ends_them(self):
        """Like trashing (decided 2026-11-28): the item and what's in it;
        moving within the project keeps them"""
        other = project("Other", members=[self.ada])
        internal = ops.create_list(
            project=self.project, title="Second", creator=self.ada
        )
        link = self.share()
        ops.move_todo(self.todo, todolist=internal, actor=self.ada)
        self.assertTrue(PublicLink.objects.exists())
        message = ops.create_message(project=self.project, title="M", creator=self.ada)
        kept = self.share(message)
        ops.move_to_project(internal, project=other, actor=self.ada)
        self.assertEqual(list(PublicLink.objects.all()), [kept])
        self.assertEqual(self.client.get(f"/p/{link.token}/").status_code, 404)
        ops.move_to_project(message, project=other, actor=self.ada)
        self.assertFalse(PublicLink.objects.exists())

    def test_moving_todos_to_another_project_ends_them(self):
        other = project("Other", members=[self.ada])
        there = ops.create_list(project=other, title="There", creator=self.ada)
        here = ops.create_todo(todolist=self.todolist, title="Pegs", creator=self.ada)
        self.share()
        kept = self.share(here)
        ops.move_todos_to([self.todo], todolist=there, actor=self.ada)
        self.assertEqual(list(PublicLink.objects.all()), [kept])

    def test_fairy_tasks_delete_expired_links(self):
        link = self.share(days=1)
        message = ops.create_message(project=self.project, title="M", creator=self.ada)
        live = self.share(message)
        PublicLink.objects.filter(pk=link.pk).update(
            expires_at=timezone.now() - dt.timedelta(minutes=1)
        )
        call_command("fairy_tasks")
        self.assertEqual(list(PublicLink.objects.all()), [live])


class ArchivedAtTheSameMomentTest(TransactionTestCase):
    def test_sharing_while_the_project_is_archived(self):
        """The archiving ended the links, then the new one was made: it
        outlived the archiving"""
        from biwak.items.test_lock_order import Race

        ada = person("Ada")
        p = project(members=[ada])
        message = ops.create_message(project=p, title="Plan", creator=ada)
        race = Race(
            lambda: project_ops.archive_project(p, actor=ada),
            lambda: link_ops.create_public_link(
                Item.objects.select_related("project").get(pk=message.pk),
                days=7,
                actor=ada,
            ),
            pause="biwak.projects.operations.record",
        )
        self.assertNotIn("first", race.errors)
        self.assertEqual(str(race.errors.get("second")), ARCHIVED)
        self.assertFalse(PublicLink.objects.exists())


class MovedOrTrashedAtTheSameMomentTest(TransactionTestCase):
    """Found 2026-11-29, verification round 7"""

    def setUp(self):
        from biwak.items.test_lock_order import Race

        self.Race = Race
        self.ada = person("Ada")
        self.p = project(members=[self.ada])
        self.folder = ops.create_folder(project=self.p, title="Plans", creator=self.ada)
        self.doc = ops.create_doc(
            project=self.p, title="Plan", content="Text", creator=self.ada
        )

    def share(self, item=None):
        return link_ops.create_public_link(
            Item.objects.select_related("project").get(pk=(item or self.doc).pk),
            days=7,
            actor=self.ada,
        )

    def errors(self, race):
        return {name: repr(error)[:120] for name, error in race.errors.items()}

    def test_sharing_while_moving_into_a_folder(self):
        """The share locked the project, which the move's event needs: a
        deadlock"""
        race = self.Race(
            lambda: ops.move_item(
                Item.objects.get(pk=self.doc.pk),
                parent=Item.objects.get(pk=self.folder.pk),
                actor=self.ada,
            ),
            self.share,
            pause="biwak.items.operations.record",
        )
        self.assertEqual(self.errors(race), {})
        self.assertEqual(Item.objects.get(pk=self.doc.pk).parent_id, self.folder.pk)
        self.assertEqual(PublicLink.objects.count(), 1)

    def test_sharing_while_moving_to_another_project(self):
        """No deadlock; the share read the doc in its old project: refused
        (``ops.MovedAway``, verification round 10), no link"""
        other = project("Other", members=[self.ada])
        race = self.Race(
            lambda: ops.move_to_project(
                Item.objects.get(pk=self.doc.pk), project=other, actor=self.ada
            ),
            self.share,
            pause="biwak.items.operations.record",
        )
        self.assertEqual(list(race.errors), ["second"])
        self.assertIsInstance(race.errors["second"], ops.MovedAway)
        self.assertEqual(Item.objects.get(pk=self.doc.pk).project_id, other.pk)
        self.assertFalse(PublicLink.objects.exists())

    def test_shared_while_moving_to_another_project(self):
        """The share first: the move ends the link"""
        other = project("Other", members=[self.ada])
        race = self.Race(
            self.share,
            lambda: ops.move_to_project(
                Item.objects.get(pk=self.doc.pk), project=other, actor=self.ada
            ),
            pause="biwak.public_links.operations.record",
        )
        self.assertEqual(self.errors(race), {})
        self.assertEqual(Item.objects.get(pk=self.doc.pk).project_id, other.pk)
        self.assertFalse(PublicLink.objects.exists())

    def test_sharing_while_the_project_is_archived(self):
        """Still refused, with the reason"""
        race = self.Race(
            lambda: project_ops.archive_project(self.p, actor=self.ada),
            self.share,
            pause="biwak.projects.operations.record",
        )
        self.assertNotIn("first", race.errors)
        self.assertEqual(str(race.errors.get("second")), ARCHIVED)
        self.assertFalse(PublicLink.objects.exists())

    def assert_trashing_ends_it(self, trashed, shared):
        # Trashing first, sharing at the same moment, and the other way round
        for name, (first, second), pause in [
            (
                "trashing first",
                (
                    lambda: ops.trash(Item.objects.get(pk=trashed.pk), actor=self.ada),
                    lambda: self.share(shared),
                ),
                "biwak.items.operations.record",
            ),
            (
                "sharing first",
                (
                    lambda: self.share(shared),
                    lambda: ops.trash(Item.objects.get(pk=trashed.pk), actor=self.ada),
                ),
                "biwak.public_links.operations.record",
            ),
        ]:
            with self.subTest(name):
                race = self.Race(first, second, pause=pause)
                self.assertEqual(
                    Item.objects.get(pk=shared.pk).status, "trashed", race.errors
                )
                ops.restore(Item.objects.get(pk=trashed.pk), actor=self.ada)
                # "Trashing ends it for good: restoring doesn't bring it back"
                self.assertFalse(PublicLink.objects.exists(), self.errors(race))

    def test_trashed_at_the_same_moment(self):
        """The share read the item active and made the link after the
        trashing ended the others: it came back alive with the restore"""
        self.assert_trashing_ends_it(self.doc, self.doc)

    def test_its_folder_trashed_at_the_same_moment(self):
        doc = ops.create_doc(
            project=self.p,
            parent=self.folder,
            title="Inside",
            content="Text",
            creator=self.ada,
        )
        self.assert_trashing_ends_it(self.folder, doc)

    def test_moved_meanwhile_to_a_project_one_cant_open(self):
        bob = person("Bob")
        other = project("Other", members=[bob], all_access=False)
        stale = Item.objects.select_related("project").get(pk=self.doc.pk)
        ops.move_to_project(Item.objects.get(pk=self.doc.pk), project=other, actor=bob)
        with self.assertRaises(ops.Gone):
            link_ops.create_public_link(stale, days=7, actor=self.ada)
