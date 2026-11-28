from django.db import migrations, models


# Staff made clients before: the last time the audit log saw ``is_client``
# ticked; clients from the start have no such change
BACKFILL = """
UPDATE accounts_user u SET client_since = (
    SELECT max(a.created_at) FROM audit_logged_actions a
    WHERE a.table_name = 'accounts_user' AND a.action = 'U'
    AND a.row_data -> 'id' = u.id::text
    AND a.changed_fields -> 'is_client' = 't'
)
WHERE u.is_client
"""


def backfill(apps, schema_editor):
    schema_editor.execute(BACKFILL)


class Migration(migrations.Migration):
    """When staff were made a client: of what they created as staff, they
    change only what clients create (decided 2026-11-28 by the user,
    verification round 2, specs/access.md)"""

    dependencies = [
        ("accounts", "0030_created_by_invitation"),
        ("audit", "0002_audited_tables"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="client_since",
            field=models.DateTimeField(
                blank=True, null=True, verbose_name="client since"
            ),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop, elidable=True),
    ]
