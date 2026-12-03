import django.db.models.deletion
from django.db import migrations, models


# The mails made before: their notifications were those sent at the row's
# time to its one recipient. Two mails to one person of one run can't be
# told apart (verification round 14): they stay without, and their retry
# goes as it is.
LINK = """
UPDATE activity_notification n SET mail_id = m.id
FROM outbox_outgoingmail m, accounts_user u
WHERE m.kind IN ('notification', 'digest')
  AND cardinality(m.recipients) = 1
  AND lower(u.email) = lower(m.recipients[1])
  AND n.user_id = u.id
  AND n.sent_at = m.created_at
  AND NOT n.skipped
  AND NOT EXISTS (
    SELECT 1 FROM outbox_outgoingmail o
    WHERE o.id <> m.id
      AND o.kind IN ('notification', 'digest')
      AND o.created_at = m.created_at
      AND lower(o.recipients[1]) = lower(m.recipients[1])
  )
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0034_invitation_message"),
        ("activity", "0031_notification_push_dropped"),
        ("outbox", "0005_outgoingmail_item"),
    ]

    operations = [
        migrations.AddField(
            model_name="notification",
            name="mail",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="notifications",
                to="outbox.outgoingmail",
                verbose_name="mail",
            ),
        ),
        migrations.RunSQL(LINK, reverse_sql=migrations.RunSQL.noop),
    ]
