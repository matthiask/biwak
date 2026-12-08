from django.conf import settings
from django.db import migrations, models

import biwak.accounts.models
from biwak.audit.operations import audit_tables


# The times become their days in the installation's time zone: a token
# works until the end of its ``expires_on``, a little longer than before
FORWARD = """
ALTER TABLE accounts_apitoken RENAME COLUMN last_used_at TO last_used_on;
ALTER TABLE accounts_apitoken RENAME COLUMN expires_at TO expires_on;
ALTER TABLE accounts_apitoken
  ALTER COLUMN last_used_on TYPE date
    USING (last_used_on AT TIME ZONE %s)::date,
  ALTER COLUMN expires_on TYPE date
    USING (expires_on AT TIME ZONE %s)::date;
"""

BACKWARD = """
ALTER TABLE accounts_apitoken
  ALTER COLUMN last_used_on TYPE timestamp with time zone
    USING last_used_on::timestamp AT TIME ZONE %s,
  ALTER COLUMN expires_on TYPE timestamp with time zone
    USING (expires_on + 1)::timestamp AT TIME ZONE %s;
ALTER TABLE accounts_apitoken RENAME COLUMN last_used_on TO last_used_at;
ALTER TABLE accounts_apitoken RENAME COLUMN expires_on TO expires_at;
"""


class Migration(migrations.Migration):
    """API tokens are written at most once a day: ``last_used_at`` and
    ``expires_at`` become the days ``last_used_on`` and ``expires_on``
    (decided 2026-12-08 by the user, verification round 21; specs/api-cli.md),
    the data kept. The audit log leaves them out under their new names."""

    dependencies = [
        ("accounts", "0035_email_unique_ignoring_case"),
        ("audit", "0003_secrets_left_out"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    [(FORWARD, [settings.TIME_ZONE] * 2)],
                    [(BACKWARD, [settings.TIME_ZONE] * 2)],
                ),
            ],
            state_operations=[
                migrations.RenameField("apitoken", "last_used_at", "last_used_on"),
                migrations.RenameField("apitoken", "expires_at", "expires_on"),
                migrations.AlterField(
                    model_name="apitoken",
                    name="last_used_on",
                    field=models.DateField(
                        blank=True, null=True, verbose_name="last used on"
                    ),
                ),
                migrations.AlterField(
                    model_name="apitoken",
                    name="expires_on",
                    field=models.DateField(
                        default=biwak.accounts.models._api_token_expires_on,
                        verbose_name="expires on",
                    ),
                ),
            ],
        ),
        audit_tables(
            "accounts_apitoken", exclude=["last_used_on", "expires_on", "key_hash"]
        ),
    ]
