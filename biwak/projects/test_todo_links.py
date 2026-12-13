"""The project page's links to its to-dos (specs/todos.md, "The to-dos page")"""

import re

from django.test import TestCase

from biwak.items import operations as ops
from biwak.test_utils import person, project, tags


class ProjectTodoLinksTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.todos = f"/projects/{self.project.pk}/todos/"

    def test_the_header_links_to_all_todos_once(self):
        """Not again under "To-do lists" (decided 2026-12-13 by the user, UI
        review); the lists' heading leads there too, by list"""
        for user in [self.ada, self.cleo]:
            self.client.force_login(user)
            html = self.client.get(self.project.get_absolute_url()).content.decode()
            self.assertNotIn("All to-dos:", html)
            self.assertNotIn(f'href="{self.todos}?grouping=due"', html)
            self.assertEqual(html.count("All to-dos</span>"), 1)

    def test_the_header_says_all_todos_and_restores_the_filters(self):
        """On phones too, as an icon with its title"""
        self.client.force_login(self.ada)
        html = self.client.get(self.project.get_absolute_url()).content.decode()
        self.assertNotIn("To-dos by due date", html)
        (button,) = tags(html, cls="btn", href=self.todos)
        self.assertEqual(button["class"], "btn btn-sm btn-quiet")
        self.assertEqual(button["title"], "All to-dos")
        self.assertIn("data-restore-filters", button)

    def test_the_more_menu_has_check_ins_but_not_all_todos(self):
        """The header's "All to-dos" shows on phones, so "More" doesn't
        offer it (decided 2026-11-29, GitHub issue #10; 2026-12-13);
        Check-ins, whose header button phones don't show, stays there"""
        for user in [self.ada, self.cleo]:
            self.client.force_login(user)
            html = self.client.get(self.project.get_absolute_url()).content.decode()
            menu = html.split('<div class="dropdown-menu dropdown-menu-end">', 1)[1]
            menu = menu.split("</details>", 1)[0]
            self.assertNotIn(self.todos, menu)
            self.assertIn(f'href="/projects/{self.project.pk}/checkins/"', menu)
            self.assertEqual(menu.count("wb-phone-only"), 1)

    def test_the_top_bar_links_restore_the_filters(self):
        self.client.force_login(self.ada)
        html = self.client.get("/todos/").content.decode()
        self.assertEqual(html.count("data-restore-filters"), 5)


class SectionHeadingsTest(TestCase):
    def test_every_heading_with_a_page_links_to_it(self):
        """Like "Messages" and "Docs and files": "To-do lists" leads to the
        to-dos by list, "Members" to the people, "Activity" to the
        project's activity (the user, 2026-11-28: "the to do lists title
        leads nowhere")"""
        ada = person("Ada")
        cleo = person("Cleo", client=True)
        p = project(members=[ada, cleo])
        # Not empty: an empty project shows one empty state instead
        ops.create_list(project=p, title="Shared", creator=ada, visible=True)
        for user in [ada, cleo]:
            self.client.force_login(user)
            html = self.client.get(p.get_absolute_url()).content.decode()
            headings = re.findall(
                r'<h2 class="h5[^"]*">\s*<a[^>]*href="([^"]*)"[^>]*>([^<]*)</a>', html
            )
            self.assertEqual(
                [(href, text.strip()) for href, text in headings],
                [
                    (f"/projects/{p.pk}/todos/", "To-do lists"),
                    (f"/projects/{p.pk}/messages/", "Messages"),
                    (f"/projects/{p.pk}/files/", "Docs and files"),
                    (f"/projects/{p.pk}/people/", "Members"),
                    (f"/projects/{p.pk}/feed/", "Activity"),
                ],
            )
