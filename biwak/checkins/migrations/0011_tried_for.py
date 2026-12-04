"""``trying_since`` (the first attempt of the mail continued, 2026-12-04)
becomes ``tried_for``, the time spent trying: the time waiting for the
recipient doesn't count (decided 2026-12-04 by the user). Summaries held now: the time from the first attempt to when they were
held (their earlier waits included)."""

import datetime as dt

from django.db import migrations, models
from django.db.models import F, Value
from django.db.models.functions import Greatest


def forwards(apps, schema_editor):
    HeldSummary = apps.get_model("checkins", "HeldSummary")
    HeldSummary.objects.exclude(trying_since=None).update(
        tried_for=Greatest(F("created_at") - F("trying_since"), Value(dt.timedelta()))
    )


class Migration(migrations.Migration):
    dependencies = [
        ("checkins", "0010_trying_since"),
    ]

    operations = [
        migrations.AddField(
            model_name="heldsummary",
            name="tried_for",
            field=models.DurationField(default=dt.timedelta, verbose_name="tried for"),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop, elidable=True),
        migrations.RemoveField(model_name="heldsummary", name="trying_since"),
    ]
