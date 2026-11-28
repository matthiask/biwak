import re
from pathlib import Path

from django.db import migrations

from biwak.audit.operations import audit_tables


# The trigger function as audit.sql has it now: an update's row leaves out
# the excluded columns too (found 2026-11-28, verification round 2: only
# the changed fields did)
FUNCTION = re.search(
    r"CREATE OR REPLACE FUNCTION audit_if_modified_func\(\).*?"
    r"SET search_path = pg_catalog, public;\n",
    (Path(__file__).parent.parent / "audit.sql").read_text(encoding="utf-8"),
    re.DOTALL,
).group(0)

# The secrets of the audited tables, left out of the rows written before
SECRETS = {
    "accounts_apitoken": ["key_hash"],
    "accounts_pushsubscription": ["endpoint", "p256dh", "auth"],
    "mfa_authenticator": ["data"],
}


def scrub(apps, schema_editor):
    for table, columns in SECRETS.items():
        schema_editor.execute(
            "UPDATE audit_logged_actions"
            " SET row_data = row_data - %s::text[],"
            " changed_fields = changed_fields - %s::text[]"
            " WHERE table_name = %s"
            " AND (row_data ?| %s::text[] OR changed_fields ?| %s::text[])",
            [columns, columns, table, columns, columns],
        )


class Migration(migrations.Migration):
    """API tokens' ``key_hash`` and push devices' ``endpoint`` are left out
    of the audit log like the other secrets (decided 2026-11-28 by the
    user, verification round 2); the rows written before lose them, and
    the secrets updates kept in their rows (specs/auditing.md)"""

    dependencies = [
        ("audit", "0002_audited_tables"),
        ("accounts", "0031_client_since"),
        ("mfa", "0003_authenticator_type_uniq"),
    ]

    operations = [
        migrations.RunSQL(FUNCTION, reverse_sql=migrations.RunSQL.noop),
        audit_tables(
            "accounts_apitoken", exclude=["last_used_at", "expires_at", "key_hash"]
        ),
        audit_tables(
            "accounts_pushsubscription",
            exclude=["endpoint", "p256dh", "auth", "last_success_at"],
        ),
        migrations.RunPython(scrub, migrations.RunPython.noop, elidable=True),
    ]
