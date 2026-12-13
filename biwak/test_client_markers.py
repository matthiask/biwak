"""Who sees the clients' markers (specs/access.md, "Making it obvious"): the
badge on rows, the tab at the window's edge on pages, the banner in modals.
Staff on everything visible to clients; clients never, for them everything
they see is visible to them (decided 2026-12-13 by the user). Live updates
fetch the pages themselves (frontend/live.js), so they follow."""

from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.items import operations as ops
from biwak.test_utils import MODAL, check_in_answers, person, project


BADGE = 'title="Clients can see this"'
TAB = "wb-client-tab"
BANNER = "wb-client-banner"


class ClientMarkersTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.todolist = ops.create_list(
            project=self.project, title="Plans", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.todolist,
            title="Pack the tent",
            creator=self.ada,
            due_on=timezone.localdate(),
            assignees=[self.ada, self.cleo],
        )
        self.message = ops.create_message(
            project=self.project,
            title="News",
            content="Hello",
            creator=self.ada,
            visible=True,
        )
        self.folder = ops.create_folder(
            project=self.project, title="Photos", creator=self.ada, visible=True
        )
        self.doc = ops.create_doc(
            project=self.project, title="Notes", creator=self.ada, visible=True
        )
        self.upload = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="plan.txt"),
            creator=self.ada,
            visible=True,
        )
        self.answer = check_in_answers(self.project, [self.ada])[0]
        self.question = self.answer.parent
        ops.set_visibility(self.question, visible=True, actor=self.ada)

    def get(self, user, url, **kwargs):
        self.client.force_login(user)
        response = self.client.get(url, **kwargs)
        self.assertEqual(response.status_code, 200, url)
        return response.content.decode()

    def rows(self):
        """Pages listing visible things with their badge"""
        return [
            self.project.get_absolute_url(),
            reverse("project_messages", args=[self.project.pk]),
            reverse("project_files", args=[self.project.pk]),
            reverse("project_checkins", args=[self.project.pk]),
            "/todos/?assignee=anybody",
            reverse("search") + "?q=tent",
        ]

    def pages(self):
        """Pages of visible things, with the tab"""
        return [
            self.todolist.get_absolute_url(),
            self.todo.get_absolute_url(),
            self.message.get_absolute_url(),
            self.folder.get_absolute_url(),
            self.doc.get_absolute_url(),
            self.upload.get_absolute_url(),
            self.question.get_absolute_url(),
            reverse("question_answer", args=[self.question.pk]),
            reverse("question_person", args=[self.question.pk, self.ada.pk]),
        ]

    def test_staff_see_the_badge_the_tab_and_the_banner(self):
        for url in self.rows():
            with self.subTest(url=url):
                # With the tab's eye (decided 2026-12-13 by the user)
                self.assertIn(
                    f'{BADGE}><i class="bi bi-eye" aria-hidden="true"></i>Clients',
                    self.get(self.ada, url),
                )
        for url in self.pages():
            with self.subTest(url=url):
                self.assertIn(TAB, self.get(self.ada, url))
        url = reverse("item_notifications", args=[self.todolist.pk])
        self.assertIn(BANNER, self.get(self.ada, url, headers=MODAL))

    def test_no_badge_in_the_heading_next_to_the_tab(self):
        """The tab says it on the page (decided 2026-12-13 by the user)"""
        for url in self.pages():
            with self.subTest(url=url):
                html = self.get(self.ada, url)
                heading = html[html.index('class="wb-title') :].split("</div>", 1)[0]
                self.assertNotIn(BADGE, heading)

    def test_clients_see_none_of_them(self):
        for url in self.rows() + self.pages():
            with self.subTest(url=url):
                html = self.get(self.cleo, url)
                for marker in [BADGE, TAB, BANNER]:
                    self.assertNotIn(marker, html)
        url = reverse("item_notifications", args=[self.todolist.pk])
        self.assertNotIn(BANNER, self.get(self.cleo, url, headers=MODAL))

    def test_home(self):
        for user, badge in [(self.ada, True), (self.cleo, False)]:
            with self.subTest(user=user):
                html = self.get(user, "/")
                self.assertIn("Pack the tent", html)
                self.assertEqual(BADGE in html, badge)
