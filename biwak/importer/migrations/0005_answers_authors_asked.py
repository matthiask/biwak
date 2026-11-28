"""Imported check-in occurrences count their answers' authors as asked
(decided 2026-11-28, specs/import-basecamp.md): those imported before
asked nobody"""

from django.db import migrations


def forwards(apps, schema_editor):
    ImportedObject = apps.get_model("importer", "ImportedObject")
    Answer = apps.get_model("checkins", "Answer")
    Occurrence = apps.get_model("checkins", "Occurrence")
    items = ImportedObject.objects.filter(
        basecamp_type="Question::Answer", deleted_at=None
    ).values("object_id")
    Asked = Occurrence.asked.through
    Asked.objects.bulk_create(
        [
            Asked(occurrence_id=occurrence_id, user_id=author_id)
            for occurrence_id, author_id in Answer.objects.filter(
                item_id__in=items
            ).values_list("occurrence_id", "author_id")
        ],
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("importer", "0004_done"),
        ("checkins", "0007_held_summaries"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
