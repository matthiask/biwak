"""``trying_since`` (the first attempt of the mail continued, 2026-12-04)
becomes ``tried_for``, the time spent trying: the time waiting for the
recipient doesn't count (decided 2026-12-04 by the user). Notifications waiting now: the time from the first attempt to when they
were held (their earlier waits included)."""

import datetime as dt

from django.db import migrations, models
from django.db.models import F, Value
from django.db.models.functions import Greatest


def forwards(apps, schema_editor):
    Notification = apps.get_model("activity", "Notification")
    Notification.objects.exclude(trying_since=None).exclude(held_at=None).update(
        tried_for=Greatest(F("held_at") - F("trying_since"), Value(dt.timedelta()))
    )


class Migration(migrations.Migration):
    dependencies = [
        ("activity", "0035_trying_since"),
    ]

    operations = [
        migrations.AddField(
            model_name="notification",
            name="tried_for",
            field=models.DurationField(default=dt.timedelta, verbose_name="tried for"),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop, elidable=True),
        migrations.RemoveField(model_name="notification", name="trying_since"),
    ]
