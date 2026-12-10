"""Docs' titles made again where their first line has the mention syntax
(migration 0038, decided 2026-12-10 by the user, verification round 24)"""

from importlib import import_module

from django.apps import apps
from django.test import TestCase

from biwak.items.models import DocVersion, Item
from biwak.test_utils import bare_doc, person, project


migration = import_module("biwak.items.migrations.0038_doc_titles_with_mentions")


class DocTitlesWithMentionsTest(TestCase):
    def test_titles_made_again(self):
        ada, bob = person("Ada"), person("Bob")
        site = project(members=[ada, bob])
        syntax = f"[@Bob](person:{bob.pk})"
        rows = {}
        for title, content in [
            # Stored as the one saving read the name
            ("Ask @Bob", f"# Ask {syntax}\n\nText"),
            # The escaped syntax made a mention
            (f"Ask {syntax}", f"# Ask \\[@Bob\\](person:{bob.pk})"),
            ("Plan", f"# Plan\n\nAsk {syntax}"),
        ]:
            rows[title] = bare_doc(
                project=site, title=title, content=content, creator=ada
            )
        updated = dict(Item.objects.values_list("pk", "updated_at"))
        migration.titles_again(apps, None)
        self.assertEqual(
            {old: Item.objects.get(pk=item.pk).title for old, item in rows.items()},
            {
                "Ask @Bob": f"Ask {syntax}",
                f"Ask {syntax}": f"Ask \\{syntax}",
                "Plan": "Plan",
            },
        )
        self.assertEqual(
            DocVersion.objects.get(doc_id=rows["Ask @Bob"].pk).title, f"Ask {syntax}"
        )
        self.assertEqual(dict(Item.objects.values_list("pk", "updated_at")), updated)
