"""Reactions are told in the lantern only, never mailed or pushed (decided
2026-12-03 by the user, verification round 14): those waiting to be
mailed are marked sent without a mail, like new ones
(``notify.LANTERN_ONLY``). The notification mails and digests waiting for
a retry were built with their reactions, and a reaction to a comment
deleted since leaves no trace (its notification is deleted with it): a
retry would send the deleted text. So they're given up and built again,
as ``outbox.sending._rebuild()`` does: what they told about waits again,
reactions aside. Not those with a mention removed meanwhile, which
``notify.forget_after_mail()`` would have to settle: they're retried as
they are."""

from django.db import migrations
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce
from django.utils import timezone


REASON = "Not sent: reactions aren't mailed any more, the mail is built again."


def lantern_only(apps, schema_editor):
    Notification = apps.get_model("activity", "Notification")
    OutgoingMail = apps.get_model("outbox", "OutgoingMail")
    now = timezone.now()
    # Notification mails about one item and digests: the mails with
    # reactions (batches and "added you" have none)
    rows = OutgoingMail.objects.filter(
        Q(kind="notification", item__isnull=False) | Q(kind="digest"),
        next_attempt_at__isnull=False,
    )
    for row in rows:
        told = Notification.objects.filter(mail=row)
        if told.filter(removed_mention_at__isnull=False).exists():
            continue
        told.filter(event__action="reacted").update(skipped=True, mail=None)
        pks = list(told.values_list("pk", flat=True))
        waiting = Notification.objects.filter(
            user=OuterRef("user"), event=OuterRef("event"), sent_at=None
        )
        Notification.objects.filter(Exists(waiting), pk__in=pks).delete()
        Notification.objects.filter(pk__in=pks).update(
            sent_at=None, mail=None, held_at=None
        )
        row.given_up_at = now
        row.next_attempt_at = None
        row.last_error = " ".join(p for p in [REASON, row.last_error] if p)
        row.save(update_fields=["given_up_at", "next_attempt_at", "last_error"])
    Notification.objects.filter(sent_at=None, event__action="reacted").update(
        sent_at=now, skipped=True, pushed_at=Coalesce("pushed_at", now)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("activity", "0033_notification_removed_mention_at"),
        ("outbox", "0006_outgoingmail_projects"),
    ]

    operations = [migrations.RunPython(lantern_only, migrations.RunPython.noop)]
