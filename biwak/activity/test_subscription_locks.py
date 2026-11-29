"""Subscribing, unsubscribing and activating under the item's project lock,
seen again under it (decided 2026-11-29 by the user, verification round
10: assigned but unsubscribed; subscribed without access)"""

from unittest import mock

from django.test import Client, TestCase, TransactionTestCase

from biwak.accounts.models import NotificationLevel
from biwak.activity.models import Subscription
from biwak.activity.operations import (
    StillAssigned,
    set_level_override,
    subscribe,
    subscribe_oneself,
    unsubscribe,
)
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.items.test_lock_order import Race
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("todo", "project", "parent").get(pk=item.pk)


class SubscriptionRaces(TransactionTestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.pia = person("Pia", organization="Example External Agency")
        self.p = project(members=[self.ada, self.bob, self.pia])
        self.list = ops.create_list(project=self.p, title="Chores", creator=self.ada)
        self.todo = ops.create_todo(todolist=self.list, title="Water", creator=self.ada)
        subscribe(self.bob, self.todo)

    def test_unsubscribing_while_being_assigned(self):
        """Bob unsubscribes while Ada assigns him: assigned, he must stay
        subscribed (``StillAssigned``)"""
        race = Race(
            lambda: ops.assign(fresh(self.todo), [self.bob], actor=self.ada),
            lambda: unsubscribe(self.bob, fresh(self.todo)),
        )
        self.assertEqual(set(race.errors), {"second"}, race.errors)
        self.assertIsInstance(race.errors["second"], StillAssigned)
        self.assertTrue(fresh(self.todo).todo.assignees.filter(pk=self.bob.pk))
        self.assertTrue(Subscription.objects.filter(user=self.bob, item=self.todo))

    def test_subscribing_while_removed_from_the_project(self):
        """Pia (external: sees only her projects) subscribes on the page
        while Ada removes her from the project: without access her
        subscriptions go (``forget_lost_access()``)"""
        client = Client()
        client.force_login(self.pia)

        def second():
            response = client.post(
                f"/items/{self.todo.pk}/subscription/", {"subscribe": "1"}
            )
            self.status = response.status_code

        race = Race(
            lambda: project_ops.remove_member(self.p, self.pia, actor=self.ada),
            second,
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(self.p.memberships.filter(user=self.pia).exists())
        self.assertFalse(
            Subscription.objects.filter(user=self.pia, item=self.todo).exists(),
            f"subscribed without access (status {self.status})",
        )


class ActivationRace(TransactionTestCase):
    def test_activating_while_removed_from_the_project(self):
        """Activating subscribes to the open to-dos assigned to them that
        they see (``subscribe_assigned()``, no lock at all); removed from
        the project at the same moment, they're subscribed to a to-do in
        a project they can't open"""
        from biwak.organizations import activation

        ada = person("Ada", is_admin=True)
        pia = person("Pia", organization="Example External Agency")
        p = project(members=[ada, pia])
        todolist = ops.create_list(project=p, title="Chores", creator=ada)
        todo = ops.create_todo(todolist=todolist, title="Water", creator=ada)
        ops.assign(todo, [pia], actor=ada)
        activation.deactivate([pia], actor=ada)
        Subscription.objects.filter(user=pia).delete()
        race = Race(
            lambda: project_ops.remove_member(p, pia, actor=ada),
            lambda: activation.activate([pia], actor=ada),
        )
        self.assertEqual(race.errors, {})
        self.assertFalse(p.memberships.filter(user=pia).exists())
        self.assertFalse(
            Subscription.objects.filter(user=pia, item__project=p).exists(),
            "subscribed in a project she isn't in",
        )


class SeenAgainTest(TestCase):
    """Out of sight by the time they hold the lock: refused (``Gone``)"""

    def setUp(self):
        self.ada = person("Ada")
        self.pia = person("Pia", organization="Example External Agency")
        self.p = project(members=[self.ada])
        self.list = ops.create_list(project=self.p, title="Chores", creator=self.ada)

    def test_subscribing_oneself(self):
        with self.assertRaises(ops.Gone):
            subscribe_oneself(self.pia, self.list)
        self.assertFalse(Subscription.objects.filter(user=self.pia).exists())

    def test_a_lists_everything(self):
        with self.assertRaises(ops.Gone):
            set_level_override(self.pia, NotificationLevel.EVERYTHING, item=self.list)
        self.assertFalse(Subscription.objects.filter(user=self.pia).exists())

    def test_a_questions_mail(self):
        from biwak.checkins import operations as checkins
        from biwak.checkins.support import MONDAY_9, at

        question = checkins.create_question(
            project=self.p, title="How are you?", creator=self.ada,
            people=[self.ada], now=at("2027-03-19 12:00"), **MONDAY_9,
        )  # fmt: skip
        with self.assertRaises(ops.Gone):
            checkins.set_mail_mode(question, user=self.pia, mode="each")
        self.assertFalse(Subscription.objects.filter(user=self.pia).exists())

    def test_the_page_answers_404(self):
        self.client.force_login(self.pia)
        with mock.patch("biwak.items.views.item_for", return_value=self.list):
            response = self.client.post(
                f"/items/{self.list.pk}/subscription/", {"subscribe": "1"}
            )
        self.assertEqual(response.status_code, 404)
