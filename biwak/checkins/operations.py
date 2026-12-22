"""Check-ins (specs/checkins.md): creating and changing questions, asking
them on schedule, summarizing, answering. There are no
reminders for missed check-ins (decided 2026-11-20).

Every change goes through here. ``ask_due()`` and ``summarize_due()`` are
what ``./manage.py send_mails`` runs every minute (see ``run()``): nothing
runs in threads or on requests.
"""

import datetime as dt
import logging

from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from django.utils.translation import gettext

from biwak import schedules
from biwak.accounts.models import User
from biwak.accounts.quiet import is_away, mails_held
from biwak.activity import mentions
from biwak.activity.models import Action, Subscription
from biwak.activity.notify import can_see, people_who_see, who_can_see
from biwak.activity.operations import (
    is_importing,
    read_by_acting,
    record,
    subscribe,
)
from biwak.checkins import mails, schedule
from biwak.checkins.models import (
    DEFAULT_MODE,
    Answer,
    HeldSummary,
    Mode,
    Occurrence,
    Question,
    QuestionMail,
)
from biwak.files import attachments
from biwak.items import editing, operations as items_ops, visibility
from biwak.items.models import Item, Kind, Status
from biwak.projects.locks import lock_projects, lock_projects_of
from biwak.projects.models import knows_people_of


logger = logging.getLogger(__name__)

# The morning after an occurrence the summary goes out at this time, in the
# installation's time zone (decided 2026-11-20)
SUMMARY_AT = dt.time(7, 0)

_UNCHANGED = object()


class NotAllowed(Exception):
    """The person can't answer this question; views and the API check
    first, and answer access lost since as their check does (403, 404 for
    what they can't see anymore), a reply by mail as ``no_access`` (found
    2026-11-29, verification round 7: a 500)"""


class RestoringShows(ValueError):
    """Answering again restores the answer from the trash, which shows
    clients what they didn't see when it was trashed: asks first, like the
    trash page (decided 2026-11-28, specs/access.md); ``item`` is the
    answer in the trash"""

    def __init__(self, item):
        self.item = item
        super().__init__(
            gettext(
                "Answering restores your answer from the trash and shows"
                " clients what they didn't see."
            )
        )


# Who -------------------------------------------------------------------------


def can_answer(user, item):
    """Anybody who can see the question, asked or not (decided 2026-11-21,
    specs/checkins.md): the people asked are who gets asked, reminded and
    has it "due"; clients only questions visible to them"""
    return user.is_active and can_see(user, item)


def _check_people(item, people, *, actor, kept=()):
    """Only people who can see the question are asked, and by clients
    (``actor``) only members, whom they may know (specs/access.md; externals
    know the project's people, decided 2026-11-21). ``kept``: people
    already in the list, who stay: when the question turns internal
    (clients aren't asked then, but aren't removed), when somebody who
    knows only members edits the list, and when they were deactivated or
    left (decided 2026-11-28: kept, not added; they aren't asked while
    they can't answer). The error names nobody: the IDs come from the
    API. While importing, inactive people too, as if they were active:
    clients and externals are imported inactive, and asked once activated
    (decided 2026-11-29 by the user, specs/import-basecamp.md)."""
    knows = knows_people_of(actor, item.project) or is_importing()
    sees = (
        people_who_see(item.project, item.is_client_visible, active=False)
        if is_importing() and item.status != Status.TRASHED
        else who_can_see(item)
    )
    candidates = sees.filter(pk__in=[u.pk for u in people])
    if not knows:
        candidates = candidates.filter(memberships__project=item.project)
    allowed = set(candidates) | set(kept)
    for user in people:
        if user.is_integration and user not in set(kept):
            # Nobody reads what it's asked (decided 2026-12-17 by the user,
            # issue #15)
            raise ValueError(
                gettext("%(name)s is an integration: it can't be asked.")
                % {"name": user}
            )
        if user not in allowed:
            raise ValueError(
                gettext("Only people who can see the check-in can be asked.")
            )


def _newer():
    """Occurrences of the same question with a later date, asked in Biwak:
    an imported one isn't due, and a newer one didn't hide Biwak's latest
    (found 2026-11-29, verification round 7)"""
    return Occurrence.objects.filter(
        question=OuterRef("question"), date__gt=OuterRef("date"), imported=False
    )


# Questions -------------------------------------------------------------------

# How far back a question's first date may be set (decided 2026-11-28 by the
# user, verification): a typo in the year would ask from long ago
STARTS_AT_MOST = relativedelta(years=1)
# The ``base`` of an answer form opened without an answer of the person's
# (decided 2026-11-29 by the user, verification round 6: answered by mail
# meanwhile, the form replaced it silently)
NO_ANSWER = "none"


def check_starts_on(starts_on, *, was=None, now=None):
    """``ValueError`` for a first date more than a year before ``now``'s
    day, or further ahead than the dates people enter may be
    (``items.operations.reasonable_range()``: 20 years, decided 2026-12-02
    by the user, verification round 13), when it's set or changed:
    existing questions keep theirs, and the importer brings Basecamp's"""
    if starts_on == was or is_importing():
        return
    today = timezone.localdate(now) if now else schedules.today()
    if starts_on < today - STARTS_AT_MOST:
        raise ValueError(gettext("The first date can be at most a year in the past."))
    if starts_on > items_ops.reasonable_range(today)[1]:
        raise items_ops.too_far()


@transaction.atomic
def create_question(
    *,
    project,
    title,
    creator,
    rule,
    starts_on,
    time_of_day,
    people=(),
    visible=False,
    now=None,
):
    """Asks the first time on or after ``starts_on`` at ``time_of_day``
    (later than ``now``); ``starts_on`` at most a year ago
    (``check_starts_on()``)"""
    rule = schedules.validate(rule)
    check_starts_on(starts_on, now=now)
    item = items_ops.create_item(
        project=project,
        kind=Kind.QUESTION,
        title=title,
        creator=creator,
        visible=visible,
        position=0,  # Questions are ordered by title
    )
    _check_people(item, people, actor=creator)
    question = Question.objects.create(
        item=item,
        rule=rule,
        starts_on=starts_on,
        time_of_day=time_of_day,
    )
    question.next_at = schedule.next_fire_of(question, after=now or timezone.now())
    question.save(update_fields=["next_at"])
    event = items_ops.created(item, creator)
    set_people(item, people, actor=creator, event=False)
    # Its title's mentions, as other items' titles (decided 2026-12-13 by
    # the user, verification round 28)
    mentions.update(item, mentions.titled(title, ""), actor=creator, event=event)
    # Its subscribers, who hear about the answers, are a list of their own;
    # at first the people asked and the creator (proposed 2026-11-21,
    # specs/checkins.md)
    for user in people:
        subscribe(user, item, added_by=creator)
    return item


@transaction.atomic
def copy_question(item, project, *, actor, now=None):
    """A copy of the question in ``project``, a new project from a template
    (specs/templates.md): its schedule as it is (paused or not, asked
    from the next date on) and the people asked, those who wouldn't see
    it there added as members, as for assignees (``people_plan()``).
    Created silently: no event; the creator and the people asked
    subscribed, as by ``create_question()``. Not its answers."""
    # Both projects' locks first (specs/access.md, "One lock per project")
    items_ops.lock_projects(item.project_id, project.pk)
    from biwak.projects import operations as project_ops

    source = item.question
    copy = items_ops.create_item(
        project=project,
        kind=Kind.QUESTION,
        title=item.title,
        creator=actor,
        visible=item.visible_to_clients,
        position=0,
    )
    visible = copy.visible_to_clients
    asked = source.people.all()
    added, _dropped = items_ops.people_plan(
        asked, User.objects.none(), project, visible
    )
    for user in added:
        project_ops.add_member(project, user, actor=actor)
    people = list(asked.filter(items_ops.staying(project, visible)))
    now = now or timezone.now()
    question = Question.objects.create(
        item=copy,
        rule=source.rule,
        starts_on=source.starts_on,
        time_of_day=source.time_of_day,
        paused_at=now if source.paused_at else None,
    )
    if question.paused_at is None:
        question.next_at = schedule.next_fire_of(question, after=now)
        question.save(update_fields=["next_at"])
    question.people.set(people)
    # Its title's mentions stored silently, as copies' (decided
    # 2026-12-13 by the user, verification round 28)
    mentions.copied(copy, mentions.titled(copy.title, ""), actor=actor)
    subscribe(actor, copy)
    # Deactivated people stay in the list, as on the template, but aren't
    # asked (``_recipients()``); subscribed as if they were active (decided
    # 2026-11-29 by the user, verification round 5), as when they get
    # sight back (``subscribe_asked()``)
    for user in people:
        subscribe(user, copy, added_by=actor, even_inactive=True)
    return copy


@transaction.atomic
def set_people(item, people, *, actor, event=True):
    """The complete set of people asked, from the next occurrence on. Only
    who gets asked: the subscribers, who hear about the answers, are a list
    of their own (decided 2026-11-21, specs/checkins.md). A change is an
    edit naming who was asked before and is now (``people_was`` and
    ``people``: the feed names who was added and removed), its own line,
    reading by acting (decided 2026-11-28 by the user, verification round
    3); not with ``event=False``, for a question just created, nor while
    importing. The question's item locked and read again first: moved to
    another project after the request read it, the people are checked
    against that one (found 2026-11-29, verification round 9)."""
    lock_projects_of(item)
    item = Item.objects.select_for_update().select_related("project").get(pk=item.pk)
    question = Question.objects.select_for_update().get(item=item)
    old = set(question.people.all())
    # Those the actor may not know stay: not shown, not dropped (found
    # 2026-11-28, verification round 2)
    people = list(
        dict.fromkeys([
            *people,
            *items_ops.unknown_to(actor, item.project, old),
        ])
    )
    _check_people(item, people, actor=actor, kept=old)
    new = set(people)
    question.people.set(new)
    # Not the importer's adding who answered in Basecamp: the question's
    # events keep Basecamp's times
    if event and new != old and not is_importing():
        record(
            actor=actor,
            action=Action.EDITED,
            project=item.project,
            item=item,
            fields=["people"],
            people_was=sorted(u.pk for u in old),
            people=sorted(u.pk for u in new),
        )
        read_by_acting(actor, item)
    return sorted(new - old, key=lambda u: u.pk)


@transaction.atomic
def update_question(
    item,
    *,
    actor,
    title=_UNCHANGED,
    rule=_UNCHANGED,
    starts_on=_UNCHANGED,
    time_of_day=_UNCHANGED,
    people=_UNCHANGED,
    now=None,
):
    """Changes what's given. A new
    schedule counts from now: today's time of day only if it's still ahead,
    and a date already asked isn't asked again. A new ``starts_on`` at most
    a year ago (``check_starts_on()``). ``Gone`` when ``actor`` doesn't see
    it under the lock, trashed meanwhile (found 2026-12-22, verification
    round 39)."""
    lock_projects_of(item)
    question = (
        Question.objects.select_for_update().select_related("item").get(item=item)
    )
    items_ops.refuse_unseen(item, actor)
    # As it is now, locked (moved meanwhile: set_people() checks there)
    item = question.item
    if starts_on is not _UNCHANGED:
        check_starts_on(starts_on, was=question.starts_on, now=now)
    changed = []
    title_was = item.title
    if title is not _UNCHANGED and title != item.title:
        item.title = title
        item.updated_at = timezone.now()
        item.save(update_fields=["title", "updated_at"])
        # Answers carry the question as their title (feed, search, events)
        Item.objects.filter(parent=item, kind=Kind.ANSWER).update(title=title)
        changed.append("title")
    if rule is not _UNCHANGED and rule != question.rule:
        # The stored one as it is: it may not be valid any more, and
        # saving something else keeps it (specs/rule-widget.md)
        rule = schedules.validate(rule)
    given = {
        "rule": rule,
        "starts_on": starts_on,
        "time_of_day": time_of_day,
    }
    schedule_changed = False
    for name, value in given.items():
        if value is not _UNCHANGED and getattr(question, name) != value:
            setattr(question, name, value)
            changed.append(name)
            schedule_changed = True
    if schedule_changed and question.paused_at is None:
        question.next_at = schedule.next_fire_of(question, after=now or timezone.now())
        changed.append("next_at")
    fields = [c for c in changed if c != "title"]
    if fields:
        question.save(update_fields=fields)
    if changed:
        event = record(
            actor=actor, action=Action.EDITED, project=item.project, item=item
        )
        if "title" in changed:
            _title_mentions(item, title_was, actor=actor, event=event)
        read_by_acting(actor, item)
    if people is not _UNCHANGED:
        set_people(item, people, actor=actor)
    return item


def _title_mentions(item, was, *, actor, event):
    """The renamed question's mentions, as other items' titles', and its
    answers' copied ones (``mentions.carried()``; decided 2026-12-13 by
    the user, verification round 28)"""
    mentions.update(
        item,
        mentions.titled(item.title, ""),
        actor=actor,
        event=event,
        previous=mentions.titled(was, ""),
    )
    answers = Item.objects.filter(parent=item, kind=Kind.ANSWER).select_related(
        "answer"
    )
    mentions.carried(item, [(answer, answer.answer.content) for answer in answers])


@transaction.atomic
def pause(item, *, actor, now=None):
    """A paused question isn't asked. ``Gone`` when ``actor`` doesn't see it
    under the lock, also when resuming (decided 2026-12-22 by the user,
    verification round 39)."""
    lock_projects_of(item)
    question = Question.objects.select_for_update().get(item=item)
    items_ops.refuse_unseen(item, actor)
    if question.paused_at is not None:
        return
    question.paused_at = now or timezone.now()
    question.next_at = None
    question.save(update_fields=["paused_at", "next_at"])
    # Tells nobody (``notify.SILENT``), the feed says it (decided 2026-12-13
    # by the user, verification round 28)
    record(actor=actor, action=Action.PAUSED, project=item.project, item=item)


@transaction.atomic
def resume(item, *, actor, now=None):
    """Asks again from the next date on; what was missed meanwhile isn't
    asked"""
    lock_projects_of(item)
    question = Question.objects.select_for_update().get(item=item)
    items_ops.refuse_unseen(item, actor)
    if question.paused_at is None:
        return
    now = now or timezone.now()
    # What was asked before the pause isn't due any more (decided
    # 2026-12-13 by the user, verification round 28), when it skipped a
    # date (round 29)
    if skipped(question, since=question.paused_at, now=now):
        question.resumed_at = now
    question.paused_at = None
    question.next_at = schedule.next_fire_of(question, after=now)
    question.save(update_fields=["paused_at", "resumed_at", "next_at"])
    record(actor=actor, action=Action.RESUMED, project=item.project, item=item)


def skipped(question, *, since, now):
    """Whether the question's schedule, as it is now, had a date between
    ``since`` and ``now`` which wasn't asked: a pause (or the trash, or
    its project's archive) which skipped none keeps the question asked
    before due (decided 2026-12-13 by the user, verification round 29). A
    schedule edited meanwhile counts as edited: a new time on the day
    asked skips nothing, a new day does. Only Biwak's own occurrences
    count as asked: one the importer brought from Basecamp for the date
    doesn't, as for ``due()`` (found 2026-12-14 in verification round
    30)."""
    first = schedule.next_fire_of(question, after=since)
    if first is None or first > now:
        return False
    latest = schedule.latest_due(question, first=first, now=now)
    return (
        latest is not None
        and not question.occurrences.filter(date=latest[0], imported=False).exists()
    )


def came_back(questions, *, since, now=None):
    """Questions back from the trash or out of their project's archive
    since ``since``: what was asked before isn't due when a date was
    skipped meanwhile, as after resuming (decided 2026-12-13 by the user,
    verification round 29)"""
    now = now or timezone.now()
    for question in questions:
        if skipped(question, since=since, now=now):
            question.resumed_at = now
            question.save(update_fields=["resumed_at"])


@transaction.atomic
def resume_all(project, *, actor, now=None):
    """Resumes the project's paused questions together, each one's next
    date computed as for a single ``resume()`` (the importer leaves them
    paused, decided 2026-11-21). Returns the questions' items resumed."""
    lock_projects(project)
    now = now or timezone.now()
    paused = Item.objects.filter(
        project=project,
        kind=Kind.QUESTION,
        trashed_at__isnull=True,
        question__paused_at__isnull=False,
    ).order_by("title", "pk")
    items = list(paused)
    for item in items:
        resume(item, actor=actor, now=now)
    return items


# Asking and summarizing ------------------------------------------------------


def _recipients(question, occurrence=None):
    """Active people asked who can see the question now (a client doesn't
    once it's internal), and, with an ``occurrence``, were asked then"""
    people = question.people.filter(pk__in=who_can_see(question.item).values("pk"))
    if occurrence is not None:
        people = people.filter(pk__in=occurrence.asked.values("pk"))
    return list(people.select_related("organization").order_by("pk"))


def asked_ids(question):
    """The IDs of the people asked who are asked when the question is:
    active and seeing it (``_recipients()``, whether the question is paused
    or trashed or not). The others stay among the people asked, marked
    (decided 2026-11-28, specs/checkins.md)."""
    item = question.item
    return set(
        question.people.filter(
            pk__in=people_who_see(item.project, item.is_client_visible).values("pk")
        ).values_list("pk", flat=True)
    )


def questions_seen(people, *, project=None):
    """``{person's ID: IDs of the questions (in ``project``, or everywhere)
    they're asked and see}``, before a change that may give them sight of
    some, for ``subscribe_asked()`` after it. Judged as if they were active,
    like ``forget_lost_access()``: deactivating and activating change
    nobody's sight (specs/checkins.md)."""
    from biwak.accounts.models import User

    seen = {}
    for user in User.objects.filter(pk__in={getattr(p, "pk", p) for p in people}):
        if not user.is_active:
            user.is_active = True
        # In the trash too: sight gained while it's there is sight once
        # it's restored (decided 2026-11-28, verification round 3)
        items = Item.objects.visible_to(user, with_trashed=True).filter(
            kind=Kind.QUESTION, question__people=user
        )
        if project is not None:
            items = items.filter(project=project)
        seen[user.pk] = set(items.values_list("pk", flat=True))
    return seen


def subscribe_asked(user, *, seen, project=None):
    """Subscribes the person to the questions they're asked and see now (in
    ``project``, or everywhere) but didn't before the change (``seen``,
    from ``questions_seen()``), automatically: an earlier unsubscribing
    stays. Losing access drops the subscription (``forget_lost_access()``);
    getting it back, re-added to the project or in another organization,
    brings it back (decided 2026-11-28 by the user, verification round 2),
    and only that: people added to "People asked" later aren't subscribed
    by a change that leaves their sight as it was (decided 2026-11-28 by
    the user, verification round 3). Inactive people too: their
    subscriptions are judged as if they were active, also when they get
    sight back (decided 2026-11-29 by the user, verification round 4)."""
    if is_importing():
        # The importer brings the source's subscriptions
        return
    before = seen.get(user.pk, set())
    now = questions_seen([user], project=project).get(user.pk, set())
    items = Item.objects.filter(pk__in=now - before).exclude(subscriptions__user=user)
    for item in items.order_by("pk"):
        subscribe(user, item, explicit=False, even_inactive=True)


def asked_sight(*, project, question=None, lock=False):
    """``questions_seen()`` of the people asked on the project's questions
    (or on ``question``), before a change that may give them sight of them
    again, for ``subscribe_regaining()`` after it (decided 2026-11-29 by
    the user, verification round 4: any change giving them sight again,
    e.g. the project made all-access again or the question visible
    again). With ``lock`` their rows are locked first (``FOR NO KEY
    UPDATE``, in id order, under the project's lock), for making the
    project all-access: an access change of theirs
    (``locks.lock_access()``, which locks them ``FOR UPDATE``) didn't
    find the project in its set while it wasn't committed; so it waits
    for this change, then finds the project in its set, or this waits for
    it and reads them as they are after it (found 2026-11-29 after
    verification round 10)."""
    asked = Question.objects.filter(item__project=project)
    if question is not None:
        asked = asked.filter(item=question)
    people = User.objects.filter(pk__in=asked.values("people")).order_by("pk")
    if lock:
        people = people.select_for_update(no_key=True)
    return questions_seen(list(people), project=project)


def subscribe_regaining(seen, *, project):
    """``subscribe_asked()`` for the people of ``asked_sight()``"""
    for user in User.objects.filter(pk__in=seen).order_by("pk"):
        subscribe_asked(user, seen=seen, project=project)


def _answered_ids(occurrence):
    """People who answered (an answer in the trash doesn't count)"""
    answered = Answer.objects.filter(occurrence=occurrence).not_trashed()
    return set(answered.values_list("author", flat=True))


def missing(occurrence):
    """Those asked who haven't answered, still asked and still
    allowed to see the question; nobody for an imported occurrence
    (decided 2026-11-29 by the user, verification round 6: Basecamp's
    last one listed who answered there and had the answer trashed)"""
    if occurrence.imported:
        return []
    done = _answered_ids(occurrence)
    return [u for u in _recipients(occurrence.question, occurrence) if u.pk not in done]


def ask_due(*, now=None):
    """Asks the questions due: one occurrence for the latest date due, mail
    to the people (after the commit), the next time computed. Questions
    which can't be asked (paused ones have no next time; trashed, archived
    or in archived projects) move on without asking. Returns the
    occurrences created."""
    now = now or timezone.now()
    due = list(
        Question.objects
        .filter(next_at__lte=now, paused_at__isnull=True)
        .order_by("next_at", "pk")
        .values_list("pk", flat=True)
    )
    created = []
    for pk in due:
        with transaction.atomic():
            # Its project's lock first, as every change; without waiting:
            # held by another run (or a change), the question is skipped,
            # the next run asks it (``skip_locked`` before the project lock)
            # (moved meanwhile: its new project's too, without waiting)
            if not items_ops.try_lock_project_of(pk, job="ask_due"):
                continue
            question = (
                Question.objects
                .select_for_update(skip_locked=True, of=("self",))
                .select_related("item__project")
                .filter(pk=pk, next_at__lte=now, paused_at__isnull=True)
                .first()
            )
            if question is None:
                continue
            # Decided on the question's item and project read again under
            # the lock: trashed or archived meanwhile, it isn't asked (found
            # 2026-11-29, verification round 8)
            question.item = Item.objects.select_related("project").get(
                pk=question.item_id
            )
            due = schedule.latest_due(question, first=question.next_at, now=now)
            # A stored rule which isn't valid any more gives no date: not
            # asked, and no next time (specs/checkins.md)
            if due is not None and question.is_askable:
                occurrence = _ask(question, due[0], now)
                if occurrence is not None:
                    created.append(occurrence)
            question.next_at = schedule.next_fire_of(question, after=now)
            question.save(update_fields=["next_at"])
    return created


def _ask(question, date, now):
    """The occurrence of the rule's ``date``, unless it was asked already
    (the schedule was edited on the day). One imported from Basecamp for
    the date becomes Biwak's: those Basecamp didn't ask are asked, mailed
    unless they answered it in Biwak, and it's summarized like the others (found 2026-11-29 in verification
    round 6: resumed on the day, nobody was asked)."""
    occurrence, was_created = Occurrence.objects.get_or_create(
        question=question, date=date, defaults={"asked_at": now}
    )
    asked = set()
    if not was_created:
        if not occurrence.imported:
            return None
        occurrence.imported = False
        occurrence.summarized_at = None
        # Asked by Biwak now: due although the question was resumed after
        # Basecamp asked (``due()``, decided 2026-12-13 by the user,
        # verification round 28)
        occurrence.asked_at = now
        occurrence.save(update_fields=["imported", "summarized_at", "asked_at"])
        asked = set(occurrence.asked.values_list("pk", flat=True))
        # Who answered it in Biwak meanwhile is asked without a mail
        # (found 2026-11-29, verification round 7: they were mailed;
        # decided 2026-11-29, verification round 8: asked, so trashing
        # the answer makes them missing)
        answered = _answered_ids(occurrence)
    else:
        answered = set()
    # People away aren't asked: no mail, not missing (specs/quiet-hours.md);
    # away on the occurrence's date, which after downtime or a gap before
    # midnight is a day before the run's
    people = [
        person
        for person in _recipients(question)
        if not is_away(person, date) and person.pk not in asked
    ]
    occurrence.asked.add(*people)
    mails.queue(
        mails.question_mail,
        occurrence,
        [person for person in people if person.pk not in answered],
    )
    return occurrence


def summary_due_at(occurrence):
    """07:00 on the day after the occurrence's date, in the installation's
    time zone; after downtime, the day after it was really asked (people
    can answer first)"""
    time_zone = schedule.time_zone()
    day = max(occurrence.date, schedule.local_date(occurrence.asked_at, time_zone))
    return schedule.fire_at(day + dt.timedelta(days=1), SUMMARY_AT, time_zone)


def summary_recipients(question, *, even_trashed=False):
    """Subscribers of the question who get summaries (the default mode) and
    see it, whatever their level: subscribing is the switch (decided
    2026-11-21, specs/checkins.md, "Decided"); ``even_trashed``: who would
    see it restored"""
    item = question.item
    people = list(
        User.objects
        .filter(pk__in=Subscription.objects.filter(item=item).values("user"))
        .filter(pk__in=who_can_see(item, even_trashed=even_trashed).values("pk"))
        .order_by("pk")
    )
    modes = dict(
        QuestionMail.objects.filter(question=question, user__in=people).values_list(
            "user", "mode"
        )
    )
    return [user for user in people if modes.get(user.pk, DEFAULT_MODE) == Mode.SUMMARY]


def waits_in_the_trash(occurrence):
    """Whether the occurrence's answers are all in the trash (the question
    is, or each answer): its summary waits until they're restored or
    purged (decided 2026-11-28 by the user, verification round 2)"""
    answers = Answer.objects.filter(occurrence=occurrence)
    return answers.exists() and not answers.not_trashed().exists()


def summarize_due(*, now=None):
    """One mail per person the morning after an occurrence with all its
    answers; none for an occurrence nobody answered. One whose answers
    are all in the trash (``waits_in_the_trash()``) waits. Returns the
    occurrences summarized."""
    now = now or timezone.now()
    answers = Answer.objects.filter(occurrence=OuterRef("pk"))
    pending = (
        Occurrence.objects
        .filter(summarized_at__isnull=True, asked_at__lte=now)
        # ``waits_in_the_trash()`` in SQL, not loaded every minute
        .exclude(Exists(answers) & ~Exists(answers.not_trashed()))
        .select_related("question__item__project")
    )
    done = []
    for occurrence in pending.order_by("pk"):
        if summary_due_at(occurrence) > now:
            continue
        with transaction.atomic():
            # Without waiting: a project somebody else holds is summarized
            # at the next run (decided 2026-11-29 by the user, verification
            # round 10, like ``ask_due()``)
            if not items_ops.try_lock_project_of(
                occurrence.question_id, job="summarize_due"
            ):
                continue
            locked = (
                Occurrence.objects
                .select_for_update(skip_locked=True, of=("self",))
                .filter(pk=occurrence.pk, summarized_at__isnull=True)
                .first()
            )
            if locked is None or waits_in_the_trash(locked):
                continue
            locked.summarized_at = now
            locked.save(update_fields=["summarized_at"])
            answers = answers_of(occurrence)
            if answers:
                people = summary_recipients(occurrence.question)
                # Waiting while their mails wait (specs/quiet-hours.md)
                held = [person for person in people if mails_held(person, now)]
                HeldSummary.objects.bulk_create(
                    [HeldSummary(occurrence=locked, user=person) for person in held],
                    ignore_conflicts=True,
                )
                people = [person for person in people if person not in held]
                if people:
                    mails.queue(mails.summary_mail, occurrence, people)
            done.append(occurrence)
    return done


def send_held_summaries(*, now=None):
    """The summaries which waited, to those who may get mail now and still
    would get it (``summarize_due()``'s checks again, decided 2026-11-28:
    in summary mode, subscribed, seeing the question, answers left), one
    mail per person and question with its occurrences one after the other
    (decided 2026-11-28 by the user, verification round 2); those whose
    answers are all in the trash, the question's too, keep waiting
    (``waits_in_the_trash()``). Under the question's project lock, taken
    without waiting (held: the next run, like ``summarize_due()``).
    Returns how many mails."""
    now = now or timezone.now()
    count = 0
    waiting = {}
    for held in HeldSummary.objects.select_related(
        "user", "occurrence__question__item"
    ).order_by("occurrence__date", "pk"):
        key = (held.user_id, held.occurrence.question_id)
        waiting.setdefault(key, []).append(held)
    for rows in waiting.values():
        user = rows[0].user
        if mails_held(user, now):
            continue
        with transaction.atomic():
            if not items_ops.try_lock_project_of(
                rows[0].occurrence.question_id, job="send_held_summaries"
            ):
                continue
            # Those no other run is sending
            mine = set(
                HeldSummary.objects
                .select_for_update(skip_locked=True)
                .filter(pk__in=[h.pk for h in rows])
                .values_list("pk", flat=True)
            )
            going = [
                h for h in rows if h.pk in mine and not waits_in_the_trash(h.occurrence)
            ]
            if not going:
                continue
            HeldSummary.objects.filter(pk__in=[h.pk for h in going]).delete()
            if user not in summary_recipients(going[0].occurrence.question):
                continue
            occurrences = [h.occurrence for h in going if answers_of(h.occurrence)]
            if not occurrences:
                continue
            mails.queue(mails.summary_mail, occurrences, [user])
        count += 1
    return count


def run(*, now=None):
    """What ``send_mails`` does about check-ins; returns the counts (the
    summaries which waited count as summarized)"""
    now = now or timezone.now()
    return {
        "asked": len(ask_due(now=now)),
        "summarized": len(summarize_due(now=now)) + send_held_summaries(now=now),
    }


# Answering -------------------------------------------------------------------


def answers_of(occurrence):
    """The occurrence's answers, newest first, without those in the trash"""
    return list(
        Answer.objects
        .filter(occurrence=occurrence)
        .not_trashed()
        .select_related("item__creator")
        .order_by("-item__created_at", "-pk")
    )


def latest_occurrence(item):
    """The question's latest ``Occurrence`` asked in Biwak, the default to
    answer and the one missing people (``schedule.latest_due()`` is the
    date the rule asks). Imported ones aren't (decided 2026-11-29 by the
    user, verification round 6): with only those, None, as if never asked."""
    return (
        Occurrence.objects
        .filter(question__item=item, imported=False)
        .order_by("-date", "-pk")
        .first()
    )


def _occurrence(item, occurrence):
    """The occurrence to answer: the latest by default"""
    if occurrence is None:
        occurrence = latest_occurrence(item)
        if occurrence is None:
            raise ValueError(gettext("The question hasn't been asked yet."))
    elif occurrence.question_id != item.pk:
        raise ValueError(gettext("The occurrence belongs to another question."))
    return occurrence


@transaction.atomic
def answer(
    item,
    *,
    user,
    content,
    occurrence=None,
    base=None,
    show_to_clients=False,
    answer=None,
):
    """The person's answer to the occurrence (default: the latest): creates
    it, or changes the active one they gave (the newest, when staff
    restored an older one next to it). ``answer`` (an answer's item or
    ID): changes that one of their active answers, its occurrence's
    (``ValueError`` for any other, and for another ``occurrence``; decided 2026-11-29 by the user,
    verification round 5: each of a person's active answers has its own
    "Edit"). One active answer per person and
    occurrence (decided 2026-11-29 by the user, verification round 4):
    staff's answer in the trash comes back by answering
    (``restorable_answer()``), ``RestoringShows`` unless ``show_to_clients``
    when that shows clients what they didn't see; clients answer anew, told
    nothing about the old one (restoring is staff only). ``NotAllowed``
    unless they see the question. The author is subscribed to their own
    answer (``create_item()``), so comments on it reach them; not to the
    question, whose subscribers stay the deliberate list (decided
    2026-11-21, specs/checkins.md). ``base``: as ``update_answer()``'s;
    ``NO_ANSWER`` (a form opened without an answer) raises ``StaleEdit``
    when the person has an active answer now. ``Gone`` when the question
    was trashed after the request read it: decided under its lock, before
    the occurrence's (found 2026-11-29, after verification round 6: the
    answer was active inside the trashed question). Under its locks it
    reads the person's answers again and checks access again
    (``NotAllowed``; verification round 8). Its project's lock first
    (``lock_projects_of()``), where the question is now."""
    lock_projects_of(item)
    if not can_answer(user, item):
        raise NotAllowed(f"{user} can't answer {item}")
    if answer is not None:
        existing = chosen_answer(item, user, answer)
        if existing is None:
            raise ValueError(
                gettext("That isn't one of your answers to this question.")
            )
        if occurrence is not None and occurrence.pk != existing.occurrence_id:
            # Both named, they disagree (decided 2026-11-29 by the user,
            # verification round 7: the occurrence was ignored)
            raise ValueError(gettext("The answer belongs to another occurrence."))
        occurrence = existing.occurrence
    occurrence = _occurrence(item, occurrence)
    _lock_question(item)
    # Read again under its lock: moved to another project meanwhile, the
    # answer is created there and access checked there (found 2026-11-29,
    # verification round 9: created in the old project, its clients saw it)
    item = Item.objects.select_related("project").get(pk=item.pk)
    # Serializes answers to one occurrence: one active answer per person
    # (the trash lives on the item, no constraint can say it)
    Occurrence.objects.select_for_update().get(pk=occurrence.pk)
    existing, trashed = _locked_answers(item, user, occurrence, answer)
    # Before the conflict, which says who changed the answer and when
    # (verification round 39, 2026-12-22)
    _check_access_locked(item, user)
    if base == NO_ANSWER:
        if existing is not None:
            raise editing.StaleEdit(*editing.last_change(existing.item))
        base = None
    if trashed is not None:
        if not show_to_clients and visibility.shown_by_restoring(trashed):
            raise RestoringShows(trashed)
        items_ops.restore(trashed, actor=user)
        existing = Answer.objects.select_related("item").get(item=trashed)
    if existing is None:
        answer_item = create_answer(item, user, content, occurrence)
        read_by_acting(user, item, answer_item)
        return answer_item
    answer_item = existing.item
    update_answer(existing, content, actor=user, base=base)
    read_by_acting(user, item, answer_item)
    return answer_item


def _lock_question(item):
    """The question's row locked (a trashing locks it too) and its status
    read again: ``Gone`` when it's in the trash now (the importer creates
    its answers with ``create_answer()``)"""
    status = (
        Item.objects
        .select_for_update()
        .filter(pk=item.pk)
        .values_list("status", flat=True)
        .get()
    )
    if status == Status.TRASHED:
        raise items_ops.Gone


def _locked_answers(item, user, occurrence, answer):
    """``(existing, trashed)``: the person's active ``Answer`` to change
    (``answer``: that one, else ``active_answer()``), or else their item
    in the trash that answering restores (``restorable_answer()``), with
    their rows locked and statuses read again. Trashing and restoring an
    answer don't take the question's or the occurrence's lock (found
    2026-11-29, verification round 8: the text was saved into an answer
    trashed meanwhile, restoring one restored meanwhile was a 500)."""
    trashed = None
    if answer is not None:
        existing = _locked_active(chosen_answer(item, user, answer))
        if existing is None:
            raise ValueError(
                gettext("That isn't one of your answers to this question.")
            )
    else:
        existing = _locked_active_answer(occurrence, user)
    if existing is None:
        trashed = restorable_answer(occurrence, user)
    if trashed is not None and _locked_status(trashed.pk) != Status.TRASHED:
        # Restored meanwhile: changed, as restoring by answering would
        existing = Answer.objects.select_related("item").get(item=trashed)
        trashed = None
    # Their detail rows before the project's (``update_answer()``)
    if existing is not None:
        list(Answer.objects.select_for_update().filter(pk=existing.pk))
    elif trashed is not None:
        list(Answer.objects.select_for_update().filter(item=trashed))
    return existing, trashed


def _locked_status(pk):
    """The item's status read again with its row locked"""
    return (
        Item.objects
        .select_for_update()
        .filter(pk=pk)
        .values_list("status", flat=True)
        .get()
    )


def _locked_active(found):
    """The ``Answer`` with its item's row locked, None if it's in the trash
    now"""
    if found is None or _locked_status(found.item_id) == Status.TRASHED:
        return None
    return found


def _locked_active_answer(occurrence, user):
    """``active_answer()`` with its item's row locked: one trashed after it
    was read gives way to the next active one, or none"""
    while (found := active_answer(occurrence, user)) is not None:
        if _locked_active(found) is not None:
            return found
    return None


def _check_access_locked(item, user):
    """``can_answer()`` again under the project's lock: the switch and
    removing a member take it (found 2026-11-29, verification round 8: a
    client's answer was created inside a question made internal
    meanwhile)"""
    if not can_answer(user, item):
        raise NotAllowed(f"{user} can't answer {item}")


def active_answer(occurrence, user):
    """The person's ``Answer`` to the occurrence not in the trash, the
    newest if staff restored an older one next to it"""
    return (
        Answer.objects
        .select_related("item")
        .filter(occurrence=occurrence, author=user)
        .not_trashed()
        .order_by("-item__created_at", "-pk")
        .first()
    )


def chosen_answer(item, user, answer):
    """The person's active ``Answer`` to the question ``item`` whose item
    is ``answer`` (an item or ID), or None"""
    pk = getattr(answer, "pk", answer)
    return (
        Answer.objects
        .select_related("item", "occurrence")
        .filter(item=pk, occurrence__question__item=item, author=user)
        .not_trashed()
        .first()
    )


def restorable_answer(occurrence, user):
    """The person's answer in the trash that answering the occurrence
    brings back: staff's newest, while they have none active. Clients
    answer anew (decided 2026-11-29 by the user, verification round 4:
    restoring is staff only, and a client was told about and shown
    internal comments)."""
    if user.is_client or active_answer(occurrence, user) is not None:
        return None
    return (
        Item.objects
        .filter(
            answer__occurrence=occurrence,
            answer__author=user,
            status=Status.TRASHED,
        )
        .order_by("-created_at", "-pk")
        .first()
    )


@transaction.atomic
def add_occurrence(item, *, date, asked_at, people=()):
    """A time the question was asked in the past (the importer), without
    asking anybody: no mails, and no summary later either (summarized
    already: Basecamp mailed it back then; decided 2026-11-22), never due
    (``due()``). Returns the
    occurrence, which exists already for the date when it was added
    before."""
    lock_projects_of(item)
    question = Question.objects.get(item=item)
    occurrence, was_created = Occurrence.objects.get_or_create(
        question=question,
        date=date,
        defaults={"asked_at": asked_at, "summarized_at": asked_at, "imported": True},
    )
    if was_created:
        occurrence.asked.set(people)
    return occurrence


def create_answer(question_item, user, content, occurrence):
    item = items_ops.create_item(
        project=question_item.project,
        parent=question_item,
        kind=Kind.ANSWER,
        title=question_item.title,
        creator=user,
        position=0,  # Answers are ordered by date
    )
    content = attachments.link(item, content, actor=user, before="")
    Answer.objects.create(
        item=item, content=content, occurrence=occurrence, author=user
    )
    event = items_ops.created(item, user)
    # The question's title silently, the answer's mentions as its own
    # (decided 2026-12-13 by the user, verification round 28)
    mentions.carried(question_item, [(item, "")])
    mentions.update(
        item,
        mentions.titled(item.title, content),
        actor=user,
        event=event,
        previous=mentions.titled(item.title, ""),
    )
    return item


@transaction.atomic
def update_answer(answer, content, *, actor, base=None):
    """``base``: see ``items.operations.update_todo()``. ``Gone`` when
    ``actor`` doesn't see it under the lock (it or its question trashed or
    hidden meanwhile; found 2026-12-22, verification round 39: a box ticked
    there was saved)."""
    lock_projects_of(answer.item_id)
    item = answer.item
    answer = Answer.objects.select_for_update().select_related("item").get(pk=answer.pk)
    items_ops.refuse_unseen(item, actor)
    editing.check_base(item, base, actor=actor)
    editing.stop(item, actor)
    if content == answer.content:
        return
    previous = answer.content
    answer.content = content = attachments.link(
        item, content, actor=actor, before=previous
    )
    answer.save(update_fields=["content"])
    items_ops.mark_unused(item, previous)
    item.updated_at = timezone.now()
    item.save(update_fields=["updated_at"])
    event = record(actor=actor, action=Action.EDITED, project=item.project, item=item)
    mentions.update(
        item,
        mentions.titled(item.title, content),
        actor=actor,
        event=event,
        previous=mentions.titled(item.title, previous),
    )
    mentions.uncarried(item, content)
    read_by_acting(actor, item)


@transaction.atomic
def set_mail_mode(item, *, user, mode):
    """How the person hears about answers; choosing a mail subscribes
    them: under the question's project lock, ``Gone`` when they don't see
    it anymore (decided 2026-11-29 by the user, verification round 10).
    From the summary to a mail each, the answers their summary would have
    carried go as their mails (``_tell_unsummarized()``)."""
    from biwak.activity.operations import locked_seen

    mode = Mode(mode)
    locked_seen(user, item)
    summary = user in summary_recipients(item.question)
    QuestionMail.objects.update_or_create(
        question=item.question, user=user, defaults={"mode": mode}
    )
    if mode != Mode.NONE:
        subscribe(user, item)
    if summary and mode == Mode.EACH:
        _tell_unsummarized(item.question, user)
    return mode


def _tell_unsummarized(question, user):
    """Answers given before switching from the summary to a mail each, of
    the occurrences not summarized yet or whose summary waits for the
    person (``HeldSummary``), go as their mails (decided 2026-12-07 by the
    user, verification round 19: the summary at 07:00 left them out, they
    weren't summary people any more; a failed summary waiting for its
    retry goes as built, decided 2026-12-17 by the user, review of the
    notification code): their ``created`` events notify
    the person again, after the commit, as ``notify()`` decides (seeing
    them, not their own). Answers in the trash too (``even_trashed``), as
    the held summary would have waited for them: restored, they reach the
    person as an answer trashed after its notification does (a risk of
    verification round 20, fixed 2026-12-08: they reached nobody)."""
    from biwak.activity.models import Event
    from biwak.activity.notify import notify

    held = HeldSummary.objects.filter(user=user, occurrence__question=question)
    occurrences = Occurrence.objects.filter(question=question).filter(
        Q(summarized_at__isnull=True) | Q(pk__in=held.values("occurrence"))
    )
    answers = Answer.objects.filter(occurrence__in=occurrences)
    events = list(
        Event.objects
        .filter(item__in=answers.values("item"), action=Action.CREATED)
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)
    )
    held.delete()
    for pk in events:
        transaction.on_commit(
            lambda pk=pk: notify(pk, only=[user.pk], even_trashed=True), robust=True
        )


def due(user, *, project=None):
    """The latest occurrences of questions the person was asked and
    hasn't answered, newest first: "due". Not imported ones (decided
    2026-11-29 by the user, verification round 6: Basecamp's last one,
    months old, was due after "Resume" with its answer trashed), nor those
    asked before the question was last resumed (decided 2026-12-13 by the
    user, verification round 28)."""
    visible = Item.objects.visible_to(user).filter(
        kind=Kind.QUESTION,
        status=Status.ACTIVE,
        project__archived_at__isnull=True,
        project__is_template=False,
    )
    if project is not None:
        visible = visible.filter(project=project)
    occurrences = (
        Occurrence.objects
        .filter(
            question__item__in=visible,
            question__paused_at__isnull=True,
            question__people=user,
            asked=user,
            imported=False,
        )
        .annotate(
            has_newer=Exists(_newer()),
            answered=Exists(
                Answer.objects.filter(
                    occurrence=OuterRef("pk"), author=user
                ).not_trashed()
            ),
        )
        .filter(has_newer=False, answered=False)
        .filter(
            Q(question__resumed_at__isnull=True)
            | Q(asked_at__gte=F("question__resumed_at"))
        )
        .select_related("question__item__project")
        .order_by("-asked_at", "-pk")
    )
    return list(occurrences)
