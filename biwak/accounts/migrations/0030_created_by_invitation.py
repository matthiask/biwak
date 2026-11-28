from django.db import migrations, models


# An account is the invitation's when the audit log's insert of it has
# ``invited_at`` (``invite_people()`` sets it when creating); without an
# insert in the audit log (none is ever pruned, so only rows older than the
# trigger), when it's invited and wasn't imported
BACKFILL = """
UPDATE accounts_user u SET created_by_invitation = TRUE
WHERE u.invited_at IS NOT NULL AND (
    EXISTS (
        SELECT 1 FROM audit_logged_actions a
        WHERE a.table_name = 'accounts_user' AND a.action = 'I'
        AND a.row_data -> 'id' = u.id::text
        AND a.row_data -> 'invited_at' IS NOT NULL
    )
    OR (
        NOT EXISTS (
            SELECT 1 FROM audit_logged_actions a
            WHERE a.table_name = 'accounts_user' AND a.action = 'I'
            AND a.row_data -> 'id' = u.id::text
        )
        AND NOT EXISTS (
            SELECT 1 FROM importer_importedobject i
            WHERE i.basecamp_type = 'Person' AND i.object_id = u.id
        )
    )
)
"""


def backfill(apps, schema_editor):
    schema_editor.execute(BACKFILL)


class Migration(migrations.Migration):
    """Whether inviting created the account (specs/activation.md, decided
    2026-11-28 by the user, verification round 2): only such invitations
    can be withdrawn, people activated with the mail are deactivated
    instead. The invitations of today stay withdrawable when an invitation
    created the account."""

    dependencies = [
        ("accounts", "0029_audited_sign_in_addresses"),
        ("audit", "0002_audited_tables"),
        ("importer", "0004_done"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="created_by_invitation",
            field=models.BooleanField(
                default=False, verbose_name="created by an invitation"
            ),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop, elidable=True),
    ]
