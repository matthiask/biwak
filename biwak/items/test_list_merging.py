"""Merging a to-do list into another list of its project
(specs/merging-lists.md): the operation, its plan, the locks, the modal,
the menu, the palette and the API"""

from django.core.exceptions import PermissionDenied
from django.test import TestCase, TransactionTestCase

from biwak.accounts.models import APIToken, NotificationLevel
from biwak.activity import feed
from biwak.activity.models import Action, Event, LevelOverride, Notification
from biwak.activity.operations import set_level_override, subscribe
from biwak.items import operations as ops
from biwak.items.models import Comment, Group, Item, Status
from biwak.items.test_checked_under_locks import meanwhile
from biwak.items.test_lock_order import Race
from biwak.palette.test_actions import palette_data
from biwak.projects import operations as project_ops
from biwak.test_utils import (
    MODAL,
    assert_modal,
    assert_modal_redirect,
    assert_page,
    external,
    person,
    project,
)


class Fixture:
    """Camp (Ada, Bob, Cleo a client, Pia an external): "Launch tasks"
    (internal: two groups, Later named like one of Launch's, an ungrouped
    to-do, a completed one, one in the trash) merged into "Launch"
    (visible to clients: a group Later and an ungrouped to-do)"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.pia = external("Pia")
        self.camp = project("Camp", members=[self.ada, self.bob, self.cleo, self.pia])
        self.source = ops.create_list(
            project=self.camp, title="Launch tasks", creator=self.ada
        )
        self.target = ops.create_list(
            project=self.camp, title="Launch", creator=self.ada, visible=True
        )
        self.now = ops.create_group(
            todolist=self.source.todolist, title="Now", color="ember"
        )
        self.later = ops.create_group(todolist=self.source.todolist, title="Later")
        self.target_later = ops.create_group(
            todolist=self.target.todolist, title="Later"
        )
        self.tent = ops.create_todo(
            todolist=self.source,
            title="Tent",
            creator=self.ada,
            group=self.now,
            assignees=[self.bob],
        )
        ops.add_comment(self.tent, author=self.bob, content="Which one?")
        self.water = ops.create_todo(
            todolist=self.source, title="Water", creator=self.ada
        )
        self.food = ops.create_todo(
            todolist=self.source, title="Food", creator=self.ada
        )
        ops.complete(self.food, actor=self.ada)
        self.gone = ops.create_todo(
            todolist=self.source, title="Gone", creator=self.ada
        )
        ops.trash(self.gone, actor=self.ada)
        self.map = ops.create_todo(todolist=self.target, title="Map", creator=self.ada)

    def fresh(self, item):
        return Item.objects.select_related("project", "todo").get(pk=item.pk)

    def merge(self, **kwargs):
        return ops.merge_list(
            self.fresh(self.source),
            into=self.fresh(self.target),
            actor=kwargs.pop("actor", self.ada),
            **kwargs,
        )

    def key(self):
        return ops.list_merge_plan(
            self.fresh(self.source), self.fresh(self.target)
        ).key()


class MergeTest(Fixture, TestCase):
    def test_everything_moves(self):
        self.merge()
        for moved in [self.tent, self.water, self.food, self.gone]:
            todo = self.fresh(moved)
            self.assertEqual(todo.parent_id, self.target.pk)
            # The target's visibility
            self.assertTrue(todo.is_client_visible)
        self.assertEqual(self.fresh(self.gone).status, Status.TRASHED)
        self.assertEqual(self.fresh(self.food).todo.completed_by, self.ada)
        # Comments, assignees and subscribers stay
        tent = self.fresh(self.tent)
        self.assertEqual(list(tent.todo.assignees.all()), [self.bob])
        self.assertTrue(tent.subscriptions.filter(user=self.bob).exists())
        self.assertEqual(Comment.objects.get().item_id, tent.pk)
        self.assertFalse(Item.objects.filter(parent=self.source).exists())

    def test_groups_appended_in_order(self):
        """Same-named groups stay side by side (like same-named lists when
        merging projects)"""
        self.merge()
        groups = list(Group.objects.filter(todolist_id=self.target.pk))
        self.assertEqual(
            [(g.title, g.pk) for g in groups],
            [
                ("Later", self.target_later.pk),
                ("Now", self.now.pk),
                ("Later", self.later.pk),
            ],
        )
        self.assertEqual(groups[1].color, "ember")
        self.assertEqual(self.fresh(self.tent).todo.group_id, self.now.pk)

    def test_ungrouped_after_the_targets(self):
        self.merge()
        open_ = (
            Item.objects
            .filter(parent=self.target, todo__group=None)
            .filter(todo__completed_at=None)
            .exclude(status=Status.TRASHED)
            .order_by("position", "pk")
        )
        self.assertEqual([i.title for i in open_], ["Map", "Water"])

    def test_the_source_in_the_trash(self):
        self.merge()
        source = self.fresh(self.source)
        self.assertEqual(source.status, Status.TRASHED)
        ops.restore(source, actor=self.ada)
        source = self.fresh(self.source)
        self.assertEqual(source.status, Status.ACTIVE)
        # Empty: the to-dos stay where they went
        self.assertFalse(Item.objects.filter(parent=self.source).exists())

    def test_an_archived_list_merges(self):
        """Moving to-dos out of an archived list stays allowed
        (specs/archiving.md); restored, it's archived again"""
        ops.archive(self.fresh(self.source), actor=self.ada)
        self.merge()
        source = self.fresh(self.source)
        self.assertTrue(source.archived_when_trashed)

    def test_events(self):
        Event.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            self.merge()
        merged = Event.objects.filter(action=Action.MERGED).order_by("pk")
        self.assertEqual([e.item_id for e in merged], [self.source.pk, self.target.pk])
        self.assertEqual(
            merged[1].data | {"title": ""},
            {
                "from_list": "Launch tasks",
                "from_list_id": self.source.pk,
                "to_list": "Launch",
                "to_list_id": self.target.pk,
                "title": "",
            },
        )
        moved = Event.objects.filter(action=Action.MOVED)
        self.assertEqual(moved.count(), 4)
        self.assertEqual(len({e.data["batch"] for e in moved}), 1)
        self.assertTrue(all(e.data["merged"] for e in moved))

    def test_nobody_told(self):
        """Not the target's watchers either, who are told about to-dos
        moved in one by one: the merge's event says it"""
        set_level_override(
            self.bob, NotificationLevel.EVERYTHING, item=self.fresh(self.target)
        )
        subscribe(self.pia, self.fresh(self.tent))
        subscribe(self.pia, self.fresh(self.source))
        with self.captureOnCommitCallbacks(execute=True):
            self.merge()
        self.assertFalse(Notification.objects.exists())
        # Bob watches the target: he follows the to-dos coming in
        self.assertTrue(self.fresh(self.water).subscriptions.filter(user=self.bob))

    def test_the_lists_subscribers(self):
        """Watching the source goes on in the target (like a project
        merge's members joining with their choice)"""
        set_level_override(
            self.pia, NotificationLevel.EVERYTHING, item=self.fresh(self.source)
        )
        self.merge()
        target = self.fresh(self.target)
        self.assertTrue(target.subscriptions.filter(user=self.pia).exists())
        self.assertEqual(
            LevelOverride.objects.get(user=self.pia, item=target).level,
            NotificationLevel.EVERYTHING,
        )

    def test_the_feed_names_what_the_reader_sees(self):
        self.merge()
        events = list(Event.objects.filter(action=Action.MERGED, item=self.target))
        feed.add_target_lists(events, self.ada)
        self.assertEqual(
            (events[0].source_list, events[0].target_list_name),
            ("Launch tasks", "Launch"),
        )
        # Cleo never saw the internal source
        feed.add_target_lists(events, self.cleo)
        self.assertEqual(
            (events[0].source_list, events[0].target_list_name), ("", "Launch")
        )

    def test_into_an_internal_list(self):
        """A list clients see into an internal one: clients are taken off
        its open to-dos"""
        other = ops.create_list(
            project=self.camp, title="Shown", creator=self.ada, visible=True
        )
        rope = ops.create_todo(
            todolist=other, title="Rope", creator=self.ada, assignees=[self.cleo]
        )
        plan = ops.list_merge_plan(self.fresh(other), self.fresh(self.source))
        self.assertTrue(plan.hidden)
        self.assertEqual(plan.unassigned, [self.cleo])
        ops.merge_list(self.fresh(other), into=self.fresh(self.source), actor=self.ada)
        rope = self.fresh(rope)
        self.assertFalse(rope.is_client_visible)
        self.assertFalse(rope.todo.assignees.exists())

    def test_refused(self):
        other = project("Other", members=[self.ada])
        elsewhere = ops.create_list(project=other, title="Elsewhere", creator=self.ada)
        archived = ops.create_list(project=self.camp, title="Old", creator=self.ada)
        ops.archive(archived, actor=self.ada)
        for target, message in [
            (self.source, "A list can't be merged into itself."),
            (
                elsewhere,
                (
                    "Only lists of the same project are merged. Move the list there"
                    " first."
                ),
            ),
            (archived, "No to-dos can be added to this list."),
        ]:
            with (
                self.subTest(target=target.title),
                self.assertRaisesMessage(ValueError, message),
            ):
                ops.merge_list(
                    self.fresh(self.source),
                    into=self.fresh(target),
                    actor=self.ada,
                )
        with self.assertRaises(PermissionDenied):
            self.merge(actor=self.cleo)
        self.assertEqual(self.fresh(self.source).status, Status.ACTIVE)

    def test_changed_meanwhile(self):
        key = self.key()
        ops.create_todo(todolist=self.source, title="New", creator=self.ada)
        with self.assertRaisesMessage(
            ValueError, "Launch tasks or Launch changed meanwhile: nothing was merged."
        ):
            self.merge(key=key)
        self.assertEqual(self.fresh(self.water).parent_id, self.source.pk)
        self.merge(key=self.key())
        self.assertFalse(Item.objects.filter(parent=self.source).exists())

    def test_shown_after_confirming(self):
        """The source shown to clients meanwhile: what the plan said
        changed"""
        key = self.key()
        ops.set_visibility(self.fresh(self.target), visible=False, actor=self.ada)
        with self.assertRaises(ops.ListMergeChanged):
            self.merge(key=key)

    def test_the_target_trashed_meanwhile(self):
        source, target = self.fresh(self.source), self.fresh(self.target)
        key = self.key()
        with (
            meanwhile(
                ops,
                "lock_lists",
                lambda: ops.trash(self.fresh(self.target), actor=self.bob),
            ),
            self.assertRaises(ops.Gone),
        ):
            ops.merge_list(source, into=target, actor=self.ada, key=key)
        self.assertEqual(self.fresh(self.water).parent_id, self.source.pk)

    def test_the_source_moved_away_meanwhile(self):
        other = project("Other", members=[self.ada])
        source, target = self.fresh(self.source), self.fresh(self.target)
        with (
            meanwhile(
                ops,
                "lock_projects_of",
                lambda: ops.move_to_project(
                    self.fresh(self.source), project=other, actor=self.bob
                ),
            ),
            self.assertRaises(ops.MovedAway),
        ):
            ops.merge_list(source, into=target, actor=self.ada)
        self.assertEqual(self.fresh(self.water).parent_id, self.source.pk)

    def test_the_target_archived_meanwhile(self):
        source, target = self.fresh(self.source), self.fresh(self.target)
        with (
            meanwhile(
                ops,
                "lock_lists",
                lambda: ops.archive(self.fresh(self.target), actor=self.bob),
            ),
            self.assertRaisesMessage(ValueError, "No to-dos can be added"),
        ):
            ops.merge_list(source, into=target, actor=self.ada)


class PlanTest(Fixture, TestCase):
    def test_counts(self):
        plan = ops.list_merge_plan(self.fresh(self.source), self.fresh(self.target))
        self.assertEqual(
            (plan.open, plan.completed, plan.groups, plan.trashed), (2, 1, 2, 1)
        )
        # Internal into visible: Tent, Water and Food, Tent's comment, the
        # groups Now and Later (decided 2026-12-02 by the user, verification
        # round 13), Cleo
        self.assertEqual(
            plan.shown, {"items": 3, "groups": 2, "comments": 1, "clients": 1}
        )
        self.assertFalse(plan.hidden)

    def test_the_notes(self):
        from biwak.items.list_merging import merge_text

        plan = ops.list_merge_plan(self.fresh(self.source), self.fresh(self.target))
        self.assertEqual(
            merge_text(plan, self.ada),
            "Moves 2 open to-dos, 1 completed to-do, 2 groups and 1 to-do in the"
            " trash to Launch. Makes 3 to-dos, 2 groups and 1 comment visible to"
            " 1 client. Then Launch tasks goes to the trash, empty.",
        )

    def test_only_groups_shown(self):
        """An internal list with groups but no to-dos still shows its
        groups' titles to clients (verification round 13)"""
        from biwak.items.list_merging import merge_text

        empty = ops.create_list(project=self.camp, title="Ideas", creator=self.ada)
        ops.create_group(todolist=empty.todolist, title="Someday")
        plan = ops.list_merge_plan(self.fresh(empty), self.fresh(self.target))
        self.assertEqual(
            plan.shown, {"items": 0, "groups": 1, "comments": 0, "clients": 1}
        )
        self.assertEqual(
            merge_text(plan, self.ada),
            "Moves 1 group to Launch. Makes 1 group visible to 1 client."
            " Then Ideas goes to the trash, empty.",
        )
        # Into an internal list, nothing is shown
        inner = ops.create_list(project=self.camp, title="Inner", creator=self.ada)
        plan = ops.list_merge_plan(self.fresh(empty), self.fresh(inner))
        self.assertIsNone(plan.shown)


class LockOrderTest(TransactionTestCase):
    """Merging while a to-do of the source is completed: one waits for the
    other at the project's lock, never deadlocks (``CHECK_LOCK_ORDER`` is on
    in tests)"""

    def setUp(self):
        self.ada = person("Ada")
        self.camp = project("Camp", members=[self.ada])
        self.source = ops.create_list(project=self.camp, title="Tent", creator=self.ada)
        self.target = ops.create_list(project=self.camp, title="Camp", creator=self.ada)
        self.water = ops.create_todo(
            todolist=self.source, title="Water", creator=self.ada
        )

    def complete(self):
        ops.complete(Item.objects.get(pk=self.water.pk), actor=self.ada)

    def merge(self):
        ops.merge_list(
            Item.objects.select_related("project").get(pk=self.source.pk),
            into=Item.objects.select_related("project").get(pk=self.target.pk),
            actor=self.ada,
        )

    def check(self, race):
        self.assertEqual({k: repr(v)[:200] for k, v in race.errors.items()}, {})
        water = Item.objects.select_related("todo").get(pk=self.water.pk)
        self.assertEqual(water.parent_id, self.target.pk)
        self.assertTrue(water.todo.is_completed)

    def test_completing_while_merging(self):
        self.check(
            Race(self.complete, self.merge, pause="biwak.items.operations.record")
        )

    def test_merging_while_completing(self):
        self.check(
            Race(self.merge, self.complete, pause="biwak.items.operations.trash")
        )

    def test_trashing_the_source_while_merging(self):
        """The trash waits for the merge; the merge trashed it already"""
        race = Race(
            self.merge,
            lambda: ops.trash(
                Item.objects.select_related("project").get(pk=self.source.pk),
                actor=self.ada,
            ),
            pause="biwak.items.operations.trash",
        )
        self.assertEqual(race.errors, {})
        self.assertEqual(Item.objects.get(pk=self.water.pk).parent_id, self.target.pk)

    def test_merging_into_a_list_trashed_meanwhile(self):
        """The merge waits for the trash and finds the target gone"""
        race = Race(
            lambda: ops.trash(
                Item.objects.select_related("project").get(pk=self.target.pk),
                actor=self.ada,
            ),
            self.merge,
        )
        self.assertIsInstance(race.errors.pop("second", None), ops.Gone)
        self.assertEqual(race.errors, {})
        self.assertEqual(Item.objects.get(pk=self.water.pk).parent_id, self.source.pk)


class PagesTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.url = f"/lists/{self.source.pk}/merge/"
        self.client.force_login(self.ada)

    def form_key(self):
        return f"{self.target.pk}:{self.key()}"

    def test_the_menu(self):
        response = self.client.get(self.source.get_absolute_url())
        self.assertContains(response, self.url)
        self.assertContains(response, "Merge into another list…")
        # Not for clients
        self.client.force_login(self.cleo)
        response = self.client.get(self.target.get_absolute_url())
        self.assertNotContains(response, "Merge into another list…")

    def test_only_where_there_is_a_target(self):
        lonely = project("Lonely", members=[self.ada])
        alone = ops.create_list(project=lonely, title="Alone", creator=self.ada)
        response = self.client.get(alone.get_absolute_url())
        self.assertNotContains(response, "Merge into another list…")
        labels = {a["label"] for a in palette_data(response)["actions"]}
        self.assertNotIn("Merge into another list…", labels)

    def test_the_palette(self):
        response = self.client.get(self.source.get_absolute_url())
        actions = {a["label"]: a for a in palette_data(response)["actions"]}
        self.assertEqual(actions["Merge into another list…"]["url"], self.url)
        self.client.force_login(self.cleo)
        response = self.client.get(self.target.get_absolute_url())
        labels = {a["label"] for a in palette_data(response)["actions"]}
        self.assertNotIn("Merge into another list…", labels)

    def test_the_modal_and_the_page(self):
        other = project("Other", members=[self.ada])
        ops.create_list(project=other, title="Elsewhere", creator=self.ada)
        archived = ops.create_list(project=self.camp, title="Old", creator=self.ada)
        ops.archive(archived, actor=self.ada)
        response = self.client.get(self.url, headers=MODAL)
        assert_modal(self, response, title="Merge into another list…")
        self.assertContains(response, "data-combobox")
        self.assertContains(
            response,
            f'<option value="{self.target.pk}">Launch (clients can see this)',
        )
        for name in ["Elsewhere", "Old", "Launch tasks"]:
            self.assertNotContains(response, f">{name}</option>")
        self.assertContains(response, "move this list there first")
        self.assertContains(response, "btn-destructive")
        assert_page(self, self.client.get(self.url), title="Merge into another list…")

    def test_says_first_what_it_does(self):
        response = self.client.post(
            self.url, {"todolist": self.target.pk}, headers=MODAL
        )
        assert_modal(self, response, title="Merge into another list…")
        self.assertContains(response, "Moves 2 open to-dos")
        self.assertContains(
            response, "Makes 3 to-dos, 2 groups and 1 comment visible to 1 client."
        )
        self.assertContains(response, "Then Launch tasks goes to the trash, empty.")
        self.assertContains(response, f'value="{self.form_key()}"')
        self.assertEqual(self.fresh(self.source).status, Status.ACTIVE)

    def test_merges_when_confirmed(self):
        response = self.client.post(
            self.url,
            {"todolist": self.target.pk, "confirmed": self.form_key()},
            headers=MODAL,
        )
        assert_modal_redirect(self, response, self.target.get_absolute_url())
        self.assertEqual(self.fresh(self.source).status, Status.TRASHED)
        self.assertEqual(self.fresh(self.water).parent_id, self.target.pk)

    def test_changed_since_asks_again(self):
        key = self.form_key()
        ops.create_todo(todolist=self.source, title="New", creator=self.ada)
        response = self.client.post(
            self.url, {"todolist": self.target.pk, "confirmed": key}, headers=MODAL
        )
        self.assertContains(response, "Moves 3 open to-dos")
        self.assertEqual(self.fresh(self.source).status, Status.ACTIVE)

    def test_clients(self):
        """403 on a list they see, 404 on an internal one"""
        self.client.force_login(self.cleo)
        response = self.client.get(f"/lists/{self.target.pk}/merge/")
        self.assertEqual(response.status_code, 403)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_not_in_archived_projects(self):
        project_ops.archive_project(self.camp, actor=self.ada)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        response = self.client.get(self.source.get_absolute_url())
        self.assertNotContains(response, "Merge into another list…")


class APITest(Fixture, TestCase):
    def post(self, user, list_id=None, **data):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return self.client.post(
            f"/api/v1/lists/{list_id or self.source.pk}/merge/",
            {"into_id": self.target.pk} | data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_says_first_then_merges(self):
        response = self.post(self.ada)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        key = self.key()
        self.assertIn("Moves 2 open to-dos", data["detail"])
        self.assertIn(f"Send “confirm”: “{key}” to merge them.", data["detail"])
        self.assertEqual(
            data["send"][0],
            {
                "field": "confirm",
                "value": key,
                "reason": data["send"][0]["reason"],
            },
        )
        response = self.post(self.ada, confirm=key)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["id"], self.target.pk)
        self.assertEqual(self.fresh(self.source).status, Status.TRASHED)

    def test_another_key(self):
        response = self.post(self.ada, confirm="0123456789abcdef")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(
            response.json()["detail"].startswith(
                "Launch tasks or Launch changed meanwhile: nothing was merged."
            )
        )

    def test_refused(self):
        other = project("Other", members=[self.ada])
        elsewhere = ops.create_list(project=other, title="Elsewhere", creator=self.ada)
        response = self.post(self.ada, into_id=elsewhere.pk)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Move the list there first.", response.json()["detail"])
        self.assertEqual(self.post(self.cleo, self.target.pk).status_code, 403)
        # Cleo doesn't see the internal source
        self.assertEqual(self.post(self.cleo).status_code, 404)

    def test_the_event_data(self):
        self.post(self.ada, confirm=self.key())
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        response = self.client.get(
            f"/api/v1/projects/{self.camp.pk}/feed/",
            headers={"authorization": f"Bearer {secret}"},
        )
        merged = [e for e in response.json()["results"] if e["action"] == "merged"]
        self.assertEqual(len(merged), 1)
        self.assertNotIn("from_list", merged[0]["data"])
        self.assertNotIn("from_list_id", merged[0]["data"])
        self.assertEqual(merged[0]["data"]["to_list"], "Launch")
