from django.db import migrations, models


class Migration(migrations.Migration):
    """Who typed in a doc version when (``DocVersion.saves``, found
    2026-11-28, verification round 2): a whole-text save is refused only
    for others' typing since it read the text. No backfill: versions from
    before count their creator and co-authors, as until now."""

    dependencies = [
        ("items", "0026_doc_version_kept"),
    ]

    operations = [
        migrations.AddField(
            model_name="docversion",
            name="saves",
            field=models.JSONField(blank=True, default=dict, verbose_name="saves"),
        ),
    ]
