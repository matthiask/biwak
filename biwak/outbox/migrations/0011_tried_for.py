"""``trying_since`` (the first attempt of the mail continued, 2026-12-04)
becomes ``tried_for``, the time spent trying: the time waiting for the
recipient doesn't count (decided 2026-12-04 by the user). Rows waiting now: the time from the first attempt to their own
creation (their waits included, when they were held)."""

import datetime as dt

from django.db import migrations, models
from django.db.models import F, Value
from django.db.models.functions import Greatest


def forwards(apps, schema_editor):
    OutgoingMail = apps.get_model("outbox", "OutgoingMail")
    OutgoingMail.objects.exclude(trying_since=None).update(
        tried_for=Greatest(F("created_at") - F("trying_since"), Value(dt.timedelta()))
    )


class Migration(migrations.Migration):
    dependencies = [
        ("outbox", "0010_trying_since"),
    ]

    operations = [
        migrations.AddField(
            model_name="outgoingmail",
            name="tried_for",
            field=models.DurationField(default=dt.timedelta, verbose_name="tried for"),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop, elidable=True),
        migrations.RemoveField(model_name="outgoingmail", name="trying_since"),
    ]
