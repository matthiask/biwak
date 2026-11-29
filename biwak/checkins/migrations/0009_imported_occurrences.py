from django.db import migrations, models


def mark(apps, schema_editor):
    """The importer's occurrences were summarized when asked
    (``add_occurrence()``); those Biwak asks are summarized later"""
    Occurrence = apps.get_model("checkins", "Occurrence")
    Occurrence.objects.filter(summarized_at=models.F("asked_at")).update(imported=True)


class Migration(migrations.Migration):
    """Imported occurrences are never due (decided 2026-11-29 by the user,
    verification round 6)"""

    dependencies = [
        ("checkins", "0008_answers_anew"),
    ]

    operations = [
        migrations.AddField(
            model_name="occurrence",
            name="imported",
            field=models.BooleanField(default=False, verbose_name="imported"),
        ),
        migrations.RunPython(mark, migrations.RunPython.noop, elidable=True),
    ]
