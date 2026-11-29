from django.db import migrations


# The tables whose secrets 0003 and 0004 scrubbed
SCRUBBED = [
    "accounts_user",
    "accounts_apitoken",
    "accounts_pushsubscription",
    "mfa_authenticator",
]


def delete_emptied(apps, schema_editor):
    """Updates the scrubs left without a changed field: they changed only
    a secret, which the trigger skips now"""
    schema_editor.execute(
        "DELETE FROM audit_logged_actions"
        " WHERE action = 'U' AND table_name = ANY(%s)"
        " AND (changed_fields IS NULL OR changed_fields = ''::hstore)",
        [SCRUBBED],
    )


class Migration(migrations.Migration):
    """The audit rows emptied by the scrubs of 0003 and 0004 (updates of a
    password or another secret alone, with nothing changed left) are
    deleted (decided 2026-11-29 by the user, verification round 6;
    specs/auditing.md)"""

    dependencies = [("audit", "0004_passwords_left_out")]

    operations = [
        migrations.RunPython(delete_emptied, migrations.RunPython.noop, elidable=True),
    ]
