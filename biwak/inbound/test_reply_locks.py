"""A reply's attachments are stored before the project's lock is taken
(decided 2026-11-29 by the user, specs/access.md "One lock per
project"): the whole way, ``receive()``"""

from unittest import mock

from biwak.files import attachments
from biwak.files.models import Attachment
from biwak.inbound.models import InboundStatus
from biwak.inbound.support import ReplyTestCase
from biwak.inbound.support_mails import ReceiveMixin, sample
from biwak.projects import locks


class StoredBeforeTheLockTest(ReceiveMixin, ReplyTestCase):
    def test_a_reply_with_an_attachment(self):
        real = attachments.store
        held = []

        def store(fieldfile, name, file):
            held.append(self.project.pk in locks.taken())
            return real(fieldfile, name, file)

        with mock.patch.object(attachments, "store", store):
            message = self.receive(sample("apple_mail_en.eml", self.token()))
        self.assertEqual(message.status, InboundStatus.POSTED)
        self.assertEqual(held, [False])
        attachment = Attachment.objects.get()
        self.assertEqual(
            (attachment.item, attachment.project), (self.todo, self.project)
        )
