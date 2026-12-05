"""Mails of check-ins (specs/checkins.md): the question and the summary of
the answers. Put into the outbox in the transaction which asks or
summarizes (``queue()``), attempted after it commits
(specs/mail-sending.md); the mails of single answers are the normal
notifications (``biwak.activity``)."""

import logging

from django.db import transaction
from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from biwak.accounts.languages import language_for
from biwak.accounts.models import MailDelivery
from biwak.activity import mentions
from biwak.activity.mails import (
    OPEN,
    absolute,
    build_mail,
    host,
    plain_text,
    unsubscribe_headers,
    unsubscribe_url,
)
from biwak.activity.notify import who_can_see
from biwak.inbound.tokens import reply_to
from biwak.items.models import Item, Kind
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind


logger = logging.getLogger(__name__)


def queue(build, occurrence, people, *, tried_for=None):
    """Puts ``build(person, occurrence)`` into the outbox for each of the
    people, in the current transaction, if they're still active, see the
    question and want mails ("No mails" stops these too; like
    ``biwak.activity.mails._deliverable()``); the outbox attempts them
    after the commit. Every row is committed with what marks them asked
    or summarized, before any attempt (found 2026-12-05, verification
    round 18: made one at a time after the commit, each attempting at
    once, a run killed during a slow attempt left the rest unmailed for
    good). A mail which can't be built is logged and rolled back alone,
    the others go out. ``occurrence`` may be several of one question,
    oldest first (the summaries held while away, ``summary_mail()``).
    ``tried_for``: how long the mail it continues was tried
    (``outbox.sending.tried()``)."""
    occurrences = occurrence if isinstance(occurrence, list) else [occurrence]
    first = occurrences[0]
    # As it is now, not as it was loaded
    item = Item.objects.select_related("project").get(pk=first.question.item_id)
    # Not to addresses which bounced (specs/mail-sending.md), not to people
    # who want no mails (decided 2026-11-21: check-ins aren't special)
    users = (
        who_can_see(item)
        .filter(
            pk__in=[person.pk for person in people],
            mail_undeliverable_at__isnull=True,
        )
        .exclude(mail_delivery=MailDelivery.NONE)
    )
    # A summary's retry checks its answers and builds it again
    # (``outbox.sending._rebuild_from_source()``), a question's checks the
    # person is still due for it (``outbox.sending._not_due()``)
    if build is summary_mail:
        source = {"occurrences": [each.pk for each in occurrences]}
    elif build is question_mail:
        source = {"occurrence": first.pk}
    else:
        source = None
    for user in users.order_by("pk"):
        try:
            # A savepoint each: one failing doesn't take the others along
            with transaction.atomic():
                with (
                    translation.override(language_for(user)),
                    mentions.reading_as(user),
                ):
                    message = build(user, occurrence)
                outbox.send(
                    message,
                    MailKind.CHECKIN,
                    person=user,
                    item=item,
                    source=source,
                    tried_for=tried_for,
                )
        except Exception:
            logger.exception("Building a check-in mail failed")


def question_url(occurrence):
    """The answer form of the occurrence (the mail and the API's "due")"""
    item = occurrence.question.item
    return (
        absolute(reverse("question_answer", args=[item.pk]))
        + f"?occurrence={occurrence.pk}"
    )


def thread(user, occurrence):
    """One thread per person and occurrence: the question (its message ID)
    and the summary"""
    return (
        f"<question-{occurrence.question.item_id}-{occurrence.pk}-{user.pk}@{host()}>"
    )


def reply_headers(user, occurrence):
    """Replying answers the occurrence (``notifications.md``, stage 2): a
    reply token's address in ``Reply-To``, nothing while replying is off"""
    return reply_to(user, occurrence.question.item, occurrence=occurrence)


def _context(user, occurrence):
    question = occurrence.question
    item = question.item
    return {
        "user": user,
        "item": item,
        "title": mentions.title(item.title, item),
        "project": item.project,
        "question": question,
        "occurrence": occurrence,
        "schedule": question.schedule_description,
        "url": question_url(occurrence),
        "page_url": absolute(item.get_absolute_url()),
        "unsubscribe_url": unsubscribe_url(user, item),
        "settings_url": absolute(reverse("settings")),
    }


def _build(user, occurrence, *, subject, context, name, first=False):
    """``first``: the mail starting the occurrence's thread"""
    thread_id = thread(user, occurrence)
    headers = unsubscribe_headers(context["unsubscribe_url"])
    if first:
        # Only the question takes replies: a reply to the summary isn't
        # an answer
        headers |= {"Message-ID": thread_id} | reply_headers(user, occurrence)
    else:
        headers |= {"In-Reply-To": thread_id, "References": thread_id}
    return build_mail(
        user,
        subject=subject,
        template=f"checkins/mails/{name}",
        context=context,
        headers=headers,
    )


def question_mail(user, occurrence):
    """The question, with the link to the answer form; linking to the
    question at the top and with a button, like other mails about one item
    (``activity.mails.OPEN``, decided 2026-12-04 by the user, verification
    round 15)"""
    context = _context(user, occurrence) | {"open": OPEN[Kind.QUESTION]}
    subject = _("[%(project)s] %(title)s") % context
    return _build(
        user, occurrence, subject=subject, context=context, name="question", first=True
    )


def summary_mail(user, occurrence):
    """All answers of the occurrence in one mail; of several occurrences of
    one question (a list, oldest first: the summaries held while away,
    decided 2026-11-28) one after the other"""
    from biwak.checkins.operations import answers_of

    occurrences = occurrence if isinstance(occurrence, list) else [occurrence]
    _first, last = occurrences[0], occurrences[-1]
    context = _context(user, last)
    context["occurrences"] = [
        {
            "day": date_format(each.date, "DATE_FORMAT"),
            "answers": [
                {
                    "author": answer.author,
                    "content": answer.content,
                    "text": plain_text(answer.content, answer.item),
                    "item": answer.item,
                    "url": absolute(answer.item.get_absolute_url()),
                }
                for answer in reversed(answers_of(each))
            ],
        }
        for each in occurrences
    ]
    context["day"] = context["occurrences"][0]["day"]
    if len(occurrences) == 1:
        subject = _("[%(project)s] %(title)s: answers of %(day)s") % context
    else:
        subject = _("[%(project)s] %(title)s: answers from %(first)s to %(last)s") % (
            context
            | {"first": context["day"], "last": context["occurrences"][-1]["day"]}
        )
    message = _build(user, last, subject=subject, context=context, name="summary")
    if len(occurrences) > 1:
        # In the threads of all of them, answering the last
        message.extra_headers["References"] = " ".join(
            thread(user, each) for each in occurrences
        )
    return message
