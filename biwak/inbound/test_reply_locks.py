"""A reply's attachments are stored before the project's lock is taken
(decided 2026-11-29 by the user, specs/access.md "One lock per
project"): the whole way, ``receive()``"""

from unittest import mock

from django.core import mail

from biwak.files import attachments
from biwak.files.models import Attachment
from biwak.inbound import receive as receive_module, tokens
from biwak.inbound.models import InboundStatus, ReplyToken
from biwak.inbound.support import ReplyTestCase
from biwak.inbound.support_mails import ReceiveMixin, sample
from biwak.items import operations as ops
from biwak.items.models import Comment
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


class ShownBeforeTheLockTest(ReceiveMixin, ReplyTestCase):
    """The "shown since" refusal decided again under the lock (found
    2026-11-29, verification round 11: a reply to an internal item
    shown to clients between the check and the lock was posted)"""

    def setUp(self):
        super().setUp()
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.bea
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Raise the rate", creator=self.bea
        )

    def test_shown_after_the_check(self):
        tokens.reply_to(self.ada, self.secret)
        token = ReplyToken.objects.latest("pk")
        self.assertTrue(token.internal)
        real = receive_module.lock_projects_of

        def meanwhile(*args):
            with locks.meanwhile():
                ops.set_visibility(self.internal, visible=True, actor=self.bea)
            return real(*args)

        with mock.patch.object(receive_module, "lock_projects_of", meanwhile):
            message = self.receive(sample("apple_mail_en.eml", token))
        self.assertEqual(message.status, InboundStatus.SHOWN)
        self.assertFalse(Comment.objects.filter(item=self.secret).exists())
        self.assertFalse(Attachment.objects.exists())
        [answer] = mail.outbox
        self.assertIn("Clients see this now: reply in the app.", answer.body)
