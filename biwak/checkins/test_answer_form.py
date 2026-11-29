"""The answer form left open while its answer changes elsewhere: trashed
in another tab, the text is saved (a client answers anew, staff restore
theirs by answering; decided 2026-11-29 by the user, verification round
6); answered elsewhere (by mail, the API) while the form had no answer
yet, the save is refused like a stale edit, the text kept"""

import re
from unittest import mock

from biwak.checkins import operations as ops
from biwak.checkins.models import Answer
from biwak.checkins.support import CheckinTestCase
from biwak.items import operations as items_ops
from biwak.items.models import Item, Status


def hidden(response, name):
    found = re.search(rf'name="{name}" value="([^"]*)"', response.content.decode())
    return found[1] if found else None


class AccessLostMeanwhileTest(CheckinTestCase):
    def test_404_or_403_not_a_500(self):
        """Between the view's check and the operation: answered as the
        check does (found 2026-11-29, verification round 7: the API's 500,
        the page's the same)"""
        visible = self.question("Shared", visible=True, people=[self.cleo])
        self.run_at("2027-03-22 09:00")
        self.client.force_login(self.cleo)
        url = f"/questions/{visible.pk}/answer/"
        original = ops.answer

        def made_internal(item, **kwargs):
            items_ops.set_visibility(
                Item.objects.get(pk=item.pk), visible=False, actor=self.ada
            )
            return original(item, **kwargs)

        with mock.patch.object(ops, "answer", made_internal):
            response = self.client.post(url, {"content": "Fine"})
        self.assertEqual(response.status_code, 404)
        items_ops.set_visibility(visible, visible=True, actor=self.ada)
        with mock.patch.object(ops, "can_answer", side_effect=[True, False, False]):
            response = self.client.post(url, {"content": "Fine"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Answer.objects.exists())


class TrashedMeanwhileTest(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.visible = self.question(
            "Shared", visible=True, people=[self.ada, self.cleo]
        )
        self.run_at("2027-03-22 09:00")

    def answers(self, user):
        return list(
            Item.objects
            .filter(answer__author=user, parent=self.visible)
            .order_by("pk")
            .values_list("status", "answer__content")
        )

    def open_and_trash(self, user, url):
        old = ops.answer(self.visible, user=user, content="Fine")
        self.client.force_login(user)
        form = self.client.get(url.format(answer=old.pk))
        self.assertContains(form, "Fine")
        data = {
            "content": "Better",
            "answer": hidden(form, "answer"),
            "occurrence": hidden(form, "occurrence"),
            "base": hidden(form, "base"),
        }
        # Another tab trashes it
        items_ops.trash(old, actor=user)
        return self.client.post(url.format(answer=old.pk), data)

    def test_a_client_answers_anew(self):
        for url in [
            "/questions/{pk}/answer/",
            "/questions/{pk}/answer/?answer={{answer}}",
        ]:
            with self.subTest(url=url):
                Item.objects.filter(answer__author=self.cleo).delete()
                response = self.open_and_trash(
                    self.cleo, url.format(pk=self.visible.pk)
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    self.answers(self.cleo),
                    [(Status.TRASHED, "Fine"), (Status.ACTIVE, "Better")],
                )

    def test_staff_restore_theirs(self):
        for url in [
            "/questions/{pk}/answer/",
            "/questions/{pk}/answer/?answer={{answer}}",
        ]:
            with self.subTest(url=url):
                Item.objects.filter(answer__author=self.ada).delete()
                response = self.open_and_trash(self.ada, url.format(pk=self.visible.pk))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.answers(self.ada), [(Status.ACTIVE, "Better")])

    def test_the_edit_link_of_a_trashed_answer(self):
        """The inline "Edit" opened after the answer went to the trash: the
        form to answer its occurrence"""
        old = ops.answer(self.visible, user=self.cleo, content="Fine")
        items_ops.trash(old, actor=self.cleo)
        self.client.force_login(self.cleo)
        form = self.client.get(f"/questions/{self.visible.pk}/answer/?answer={old.pk}")
        self.assertEqual(form.status_code, 200)
        self.assertIsNone(hidden(form, "answer"))
        self.assertEqual(
            hidden(form, "occurrence"), str(Answer.objects.get(item=old).occurrence_id)
        )

    def test_somebody_elses_trashed_answer(self):
        old = ops.answer(self.visible, user=self.ada, content="Ada's")
        items_ops.trash(old, actor=self.ada)
        self.client.force_login(self.cleo)
        url = f"/questions/{self.visible.pk}/answer/?answer={old.pk}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"content": "No"}).status_code, 404)


class AnsweredElsewhereTest(CheckinTestCase):
    """The form opened without an answer, the person answering by mail or
    through the API meanwhile"""

    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.url = f"/questions/{self.item.pk}/answer/"
        self.client.force_login(self.ada)
        form = self.client.get(self.url)
        self.data = {
            "content": "Typed in the form",
            "occurrence": hidden(form, "occurrence"),
            "base": hidden(form, "base") or "",
        }

    def test_refused(self):
        answer = ops.answer(self.item, user=self.ada, content="By mail")
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "so your changes weren")
        self.assertContains(response, "Typed in the form")
        self.assertEqual(Answer.objects.get(item=answer).content, "By mail")

    def test_saved_without_one(self):
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Answer.objects.get(author=self.ada).content, "Typed in the form"
        )

    def test_restoring_from_the_trash(self):
        """Staff's answer in the trash comes back by answering, also from a
        form opened while it was there"""
        answer = ops.answer(self.item, user=self.ada, content="Old")
        items_ops.trash(answer, actor=self.ada)
        form = self.client.get(self.url)
        self.data["base"] = hidden(form, "base") or ""
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Item.objects.get(pk=answer.pk).status, Status.ACTIVE)
        self.assertEqual(Answer.objects.get(item=answer).content, "Typed in the form")
