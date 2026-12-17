import datetime as dt
import hashlib
import json
import threading
from unittest.mock import Mock, patch

import time_machine
from django.core import mail
from django.core.cache import cache
from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.core.management import call_command
from django.db import (
    OperationalError,
    close_old_connections,
    connection,
    transaction,
)
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from biwak.accounts.models import MailDelivery
from biwak.activity.operations import subscribe
from biwak.activity.test_mails import MailsBase
from biwak.items import operations as ops
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind, OutgoingMail, deserialize, serialize
from biwak.projects import operations as project_ops
from biwak.test_utils import person, project


def message(to="ada@example.org", subject="Hello"):
    message = EmailMultiAlternatives(
        subject,
        "Plain",
        '"Bea Example (Biwak)" <biwak@example.org>',
        [to],
        headers={"Message-ID": "<1@example.org>", "Auto-Submitted": "auto-generated"},
        reply_to=["r-token@reply.example.org"],
    )
    message.attach_alternative("<p>HTML</p>", "text/html")
    return message


def failing(exc=None):
    """The transport failing"""
    return patch.object(
        mail.mailers.default.__class__,
        "send_messages",
        side_effect=exc or OSError("down"),
    )


class RateLimited(Exception):
    status_code = 429


@override_settings(ADMINS=["admin@example.org"], BASE_URL="https://biwak.example.org")
class OutboxTest(TestCase):
    def queue(self, kind=Kind.NOTIFICATION, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return outbox.send(message(**kwargs), kind)

    def test_sent_at_once_after_the_commit(self):
        with self.captureOnCommitCallbacks() as callbacks:
            row = outbox.send(message(), Kind.NOTIFICATION)
            self.assertEqual(mail.outbox, [])
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        (sent,) = mail.outbox
        self.assertEqual(sent.to, ["ada@example.org"])
        self.assertEqual(sent.from_email, '"Bea Example (Biwak)" <biwak@example.org>')
        self.assertEqual(sent.reply_to, ["r-token@reply.example.org"])
        self.assertEqual(sent.extra_headers["Message-ID"], "<1@example.org>")
        self.assertEqual(sent.alternatives[0].content, "<p>HTML</p>")
        row.refresh_from_db()
        self.assertIsNotNone(row.sent_at)
        self.assertIsNone(row.next_attempt_at)
        self.assertEqual(row.attempts, 1)
        self.assertEqual(row.recipients, ["ada@example.org"])
        # Only bookkeeping is kept
        self.assertIsNone(row.message)
        # Nothing twice
        self.assertIsNone(outbox.deliver(row.pk))
        self.assertEqual(outbox.retry(now=timezone.now() + dt.timedelta(hours=1)), {})
        self.assertEqual(len(mail.outbox), 1)

    def test_nothing_sent_on_rollback(self):
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    outbox.send(message(), Kind.NOTIFICATION)
                    raise ValueError
            except ValueError:
                pass
        self.assertFalse(OutgoingMail.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_failure_retried_with_backoff(self):
        start = timezone.now()
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            row = self.queue()
        row.refresh_from_db()
        self.assertEqual(row.attempts, 1)
        self.assertIn("OSError: down", row.last_error)
        self.assertIsNotNone(row.message)
        waits = []
        now = row.next_attempt_at
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            for _i in range(6):
                # Not before it's due
                self.assertEqual(outbox.retry(now=now - dt.timedelta(seconds=1)), {})
                self.assertEqual(outbox.retry(now=now), {"failed": 1})
                row.refresh_from_db()
                waits.append(row.next_attempt_at - now)
                now = row.next_attempt_at
        self.assertEqual(
            [round(w.total_seconds() / 60) for w in waits], [2, 5, 10, 30, 60, 60]
        )
        self.assertEqual(row.attempts, 7)
        self.assertLess(row.next_attempt_at, start + dt.timedelta(hours=4))
        self.assertEqual(outbox.retry(now=now), {"sent": 1})
        self.assertEqual(len(mail.outbox), 1)
        row.refresh_from_db()
        self.assertEqual(row.last_error, "")

    def test_given_up_after_a_day_and_the_admins_told(self):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            row = self.queue(subject="Lost")
            self.queue(to="bea@example.org", subject="Also lost")
        later = timezone.now() + dt.timedelta(hours=24, minutes=1)
        with self.assertLogs("biwak.outbox.sending", "ERROR"):
            self.assertEqual(outbox.retry(now=later), {"given-up": 2})
        row.refresh_from_db()
        self.assertIsNotNone(row.given_up_at)
        self.assertIsNone(row.next_attempt_at)
        # Kept for the admins to look at
        self.assertEqual(row.subject, "Lost")
        self.assertIn("OSError: down", row.last_error)
        # One mail to the admins, around the outbox
        (notice,) = mail.outbox
        self.assertEqual(notice.to, ["admin@example.org"])
        self.assertIn("2 mails not sent", notice.subject)
        self.assertIn("'Lost'", notice.body)
        self.assertIn("bea@example.org", notice.body)
        self.assertIn(
            "https://biwak.example.org/admin/outbox/outgoingmail/?state=given_up",
            notice.body,
        )
        # As long as they're kept (RETENTION)
        self.assertIn("kept in the outbox for 90 days", notice.body)
        self.assertEqual(OutgoingMail.objects.count(), 2)
        self.assertEqual(outbox.retry(now=later), {})

    def test_login_codes_not_sent_after_they_expired(self):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            row = self.queue(kind=Kind.LOGIN_CODE)
        row.refresh_from_db()
        self.assertEqual(row.expires_at, row.created_at + dt.timedelta(minutes=10))
        # Retried while the code is valid
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            outbox.retry(now=row.created_at + dt.timedelta(minutes=2))
        self.assertEqual(
            outbox.retry(now=row.created_at + dt.timedelta(minutes=10)),
            {"expired": 1},
        )
        row.refresh_from_db()
        self.assertIsNotNone(row.given_up_at)
        self.assertEqual(row.attempts, 2)
        # Why it wasn't sent stays, for whoever looks
        self.assertEqual(
            row.last_error,
            "Not sent before the login code expired. OSError: down",
        )
        # Nothing sent, and nothing for the admins to do
        self.assertEqual(mail.outbox, [])

    def test_retries_to_deactivated_people_given_up(self):
        """Whatever the kind, sign-in mails too (decided 2026-11-28):
        given up quietly, the last error kept"""
        bob = person("Bob")
        rows = []
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            for kind in [Kind.NOTIFICATION, Kind.INVITATION, Kind.ACCOUNT]:
                rows.append(self.queue(kind=kind, to=bob.email.upper()))
            self.queue(to="someone@example.org")
        bob.is_active = False
        bob.save()
        self.assertEqual(
            outbox.retry(now=timezone.now() + dt.timedelta(minutes=2)),
            {"dropped": 3, "sent": 1},
        )
        self.assertEqual([m.to for m in mail.outbox], [["someone@example.org"]])
        for row in rows:
            row.refresh_from_db()
            self.assertIsNotNone(row.given_up_at)
            self.assertEqual(
                row.last_error, "Not sent: the recipient was deactivated. OSError: down"
            )

    def test_rate_limited_then_deactivated(self):
        """A 429 doesn't count as an attempt, the retry after it checks all
        the same (found 2026-11-28, verification)"""
        bob = person("Bob")
        with failing(RateLimited()), self.assertLogs("biwak.outbox.sending"):
            self.queue(to=bob.email)
        bob.is_active = False
        bob.save()
        self.assertEqual(
            outbox.retry(now=timezone.now() + dt.timedelta(minutes=2)),
            {"dropped": 1},
        )
        self.assertEqual(mail.outbox, [])

    def test_retries_to_undeliverable_addresses_given_up(self):
        """Notifications, digests, check-ins and stale to-dos (what the mark
        stops, decided 2026-11-28); what somebody asked for still goes"""
        bob = person("Bob")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            for kind in [Kind.NOTIFICATION, Kind.DIGEST, Kind.CHECKIN, Kind.STALE]:
                self.queue(kind=kind, to=bob.email)
            for kind in [Kind.INVITATION, Kind.ACCOUNT, Kind.REPLY_REFUSED]:
                self.queue(kind=kind, to=bob.email)
        bob.mail_undeliverable_at = timezone.now()
        bob.save()
        self.assertEqual(
            outbox.retry(now=timezone.now() + dt.timedelta(minutes=2)),
            {"dropped": 4, "sent": 3},
        )
        self.assertEqual(
            OutgoingMail.objects.filter(given_up_at__isnull=False).count(), 4
        )

    def test_retries_to_people_on_no_mails_given_up(self):
        """Switched to "No mails" meanwhile: what that stops isn't sent
        (decided 2026-11-28 by the user, verification round 3); login
        codes, invitations and the like still go"""
        bob = person("Bob")
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            for kind in [Kind.NOTIFICATION, Kind.DIGEST, Kind.CHECKIN, Kind.STALE]:
                self.queue(kind=kind, to=bob.email)
            for kind in [Kind.INVITATION, Kind.ACCOUNT, Kind.REPLY_REFUSED]:
                self.queue(kind=kind, to=bob.email)
        bob.mail_delivery = MailDelivery.NONE
        bob.save()
        self.assertEqual(
            outbox.retry(now=timezone.now() + dt.timedelta(minutes=2)),
            {"dropped": 4, "sent": 3},
        )
        self.assertEqual(
            set(
                OutgoingMail.objects.filter(given_up_at__isnull=False).values_list(
                    "last_error", flat=True
                )
            ),
            {"Not sent: the recipient switched to no mails. OSError: down"},
        )

    def test_rate_limited_not_counted(self):
        with failing(RateLimited()), self.assertLogs("biwak.outbox.sending"):
            first = self.queue()
            self.queue()
        due = timezone.now() + dt.timedelta(minutes=1)
        with failing(RateLimited()), self.assertLogs("biwak.outbox.sending"):
            # The run stops at the first: the others wait for the next
            self.assertEqual(outbox.retry(now=due), {"rate-limited": 1})
        first.refresh_from_db()
        self.assertEqual(first.attempts, 0)
        self.assertEqual(first.next_attempt_at, due + dt.timedelta(minutes=1))

    def test_retry_leaves_new_mails_to_the_attempt_after_the_commit(self):
        """A crash before the attempt after the commit: a retry a minute
        later sends it"""
        with self.captureOnCommitCallbacks():
            row = outbox.send(message(), Kind.NOTIFICATION)
        self.assertEqual(outbox.retry(now=row.created_at), {})
        self.assertEqual(
            outbox.retry(now=row.created_at + dt.timedelta(minutes=1)), {"sent": 1}
        )
        self.assertEqual(len(mail.outbox), 1)

    def test_send_mails_retries(self):
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.queue()
        with time_machine.travel(timezone.now() + dt.timedelta(minutes=1)):
            call_command("send_mails")
        self.assertEqual(len(mail.outbox), 1)

    def test_pruned_after_90_days(self):
        old = self.queue()
        OutgoingMail.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - dt.timedelta(days=90, minutes=1)
        )
        new = self.queue()
        self.assertEqual(outbox.prune(), 1)
        self.assertEqual(list(OutgoingMail.objects.all()), [new])

    def test_fairy_tasks_prune(self):
        row = self.queue()
        OutgoingMail.objects.update(created_at=timezone.now() - dt.timedelta(days=91))
        call_command("fairy_tasks")
        self.assertFalse(OutgoingMail.objects.filter(pk=row.pk).exists())

    def test_attachments_and_plain_messages(self):
        plain = EmailMessage("Hi", "Text", "biwak@example.org", ["ada@example.org"])
        plain.attach("a.pdf", b"%PDF-\x00\xff", "application/pdf")
        plain.attach("a.txt", "Text", "text/plain")
        copy = deserialize(json.loads(json.dumps(serialize(plain))))
        self.assertEqual(
            [tuple(a) for a in copy.attachments],
            [
                ("a.pdf", b"%PDF-\x00\xff", "application/pdf"),
                ("a.txt", "Text", "text/plain"),
            ],
        )
        self.assertEqual(copy.alternatives, [])
        self.assertEqual(copy.body, "Text")


@override_settings(
    BASE_URL="https://biwak.example.org", DEFAULT_FROM_EMAIL="biwak@example.org"
)
class KindsTest(TestCase):
    """Every mail of the app goes through the outbox, with its kind"""

    def test_login_codes(self):
        cache.clear()
        ada = person("Ada")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/accounts/login/code/", {"email": ada.email})
        (row,) = OutgoingMail.objects.all()
        self.assertEqual(row.kind, Kind.LOGIN_CODE)
        self.assertIsNotNone(row.expires_at)
        self.assertEqual(mail.outbox[0].to, [ada.email])
        self.assertEqual(mail.outbox[0].from_email, "Biwak <biwak@example.org>")

    def test_unknown_addresses_asking_for_a_code(self):
        cache.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/accounts/login/code/", {"email": "x@example.org"})
        self.assertEqual(
            list(OutgoingMail.objects.values_list("kind", flat=True)),
            [Kind.LOGIN_CODE] * len(mail.outbox),
        )

    def test_invitations(self):
        ada = person("Ada")
        with self.captureOnCommitCallbacks(execute=True):
            project_ops.invite(
                project(members=[ada]), email="new@example.org", actor=ada
            )
        (row,) = OutgoingMail.objects.all()
        self.assertEqual(row.kind, Kind.INVITATION)
        self.assertEqual(mail.outbox[0].to, ["new@example.org"])
        self.assertEqual(
            mail.outbox[0].from_email, '"Ada Example (Biwak)" <biwak@example.org>'
        )

    def test_invitation_not_sent_on_rollback(self):
        ada = person("Ada")
        website = project(members=[ada])
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    project_ops.invite(website, email="new@example.org", actor=ada)
                    raise ValueError
            except ValueError:
                pass
        self.assertFalse(OutgoingMail.objects.exists())
        self.assertEqual(mail.outbox, [])


def expected_key(row):
    """The host, the row's ID, its creation time and its address"""
    created = row.created_at.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    address = hashlib.sha256(",".join(row.recipients).lower().encode()).hexdigest()
    return f"biwak.example.org/outgoing-mail/{row.pk}/{created}/{address[:16]}"


@override_settings(
    MAILERS={
        "default": {
            "BACKEND": "biwak.outbox.resend.EmailBackend",
            "OPTIONS": {"api_key": "re_test_key", "timeout": 10},
        }
    },
    BASE_URL="https://biwak.example.org",
)
class ResendTest(TestCase):
    """Resend's API through anymail, never called for real"""

    def setUp(self):
        self.requests = []

        def request(**params):
            self.requests.append(params)
            return Mock(
                status_code=200,
                json=lambda: {"id": "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"},
            )

        patcher = patch("requests.Session.request", side_effect=request)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_idempotency_key_tags_and_message_id(self):
        with self.captureOnCommitCallbacks(execute=True):
            row = outbox.send(message(), Kind.DIGEST)
        (params,) = self.requests
        self.assertEqual(params["url"], "https://api.resend.com/emails")
        self.assertEqual(params["timeout"], 10)
        self.assertEqual(
            params["headers"]["Idempotency-Key"],
            expected_key(row),
        )
        self.assertEqual(params["headers"]["Authorization"], "Bearer re_test_key")
        data = json.loads(params["data"])
        self.assertEqual(data["tags"], [{"name": "kind", "value": "digest"}])
        self.assertEqual(data["from"], '"Bea Example (Biwak)" <biwak@example.org>')
        self.assertEqual(data["to"], ["ada@example.org"])
        self.assertEqual(data["reply_to"], ["r-token@reply.example.org"])
        self.assertEqual(data["html"], "<p>HTML</p>")
        self.assertEqual(data["headers"]["Message-ID"], "<1@example.org>")
        row.refresh_from_db()
        self.assertEqual(row.provider_id, "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794")

    def test_a_recreated_database_doesnt_repeat_keys(self):
        # Resend refuses a key it saw in the last 24 hours with another
        # body: a fresh database's rows start at the same IDs again
        with self.captureOnCommitCallbacks(execute=True):
            first = outbox.send(message(), Kind.DIGEST)
        first_pk = first.pk
        first.delete()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT setval(pg_get_serial_sequence(%s, 'id'), %s, false)",
                [OutgoingMail._meta.db_table, first_pk],
            )
        with (
            time_machine.travel(timezone.now() + dt.timedelta(hours=1)),
            self.captureOnCommitCallbacks(execute=True),
        ):
            second = outbox.send(message(), Kind.DIGEST)
        self.assertEqual(second.pk, first_pk)
        keys = [params["headers"]["Idempotency-Key"] for params in self.requests]
        self.assertEqual(len(set(keys)), 2)

    def test_the_same_key_when_retried(self):
        with (
            patch(
                "requests.Session.request",
                side_effect=[Mock(status_code=500, text="", json=dict), Mock()],
            ),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            row = outbox.send(message(), Kind.NOTIFICATION)
        row.refresh_from_db()
        self.assertIn("AnymailRequestsAPIError", row.last_error)
        outbox.retry(now=row.next_attempt_at)
        (params,) = self.requests
        self.assertEqual(
            params["headers"]["Idempotency-Key"],
            expected_key(row),
        )
        row.refresh_from_db()
        self.assertEqual(row.attempts, 2)
        self.assertIsNotNone(row.sent_at)

    def test_another_key_when_readdressed(self):
        """A retry going to its person's address now has a key of its own:
        Resend would refuse the first one's with another body for a day
        (found 2026-12-04, verification round 15)"""
        ada = person("Ada")
        with (
            patch(
                "requests.Session.request",
                side_effect=[Mock(status_code=500, text="", json=dict), Mock()],
            ),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            row = outbox.send(message(to=ada.email), Kind.ACCOUNT, person=ada)
        row.refresh_from_db()
        first = expected_key(row)
        ada.email = "ada.new@example.org"
        ada.save()
        outbox.retry(now=row.next_attempt_at)
        (params,) = self.requests
        row.refresh_from_db()
        self.assertEqual(row.recipients, ["ada.new@example.org"])
        self.assertEqual(params["headers"]["Idempotency-Key"], expected_key(row))
        self.assertNotEqual(expected_key(row), first)

    def test_admin_mails_tagged(self):
        with override_settings(ADMINS=["admin@example.org"]):
            mail.mail_admins("Hi", "Text")
        (params,) = self.requests
        self.assertEqual(
            json.loads(params["data"])["tags"], [{"name": "kind", "value": "admin"}]
        )
        self.assertNotIn("Idempotency-Key", params["headers"])
        self.assertFalse(OutgoingMail.objects.exists())


@override_settings(ADMINS=["admin@example.org"], BASE_URL="https://biwak.example.org")
class RetryRunBrokenTest(TestCase):
    """The admins hear of every mail given up, also when the run giving it
    up is killed or one row raises, and a row raising doesn't keep the
    others from going (found 2026-12-04, verification round 17: told only
    after the loop, the CronJob's deadline killing a run while Resend timed
    out lost the notice)"""

    def queue(self, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return outbox.send(message(**kwargs), Kind.NOTIFICATION)

    def rows(self, start):
        """A: failing for more than a day (given up next run); B, C: due"""
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            a = self.queue(to="a@example.org", subject="Lost")
            b = self.queue(to="b@example.org")
            c = self.queue(to="c@example.org")
        OutgoingMail.objects.filter(pk=a.pk).update(
            created_at=start - dt.timedelta(hours=25),
            next_attempt_at=start - dt.timedelta(hours=2),
        )
        OutgoingMail.objects.filter(pk=b.pk).update(
            next_attempt_at=start - dt.timedelta(hours=1)
        )
        mail.outbox.clear()
        return a, b, c

    def notices(self):
        return [m for m in mail.outbox if m.to == ["admin@example.org"]]

    def test_a_row_raising(self):
        start = timezone.now() + dt.timedelta(minutes=5)
        _a, b, c = self.rows(start)
        real = outbox._undeliverable

        def raising(row):
            if row.pk == b.pk:
                raise OperationalError("deadlock detected")
            return real(row)

        with (
            patch.object(outbox, "_undeliverable", raising),
            self.assertLogs("biwak.outbox.sending", "ERROR") as logs,
        ):
            self.assertEqual(
                outbox.retry(now=start), {outbox.GIVEN_UP: 1, outbox.SENT: 1}
            )
        self.assertIn("Sending mail", "\n".join(logs.output))
        (notice,) = self.notices()
        self.assertIn("'Lost'", notice.body)
        c.refresh_from_db()
        self.assertIsNotNone(c.sent_at)
        b.refresh_from_db()
        self.assertIsNone(b.sent_at)
        # B next time; the admins told once
        mail.outbox.clear()
        self.assertEqual(
            outbox.retry(now=start + dt.timedelta(minutes=1)), {outbox.SENT: 1}
        )
        self.assertEqual(self.notices(), [])

    def test_a_run_killed(self):
        """Simulated by SystemExit in B's send, after A was given up"""
        start = timezone.now() + dt.timedelta(minutes=5)
        a, _b, _c = self.rows(start)
        with failing(SystemExit()), self.assertRaises(SystemExit):
            outbox.retry(now=start)
        a.refresh_from_db()
        self.assertIsNotNone(a.given_up_at)
        self.assertEqual(self.notices(), [])
        with self.assertLogs("biwak.outbox.sending", "ERROR"):
            self.assertEqual(
                outbox.retry(now=start + dt.timedelta(minutes=1)), {outbox.SENT: 2}
            )
        (notice,) = self.notices()
        self.assertIn("'Lost'", notice.body)

    def test_the_notice_failing(self):
        """Kept for the next run"""
        start = timezone.now() + dt.timedelta(minutes=5)
        self.rows(start)
        with (
            patch.object(outbox.django_mail, "mail_admins", side_effect=OSError),
            self.assertLogs("biwak.outbox.sending", "ERROR"),
        ):
            outbox.retry(now=start)
        self.assertEqual(self.notices(), [])
        with self.assertLogs("biwak.outbox.sending", "ERROR"):
            outbox.retry(now=start + dt.timedelta(minutes=1))
        (notice,) = self.notices()
        self.assertIn("'Lost'", notice.body)


class AdminTest(TestCase):
    def test_list_and_detail(self):
        admin = person("Root", is_admin=True)
        self.client.force_login(admin)
        with self.captureOnCommitCallbacks(execute=True):
            sent = outbox.send(message(), Kind.NOTIFICATION)
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            waiting = outbox.send(message(to="bea@example.org"), Kind.DIGEST)
        url = "/admin/outbox/outgoingmail/"
        response = self.client.get(url, {"q": "bea@example.org"})
        self.assertContains(response, "bea@example.org")
        self.assertNotContains(response, "ada@example.org")
        for state in ("waiting", "sent", "given_up"):
            self.assertEqual(self.client.get(url, {"state": state}).status_code, 200)
        self.assertContains(
            self.client.get(f"{url}{sent.pk}/change/"), "Resend&#x27;s log has it"
        )
        self.assertContains(self.client.get(f"{url}{waiting.pk}/change/"), "Hello")
        self.assertEqual(self.client.get(f"{url}add/").status_code, 403)


@override_settings(BASE_URL="https://biwak.example.org")
class TwoAtOnceTest(TransactionTestCase):
    def test_a_mail_being_sent_is_skipped(self):
        """While one run sends a mail (holding its lock), another skips it
        at once instead of sending it too"""
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            row = outbox.send(message(), Kind.NOTIFICATION)
        row.refresh_from_db()
        sending, release = threading.Event(), threading.Event()
        sent = []

        def slow(backend, messages):
            sending.set()
            release.wait(10)
            sent.extend(messages)
            return len(messages)

        results = {}

        def run(name):
            try:
                results[name] = outbox.retry(now=row.next_attempt_at)
            finally:
                close_old_connections()
                connection.close()

        with patch.object(mail.mailers.default.__class__, "send_messages", slow):
            first = threading.Thread(target=run, args=["first"])
            first.start()
            self.assertTrue(sending.wait(10))
            second = threading.Thread(target=run, args=["second"])
            second.start()
            second.join(5)
            waited = second.is_alive()
            release.set()
            first.join()
            second.join()
        self.assertFalse(waited, "the second run waited for the first")
        self.assertEqual(results, {"first": {"sent": 1}, "second": {}})
        self.assertEqual(len(sent), 1)


class AboutAnItemTest(MailsBase):
    """Retries of a mail about an item to somebody who can't see it any
    more are given up (decided 2026-11-29 by the user, verification round
    4); mails not about an item stay as they are"""

    def test_given_up_once_hidden(self):
        subscribe(self.cleo, self.todo)
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        later = timezone.now() + dt.timedelta(minutes=11)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(later), 2)
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        mail.outbox.clear()
        self.assertEqual(
            outbox.retry(now=later + dt.timedelta(minutes=2)),
            {"dropped": 1, "sent": 1},
        )
        self.assertEqual([m.to for m in mail.outbox], [[self.bob.email]])
        dropped = OutgoingMail.objects.get(given_up_at__isnull=False)
        self.assertEqual(dropped.recipients, [self.cleo.email])
        self.assertEqual(
            dropped.last_error,
            "Not sent: the recipient can't see it any more. OSError: down",
        )

    def test_trashed(self):
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        later = timezone.now() + dt.timedelta(minutes=11)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(later), 1)
        self.act(lambda: ops.trash(self.todo, actor=self.ada))
        self.assertEqual(
            outbox.retry(now=later + dt.timedelta(minutes=2)), {"dropped": 1}
        )

    def test_a_mail_of_several_items_given_up_when_one_is_trashed(self):
        """Its notifications' items: not built again without it, given up
        quietly, the lantern keeps the rest (decided 2026-12-17 by the
        user, review of the notification code)"""
        other = ops.create_todo(
            todolist=self.shared, title="Pack the stove", creator=self.ada
        )
        subscribe(self.bob, other)
        self.bob.mail_delivery = MailDelivery.DIGEST
        self.bob.save()
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.act(lambda: ops.add_comment(other, author=self.ada, content="Two"))
        # The digest, the next morning
        later = timezone.localtime() + dt.timedelta(days=1)
        later = later.replace(hour=7, minute=5)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.assertEqual(self.send(later), 1)
        self.act(lambda: ops.trash(other, actor=self.ada))
        self.assertEqual(
            outbox.retry(now=later + dt.timedelta(minutes=2)), {"dropped": 1}
        )
        self.assertEqual(
            OutgoingMail.objects.get().last_error,
            "Not sent: the recipient can't see some of it any more. OSError: down",
        )

    def test_sent_as_built(self):
        """A comment edited since: the retry goes with the text it was
        built with (decided 2026-12-17 by the user, review of the
        notification code)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        later = timezone.now() + dt.timedelta(minutes=11)
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            self.send(later)
        comment = self.todo.comments.get()
        self.act(lambda: ops.edit_comment(comment, actor=self.ada, content="Uno"))
        mail.outbox.clear()
        self.assertEqual(outbox.retry(now=later + dt.timedelta(minutes=2)), {"sent": 1})
        (message,) = mail.outbox
        self.assertIn("One", message.body)

    def test_mails_not_about_an_item_go(self):
        with (
            failing(),
            self.assertLogs("biwak.outbox.sending", "WARNING"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            outbox.send(message(to=self.cleo.email), Kind.DIGEST)
        self.act(lambda: ops.set_visibility(self.shared, visible=False, actor=self.ada))
        self.assertEqual(
            outbox.retry(now=timezone.now() + dt.timedelta(minutes=2)), {"sent": 1}
        )

    def test_the_item_in_the_admin(self):
        """Shown, read only, linked to its page (found 2026-11-29,
        verification round 4)"""
        self.act(lambda: ops.add_comment(self.todo, author=self.ada, content="One"))
        self.send(timezone.now() + dt.timedelta(minutes=11))
        row = OutgoingMail.objects.filter(item=self.todo).first()
        self.client.force_login(person("Root", is_admin=True))
        response = self.client.get(f"/admin/outbox/outgoingmail/{row.pk}/change/")
        self.assertContains(
            response,
            f'<a href="{self.todo.get_absolute_url()}">{self.todo.title}</a>',
            html=True,
        )
        self.assertNotContains(response, 'name="item"')
