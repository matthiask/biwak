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
they are, and not those ``0032`` left without their notifications (two
mails to one person in one run): given up, what they told about would
stay marked sent, never mailed (found 2026-12-04, verification round 15);
their retry goes as it is, as ``0032`` says."""

from django.db import migrations
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Coalesce
from django.utils import timezone


REASON = "Not sent: reactions aren't mailed any more, the mail is built again."


def _unlinked(apps, row):
    """Whether ``0032`` left the row without its notifications: another
    mail to its recipient of its run (the case it left out), or notifications
    of its recipient sent at its time linked to no mail. A row whose every
    notification was deleted since (a reaction's comment deleted) has
    neither: given up."""
    Notification = apps.get_model("activity", "Notification")
    OutgoingMail = apps.get_model("outbox", "OutgoingMail")
    if len(row.recipients) != 1:
        return False
    twins = (
        OutgoingMail.objects
        .filter(
            kind__in=["notification", "digest"],
            created_at=row.created_at,
            recipients__0__iexact=row.recipients[0],
        )
        .exclude(pk=row.pk)
        .exists()
    )
    return twins or (
        Notification.objects.filter(
            user__email__iexact=row.recipients[0],
            sent_at=row.created_at,
            mail=None,
            skipped=False,
        ).exists()
    )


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
        if not told.exists() and _unlinked(apps, row):
            continue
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
