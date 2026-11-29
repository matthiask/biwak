from django.db import migrations

from biwak.audit.operations import audit_tables


def scrub(apps, schema_editor):
    """The rows written before lose the password hashes"""
    schema_editor.execute(
        "UPDATE audit_logged_actions"
        " SET row_data = row_data - 'password'::text,"
        " changed_fields = changed_fields - 'password'::text"
        " WHERE table_name = 'accounts_user'"
        " AND (row_data ? 'password'::text OR changed_fields ? 'password'::text)"
    )


class Migration(migrations.Migration):
    """Users' ``password`` is left out of the audit log: passwords are
    never checked, and ``changepassword`` put the hash into it (decided
    2026-11-29 by the user, verification round 6; specs/auditing.md)"""

    dependencies = [
        ("audit", "0003_secrets_left_out"),
        ("accounts", "0032_staff_periods"),
    ]

    operations = [
        audit_tables("accounts_user", exclude=["last_login", "password"]),
        migrations.RunPython(scrub, migrations.RunPython.noop, elidable=True),
    ]
