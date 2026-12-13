"""Check-in questions' titles get ``Mention`` rows, as other items'
titles do, and answers, which carry their question's title, get them
silently (decided 2026-12-13 by the user, verification round 28): search
finds them by the current names their pages show"""

from django.apps import apps

from biwak.activity.models import Action, Event, Mention
from biwak.checkins import operations as ops
from biwak.checkins.models import Occurrence
from biwak.checkins.support import CheckinTestCase
from biwak.items.models import Item
from biwak.projects import operations as project_ops
from biwak.search.queries import search
from biwak.test_utils import person


def mention(user):
    return f"[@{user.get_short_name()}](person:{user.pk})"


class TitleMentionsTest(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.zed = person("Zed")
        project_ops.add_member(self.project, self.zed, actor=self.ada)
        self.item = self.question(title=f"How is {mention(self.bob)}?")

    def rows(self, item):
        return dict(
            Mention.objects.filter(item=item, comment=None).values_list(
                "user", "copied"
            )
        )

    def told(self, item, action=Action.CREATED):
        event = Event.objects.filter(item=item, action=action).latest("pk")
        return event.data.get("mentioned", [])

    def answered(self, content="Fine"):
        self.run_at("2027-03-22 09:00")
        self.assertTrue(Occurrence.objects.exists())
        return ops.answer(self.item, user=self.ada, content=content)

    def test_a_new_question(self):
        self.assertEqual(self.rows(self.item), {self.bob.pk: False})
        self.assertEqual(self.told(self.item), [self.bob.pk])

    def test_renaming_the_question(self):
        ops.update_question(
            self.item, actor=self.ada, title=f"How is {mention(self.zed)}?"
        )
        self.assertEqual(self.rows(self.item), {self.zed.pk: False})
        self.assertEqual(self.told(self.item, Action.EDITED), [self.zed.pk])

    def test_answers_silently(self):
        answer = self.answered()
        self.assertEqual(self.rows(answer), {self.bob.pk: True})
        self.assertEqual(self.told(answer), [])

    def test_answers_follow_a_renamed_question(self):
        answer = self.answered(f"Ask {mention(self.zed)}")
        ops.update_question(
            self.item, actor=self.ada, title=f"How is {mention(self.zed)}?"
        )
        # Bob gone with the title, Zed's typed mention kept as it was
        self.assertEqual(self.rows(answer), {self.zed.pk: False})
        ops.update_question(self.item, actor=self.ada, title=self.item.title)
        ops.update_question(
            self.item,
            actor=self.ada,
            title=f"How are {mention(self.bob)} and {mention(self.zed)}?",
        )
        self.assertEqual(self.rows(answer), {self.bob.pk: True, self.zed.pk: False})

    def test_editing_an_answer_keeps_the_titles(self):
        answer = self.answered()
        ops.update_answer(answer.answer, "Fine, thanks", actor=self.ada)
        self.assertEqual(self.rows(answer), {self.bob.pk: True})
        self.assertEqual(self.told(answer, Action.EDITED), [])

    def test_typed_into_an_answer_tells(self):
        """The title's mention is only copied there (decided 2026-12-13
        by the user, verification round 28)"""
        answer = self.answered(f"Ask {mention(self.bob)}")
        self.assertEqual(self.told(answer), [self.bob.pk])
        self.assertEqual(self.rows(answer), {self.bob.pk: False})

    def test_typed_and_dropped_again(self):
        """Back to a copy while the title mentions the person, so renaming
        the question takes it (decided 2026-12-13 by the user, verification
        round 29)"""
        answer = self.answered(f"Ask {mention(self.bob)}")
        ops.update_answer(answer.answer, "Fine", actor=self.ada)
        self.assertEqual(self.rows(answer), {self.bob.pk: True})
        ops.update_question(self.item, actor=self.ada, title="How is it going?")
        self.assertEqual(self.rows(answer), {})

    def test_a_project_from_a_template(self):
        template = project_ops.create_template(name="Weekly", actor=self.ada)
        source = self.question(
            project=template, title=f"How is {mention(self.bob)}?", people=[]
        )
        self.assertEqual(self.rows(source), {})
        new = project_ops.create_from_template(
            template, actor=self.ada, name="Shop", members=[self.bob]
        )
        copy = Item.objects.get(project=new, kind=source.kind)
        self.assertEqual(self.rows(copy), {self.bob.pk: True})

    def test_found_by_the_current_name(self):
        answer = self.answered()
        self.bob.full_name = "Robert Example"
        self.bob.save()
        self.assertEqual(set(search(self.ada, "robert")), {self.item, answer})

    def test_stored_for_those_made_before(self):
        """``activity/migrations/0038_title_mentions_stored.py``"""
        from importlib import import_module

        from biwak.items import operations as items_ops

        migration = import_module(
            "biwak.activity.migrations.0038_title_mentions_stored"
        )
        answer = self.answered()
        folder = items_ops.create_folder(
            project=self.project, title=f"For {mention(self.zed)}", creator=self.ada
        )
        Mention.objects.all().delete()
        migration.stored(apps, None)
        self.assertEqual(self.rows(self.item), {self.bob.pk: False})
        self.assertEqual(self.rows(answer), {self.bob.pk: True})
        self.assertEqual(self.rows(folder), {self.zed.pk: False})
