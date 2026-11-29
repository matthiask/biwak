from django.db import migrations, models


# Every change of ``is_client`` the audit log saw, oldest first
CHANGES = """
SELECT (a.row_data -> 'id')::int, a.created_at, a.changed_fields -> 'is_client'
FROM audit_logged_actions a
WHERE a.table_name = 'accounts_user' AND a.action = 'U'
AND a.changed_fields ? 'is_client'
ORDER BY a.event_id
"""


def periods_of(changes):
    """``User.staff_periods`` from the changes of ``is_client`` (``(when,
    ticked)``, oldest first): unticked starts a period as staff, ticked
    ends one (from the start if none was open)"""
    periods = []
    for when, ticked in changes:
        if not ticked:
            periods.append([when.isoformat(), None])
        elif periods and periods[-1][1] is None:
            periods[-1][1] = when.isoformat()
        else:
            periods.append([None, when.isoformat()])
    return periods


def audited_periods(connection):
    """``{person's ID: staff_periods}`` of the people the audit log saw made
    a client or staff"""
    changes = {}
    with connection.cursor() as cursor:
        cursor.execute(CHANGES)
        for pk, when, ticked in cursor.fetchall():
            changes.setdefault(pk, []).append((when, ticked == "t"))
    return {pk: periods_of(found) for pk, found in changes.items()}


def backfill(apps, schema_editor):
    """From the audit log; ``client_since`` for whoever it has nothing
    of"""
    User = apps.get_model("accounts", "User")
    changes = audited_periods(schema_editor.connection)
    for user in User.objects.filter(
        models.Q(pk__in=changes) | models.Q(client_since__isnull=False)
    ):
        if user.pk in changes:
            user.staff_periods = changes[user.pk]
        else:
            user.staff_periods = [[None, user.client_since.isoformat()]]
        user.save(update_fields=["staff_periods"])


class Migration(migrations.Migration):
    """The periods people were staff, instead of when they were last made a
    client: a client made staff and client again keeps what they created
    as a client (decided 2026-11-29, verification round 4,
    specs/access.md)"""

    dependencies = [
        ("accounts", "0031_client_since"),
        ("audit", "0002_audited_tables"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="staff_periods",
            field=models.JSONField(
                blank=True, default=list, verbose_name="staff periods"
            ),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop, elidable=True),
        migrations.RemoveField(model_name="user", name="client_since"),
    ]
