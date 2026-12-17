from django.db import migrations


# Bookkeeping of the notification rules removed 2026-12-17 (review of the
# notification code): removed mentions, taken off within the minute, the
# list merges' carrying of to-dos added from text. Nothing reads them.
KEYS = [
    "unmentioned",
    "replaced",
    "carried_from",
    "carried_at",
    "not_carried",
    "emptied",
]


class Migration(migrations.Migration):
    dependencies = [
        ("activity", "0040_notification_bookkeeping_removed"),
    ]

    operations = [
        migrations.RunSQL(
            f"UPDATE activity_event SET data = data - '{key}' WHERE data ? '{key}'",
            migrations.RunSQL.noop,
        )
        for key in KEYS
    ]
