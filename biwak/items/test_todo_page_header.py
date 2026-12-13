"""The to-do page's header on phones (specs/ui.md, "Layout", "Phones")"""

from django.test import TestCase

from biwak.items import operations as ops
from biwak.test_utils import person, project, tags


class CompleteLabelTest(TestCase):
    def test_complete_keeps_its_label_on_phones(self):
        # It's the page's action; the others are icons with a title there
        # (decided 2026-12-13 by the user, UI review)
        ada = person("Ada")
        cleo = person("Cleo", client=True)
        p = project(members=[ada, cleo])
        shared = ops.create_list(project=p, title="Shared", creator=ada, visible=True)
        todo = ops.create_todo(todolist=shared, title="Pitch the tent", creator=ada)
        for user in [ada, cleo]:
            with self.subTest(user=user):
                self.client.force_login(user)
                html = self.client.get(todo.get_absolute_url()).content.decode()
                self.assertRegex(
                    html, r'class="wb-label wb-label-kept"\s*>Complete</span>'
                )
                # Edit (staff) and the rest lose theirs
                self.assertEqual(len(tags(html, cls="wb-label-kept")), 1)
