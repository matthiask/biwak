from django.core import mail

from biwak.activity.mails import send_mails, unsubscribe_url
from biwak.activity.models import Notification
from biwak.activity.operations import subscribe, unsubscribe
from biwak.checkins import operations as ops
from biwak.checkins.models import Mode
from biwak.checkins.support import at
from biwak.checkins.test_answers import AnswerTestCase


class UnsubscribingFromTheQuestionTest(AnswerTestCase):
    """Unsubscribing from a question stops the answer mails waiting for it
    (decided 2026-11-29 by the user, verification round 5)"""

    def answer(self):
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        with self.captureOnCommitCallbacks(execute=True):
            answer = ops.answer(self.item, user=self.ada, content="Fine")
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)
        return answer

    def mailed_to_bob(self):
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=at("2027-03-29 12:00"))
        return [m.subject for m in mail.outbox if m.to == [self.bob.email]]

    def test_a_waiting_answer_isnt_mailed(self):
        answer = self.answer()
        # The answer mail's link unsubscribes from the question
        self.assertEqual(
            unsubscribe_url(self.bob, answer), unsubscribe_url(self.bob, self.item)
        )
        unsubscribe(self.bob, self.item)
        self.assertEqual(self.mailed_to_bob(), [])
        # Still in the lantern
        self.assertTrue(
            Notification.objects.filter(user=self.bob, skipped=True).exists()
        )

    def test_subscribed_to_the_answer_itself(self):
        answer = self.answer()
        subscribe(self.bob, answer)
        unsubscribe(self.bob, self.item)
        self.assertEqual(len(self.mailed_to_bob()), 1)
