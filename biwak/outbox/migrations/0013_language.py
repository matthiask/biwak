"""The language a mail to one person was built in: a retry after they
switched theirs is built again (decided 2026-12-05 by the user,
verification round 18)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("outbox", "0012_admins_to_tell"),
    ]

    operations = [
        migrations.AddField(
            model_name="outgoingmail",
            name="language",
            field=models.CharField(blank=True, max_length=10, verbose_name="language"),
        ),
    ]
