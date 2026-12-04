"""Mails given up whose admins weren't told yet: every ``retry()`` tells
them (found 2026-12-04, verification round 17: a run killed lost the
notice)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("outbox", "0011_tried_for"),
    ]

    operations = [
        migrations.AddField(
            model_name="outgoingmail",
            name="admins_to_tell",
            field=models.BooleanField(default=False, verbose_name="admins to tell"),
        ),
        migrations.AddIndex(
            model_name="outgoingmail",
            index=models.Index(
                condition=models.Q(("admins_to_tell", True)),
                fields=["id"],
                name="outbox_admins_to_tell",
            ),
        ),
    ]
