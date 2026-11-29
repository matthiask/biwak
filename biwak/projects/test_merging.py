"""Merging one project into another (specs/merging-projects.md): the
operation and its plan"""

from django.core.files.base import ContentFile
from django.db.models import ProtectedError
from django.test import TestCase, TransactionTestCase

from biwak.activity import feed
from biwak.activity.models import Action, Event, Subscription
from biwak.activity.operations import subscribe
from biwak.checkins.models import Occurrence
from biwak.checkins.support import at, on_the_checkins_day
from biwak.items import operations as ops, visibility
from biwak.items.models import Item, Kind, Status
from biwak.items.test_checked_under_locks import meanwhile
from biwak.items.test_lock_order import Race
from biwak.projects import operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.public_links import operations as link_ops
from biwak.public_links.models import PublicLink
from biwak.test_utils import check_in_answers, external, person, project


class Fixture:
    """Pitch (all-access: Ada, Bob, Cleo a client, Pia an external) with
    one of everything, merged into Website (Ada, Dora a client of another
    organization)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.eve = person("Eve")
        self.cleo = person("Cleo", client=True)
        self.dora = person("Dora", client=True, organization="Example Shop Ltd")
        self.pia = external("Pia")
        self.pitch = project("Pitch", members=[self.ada, self.bob, self.cleo, self.pia])
        self.website = project("Website", members=[self.ada, self.dora])
        self.launch = ops.create_list(
            project=self.pitch, title="Launch", creator=self.ada, visible=True
        )
        self.tent = ops.create_todo(
            todolist=self.launch,
            title="Order the tent",
            creator=self.ada,
            assignees=[self.ada, self.cleo],
        )
        self.budget = ops.create_list(
            project=self.pitch, title="Budget", creator=self.ada
        )
        self.old = ops.create_list(project=self.pitch, title="Old", creator=self.ada)
        ops.archive(self.old, actor=self.ada)
        self.hello = ops.create_message(
            project=self.pitch, title="Hello", creator=self.ada, visible=True
        )
        self.gone = ops.create_message(
            project=self.pitch, title="Gone", creator=self.ada
        )
        ops.trash(self.gone, actor=self.ada)
        self.designs = ops.create_folder(
            project=self.pitch, title="Designs", creator=self.ada
        )
        self.sketch = ops.create_doc(
            project=self.pitch, title="Sketch", creator=self.ada, parent=self.designs
        )
        self.plan = ops.create_doc(project=self.pitch, title="Plan", creator=self.ada)
        self.file = ops.create_upload(
            project=self.pitch,
            file=ContentFile(b"x", name="logo.txt"),
            creator=self.ada,
        )
        # A list of the same name in the target
        self.website_launch = ops.create_list(
            project=self.website, title="Launch", creator=self.ada
        )

    def merge(self, **kwargs):
        return project_ops.merge_project(
            self.pitch, into=self.website, actor=self.ada, **kwargs
        )


class MergeTest(Fixture, TestCase):
    def test_everything_moves(self):
        link = link_ops.create_public_link(self.tent, days=7, actor=self.ada)
        pks = list(Item.objects.filter(project=self.pitch).values_list("pk", flat=True))
        self.assertEqual(self.merge(), self.website)
        self.assertFalse(Item.objects.filter(project=self.pitch).exists())
        self.assertEqual(
            set(Item.objects.filter(pk__in=pks).values_list("project", flat=True)),
            {self.website.pk},
        )
        # What was in the trash stays there, what was archived archived
        self.gone.refresh_from_db()
        self.assertEqual(self.gone.status, Status.TRASHED)
        self.old.refresh_from_db()
        self.assertEqual(self.old.status, Status.ARCHIVED)
        # Same-named lists side by side
        self.assertEqual(
            Item.objects.filter(
                project=self.website, kind=Kind.LIST, title="Launch"
            ).count(),
            2,
        )
        # The rules of moving: public links end, visibility kept
        self.assertFalse(PublicLink.objects.filter(pk=link.pk).exists())
        self.launch.refresh_from_db()
        self.assertTrue(self.launch.is_client_visible)
        self.budget.refresh_from_db()
        self.assertFalse(self.budget.is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_the_source_archived_and_marked(self):
        self.merge()
        self.pitch.refresh_from_db()
        self.assertIsNotNone(self.pitch.archived_at)
        self.assertEqual(self.pitch.merged_into, self.website)
        self.assertIsNone(self.website.archived_at)

    def test_people_join(self):
        """All members, clients and externals too, with their notification
        choice for Pitch, recorded as added"""
        self.bob.is_active = False
        self.bob.save()
        choice = project_ops.notify_choice(self.cleo, self.pitch)
        self.merge()
        self.assertEqual(
            set(
                Membership.objects.filter(project=self.website).values_list(
                    "user", flat=True
                )
            ),
            {u.pk for u in [self.ada, self.bob, self.cleo, self.dora, self.pia]},
        )
        self.assertEqual(project_ops.notify_choice(self.cleo, self.website), choice)
        self.assertEqual(
            sorted(
                Event.objects.filter(
                    project=self.website, action=Action.ADDED
                ).values_list("data__user", flat=True)
            ),
            sorted(u.pk for u in [self.bob, self.cleo, self.pia]),
        )
        # Cleo kept her assignment
        self.assertEqual(set(self.tent.todo.assignees.all()), {self.ada, self.cleo})

    def test_people_keep_their_notification_choice(self):
        """Bob chose "Everything new" for Pitch: so for Website too, his lists
        watched there still bring new to-dos; Ada's choice for Website
        stays (decided 2026-11-29 by the user, verification round 9: list
        watching stopped silently)"""
        from biwak.accounts.models import NotificationLevel
        from biwak.activity.operations import set_level_override

        set_level_override(self.bob, NotificationLevel.EVERYTHING, project=self.pitch)
        set_level_override(self.ada, NotificationLevel.EVERYTHING, project=self.pitch)
        for user, project_ in [(self.ada, self.website), (self.cleo, self.pitch)]:
            set_level_override(user, NotificationLevel.CONCERNS_ME, project=project_)
        subscribe(self.bob, self.launch)
        self.merge()
        self.assertEqual(
            project_ops.notify_choice(self.bob, self.website),
            project_ops.NOTIFY_DEFAULT,
        )
        self.assertEqual(
            project_ops.notify_choice(self.ada, self.website), project_ops.NOTIFY_TAGGED
        )
        self.assertEqual(
            project_ops.notify_choice(self.cleo, self.website),
            project_ops.NOTIFY_TAGGED,
        )
        after = ops.create_todo(todolist=self.launch, title="Two", creator=self.ada)
        self.assertTrue(Subscription.objects.filter(user=self.bob, item=after).exists())

    def test_events(self):
        self.merge()
        merged = Event.objects.filter(action=Action.MERGED).order_by("pk")
        self.assertEqual(
            [event.project for event in merged], [self.pitch, self.website]
        )
        for event in merged:
            self.assertIsNone(event.item)
            self.assertFalse(event.is_client_visible)
            self.assertEqual(event.data["from_project_id"], self.pitch.pk)
            self.assertEqual(event.data["to_project_id"], self.website.pk)
        # Each item's move in the target, no trace of each in the source
        self.assertTrue(
            Event.objects.filter(
                project=self.website, item=self.launch, action=Action.MOVED
            ).exists()
        )
        self.assertFalse(
            Event.objects.filter(project=self.pitch, action=Action.MOVED).exists()
        )
        # The source's own history stays there
        self.assertTrue(
            Event.objects.filter(project=self.pitch, action=Action.ARCHIVED).exists()
        )
        # Named for who may open both, else "another project"
        event = merged.last()
        feed.add_projects([event], self.ada)
        self.assertEqual(
            (event.source_project, event.target_project), ("Pitch", "Website")
        )
        Project.objects.filter(pk=self.website.pk).update(is_all_access=False)
        Membership.objects.filter(project=self.website, user=self.eve).delete()
        feed.add_projects([event], self.eve)
        self.assertEqual((event.source_project, event.target_project), ("Pitch", ""))

    def test_trashed_items_restorable(self):
        self.merge()
        self.gone.refresh_from_db()
        ops.restore(self.gone, actor=self.ada)
        self.gone.refresh_from_db()
        self.assertEqual(self.gone.status, Status.ACTIVE)
        self.assertEqual(self.gone.project, self.website)

    def test_internal_past_hidden(self):
        """Internal items' events stay out of clients' sight there"""
        self.merge()
        self.assertFalse(
            Event.objects.filter(item=self.budget, is_client_visible=True).exists()
        )

    def test_who_merges(self):
        for user in [self.cleo, self.pia]:
            with self.subTest(user=user), self.assertRaises(PermissionError):
                project_ops.merge_project(self.pitch, into=self.website, actor=user)
        self.assertTrue(project_ops.can_merge(self.bob))

    def test_refused(self):
        archived = project("Archived", members=[self.ada])
        project_ops.archive_project(archived, actor=self.ada)
        template = Project.objects.create(name="Template", is_template=True)
        for target in [self.pitch, archived, template]:
            with self.subTest(target=target.name), self.assertRaises(ValueError):
                project_ops.merge_project(self.pitch, into=target, actor=self.ada)
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())

    def test_archived_meanwhile(self):
        """The request's instance says active; the locked row doesn't"""
        Project.objects.filter(pk=self.website.pk).update(
            archived_at=at("2027-01-01 12:00")
        )
        with self.assertRaisesMessage(
            ValueError, "Nothing moves into or out of an archived project."
        ):
            self.merge()
        self.assertTrue(Item.objects.filter(project=self.pitch).exists())
        self.assertFalse(Membership.objects.filter(project=self.website, user=self.bob))

    def test_changed_meanwhile(self):
        """What the person confirmed differs from the plan under the locks:
        nothing happens at all"""
        key = project_ops.merge_plan(self.pitch, self.website).key()
        ops.create_list(project=self.pitch, title="New", creator=self.ada)
        with self.assertRaisesMessage(
            ValueError, "Pitch or Website changed meanwhile: nothing was merged."
        ):
            self.merge(key=key)
        self.assertFalse(Item.objects.filter(project=self.website, title="New"))
        self.assertFalse(Membership.objects.filter(project=self.website, user=self.bob))
        self.pitch.refresh_from_db()
        self.assertIsNone(self.pitch.archived_at)
        key = project_ops.merge_plan(self.pitch, self.website).key()
        self.merge(key=key)
        self.assertTrue(Item.objects.filter(project=self.website, title="New"))

    def test_shown_after_confirming(self):
        """Budget shown to clients after Ada confirmed the plan (Dora sees
        Pitch's visible items already): Dora would see what the plan
        didn't say (found 2026-11-29, verification round 9: the key
        covered no visibility, and each move compared the row read under
        the locks with itself)"""
        key = project_ops.merge_plan(self.pitch, self.website).key()
        visibility.set_switch(Item.objects.get(pk=self.budget.pk), visible=True)
        with self.assertRaises(project_ops.MergeChanged):
            self.merge(key=key)
        self.assertFalse(
            Item.objects.visible_to(self.dora).filter(pk=self.budget.pk).exists()
        )

    def test_a_draft_made_at_the_same_moment_moves_too(self):
        """ "New doc" in Pitch while the merge locks it (a draft doesn't
        change the plan): it moves (found 2026-11-29, verification round
        9: it stayed in the archived project)"""
        made = []
        key = project_ops.merge_plan(self.pitch, self.website).key()
        with meanwhile(
            ops,
            "lock_projects",
            lambda: made.append(ops.create_draft(project=self.pitch, creator=self.bob)),
        ):
            self.merge(key=key)
        made[0].refresh_from_db()
        self.assertEqual(made[0].project, self.website)
        self.assertFalse(Item.objects.filter(project=self.pitch).exists())

    def test_a_doc_made_at_the_same_moment_changes_the_plan(self):
        key = project_ops.merge_plan(self.pitch, self.website).key()
        with (
            meanwhile(
                ops,
                "lock_projects",
                lambda: ops.create_doc(
                    project=self.pitch, title="Late", creator=self.bob
                ),
            ),
            self.assertRaises(project_ops.MergeChanged),
        ):
            self.merge(key=key)


@on_the_checkins_day
class CheckinsTest(Fixture, TestCase):
    def test_with_occurrences_and_answers(self):
        answers = check_in_answers(self.pitch, [self.ada, self.bob])
        question = answers[0].parent
        self.merge()
        question.refresh_from_db()
        self.assertEqual(question.project, self.website)
        self.assertEqual(
            set(Item.objects.filter(parent=question).values_list("project", flat=True)),
            {self.website.pk},
        )
        self.assertEqual(
            Occurrence.objects.filter(question=question.question).count(), 1
        )


class PlanTest(Fixture, TestCase):
    def test_counts_and_people(self):
        plan = project_ops.merge_plan(self.pitch, self.website)
        self.assertEqual(
            plan.counts,
            {"list": 3, "message": 1, "folder": 1, "doc": 2, "file": 1},
        )
        self.assertEqual(plan.trashed, 1)
        self.assertEqual(plan.joining, [self.bob, self.cleo, self.pia])
        # Dora sees Pitch's visible items
        self.assertEqual(plan.seeing, [self.dora])
        self.assertEqual(plan.added, [])
        self.assertEqual(plan.dropped, [])
        self.assertFalse(plan.limited)

    def test_into_a_limited_project(self):
        """Eve, own staff not in Pitch, is assigned (added there) and Fay
        subscribed (dropped): Website is limited"""
        fay = person("Fay")
        Project.objects.filter(pk=self.website.pk).update(is_all_access=False)
        self.website.refresh_from_db()
        # Assigned while Pitch was limited, not a member: assigning
        # would have made her one
        self.tent.todo.assignees.add(self.eve)
        subscribe(fay, self.budget)
        plan = project_ops.merge_plan(self.pitch, self.website)
        self.assertEqual(plan.added, [self.eve])
        self.assertEqual(plan.dropped, [fay])
        self.assertTrue(plan.limited)
        self.merge(key=plan.key())
        self.assertTrue(self.website.is_member(self.eve))
        self.assertFalse(self.website.is_member(fay))
        self.assertFalse(Subscription.objects.filter(user=fay, item=self.budget))

    def test_nothing_seen_by_clients(self):
        """Without visible items Dora sees nothing new"""
        for item in [self.launch, self.hello]:
            ops.set_visibility(item, visible=False, actor=self.ada)
        self.assertEqual(project_ops.merge_plan(self.pitch, self.website).seeing, [])

    def test_the_key(self):
        key = project_ops.merge_plan(self.pitch, self.website).key()
        self.assertEqual(project_ops.merge_plan(self.pitch, self.website).key(), key)
        Membership.objects.create(project=self.pitch, user=self.eve)
        self.assertNotEqual(project_ops.merge_plan(self.pitch, self.website).key(), key)


class MergedBackTest(Fixture, TestCase):
    """Pitch merged into Website by mistake, brought back from the archive,
    Website merged into Pitch: Pitch is the end again (found 2026-11-29 in
    verification round 9: the two pointed at each other and the importer
    imported into Website, archived and empty)"""

    def merge_back(self):
        self.merge()
        project_ops.unarchive_project(
            Project.objects.get(pk=self.pitch.pk), actor=self.ada
        )
        project_ops.merge_project(
            Project.objects.get(pk=self.website.pk),
            into=Project.objects.get(pk=self.pitch.pk),
            actor=self.ada,
        )
        self.pitch.refresh_from_db()
        self.website.refresh_from_db()

    def test_merging_into_it_ends_its_merge(self):
        self.merge_back()
        self.assertEqual((self.pitch.merged_into, self.pitch.merged_at), (None, None))
        self.assertEqual(self.website.merged_into, self.pitch)
        self.assertEqual(self.website.merged_at, self.website.archived_at)
        for merged in (self.pitch, self.website):
            with self.subTest(merged.name):
                self.assertEqual(project_ops.merged_end(merged), self.pitch)

    def test_the_end_of_a_loop_is_the_active_one(self):
        """Two pointing at each other (merged before this was fixed)"""
        self.merge()
        project_ops.unarchive_project(
            Project.objects.get(pk=self.pitch.pk), actor=self.ada
        )
        project_ops.archive_project(
            Project.objects.get(pk=self.website.pk), actor=self.ada
        )
        Project.objects.filter(pk=self.website.pk).update(merged_into=self.pitch)
        for merged in Project.objects.filter(pk__in=[self.pitch.pk, self.website.pk]):
            with self.subTest(merged.name):
                self.assertEqual(project_ops.merged_end(merged), self.pitch)

    def test_the_target_is_not_deleted(self):
        """Deleting a project merged into refused: the merged one's later
        Basecamp runs would import into it, archived (verification round
        9's risk)"""
        self.merge()
        with self.assertRaises(ProtectedError):
            Project.objects.get(pk=self.website.pk).delete()


class LockOrderTest(TransactionTestCase):
    """Merging locks everything in the source, then the projects' rows
    (the one lock order, verification round 8): a change in the source at
    the same moment waits or is waited for, never deadlocks"""

    def setUp(self):
        self.ada = person("Ada")
        self.pitch = project("Pitch", members=[self.ada])
        self.website = project("Website", members=[self.ada])
        self.list = ops.create_list(project=self.pitch, title="Tent", creator=self.ada)
        self.water = ops.create_todo(
            todolist=self.list, title="Water", creator=self.ada
        )

    def complete(self):
        ops.complete(Item.objects.get(pk=self.water.pk), actor=self.ada)

    def merge(self):
        project_ops.merge_project(
            Project.objects.get(pk=self.pitch.pk),
            into=Project.objects.get(pk=self.website.pk),
            actor=self.ada,
        )

    def check(self, race, *, completed=True):
        self.assertEqual({k: repr(v)[:200] for k, v in race.errors.items()}, {})
        water = Item.objects.select_related("todo").get(pk=self.water.pk)
        self.assertEqual(water.project_id, self.website.pk)
        self.assertEqual(water.todo.is_completed, completed)

    def test_completing_while_merging(self):
        self.check(
            Race(self.complete, self.merge, pause="biwak.items.operations.record")
        )

    def test_merging_while_completing(self):
        """The completion read the to-do in the source: moved there
        meanwhile, refused (``ops.MovedAway``, verification round 10)"""
        race = Race(
            self.merge,
            self.complete,
            # Holding both projects' locks (one lock per project)
            pause="biwak.items.operations.move_to_project",
        )
        self.assertIsInstance(race.errors.pop("second", None), ops.MovedAway)
        self.check(race, completed=False)
