"""Mails to one person carry their person (``OutgoingMail.person``), whom a
retry checks and whose address now it goes to: invitations, "Reset
sign-in", security mails and refused replies too (found 2026-12-04, the
risks of verification round 15: their retry after the address changed
found nobody by it and skipped every check; decided 2026-12-04 by the
user)"""

import datetime as dt

from django.core import mail
from django.utils import timezone

from biwak.accounts import security_mails
from biwak.accounts.models import User
from biwak.accounts.test_two_factor import app
from biwak.forwarding.support import sample as forwarded
from biwak.inbound.models import InboundStatus
from biwak.inbound.support import ReplyTestCase
from biwak.inbound.support_mails import ReceiveMixin, sample
from biwak.organizations import activation
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind, OutgoingMail
from biwak.outbox.test_sending import failing
from biwak.projects import operations as project_ops
from biwak.test_utils import project


FAIL = {"spf": "fail", "dkim": "fail", "dmarc": "fail"}


class Base(ReceiveMixin, ReplyTestCase):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()

    def failed(self, run):
        """``run`` mails somebody (running what waits for the commit); the
        attempt after the commit fails"""
        with failing(), self.assertLogs("biwak.outbox.sending", "WARNING"):
            run()
        [row] = OutgoingMail.objects.all()
        return row

    def committed(self, function, *args, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            function(*args, **kwargs)

    def moved(self, user, *, active=True):
        user.email = "new.address@example.org"
        user.is_active = active
        user.save()

    def retry(self):
        return outbox.retry(now=self.now + dt.timedelta(minutes=2))

    def check(self, run, user):
        """Deactivated meanwhile, at another address: dropped; at another
        address: sent there"""
        address = user.email
        row = self.failed(run)
        self.assertEqual(row.person_id, user.pk)
        self.moved(user, active=False)
        self.assertEqual(self.retry(), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])
        row.refresh_from_db()
        self.assertTrue(row.last_error.startswith("Not sent: the recipient was"))
        OutgoingMail.objects.all().delete()
        user.email = address
        user.is_active = True
        user.save()
        self.failed(run)
        self.moved(user)
        self.assertEqual(self.retry(), {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [["new.address@example.org"]])

    def test_invitation(self):
        garden = project("Garden", members=[self.ada])
        row = self.failed(
            lambda: self.committed(
                project_ops.invite, garden, email="typo@exmaple.org", actor=self.ada
            )
        )
        invited = User.objects.get(email="typo@exmaple.org")
        self.assertEqual((row.kind, row.person_id), (Kind.INVITATION, invited.pk))
        self.moved(invited, active=False)
        self.assertEqual(self.retry(), {outbox.DROPPED: 1})
        self.assertEqual(mail.outbox, [])

    def test_invitation_to_the_corrected_address(self):
        garden = project("Garden", members=[self.ada])
        self.failed(
            lambda: self.committed(
                project_ops.invite, garden, email="typo@exmaple.org", actor=self.ada
            )
        )
        self.moved(User.objects.get(email="typo@exmaple.org"))
        self.assertEqual(self.retry(), {outbox.SENT: 1})
        self.assertEqual([m.to for m in mail.outbox], [["new.address@example.org"]])

    def test_sign_in_reset(self):
        def run():
            app(self.cleo)
            self.committed(activation.reset_sign_in, self.cleo, actor=self.ada)

        self.check(run, self.cleo)

    def test_security_mail(self):
        self.check(
            lambda: self.committed(security_mails.send, "totp_activated", self.bea),
            self.bea,
        )

    def test_refused_reply(self):
        self.check(
            lambda: self.receive(sample("forwarded_en.eml", self.token(), auth=FAIL)),
            self.ada,
        )

    def test_refused_forward(self):
        def run():
            message = self.receive(forwarded("gmail_en.eml", auth=FAIL))
            self.assertEqual(message.status, InboundStatus.UNAUTHENTICATED)

        self.check(run, self.ada)
