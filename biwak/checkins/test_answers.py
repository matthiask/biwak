import datetime as dt

from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from biwak.accounts.models import NotificationLevel
from biwak.activity import mentions
from biwak.activity.mails import send_mails
from biwak.activity.models import Action, Event, Notification, Subscription
from biwak.activity.operations import is_subscribed
from biwak.audit.models import LoggedAction
from biwak.checkins import operations as ops
from biwak.checkins.models import Answer, Mode, Occurrence, QuestionMail
from biwak.checkins.support import CheckinTestCase, at
from biwak.files import attachments
from biwak.items import operations as item_ops, visibility
from biwak.items.models import Comment, Item, Kind, Status
from biwak.projects import operations as project_ops
from biwak.test_utils import person


class AnswerTestCase(CheckinTestCase):
    def setUp(self):
        super().setUp()
        self.run_at("2027-03-22 09:00")
        self.first = Occurrence.objects.get()
        self.run_at("2027-03-29 09:00")
        self.second = Occurrence.objects.latest("date")
        self.sent()


class AnsweringTest(AnswerTestCase):
    def test_answering_the_latest_occurrence(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        self.assertEqual(item.kind, Kind.ANSWER)
        self.assertEqual(item.parent_id, self.item.pk)
        self.assertEqual(item.creator, self.ada)
        self.assertEqual(item.title, "How are you?")
        answer = item.answer
        self.assertEqual(
            (answer.occurrence, answer.author, answer.content),
            (self.second, self.ada, "Fine"),
        )
        self.assertEqual(ops.answers_of(self.second), [answer])
        self.assertEqual(ops.answers_of(self.first), [])

    def test_renaming_the_question_renames_its_answers(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        ops.update_question(self.item, actor=self.ada, title="How is it going?")
        item.refresh_from_db()
        self.assertEqual(item.title, "How is it going?")

    def test_answering_an_older_occurrence(self):
        item = ops.answer(
            self.item, user=self.ada, content="Last week", occurrence=self.first
        )
        self.assertEqual(item.answer.occurrence, self.first)
        self.assertEqual(ops.answers_of(self.second), [])

    def test_one_answer_per_person_and_occurrence(self):
        first = ops.answer(self.item, user=self.ada, content="Fine")
        again = ops.answer(self.item, user=self.ada, content="Better")
        self.assertEqual(first.pk, again.pk, "the answer is changed")
        self.assertEqual(Answer.objects.filter(author=self.ada).count(), 1)
        self.assertEqual(Item.objects.get(pk=first.pk).answer.content, "Better")
        # Another occurrence: another answer
        other = ops.answer(
            self.item, user=self.ada, content="Then", occurrence=self.first
        )
        self.assertNotEqual(other.pk, first.pk)

    def test_two_people_answer_the_same_occurrence(self):
        ops.answer(self.item, user=self.ada, content="One")
        ops.answer(self.item, user=self.bob, content="Two")
        self.assertEqual(
            [a.content for a in ops.answers_of(self.second)],
            ["Two", "One"],
            "newest first",
        )

    def test_editing_records_an_event_only_for_changes(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        count = Event.objects.count()
        ops.answer(self.item, user=self.ada, content="Fine")
        self.assertEqual(Event.objects.count(), count)
        ops.answer(self.item, user=self.ada, content="Better")
        self.assertEqual(
            Event.objects.filter(item=item, action=Action.EDITED).count(), 1
        )

    def test_events_and_subscriptions(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        event = Event.objects.get(item=item, action=Action.CREATED)
        self.assertEqual((event.actor, event.project), (self.ada, self.project))
        self.assertTrue(Subscription.objects.filter(item=item, user=self.ada).exists())

    def test_the_answer_inherits_the_questions_visibility(self):
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-04-05 09:00")
        answer = ops.answer(visible, user=self.cleo, content="Hello")
        self.assertTrue(answer.is_client_visible)
        internal = ops.answer(self.item, user=self.ada, content="Hello")
        self.assertFalse(internal.is_client_visible)
        self.assertEqual(visibility.check(), [])
        item_ops.set_visibility(
            Item.objects.get(pk=visible.pk), visible=False, actor=self.ada
        )
        self.assertFalse(Item.objects.get(pk=answer.pk).is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_not_asked_yet(self):
        item = self.question("New", people=[self.ada])
        with self.assertRaises(ValueError):
            ops.answer(item, user=self.ada, content="Too early")

    def test_the_occurrence_must_belong_to_the_question(self):
        other = self.question("Other", people=[self.ada])
        self.run_at("2027-04-05 09:00")
        elsewhere = Occurrence.objects.filter(question__item=other).get()
        with self.assertRaises(ValueError):
            ops.answer(self.item, user=self.ada, content="Wrong", occurrence=elsewhere)

    def test_anybody_who_sees_it_answers(self):
        """Asked or not (decided 2026-11-21); answering subscribes the
        author to their own answer, not to the question (whose subscribers
        are a deliberate list); a client can't answer an internal question"""
        dora = person("Dora")
        project_ops.add_member(self.project, dora, actor=self.ada)
        answer = ops.answer(self.item, user=dora, content="Hi")
        self.assertTrue(is_subscribed(dora, answer))
        self.assertFalse(is_subscribed(dora, self.item))
        self.assertFalse(self.item.question.people.filter(pk=dora.pk).exists())
        with self.assertRaises(ops.NotAllowed):
            ops.answer(self.item, user=self.cleo, content="Hi")
        self.assertEqual([a.author for a in Answer.objects.all()], [dora])

    def test_answering_in_an_archived_project(self):
        """Allowed, like comments: the occurrence was asked (decided
        2026-11-29 by the user, verification round 7); the page, the API
        (and the CLI through it) alike. Not due there."""
        from biwak.accounts.models import APIToken

        project_ops.archive_project(self.project, actor=self.ada)
        self.assertTrue(ops.can_answer(self.ada, self.item))
        ops.answer(self.item, user=self.ada, content="Fine")
        self.client.force_login(self.bob)
        url = f"/questions/{self.item.pk}/"
        self.assertContains(self.client.get(url), f"{url}answer/?occurrence=")
        response = self.client.post(f"{url}answer/", {"content": "Good"})
        self.assertEqual(response.status_code, 302)
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            f"/api/v1/checkins/{self.item.pk}/answer/",
            {"content": "Fine, really", "occurrence_id": self.first.pk},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            sorted(
                Answer.objects.values_list("author__email", "occurrence", "content")
            ),
            [
                (self.ada.email, self.first.pk, "Fine, really"),
                (self.ada.email, self.second.pk, "Fine"),
                (self.bob.email, self.second.pk, "Good"),
            ],
        )

    def test_the_api_strips_like_the_form(self):
        """The CLI's answer from standard input ends with a newline: the
        same text again is no change (verification round 12)"""
        from biwak.accounts.models import APIToken
        from biwak.activity.models import Action, Event

        _token, secret = APIToken.create_for(user=self.bob, title="T", access="write")

        def post(content):
            return self.client.post(
                f"/api/v1/checkins/{self.item.pk}/answer/",
                {"content": content},
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )

        self.assertEqual(post("Fine\n").status_code, 200)
        self.assertEqual(Answer.objects.get().content, "Fine")
        self.assertEqual(post("Fine\n").status_code, 200)
        self.assertFalse(Event.objects.filter(action=Action.EDITED).exists())

    def test_people_removed_still_answer_and_their_answers_stay(self):
        ops.answer(self.item, user=self.bob, content="Before")
        ops.set_people(self.item, [self.ada], actor=self.ada)
        ops.answer(self.item, user=self.bob, content="After")
        self.assertEqual([a.content for a in ops.answers_of(self.second)], ["After"])

    def test_clients_stay_in_the_list_of_an_internal_question(self):
        shared = self.question("Shared", visible=True, people=[self.cleo])
        item_ops.set_visibility(shared, visible=False, actor=self.ada)
        visible = Item.objects.get(pk=shared.pk)
        # Saving the list again works, adding a client doesn't
        ops.set_people(visible, [self.ada, self.cleo], actor=self.ada)
        ops.update_question(visible, actor=self.ada, people=[self.cleo])
        other = person("Dora", client=True)
        with self.assertRaises(ValueError):
            ops.set_people(visible, [self.cleo, other], actor=self.ada)
        ops.set_people(visible, [self.ada], actor=self.ada)
        with self.assertRaises(ValueError):  # removed: not coming back
            ops.set_people(visible, [self.cleo], actor=self.ada)

    def test_a_client_on_an_internal_question_isnt_allowed(self):
        visible = self.question("Shared", visible=True, people=[self.cleo])
        self.run_at("2027-04-05 09:00")
        item_ops.set_visibility(
            Item.objects.get(pk=visible.pk), visible=False, actor=self.ada
        )
        with self.assertRaises(ops.NotAllowed):
            ops.answer(visible, user=self.cleo, content="Still here")

    def test_a_trashed_answer_is_brought_back_by_answering_again(self):
        item = ops.answer(self.item, user=self.ada, content="Oops")
        item_ops.trash(item, actor=self.ada)
        self.assertEqual(ops.answers_of(self.second), [])
        again = ops.answer(self.item, user=self.ada, content="Better")
        self.assertEqual(again.pk, item.pk)
        self.assertEqual(Item.objects.get(pk=item.pk).status, Status.ACTIVE)
        self.assertEqual([a.content for a in ops.answers_of(self.second)], ["Better"])

    def test_attachments_are_linked_to_the_answer(self):
        attachment = attachments.upload(
            project=self.project,
            file=ContentFile(b"\x89PNG\r\n", name="photo.png"),
            uploaded_by=self.ada,
        )
        item = ops.answer(
            self.item, user=self.ada, content=f"![photo](attachment:{attachment.key})"
        )
        attachment.refresh_from_db()
        self.assertEqual(attachment.item_id, item.pk)

    def test_mentions_in_answers(self):
        item = ops.answer(
            self.item, user=self.ada, content=f"Ask {mentions.syntax(self.bob)}"
        )
        self.assertTrue(item.mentions.filter(user=self.bob).exists())

    def test_comments_on_answers(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        self.assertTrue(item.is_commentable)
        comment = item_ops.add_comment(item, author=self.bob, content="Glad to hear")
        self.assertEqual(Comment.objects.get(), comment)
        # The question itself has no comments
        with self.assertRaises(ValidationError):
            item_ops.add_comment(self.item, author=self.bob, content="No")

    def test_trashing_the_question_trashes_its_answers(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        item_ops.trash(Item.objects.get(pk=self.item.pk), actor=self.ada)
        self.assertEqual(Item.objects.get(pk=item.pk).status, Status.TRASHED)
        item_ops.restore(Item.objects.get(pk=self.item.pk), actor=self.ada)
        self.assertEqual(Item.objects.get(pk=item.pk).status, Status.ACTIVE)

    def test_the_mail_mode(self):
        self.assertEqual(
            ops.set_mail_mode(self.item, user=self.bob, mode="each"), Mode.EACH
        )
        self.assertEqual(QuestionMail.objects.get().mode, Mode.EACH)
        ops.set_mail_mode(self.item, user=self.bob, mode="none")
        self.assertEqual(QuestionMail.objects.count(), 1)
        with self.assertRaises(ValueError):
            ops.set_mail_mode(self.item, user=self.bob, mode="sometimes")

    def test_choosing_a_mail_subscribes(self):
        dora = person("Dora")
        project_ops.add_member(self.project, dora, actor=self.ada)
        ops.set_mail_mode(self.item, user=dora, mode=Mode.NONE)
        self.assertFalse(
            Subscription.objects.filter(user=dora, item=self.item).exists()
        )
        ops.set_mail_mode(self.item, user=dora, mode=Mode.SUMMARY)
        self.assertTrue(Subscription.objects.filter(user=dora, item=self.item).exists())


class DueTest(AnswerTestCase):
    def due(self, user, **kwargs):
        return [o.question.item_id for o in ops.due(user, **kwargs)]

    def test_the_latest_occurrence_not_answered(self):
        self.assertEqual(self.due(self.ada), [self.item.pk])
        self.assertEqual(self.due(self.ada, project=self.project), [self.item.pk])
        ops.answer(self.item, user=self.ada, content="Fine")
        self.assertEqual(self.due(self.ada), [])
        self.assertEqual(self.due(self.bob), [self.item.pk])

    def test_answering_an_older_occurrence_doesnt_change_what_is_due(self):
        ops.answer(self.item, user=self.ada, content="Then", occurrence=self.first)
        self.assertEqual(self.due(self.ada), [self.item.pk])

    def test_a_trashed_answer_is_due_again(self):
        item = ops.answer(self.item, user=self.ada, content="Oops")
        item_ops.trash(item, actor=self.ada)
        self.assertEqual(self.due(self.ada), [self.item.pk])

    def test_not_for_people_not_asked_then(self):
        dora = person("Dora")
        project_ops.add_member(self.project, dora, actor=self.ada)
        ops.set_people(self.item, [self.ada, self.bob, dora], actor=self.ada)
        self.assertEqual(self.due(dora), [], "from the next occurrence on")
        self.run_at("2027-04-05 09:00")
        self.assertEqual(self.due(dora), [self.item.pk])
        # Removed: not any more
        ops.set_people(self.item, [self.ada, self.bob], actor=self.ada)
        self.assertEqual(self.due(dora), [])

    def test_not_while_paused_trashed_or_in_archived_projects(self):
        ops.pause(self.item, actor=self.ada, now=at("2027-03-29 10:00"))
        self.assertEqual(self.due(self.ada), [])
        # What was asked before the pause isn't due after resuming, only
        # what's asked after it (decided 2026-12-13 by the user,
        # verification round 28), when the pause skipped a date (round 29)
        ops.resume(self.item, actor=self.ada, now=at("2027-04-05 10:00"))
        self.assertEqual(self.due(self.ada), [])
        self.run_at("2027-04-12 09:00")
        self.assertEqual(self.due(self.ada), [self.item.pk])
        item_ops.trash(Item.objects.get(pk=self.item.pk), actor=self.ada)
        self.assertEqual(self.due(self.ada), [])
        item_ops.restore(Item.objects.get(pk=self.item.pk), actor=self.ada)
        project_ops.archive_project(self.project, actor=self.ada)
        self.assertEqual(self.due(self.ada), [])

    def test_clients_only_what_they_see(self):
        visible = self.question("Shared", visible=True, people=[self.cleo])
        self.run_at("2027-04-05 09:00")
        self.assertEqual(self.due(self.cleo), [visible.pk])
        item_ops.set_visibility(
            Item.objects.get(pk=visible.pk), visible=False, actor=self.ada
        )
        self.assertEqual(self.due(self.cleo), [])

    def test_across_projects(self):
        from biwak.test_utils import project

        other = project("Other", members=[self.ada])
        item = ops.create_question(
            project=other, title="Elsewhere", creator=self.ada, people=[self.ada],
            now=at("2027-03-19 12:00"), rule="FREQ=DAILY",
            starts_on=dt.date(2027, 3, 1), time_of_day=dt.time(9),
        )  # fmt: skip
        self.run_at("2027-03-29 09:00")
        self.assertEqual(sorted(self.due(self.ada)), sorted([self.item.pk, item.pk]))
        self.assertEqual(self.due(self.ada, project=other), [item.pk])


class NotificationsTest(AnswerTestCase):
    """The mails of single answers are the normal notifications, only for
    those who chose "each" (or are mentioned)"""

    def notified(self, run):
        before = set(Notification.objects.values_list("pk", flat=True))
        with self.captureOnCommitCallbacks(execute=True):
            run()
        return {
            n.user
            for n in Notification.objects.exclude(pk__in=before).select_related("user")
        }

    def test_nobody_by_default(self):
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="Fine")
        )
        self.assertEqual(told, set())

    def test_those_who_chose_each(self):
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="Fine")
        )
        self.assertEqual(told, {self.bob})
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=at("2027-03-29 12:00"))
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.bob.email])
        self.assertEqual(message.subject, "[Website] How are you?")
        self.assertIn("Ada Example answered.", message.body)
        self.assertIn("Fine", message.body)

    def test_never_the_author(self):
        ops.set_mail_mode(self.item, user=self.ada, mode=Mode.EACH)
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="Fine")
        )
        self.assertEqual(told, set())

    def test_each_whatever_the_level(self):
        """Subscribed to the question means told, whatever the level
        (decided 2026-11-21, specs/checkins.md)"""
        for user, level in [
            (self.bob, NotificationLevel.CONCERNS_ME),
        ]:
            user.notification_level = level
            user.save()
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="One")
        )
        self.assertEqual(told, {self.bob})
        self.bob.notification_level = NotificationLevel.EVERYTHING
        self.bob.save()
        told = self.notified(
            lambda: ops.answer(
                self.item, user=self.ada, content="Two", occurrence=self.first
            )
        )
        self.assertEqual(told, {self.bob})

    def test_each_only_while_subscribed_to_the_question(self):
        """A stale "each" doesn't override unsubscribing; a mention still
        tells, on every level (decided 2026-11-21 and 2026-11-22)"""
        from biwak.activity.operations import unsubscribe

        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        unsubscribe(self.bob, self.item)
        mention = f"Ask {mentions.syntax(self.bob)}"
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content=mention)
        )
        self.assertEqual(told, {self.bob})
        unsubscribe(self.bob, self.item)
        self.bob.notification_level = NotificationLevel.CONCERNS_ME
        self.bob.save()
        told = self.notified(
            lambda: ops.answer(
                self.item, user=self.ada, content=mention, occurrence=self.first
            )
        )
        self.assertEqual(told, {self.bob})

    def test_answering_unasked_doesnt_subscribe_to_the_answers(self):
        """Dora answers without being asked: subscribed to her answer, not
        to everybody's (decided 2026-11-21)"""
        dora = person("Dora")
        project_ops.add_member(self.project, dora, actor=self.ada)
        QuestionMail.objects.create(
            question=self.item.question, user=dora, mode=Mode.EACH
        )
        mine = ops.answer(self.item, user=dora, content="Unasked")
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="Mine")
        )
        self.assertNotIn(dora, told)
        # Comments on her answer reach her
        told = self.notified(
            lambda: item_ops.add_comment(mine, author=self.bob, content="Nice")
        )
        self.assertIn(dora, told)

    def test_the_mode_none_and_summary_get_nothing(self):
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.NONE)
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="One")
        )
        self.assertEqual(told, set())

    def test_mentioned_people_are_told_whatever_their_mode(self):
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.NONE)
        told = self.notified(
            lambda: ops.answer(
                self.item, user=self.ada, content=f"Thanks {mentions.syntax(self.bob)}"
            )
        )
        self.assertEqual(told, {self.bob})

    def test_comments_on_an_answer_notify_its_author_and_commenters(self):
        item = ops.answer(self.item, user=self.ada, content="Fine")
        told = self.notified(
            lambda: item_ops.add_comment(item, author=self.bob, content="Glad")
        )
        self.assertEqual(told, {self.ada})
        told = self.notified(
            lambda: item_ops.add_comment(item, author=self.ada, content="Thanks")
        )
        self.assertEqual(told, {self.bob})

    def test_clients_each_on_visible_questions_only(self):
        visible = self.question("Shared", visible=True, people=[self.ada, self.cleo])
        self.run_at("2027-04-05 09:00")
        ops.set_mail_mode(visible, user=self.cleo, mode=Mode.EACH)
        # Not allowed to see: refused, and chosen while they still saw it
        # nothing tells them either
        with self.assertRaises(item_ops.Gone):
            ops.set_mail_mode(self.item, user=self.cleo, mode=Mode.EACH)
        QuestionMail.objects.create(
            question=self.item.question, user=self.cleo, mode=Mode.EACH
        )
        Subscription.objects.create(item=self.item, user=self.cleo)
        told = self.notified(lambda: ops.answer(visible, user=self.ada, content="One"))
        self.assertEqual(told, {self.cleo})
        told = self.notified(
            lambda: ops.answer(self.item, user=self.ada, content="Two")
        )
        self.assertNotIn(self.cleo, told)


class AuditTest(AnswerTestCase):
    def test_audit_log(self):
        LoggedAction.objects.all().delete()
        ops.update_question(
            self.item, actor=self.ada, title="Renamed", time_of_day=dt.time(10)
        )
        ops.answer(self.item, user=self.ada, content="Fine")
        ops.set_mail_mode(self.item, user=self.bob, mode=Mode.EACH)
        ops.set_people(self.item, [self.ada], actor=self.ada)
        self.run_at("2027-03-29 09:00")  # the occurrence isn't audited
        tables = set(LoggedAction.objects.values_list("table_name", flat=True))
        self.assertTrue(
            {
                "checkins_question",
                "checkins_question_people",
                "checkins_answer",
                "checkins_questionmail",
            }
            <= tables
        )
        self.assertNotIn("checkins_occurrence", tables)
        # The next fire time isn't logged
        self.assertFalse(
            LoggedAction.objects.filter(
                table_name="checkins_question", changed_fields__has_key="next_at"
            )
        )


class PastedTest(AnswerTestCase):
    """An image pasted from another item into an answer gets the answer's
    own attachment row (decided 2026-11-29 by the user, verification round
    5)"""

    def test_own_row(self):
        from biwak.files.models import Attachment
        from biwak.files.test_edited_out import night

        todolist = item_ops.create_list(
            project=self.project, title="Tasks", creator=self.ada
        )
        todo = item_ops.create_todo(todolist=todolist, title="Photo", creator=self.ada)
        photo = attachments.upload(
            project=self.project,
            file=ContentFile(b"image", name="photo.png"),
            uploaded_by=self.ada,
        )
        item_ops.update_todo(todo, actor=self.ada, notes=photo.markdown)
        item = ops.answer(self.item, user=self.bob, content=photo.markdown)
        own = Attachment.objects.get(item=item)
        self.assertEqual(item.answer.content, own.markdown)
        ops.answer(self.item, user=self.bob, content=f"Again {photo.markdown}")
        item.answer.refresh_from_db()
        # A row of its own again; the first one, edited out, goes once
        # unused for a day (decided 2026-12-02 and 2026-12-03 by the user,
        # verification of the risks and round 14)
        night()
        [again] = Attachment.objects.filter(item=item)
        self.assertNotEqual(again, own)
        self.assertIn(again.key, item.answer.content)
        self.assertNotIn(photo.key, item.answer.content)
