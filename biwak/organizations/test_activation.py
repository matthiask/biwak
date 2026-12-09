"""Activating and deactivating people (specs/activation.md): the
operations, the pages, the API and the palette; the CLI in
``biwak/test_cli_people.py``"""

import html
from unittest.mock import patch

from allauth.usersessions.models import UserSession
from django.core import mail
from django.db import transaction
from django.test import Client, TestCase
from django.utils import timezone

from biwak.accounts import sso
from biwak.accounts.models import APIToken, CalendarToken, PushSubscription, User
from biwak.organizations import (
    activation,
    operations as org_ops,
    people as people_views,
)
from biwak.outbox.models import OutgoingMail
from biwak.palette.test_actions import palette_data
from biwak.projects import locks
from biwak.projects.models import Membership
from biwak.test_utils import assert_modal, external, organization, person, project


class Base(TestCase):
    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")  # staff, no admin
        self.pia = external("Pia")
        self.cleo = person("Cleo", client=True, is_active=False)
        self.dora = person("Dora", client=True, is_active=False)
        self.staffer = person("Stan", is_active=False)
        self.extern = external("Paul", is_active=False)
        self.site = project("Site", members=[self.cleo, self.ada])
        self.archived = project("Old", members=[self.cleo])
        self.archived.archived_at = timezone.now()
        self.archived.save()

    def active(self, user):
        user.refresh_from_db()
        return user.is_active


class ActivateTest(Base):
    def test_sets_is_active_and_nothing_else(self):
        with self.captureOnCommitCallbacks(execute=True):
            done = activation.activate([self.cleo], actor=self.ada)
        self.assertEqual(done, [(self.cleo, False)])
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)
        self.assertIsNone(self.cleo.invited_at)
        self.assertTrue(self.site.is_member(self.cleo))

    def test_an_old_invitation_doesnt_come_back(self):
        """Invited once, the invitation withdrawn (deactivated), activated
        without the mail: not invited (decided 2026-11-29 by the user,
        verification round 6: back under "Invited" with "Resend")"""
        from biwak.accounts.models import User

        self.cleo.invited_by, self.cleo.invited_at = self.ada, timezone.now()
        self.cleo.save()
        for mail_too, bounced in [(False, None), (True, timezone.now())]:
            with self.subTest(mail=mail_too):
                self.cleo.is_active = False
                self.cleo.invited_at = timezone.now()
                self.cleo.mail_undeliverable_at = bounced
                self.cleo.save()
                activation.activate([self.cleo], actor=self.ada, mail=mail_too)
                self.cleo.refresh_from_db()
                self.assertIsNone(self.cleo.invited_at)
                self.assertFalse(
                    User.objects.invited().filter(pk=self.cleo.pk).exists()
                )

    def test_subscribes_to_the_todos_assigned_to_them(self):
        """ "If they are assigned they have to receive updates" (decided
        2026-11-29 by the user, verification round 4): the import brings
        Basecamp's subscribers, often not the assignees"""
        from biwak.activity.models import Subscription
        from biwak.activity.operations import importing
        from biwak.items import operations as item_ops

        todolist = item_ops.create_list(
            project=self.site, title="Launch", creator=self.ada, visible=True
        )
        with importing():
            open_todo = item_ops.create_todo(
                todolist=todolist, title="Copy", creator=self.ada
            )
            item_ops.assign(open_todo, [self.cleo], actor=self.ada)
            done = item_ops.create_todo(
                todolist=todolist, title="Logo", creator=self.ada
            )
            item_ops.assign(done, [self.cleo], actor=self.ada)
            item_ops.complete(done, actor=self.ada)
        Subscription.objects.filter(user=self.cleo).delete()
        activation.activate([self.cleo], actor=self.ada)
        self.assertEqual(
            list(
                Subscription.objects.filter(user=self.cleo).values_list(
                    "item", flat=True
                )
            ),
            [open_todo.pk],
        )

    def test_and_to_trashed_todos_assigned_to_them(self):
        """Restoring one later finds them subscribed, as assigned (decided
        2026-11-29 by the user, verification)"""
        from biwak.activity.models import Subscription
        from biwak.activity.operations import importing
        from biwak.items import operations as item_ops
        from biwak.items.models import Item

        todolist = item_ops.create_list(
            project=self.site, title="Launch", creator=self.ada, visible=True
        )
        with importing():
            todo = item_ops.create_todo(
                todolist=todolist, title="Copy", creator=self.ada
            )
            item_ops.assign(todo, [self.cleo], actor=self.ada)
        Subscription.objects.filter(user=self.cleo).delete()
        item_ops.trash(todo, actor=self.ada)
        activation.activate([self.cleo], actor=self.ada)
        item_ops.restore(Item.objects.get(pk=todo.pk), actor=self.ada)
        self.assertTrue(Subscription.objects.filter(user=self.cleo, item=todo).exists())

    def test_with_the_mail_through_the_outbox_after_the_commit(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            activation.activate([self.cleo], actor=self.ada, mail=True)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(OutgoingMail.objects.count(), 1)
        for callback in callbacks:
            callback()
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.cleo.email])
        self.assertIn("Site", message.body)
        self.assertNotIn("Old", message.body)
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.invited_by, self.ada)
        self.assertTrue(self.cleo.is_invited)

    def test_a_bounced_address_is_activated_without_the_mail(self):
        self.cleo.mail_undeliverable_at = timezone.now()
        self.cleo.save()
        with self.captureOnCommitCallbacks(execute=True):
            done = activation.activate([self.cleo], actor=self.ada, mail=True)
        self.assertEqual(done, [(self.cleo, False)])
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)
        self.cleo.refresh_from_db()
        self.assertIsNone(self.cleo.invited_at)

    def test_who_may_change_whom(self):
        # Admins manage staff, staff manages externals, and staff manages
        # clients (decided 2026-12-02 by the user, verification round 12)
        for actor, target, allowed in [
            (self.ada, self.cleo, True),
            (self.ada, self.staffer, False),
            (self.ada, self.root, False),
            (self.ada, self.extern, True),
            (self.ada, self.pia, True),
            (self.root, self.cleo, True),
            (self.root, self.staffer, True),
            (self.root, self.extern, True),
            (self.pia, self.cleo, False),
            (self.pia, self.extern, False),
            (self.pia, self.staffer, False),
            (self.cleo, self.dora, False),
            (self.cleo, self.extern, False),
        ]:
            with self.subTest(actor=actor, target=target):
                self.assertEqual(activation.can_change(actor, target), allowed)

    def test_the_active_admins_are_locked_before_the_check(self):
        """Two requests deactivating the last two admins at the same time
        would both see the other one still active: every active admin's row
        is locked first, with the people deactivated, in the order of their
        IDs (no deadlocks between requests locking several); the admins'
        ``FOR NO KEY UPDATE``, which a foreign key to them doesn't wait for
        (found 2026-12-07, verification round 19), then the people's ``FOR
        UPDATE``"""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        otto = person("Otto", is_admin=True)
        with CaptureQueriesContext(connection) as queries:
            activation.deactivate([self.cleo], actor=self.root)
        locks = [
            q["sql"]
            for q in queries
            if '"accounts_user"' in q["sql"] and q["sql"].endswith("UPDATE")
        ]
        self.assertTrue(locks)
        where = locks[0].split(" WHERE ", 1)[1]
        self.assertIn('"accounts_user"."is_admin"', where)
        self.assertIn(f"IN ({self.cleo.pk})", where)
        self.assertTrue(where.endswith(" ASC FOR NO KEY UPDATE"))
        then = locks[1].split(" WHERE ", 1)[1]
        self.assertNotIn('"is_admin"', then)
        self.assertTrue(then.endswith('ORDER BY "accounts_user"."id" ASC FOR UPDATE'))
        # The admins once (``locks.lock_access(admins=True)``)
        self.assertEqual(
            len([sql for sql in locks if '"is_admin"' in sql.split(" WHERE ", 1)[1]]),
            1,
        )
        del otto

    def test_nothing_changes_if_one_is_refused(self):
        with (
            self.captureOnCommitCallbacks(execute=True),
            self.assertRaises(PermissionError),
        ):
            activation.activate([self.cleo, self.staffer], actor=self.ada, mail=True)
        self.assertFalse(self.active(self.cleo))
        self.assertEqual(OutgoingMail.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_several_by_an_admin(self):
        activation.activate([self.cleo, self.staffer, self.extern], actor=self.root)
        for user in [self.cleo, self.staffer, self.extern]:
            self.assertTrue(self.active(user))


class ActivatedMeanwhileTest(Base):
    def test_by_another_admin(self):
        """Two admins activating the same person: the second one's page
        shows them active (found 2026-11-29, verification round 11: a
        500)"""
        real = people_views.person_to_change

        def stale(request, pk):
            who = real(request, pk)
            with locks.meanwhile():
                activation.activate([User.objects.get(pk=pk)], actor=self.root)
            return who

        self.client.force_login(self.ada)
        url = f"/people/{self.cleo.pk}/activate/"
        with patch.object(people_views, "person_to_change", stale):
            response = self.client.post(url, {})
        self.assertRedirects(
            response, f"/people/{self.cleo.pk}/", fetch_redirect_response=False
        )
        self.cleo.refresh_from_db()
        self.assertTrue(self.cleo.is_active)

    def made_own_staff(self):
        """``person_to_change()`` checking the request's reading, then the
        person made own staff meanwhile, before the operation's check"""
        from biwak.organizations.models import Organization

        real = people_views.person_to_change

        def stale(request, pk):
            who = real(request, pk)
            with locks.meanwhile():
                User.objects.filter(pk=pk).update(
                    organization=Organization.objects.own()
                )
            return who

        return patch.object(people_views, "person_to_change", stale)

    def test_made_own_staff_meanwhile(self):
        """Refused under the locks, the pages say so (found 2026-12-02,
        verification round 13's risks: a ``PermissionError``, a 500)"""
        self.client.force_login(self.ada)
        for who, action in [(self.extern, "activate"), (self.pia, "deactivate")]:
            with self.subTest(action=action):
                url = f"/people/{who.pk}/{action}/"
                with self.made_own_staff():
                    response = self.client.post(url, {}, follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    f"You may not change {who}: only admins change your own staff.",
                )
                user = User.objects.get(pk=who.pk)
                self.assertEqual(user.is_active, who.is_active)


class NoProjectTest(Base):
    """Decided 2026-11-28: the invitation mail to somebody in no project
    (none that isn't archived) would name nothing: activating with it is
    refused, everywhere; without the mail it works"""

    def test_operation(self):
        with self.assertRaisesMessage(activation.ActivationError, "Dora Example"):
            activation.activate([self.cleo, self.dora], actor=self.ada, mail=True)
        self.assertFalse(self.active(self.cleo))
        # People waiting can't be added to a project, inviting activates
        # them (decided 2026-11-28 by the user, verification round 3)
        with self.assertRaisesMessage(
            activation.ActivationError,
            "Dora Example isn't in any project, so the invitation mail would"
            " name none: invite them to a project instead, or activate them"
            " without the mail.",
        ):
            activation.activate([self.dora], actor=self.ada, mail=True)
        activation.activate([self.dora], actor=self.ada)
        self.assertTrue(self.active(self.dora))

    def test_page(self):
        self.client.force_login(self.ada)
        # The question says what activating does (decided 2026-11-29 by the
        # user, verification round 5)
        self.assertContains(
            self.client.get(f"/people/{self.dora.pk}/activate/"),
            "subscribed to the open to-dos assigned to them",
        )
        response = self.client.post(f"/people/{self.dora.pk}/activate/", {"mail": "on"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "isn&#x27;t in any project")
        self.assertFalse(self.active(self.dora))

    def test_api(self):
        self.client.force_login(self.ada)
        for url, data in [
            (f"people/{self.dora.pk}/activate/", {"mail": True}),
            ("people/activate/", {"ids": [self.cleo.pk, self.dora.pk], "mail": True}),
        ]:
            with self.subTest(url=url):
                response = self.client.post(
                    f"/api/v1/{url}", data, content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("Dora Example", response.json()["detail"])
                self.assertFalse(self.active(self.cleo))
                self.assertFalse(self.active(self.dora))


class DeactivateTest(Base):
    def setUp(self):
        super().setUp()
        User.objects.filter(pk=self.cleo.pk).update(is_active=True)
        self.cleo.refresh_from_db()
        self.client.force_login(self.cleo)
        self.key = self.client.session.session_key
        UserSession.objects.create(
            user=self.cleo, session_key=self.key, ip="127.0.0.1", user_agent="Firefox"
        )
        APIToken.create_for(user=self.cleo, title="T", access="read")
        CalendarToken.renew(self.cleo)

    def test_ends_access_and_keeps_the_rest(self):
        self.assertTrue(sso.session_alive(self.key, self.cleo))
        with (
            patch("biwak.collab.live.check_access") as check,
            self.captureOnCommitCallbacks(execute=True),
        ):
            done = activation.deactivate([self.cleo], actor=self.ada)
        self.assertEqual(done, [self.cleo])
        self.assertFalse(self.active(self.cleo))
        self.assertFalse(UserSession.objects.filter(user=self.cleo).exists())
        self.assertFalse(APIToken.objects.filter(user=self.cleo).exists())
        self.assertFalse(CalendarToken.objects.filter(user=self.cleo).exists())
        # Open websockets check again, and fail the check
        check.assert_any_call(user=self.cleo.pk)
        self.assertFalse(sso.session_alive(self.key, self.cleo))
        self.assertTrue(self.site.is_member(self.cleo))
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_removes_push_devices(self):
        # Decided 2026-11-28: nothing is pushed to the devices of somebody
        # who left
        PushSubscription.objects.create(
            user=self.cleo,
            endpoint="https://push.example.org/cleo",
            p256dh="k",
            auth="a",
        )
        PushSubscription.objects.create(
            user=self.ada, endpoint="https://push.example.org/ada", p256dh="k", auth="a"
        )
        with self.captureOnCommitCallbacks(execute=True):
            activation.deactivate([self.cleo], actor=self.ada)
        self.assertEqual(
            set(PushSubscription.objects.values_list("user", flat=True)), {self.ada.pk}
        )

    def test_ends_access_again_after_the_commit(self):
        """What another request made meanwhile (it didn't see the change
        yet) goes too, like ``sso.enforce_required_now_and_after_commit()``"""
        with self.captureOnCommitCallbacks() as callbacks:
            activation.deactivate([self.cleo], actor=self.ada)
            # Rows written as a request that read them active would
            # (``create_for()`` and ``renew()`` refuse them now)
            APIToken.objects.create(
                user=self.cleo, title="Meanwhile", access="read", key_hash="x"
            )
            CalendarToken.objects.create(user=self.cleo, token="meanwhile")
            UserSession.objects.create(
                user=self.cleo, session_key="meanwhile", ip="127.0.0.1", user_agent="x"
            )
        for callback in callbacks:
            callback()
        self.assertFalse(APIToken.objects.filter(user=self.cleo).exists())
        self.assertFalse(CalendarToken.objects.filter(user=self.cleo).exists())
        self.assertFalse(UserSession.objects.filter(user=self.cleo).exists())

    def test_the_sessions_of_others_stay(self):
        other = Client()
        other.force_login(self.ada)
        UserSession.objects.create(
            user=self.ada,
            session_key=other.session.session_key,
            ip="127.0.0.1",
            user_agent="Firefox",
        )
        activation.deactivate([self.cleo], actor=self.ada)
        self.assertEqual(UserSession.objects.filter(user=self.ada).count(), 1)
        self.assertEqual(other.get("/").status_code, 200)

    def test_not_oneself(self):
        with self.assertRaises(activation.ActivationError):
            activation.deactivate([self.root], actor=self.root)
        self.assertTrue(self.active(self.root))

    def test_not_the_last_active_admin(self):
        # An inactive admin acting (the request layer stops them) leaves
        # nobody
        other = person("Otto", is_admin=True)
        User.objects.filter(pk=self.root.pk).update(is_active=False)
        self.root.refresh_from_db()
        with self.assertRaises(activation.ActivationError) as cm:
            activation.deactivate([other], actor=self.root)
        self.assertIn("last active admin", str(cm.exception))
        self.assertTrue(self.active(other))
        # Admins may leave while another stays
        User.objects.filter(pk=self.root.pk).update(is_active=True)
        self.root.refresh_from_db()
        activation.deactivate([other], actor=self.root)
        self.assertFalse(self.active(other))

    def test_nothing_changes_if_one_is_refused(self):
        bob = person("Bob")
        with self.assertRaises(PermissionError):
            activation.deactivate([self.cleo, self.pia, bob], actor=self.ada)
        self.assertTrue(self.active(self.cleo))
        self.assertTrue(self.active(self.pia))
        self.assertTrue(APIToken.objects.filter(user=self.cleo).exists())

    def test_own_staff_by_an_admin_only_externals_by_staff(self):
        # Decided 2026-12-02 by the user, verification round 12
        bob = person("Bob")
        for target in [bob, self.root]:
            with self.subTest(target=target), self.assertRaises(PermissionError):
                activation.deactivate([target], actor=self.ada)
        activation.deactivate([self.pia], actor=self.ada)
        self.assertFalse(self.active(self.pia))
        activation.deactivate([bob, self.ada], actor=self.root)
        self.assertFalse(self.active(bob))
        self.assertFalse(self.active(self.ada))


class WaitingTest(Base):
    """Deactivating people waiting to be activated marks them left without
    activating them (decided 2026-11-28 by the user, verification round 2)"""

    def test_marks_them_left(self):
        done = activation.deactivate([self.cleo], actor=self.ada)
        self.assertEqual(done, [self.cleo])
        self.cleo.refresh_from_db()
        self.assertFalse(self.cleo.is_active)
        self.assertEqual(self.cleo.left_at, timezone.localdate())
        self.assertFalse(self.cleo.left_in_basecamp)

    def test_people_who_left_are_skipped(self):
        day = timezone.localdate() - timezone.timedelta(days=3)
        User.objects.filter(pk=self.cleo.pk).update(left_at=day)
        self.assertEqual(activation.deactivate([self.cleo], actor=self.ada), [])
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.left_at, day)

    def test_staff_waiting_by_admins_only(self):
        with self.assertRaises(PermissionError):
            activation.deactivate([self.staffer], actor=self.ada)
        activation.deactivate([self.staffer], actor=self.root)
        self.staffer.refresh_from_db()
        self.assertIsNotNone(self.staffer.left_at)

    def test_offered_on_the_page_the_list_and_the_palette(self):
        self.client.force_login(self.ada)
        url = f"/people/{self.cleo.pk}/deactivate/"
        self.assertContains(self.client.get(f"/people/{self.cleo.pk}/"), url)
        self.assertContains(self.client.get("/people/?inactive=1"), url)
        actions = palette_data(self.client.get(f"/people/{self.cleo.pk}/"))["actions"]
        self.assertIn(url, [a.get("url") for a in actions])
        # Not for those staff may not change
        self.assertNotContains(
            self.client.get("/people/?inactive=1"),
            f"/people/{self.staffer.pk}/deactivate/",
        )
        response = self.client.post(url, {"next": "/people/?inactive=1"})
        self.assertRedirects(
            response, "/people/?inactive=1", fetch_redirect_response=False
        )
        self.cleo.refresh_from_db()
        self.assertIsNotNone(self.cleo.left_at)
        self.assertFalse(self.cleo.is_active)
        self.assertContains(self.client.get("/people/?left=1"), self.cleo.email)
        # Not offered again once they left
        self.assertNotContains(self.client.get(f"/people/{self.cleo.pk}/"), url)

    def test_api(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/api/v1/people/{self.cleo.pk}/deactivate/",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["is_active"])
        self.assertEqual(response.json()["left_at"], str(timezone.localdate()))


class PagesTest(Base):
    def modal(self, url, **data):
        method = self.client.post if data else self.client.get
        return method(url, data, headers={"HX-Modal": "true"})

    def test_filter_lists_the_inactive(self):
        self.client.force_login(self.ada)
        response = self.client.get("/people/?inactive=1")
        self.assertContains(response, "Inactive")
        self.assertContains(response, self.cleo.email)
        self.assertContains(response, self.staffer.email)
        self.assertNotContains(response, self.root.email)
        # Activate… only for those staff may change
        self.assertContains(response, f"/people/{self.cleo.pk}/activate/")
        self.assertNotContains(response, f"/people/{self.staffer.pk}/activate/")
        active = self.client.get("/people/")
        self.assertContains(active, "?inactive=1")
        self.assertNotContains(active, self.cleo.email)

    def test_filter_is_for_staff(self):
        for user in [self.pia, person("Chris", client=True)]:
            self.client.force_login(user)
            response = self.client.get("/people/?inactive=1")
            self.assertNotContains(response, "?inactive=1")
            self.assertNotContains(response, self.cleo.email)

    def test_activate_modal_and_post(self):
        self.client.force_login(self.ada)
        url = f"/people/{self.cleo.pk}/activate/"
        assert_modal(self, self.modal(url), title=f"Activate {self.cleo.display_name}?")
        self.assertContains(self.client.get(url), "Send the invitation mail")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {"mail": "on"})
        self.assertRedirects(
            response, f"/people/{self.cleo.pk}/", fetch_redirect_response=False
        )
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 1)

    def test_activate_without_the_mail_and_next(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/people/{self.cleo.pk}/activate/", {"next": "/people/?inactive=1"}
        )
        self.assertRedirects(
            response, "/people/?inactive=1", fetch_redirect_response=False
        )
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)

    def test_activate_a_bounced_address_says_so(self):
        self.cleo.mail_undeliverable_at = timezone.now()
        self.cleo.save()
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/people/{self.cleo.pk}/activate/", {"mail": "on"}, follow=True
            )
        self.assertContains(response, "bounced: no invitation mail was sent")
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)

    def test_deactivate_question_and_post(self):
        self.client.force_login(self.ada)
        UserSession.objects.create(
            user=self.dora, session_key="x", ip="127.0.0.1", user_agent="F"
        )
        User.objects.filter(pk=self.dora.pk).update(is_active=True)
        url = f"/people/{self.dora.pk}/deactivate/"
        assert_modal(
            self, self.modal(url), title=f"Deactivate {self.dora.display_name}?"
        )
        self.assertTrue(self.active(self.dora))
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.active(self.dora))
        self.assertFalse(UserSession.objects.filter(user=self.dora).exists())

    def test_buttons_on_the_persons_page(self):
        self.client.force_login(self.ada)
        page = self.client.get(f"/people/{self.cleo.pk}/")
        self.assertContains(page, "Activate…")
        # Waiting to be activated: marked left (decided 2026-11-28)
        self.assertContains(page, "Deactivate…")
        self.assertNotContains(
            self.client.get(f"/people/{self.staffer.pk}/"), "Activate…"
        )
        self.assertNotContains(self.client.get(f"/people/{self.ada.pk}/"), "…</a>")
        self.client.force_login(self.root)
        self.assertContains(self.client.get(f"/people/{self.staffer.pk}/"), "Activate…")
        self.assertContains(self.client.get(f"/people/{self.ada.pk}/"), "Deactivate…")
        # Not oneself
        self.assertNotContains(
            self.client.get(f"/people/{self.root.pk}/"), "Deactivate…"
        )

    def test_staff_may_not_change_own_staff_or_admins(self):
        self.client.force_login(self.ada)
        for target in [self.staffer, self.root]:
            for name in ["activate", "deactivate"]:
                with self.subTest(target=target, name=name):
                    url = f"/people/{target.pk}/{name}/"
                    self.assertEqual(self.client.get(url).status_code, 403)
                    self.assertEqual(self.client.post(url).status_code, 403)
        self.assertFalse(self.active(self.staffer))
        self.assertTrue(self.active(self.root))
        ada_target = f"/people/{self.ada.pk}/deactivate/"
        self.assertEqual(self.client.post(ada_target).status_code, 403)
        self.assertNotContains(
            self.client.get(f"/people/{self.root.pk}/"), "Deactivate…"
        )

    def test_staff_change_externals(self):
        # Decided 2026-12-02 by the user, verification round 12
        self.client.force_login(self.ada)
        page = self.client.get(f"/people/{self.extern.pk}/")
        self.assertContains(page, f"/people/{self.extern.pk}/activate/")
        actions = palette_data(page)["actions"]
        self.assertIn(
            f"/people/{self.extern.pk}/activate/", [a.get("url") for a in actions]
        )
        response = self.client.post(f"/people/{self.extern.pk}/activate/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.active(self.extern))
        self.assertContains(
            self.client.get(f"/people/{self.pia.pk}/"),
            f"/people/{self.pia.pk}/deactivate/",
        )
        response = self.client.post(f"/people/{self.pia.pk}/deactivate/")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.active(self.pia))

    def test_admins_change_everybody(self):
        self.client.force_login(self.root)
        for target in [self.staffer, self.extern]:
            response = self.client.post(f"/people/{target.pk}/activate/")
            self.assertEqual(response.status_code, 302)
            self.assertTrue(self.active(target))
        self.assertEqual(
            self.client.post(f"/people/{self.pia.pk}/deactivate/").status_code, 302
        )
        self.assertFalse(self.active(self.pia))

    def test_oneself_is_refused_with_a_message(self):
        self.client.force_login(self.root)
        response = self.client.post(f"/people/{self.root.pk}/deactivate/", follow=True)
        self.assertContains(response, "You can&#x27;t deactivate yourself.")
        self.assertTrue(self.active(self.root))

    def test_clients_and_externals(self):
        client = person("Chris", client=True)
        for user, status in [(client, 404), (self.pia, 404)]:
            self.client.force_login(user)
            for name in ["activate", "deactivate"]:
                url = f"/people/{self.cleo.pk}/{name}/"
                with self.subTest(user=user, name=name):
                    self.assertEqual(self.client.get(url).status_code, status)
                    self.assertEqual(self.client.post(url).status_code, status)
        self.assertFalse(self.active(self.cleo))

    def test_palette(self):
        self.client.force_login(self.ada)
        actions = palette_data(self.client.get(f"/people/{self.cleo.pk}/"))["actions"]
        self.assertIn(
            f"/people/{self.cleo.pk}/activate/", [a.get("url") for a in actions]
        )
        actions = palette_data(self.client.get(f"/people/{self.staffer.pk}/"))[
            "actions"
        ]
        self.assertNotIn("/activate/", " ".join(a.get("url", "") for a in actions))


class APITest(Base):
    def setUp(self):
        super().setUp()
        self.api = Client()
        self.api.force_login(self.ada)

    def post(self, url, data=None):
        return self.api.post(
            f"/api/v1/{url}", data or {}, content_type="application/json"
        )

    def test_activate_one(self):
        response = self.post(f"people/{self.cleo.pk}/activate/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["is_active"])
        self.assertFalse(response.json()["mailed"])
        self.assertTrue(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)

    def test_activate_one_with_the_mail(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(f"people/{self.cleo.pk}/activate/", {"mail": True})
        self.assertTrue(response.json()["mailed"])
        self.assertEqual(len(mail.outbox), 1)

    def test_bounced_is_not_mailed(self):
        self.cleo.mail_undeliverable_at = timezone.now()
        self.cleo.save()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(f"people/{self.cleo.pk}/activate/", {"mail": True})
        self.assertTrue(response.json()["is_active"])
        self.assertFalse(response.json()["mailed"])
        self.assertEqual(len(mail.outbox), 0)

    def test_bulk_activate(self):
        Membership.objects.create(project=self.site, user=self.dora)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(
                "people/activate/",
                {"ids": [self.cleo.pk, self.dora.pk], "mail": True},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [p["id"] for p in response.json()], [self.cleo.pk, self.dora.pk]
        )
        self.assertEqual(len(mail.outbox), 2)

    def test_bulk_is_all_or_nothing(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(
                "people/activate/",
                {"ids": [self.cleo.pk, self.staffer.pk], "mail": True},
            )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.active(self.cleo))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            self.post("people/activate/", {"ids": [self.cleo.pk, 9999]}).status_code,
            404,
        )
        self.assertFalse(self.active(self.cleo))
        self.assertEqual(self.post("people/activate/", {"ids": []}).status_code, 400)

    def test_staff_may_not_change_own_staff_or_admins(self):
        self.assertEqual(
            self.post(f"people/{self.staffer.pk}/activate/").status_code, 403
        )
        self.assertEqual(
            self.post(f"people/{self.root.pk}/deactivate/").status_code, 403
        )
        self.assertFalse(self.active(self.staffer))
        self.assertTrue(self.active(self.root))

    def test_staff_change_externals(self):
        # Decided 2026-12-02 by the user, verification round 12
        response = self.post(f"people/{self.extern.pk}/activate/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.active(self.extern))
        response = self.post("people/deactivate/", {"ids": [self.pia.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.active(self.pia))

    def test_admins_change_everybody(self):
        self.api.force_login(self.root)
        response = self.post(
            "people/activate/", {"ids": [self.staffer.pk, self.extern.pk]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.active(self.staffer))
        response = self.post(f"people/{self.pia.pk}/deactivate/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["is_active"])

    def test_deactivate_ends_access(self):
        User.objects.filter(pk=self.cleo.pk).update(is_active=True)
        self.cleo.refresh_from_db()
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        CalendarToken.renew(self.cleo)
        response = self.post(f"people/{self.cleo.pk}/deactivate/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(APIToken.objects.filter(user=self.cleo).exists())
        self.assertFalse(CalendarToken.objects.filter(user=self.cleo).exists())
        other = Client()
        self.assertEqual(
            other.get(
                "/api/v1/me/", headers={"Authorization": f"Bearer {secret}"}
            ).status_code,
            401,
        )

    def test_bulk_deactivate_refuses_oneself_as_a_whole(self):
        self.api.force_login(self.root)
        response = self.post("people/deactivate/", {"ids": [self.ada.pk, self.root.pk]})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(self.active(self.ada))

    def test_clients_and_externals_get_403(self):
        for user in [person("Chris", client=True), self.pia]:
            self.api.force_login(user)
            with self.subTest(user=user):
                self.assertEqual(
                    self.post(f"people/{self.cleo.pk}/activate/").status_code, 403
                )
                self.assertEqual(
                    self.post("people/deactivate/", {"ids": [self.ada.pk]}).status_code,
                    403,
                )
                self.assertEqual(self.api.get("/api/v1/people/").status_code, 403)
        self.assertFalse(self.active(self.cleo))

    def test_list(self):
        response = self.api.get("/api/v1/people/", {"inactive": "true"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {p["id"] for p in response.json()},
            {self.cleo.pk, self.dora.pk, self.staffer.pk, self.extern.pk},
        )
        active = {p["id"] for p in self.api.get("/api/v1/people/").json()}
        self.assertIn(self.ada.pk, active)
        self.assertNotIn(self.cleo.pk, active)


class NameTest(TestCase):
    """Staff correct clients' names, admins everybody's (decided 2026-11-21)"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        project(members=[self.root, self.bob, self.cleo])

    def rename(self, actor, who, name="Lovelace Ada"):
        self.client.force_login(actor)
        return self.client.post(
            f"/people/{who.pk}/name/", {"full_name": name, "short_name": ""}
        )

    def test_staff_rename_clients(self):
        self.assertContains(
            (
                self.client.force_login(self.bob),
                self.client.get(f"/people/{self.cleo.pk}/"),
            )[1],
            "Edit the name…",
        )
        self.assertEqual(
            self.rename(self.bob, self.cleo, "Cleo Example").status_code, 302
        )
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.full_name, "Cleo Example")

    def test_staff_dont_rename_staff_admins_do(self):
        self.assertEqual(self.rename(self.bob, self.root).status_code, 403)
        self.assertEqual(
            self.rename(self.root, self.bob, "Bob Builder").status_code, 302
        )
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.full_name, "Bob Builder")

    def test_clients_dont(self):
        self.assertEqual(self.rename(self.cleo, self.bob).status_code, 404)

    def test_in_the_palette_as_the_button(self):
        """ "Edit the name…" in the palette exactly where the button is"""
        for actor, who, offered in [
            (self.bob, self.cleo, True),
            (self.bob, self.root, False),
            (self.root, self.bob, True),
            (self.root, self.root, False),
            (self.cleo, self.bob, False),
        ]:
            with self.subTest(actor=actor, who=who):
                self.client.force_login(actor)
                page = self.client.get(f"/people/{who.pk}/")
                urls = [a.get("url") for a in palette_data(page)["actions"]]
                self.assertEqual(f"/people/{who.pk}/name/" in urls, offered)

    def api_rename(self, actor, who, data):
        _token, secret = APIToken.create_for(user=actor, title="T", access="write")
        return self.client.put(
            f"/api/v1/people/{who.pk}/name/",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_the_api(self):
        """As on the pages, one's own name as in the settings (decided
        2026-11-28 by the user, verification round 2)"""
        name = {"full_name": " Cleo Example ", "short_name": "C."}
        response = self.api_rename(self.bob, self.cleo, name)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            (response.json()["name"], response.json()["short_name"]),
            ("Cleo Example", "C."),
        )
        self.assertEqual(
            self.api_rename(self.bob, self.root, {"full_name": "X"}).status_code, 403
        )
        response = self.api_rename(self.root, self.bob, {"full_name": "Bob Builder"})
        self.assertEqual(response.json()["short_name"], "Bob")
        self.assertEqual(
            self.api_rename(self.cleo, self.bob, {"full_name": "X"}).status_code, 404
        )
        for actor in [self.cleo, self.bob]:
            with self.subTest(actor=actor):
                response = self.api_rename(actor, actor, {"full_name": "Me Myself"})
                self.assertEqual(response.status_code, 200)
                actor.refresh_from_db()
                self.assertEqual(actor.full_name, "Me Myself")
        self.assertEqual(
            self.api_rename(self.root, self.bob, {"full_name": " "}).status_code, 422
        )

    def test_made_own_staff_meanwhile(self):
        """Decided on the person read again under their row's lock (found
        2026-12-02, verification round 13: checked on the request's
        reading)"""
        from biwak.accounts import operations as accounts_ops
        from biwak.organizations.models import Organization

        pia = external("Pia")
        stale = User.objects.get(pk=pia.pk)
        with locks.meanwhile():
            User.objects.filter(pk=pia.pk).update(
                organization=Organization.objects.own()
            )
        with self.assertRaises(PermissionError):
            accounts_ops.set_name(
                stale, full_name="Someone Else", short_name="", actor=self.bob
            )
        self.assertEqual(User.objects.get(pk=pia.pk).full_name, "Pia Example")

    def test_the_api_keeps_the_short_name_left_out(self):
        """An empty one clears it, one left out stays (decided 2026-11-28
        by the user, verification round 3: ``biwak people rename`` cleared
        it)"""
        self.cleo.short_name = "C."
        self.cleo.save()
        response = self.api_rename(self.bob, self.cleo, {"full_name": "Cleo Example"})
        self.assertEqual(response.status_code, 200, response.content)
        self.cleo.refresh_from_db()
        self.assertEqual(
            (self.cleo.full_name, self.cleo.short_name), ("Cleo Example", "C.")
        )
        name = {"full_name": "Cleo Example", "short_name": ""}
        self.assertEqual(self.api_rename(self.bob, self.cleo, name).status_code, 200)
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.short_name, "")

    def test_not_oneself_its_in_the_settings(self):
        for actor in [self.root, self.bob]:
            with self.subTest(actor=actor):
                response = self.rename(actor, actor)
                self.assertRedirects(
                    response, "/accounts/settings/", fetch_redirect_response=False
                )
                actor.refresh_from_db()
                self.assertNotEqual(actor.full_name, "Lovelace Ada")


class DjangoAdminTest(TestCase):
    """The Django admin's ``is_active`` and ``is_admin`` go through the same
    rules: unticking ``is_active`` deactivates (sessions, tokens, calendar
    links end), and the last active admin stays one"""

    def setUp(self):
        self.root = person("Root", is_admin=True)
        self.cleo = person("Cleo", client=True)
        self.client.force_login(self.root)

    def post(self, user, *, follow=False, **changes):
        data = {
            "email": user.email,
            "full_name": user.full_name,
            "short_name": user.short_name,
            "language": user.language,
            "organization": user.organization_id or "",
            "is_client": "on" if user.is_client else "",
            "is_active": "on" if user.is_active else "",
            "is_admin": "on" if user.is_admin else "",
            "mail_undeliverable_at_0": "",
            "mail_undeliverable_at_1": "",
        } | changes
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                f"/admin/accounts/user/{user.pk}/change/", data, follow=follow
            )

    def test_unticking_is_active_deactivates(self):
        other = Client()
        other.force_login(self.cleo)
        UserSession.objects.create(
            user=self.cleo,
            session_key=other.session.session_key,
            ip="127.0.0.1",
            user_agent="Firefox",
        )
        APIToken.create_for(user=self.cleo, title="T", access="read")
        CalendarToken.renew(self.cleo)
        response = self.post(self.cleo, is_active="")
        self.assertEqual(response.status_code, 302)
        self.cleo.refresh_from_db()
        self.assertFalse(self.cleo.is_active)
        self.assertFalse(UserSession.objects.filter(user=self.cleo).exists())
        self.assertFalse(APIToken.objects.filter(user=self.cleo).exists())
        self.assertFalse(CalendarToken.objects.filter(user=self.cleo).exists())

    def test_the_last_active_admin(self):
        for changes in [{"is_active": ""}, {"is_admin": ""}]:
            with self.subTest(changes=changes):
                response = self.post(self.root, **changes)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "last active admin")
                self.root.refresh_from_db()
                self.assertTrue(self.root.is_active)
                self.assertTrue(self.root.is_admin)
        # With another admin, an admin may stop being one
        otto = person("Otto", is_admin=True)
        self.assertEqual(self.post(otto, is_admin="").status_code, 302)
        otto.refresh_from_db()
        self.assertFalse(otto.is_admin)

    def meanwhile(self, change):
        """``locks.lock_access()`` finds ``change`` made meanwhile"""
        original, changes = locks.lock_access, [change]

        def lock_access(*args, **kwargs):
            while changes:
                with locks.meanwhile():
                    changes.pop()()
            return original(*args, **kwargs)

        return patch.object(locks, "lock_access", lock_access)

    def test_changed_meanwhile(self):
        """A person deleted meanwhile, and the actor deactivated meanwhile,
        are a message, not a 500 (found 2026-12-03, the risks of
        verification round 14)"""
        with self.meanwhile(lambda: User.objects.filter(pk=self.cleo.pk).delete()):
            response = self.post(self.cleo, full_name="Cleo Renamed", follow=True)
        self.cleo.full_name = "Cleo Renamed"
        self.assertContains(response, html.escape(org_ops.deleted_meanwhile(self.cleo)))
        otto = person("Otto", is_admin=True)
        with self.meanwhile(
            lambda: User.objects.filter(pk=self.root.pk).update(is_active=False)
        ):
            response = self.post(otto, is_admin="", follow=True)
        # Otto would be the last active admin, but the actor deactivated
        # meanwhile is refused first, at the first lock of a person's row
        # (decided 2026-12-09 by the user, verification round 22)
        self.assertContains(
            response, "Root Example has been deactivated.", status_code=403
        )
        otto.refresh_from_db()
        self.assertTrue(otto.is_admin)

    def test_refused_when_changed_meanwhile(self):
        """A save of a person changed after the form was built is refused,
        nothing saved (found 2026-12-04, verification round 15: a rename
        made a person converted to a client meanwhile staff again, one
        deactivated meanwhile active again; decided 2026-12-04)"""
        from biwak.organizations.models import Kind

        agency = organization("Example Agency", kind=Kind.EXTERNAL)
        pia = person("Pia", organization=agency)

        def convert():
            plan = org_ops.conversion(agency, Kind.CLIENT)
            org_ops.update_organization(
                agency, actor=self.root, kind=Kind.CLIENT, confirm=plan.key()
            )

        with self.meanwhile(convert):
            response = self.post(pia, full_name="Pia Renamed", follow=True)
        # The change meanwhile stands for another transaction: a
        # ``TestCase`` rolls it back with the refused save
        self.assertContains(response, "changed meanwhile: nothing was saved.")
        pia.refresh_from_db()
        self.assertEqual(pia.full_name, "Pia Example")

        with self.meanwhile(
            lambda: activation.deactivate([self.cleo], actor=self.root)
        ):
            response = self.post(self.cleo, full_name="Cleo Renamed", follow=True)
        self.assertContains(response, "changed meanwhile: nothing was saved.")
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.full_name, "Cleo Example")
        # Unchanged meanwhile, it's saved
        self.assertEqual(self.post(pia, full_name="Pia Renamed").status_code, 302)
        pia.refresh_from_db()
        self.assertEqual(pia.full_name, "Pia Renamed")

    def test_saves_only_the_forms_fields(self):
        """What the form doesn't show stays as stored, a first sign-in
        meanwhile too (found 2026-12-04, the risks of verification round
        15: the whole person read before the locks was written back)"""
        now = timezone.now()
        User.objects.filter(pk=self.cleo.pk).update(invited_at=now)
        with self.meanwhile(
            lambda: User.objects.filter(pk=self.cleo.pk).update(
                last_login=now, invited_at=None
            )
        ):
            response = self.post(self.cleo, full_name="Cleo Renamed")
        self.assertEqual(response.status_code, 302)
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.full_name, "Cleo Renamed")
        self.assertEqual(self.cleo.last_login, now)
        self.assertIsNone(self.cleo.invited_at)
        # Unticking ``is_active`` with a rename: both kept
        response = self.post(self.cleo, full_name="Cleo Left", is_active="")
        self.assertEqual(response.status_code, 302)
        self.cleo.refresh_from_db()
        self.assertEqual(self.cleo.full_name, "Cleo Left")
        self.assertFalse(self.cleo.is_active)
        self.assertIsNotNone(self.cleo.left_at)

    def test_reticking_is_active_activates(self):
        # Like "Activate": an active person isn't among "People who left"
        activation.deactivate([self.cleo], actor=self.root)
        self.cleo.refresh_from_db()
        self.assertIsNotNone(self.cleo.left_at)
        self.assertEqual(self.post(self.cleo, is_active="on").status_code, 302)
        self.cleo.refresh_from_db()
        self.assertTrue(self.cleo.is_active)
        self.assertIsNone(self.cleo.left_at)
        self.assertFalse(self.cleo.left_in_basecamp)

    def test_losing_access_drops_subscriptions(self):
        # Like ``set_organization()``: leaving the own organization or
        # becoming a client drops subscriptions in projects they can't open
        from biwak.activity.models import Subscription
        from biwak.activity.operations import subscribe
        from biwak.items import operations as item_ops
        from biwak.organizations.models import Organization

        ada = person("Ada")
        website = project("Website", members=[ada])
        todolist = item_ops.create_list(project=website, title="Launch", creator=ada)
        agency = Organization.objects.create(
            name="Example External Agency", kind="external"
        )
        for name, changes in [
            ("Bob", {"organization": agency.pk}),
            ("Gil", {"is_client": "on"}),
        ]:
            with self.subTest(changes=changes):
                bob = person(name)
                subscribe(bob, todolist)
                self.assertEqual(self.post(bob, **changes).status_code, 302)
                self.assertFalse(Subscription.objects.filter(user=bob).exists())

    def test_staff_made_client_lose_what_they_cant_see(self):
        """Decided 2026-11-28: assignments and subscriptions on what a client
        can't see go, and their teams; what's visible to clients stays"""
        from biwak.activity.models import Subscription
        from biwak.activity.operations import subscribe
        from biwak.items import operations as item_ops
        from biwak.teams.operations import create_team

        ada = person("Ada")
        gil = person("Gil")
        website = project("Website", members=[ada, gil])
        internal = item_ops.create_list(project=website, title="Plan", creator=ada)
        shared = item_ops.create_list(
            project=website, title="Launch", creator=ada, visible=True
        )
        secret = item_ops.create_todo(todolist=internal, title="Budget", creator=ada)
        visible = item_ops.create_todo(todolist=shared, title="Copy", creator=ada)
        for todo in [secret, visible]:
            item_ops.assign(todo, [gil], actor=ada)
            subscribe(gil, todo)
        create_team(name="Designers", members=[gil, ada], actor=ada)
        client_org = organization("Example Client Ltd")
        response = self.post(gil, is_client="on", organization=client_org.pk)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(secret.todo.assignees.all()), [])
        self.assertEqual(list(visible.todo.assignees.all()), [gil])
        self.assertEqual(
            set(Subscription.objects.filter(user=gil).values_list("item", flat=True)),
            {visible.pk},
        )
        self.assertFalse(gil.team_memberships.exists())
        self.assertTrue(ada.team_memberships.exists())

    def test_client_made_staff_only_in_the_own_or_an_external_organization(self):
        """Decided 2026-11-28: staff in a client organization would make it
        an external one by the way"""
        self.cleo.organization = organization("Example Client Ltd")
        self.cleo.save()
        response = self.post(self.cleo, is_client="")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "client organization")
        self.cleo.refresh_from_db()
        self.assertTrue(self.cleo.is_client)
        agency = external("Pia").organization
        for org in [agency, organization("Example Team", is_own=True)]:
            with self.subTest(org=org):
                self.cleo.is_client = True
                self.cleo.save()
                response = self.post(self.cleo, is_client="", organization=org.pk)
                self.assertEqual(response.status_code, 302)
                self.cleo.refresh_from_db()
                self.assertFalse(self.cleo.is_client)


class DeletedMeanwhileTest(TestCase):
    """An account deleted meanwhile (its invitation withdrawn by somebody
    else) while a request acts on the person: refused, as moving them
    (``org_ops.read_person_again()``) and their invitation
    (``_invitation_again()``) are (found 2026-12-03, verification round 14:
    a 500 renaming on the page, deactivating, activating and resetting the
    sign-in through the API, "has been deactivated" on the page)"""

    def setUp(self):
        from biwak.projects import operations as project_ops

        self.root = person("Root", is_admin=True)
        self.ada = person("Ada")
        self.site = project("Site", members=[self.ada])
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite_people(
                [self.site],
                [{"email": "dora@example.net", "full_name": "Dora Example"}],
                actor=self.ada,
            )
        self.dora = User.objects.get(email="dora@example.net")
        # Something to reset
        APIToken.create_for(user=self.dora, title="T", access="read")

    def withdrawn(self, module, name):
        """``module.name`` returning what the request read, then the
        invitation withdrawn by the admin meanwhile (the account deleted)"""
        from biwak.projects import operations as project_ops

        real = getattr(module, name)

        def stale(*args):
            found = real(*args)
            if dora := User.objects.filter(pk=self.dora.pk).first():
                with locks.meanwhile():
                    project_ops.withdraw_invitation(dora, actor=self.root)
            return found

        return patch.object(module, name, stale)

    def test_the_pages(self):
        self.client.force_login(self.ada)
        for action, data, module, name in [
            (
                "name",
                {"full_name": "Dora Other", "short_name": ""},
                people_views,
                "person_to_change",
            ),
            ("deactivate", {}, people_views, "person_to_change"),
            # After the page read what there is to reset
            ("reset-sign-in", {}, activation, "sign_in"),
        ]:
            with self.subTest(action=action), transaction.atomic():
                with self.withdrawn(module, name):
                    response = self.client.post(
                        f"/people/{self.dora.pk}/{action}/", data, follow=True
                    )
                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response, "The account of Dora Example was deleted meanwhile."
                )
                self.assertNotContains(response, "has been deactivated")
                transaction.set_rollback(True)

    def test_the_api(self):
        from biwak.organizations import api as org_api

        self.client.force_login(self.ada)
        for url in [
            f"people/{self.dora.pk}/deactivate/",
            f"people/{self.dora.pk}/activate/",
            f"people/{self.dora.pk}/reset-sign-in/",
            "people/deactivate/",
            "people/activate/",
        ]:
            with self.subTest(url=url), transaction.atomic():
                with self.withdrawn(org_api, "people_for"):
                    response = self.client.post(
                        f"/api/v1/{url}",
                        {"ids": [self.dora.pk]},
                        content_type="application/json",
                    )
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(
                    "The account of Dora Example was deleted meanwhile.",
                    response.json()["detail"],
                )
                transaction.set_rollback(True)

    def test_activating_somebody_waiting(self):
        """Activating on the page: the form says so"""
        cleo = person("Cleo", client=True, is_active=False)
        real = people_views.person_to_change

        def stale(request, pk):
            who = real(request, pk)
            with locks.meanwhile():
                User.objects.filter(pk=pk).delete()
            return who

        self.client.force_login(self.ada)
        with patch.object(people_views, "person_to_change", stale):
            response = self.client.post(f"/people/{cleo.pk}/activate/", {})
        self.assertContains(response, "was deleted meanwhile.")
