from django.db import migrations, models

from biwak.audit.operations import audit_tables


class Migration(migrations.Migration):
    dependencies = [
        ("files", "0005_attachment_file_index"),
    ]

    operations = [
        migrations.AddField(
            model_name="fileversion",
            name="preview_tries",
            field=models.PositiveSmallIntegerField(
                default=0, verbose_name="preview tries left"
            ),
        ),
        # The previews' bookkeeping, nobody's change: not worth a row each
        audit_tables("files_fileversion", exclude=["preview_tries"]),
    ]
