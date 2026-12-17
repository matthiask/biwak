"""Stale to-dos: warned, then marked obsolete (specs/stale-todos.md)

An open to-do is stale when the latest of its last activity (its latest
event except reactions, a list merge's moves and incidental unassignments, or its creation), its due date and its start date
is more than its group's ``stale_after`` days ago. The daily run
(``fairy_tasks``) clears the warnings of to-dos touched since, marks those
warned ``WARNING`` days ago obsolete, and warns about at most
``WARNINGS_PER_PROJECT`` more per project, the oldest first. The staff
following a warned to-do (or, without any, ``recipients()``' fallback) get
one mail a day (``send_warnings()``, called by
``send_mails``)."""

import datetime as dt
import logging

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import (
    DateTimeField,
    Exists,
    F,
    Func,
    Max,
    OuterRef,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce, Greatest
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from biwak.accounts.languages import language_for
from biwak.accounts.models import MailDelivery, User
from biwak.accounts.quiet import in_working_time, is_away
from biwak.activity import mentions
from biwak.activity.models import Action, Event
from biwak.activity.operations import record
from biwak.api_conventions import absolute
from biwak.items.models import STALE_AFTER, Item, Kind, StaleWarning, Status, Todo
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind
from biwak.projects import locks


logger = logging.getLogger(__name__)

# Days between the warning and marking it obsolete (decided 2026-11-26)
WARNING = 14
# Warnings per project and day, the oldest first (decided 2026-11-26): the
# first run would warn about every old to-do at once
WARNINGS_PER_PROJECT = 20


def is_on():
    return settings.STALE_TODOS


def _activity():
    """The events which are activity: not reactions, not the ``moved``
    events of a list merge (decided 2026-12-02, verification round 12: a
    merge isn't activity, as moving the list to another project isn't),
    nor ``unassigned`` ones a change of the list or project or of the
    person's membership made (``incidental``, decided 2026-12-03 by the
    user, verification round 14; a merge's before were marked ``merged``,
    decided 2026-12-02, verification round 13)"""
    return (
        Event.objects
        .exclude(action=Action.REACTED)
        .exclude(
            action__in=[Action.MOVED, Action.UNASSIGNED],
            data__contains={"merged": True},
        )
        .exclude(action=Action.UNASSIGNED, data__contains={"incidental": True})
    )


def _last_activity():
    """The latest activity of the to-do (``_activity()``), as a subquery"""
    return Subquery(
        _activity()
        .filter(item=OuterRef("pk"))
        .values("item")
        .annotate(latest=Max("created_at"))
        .values("latest")[:1]
    )


class LocalMidnight(Func):
    """A date as the start of that day in the installation's time zone
    (``TIME_ZONE``), not at midnight UTC (found 2026-11-28, verification)"""

    template = "(%(expressions)s)"
    arg_joiner = "::timestamp AT TIME ZONE "
    output_field = DateTimeField()

    def __init__(self, field):
        super().__init__(F(field), Value(settings.TIME_ZONE))


class LocalDaysLater(Func):
    """A moment ``days`` later in the installation's time zone: local days,
    not 24 hours each (decided 2026-11-29 by the user, verification round
    4: across a clock change it was an hour off local midnight)"""

    template = (
        "((%(moment)s AT TIME ZONE %(zone)s)"
        " + %(days)s * interval '1 day') AT TIME ZONE %(zone)s"
    )
    output_field = DateTimeField()

    def __init__(self, moment, days):
        super().__init__(F(moment), F(days), Value(settings.TIME_ZONE))

    def as_sql(self, compiler, connection, **extra):
        moment, days, zone = (
            compiler.compile(expression) for expression in self.source_expressions
        )
        return (
            self.template % {"moment": moment[0], "days": days[0], "zone": zone[0]},
            [*moment[1], *zone[1], *days[1], *zone[1]],
        )


def open_todos():
    """Open to-dos which may get stale: not trashed, not in a template, not
    in an archived list or project, annotated with ``touched_at`` (the
    latest of the last activity, the due date and the start date) and
    ``stale_days``"""
    return (
        Item.objects
        .filter(
            kind=Kind.TODO,
            status=Status.ACTIVE,
            todo__completed_at__isnull=True,
            parent__status=Status.ACTIVE,
            project__archived_at__isnull=True,
            project__is_template=False,
        )
        .annotate(last_activity_at=Coalesce(_last_activity(), F("created_at")))
        .annotate(
            touched_at=Greatest(
                F("last_activity_at"),
                LocalMidnight("todo__due_on"),
                LocalMidnight("todo__starts_on"),
            ),
            stale_days=Coalesce("todo__group__stale_after", Value(STALE_AFTER)),
        )
    )


def stale_todos(now):
    """The open to-dos which are stale at ``now``, the oldest first"""
    return (
        open_todos()
        .annotate(stale_from=LocalDaysLater("touched_at", "stale_days"))
        .filter(stale_from__lt=now)
        .order_by("touched_at", "pk")
    )


def touched(item):
    """``(when, reason)`` for one to-do as ``open_todos()`` sees it:
    ``reason`` is "due", "starts" or "activity" (also its creation)"""
    todo = item.todo
    # Annotated by ``open_todos()``, else one query
    latest = (
        getattr(item, "last_activity_at", None)
        or (_activity().filter(item=item).aggregate(latest=Max("created_at"))["latest"])
    )
    activity = timezone.localdate(latest or item.created_at)
    candidates = [(activity, "activity")]
    if todo.due_on:
        candidates.append((todo.due_on, "due"))
    if todo.starts_on:
        candidates.append((todo.starts_on, "starts"))
    # The activity wins a tie: "Nothing since" says more than the date
    return max(candidates, key=lambda c: (c[0], c[1] == "activity"))


def banner_reason(item):
    """The banner's first sentence"""
    day, reason = touched(item)
    formatted = date_format(day, "DATE_FORMAT")
    if reason == "due":
        return _("It was due on %(day)s.") % {"day": formatted}
    return _("Nothing happened since %(day)s.") % {"day": formatted}


def reason_text(item):
    """ "Nothing since 3 May" or "Due 3 May" """
    day, reason = touched(item)
    formatted = date_format(day, "DATE_FORMAT")
    if reason == "due":
        return _("Due %(day)s") % {"day": formatted}
    return _("Nothing since %(day)s") % {"day": formatted}


def obsolete_on(todo):
    """The day a warned to-do will be marked obsolete"""
    return timezone.localdate(todo.stale_warned_at) + dt.timedelta(days=WARNING)


def is_warned(item):
    """Open, warned and still stale: the to-do's page shows the banner.
    The daily run clears the warning of one touched since; until then the
    banner's promise wouldn't be true (found 2026-11-28, verification
    round 2), and neither while ``STALE_TODOS`` is off."""
    todo = item.todo
    if todo.stale_warned_at is None or todo.is_completed or not is_on():
        return False
    return stale_todos(timezone.now()).filter(pk=item.pk).exists()


# The daily run --------------------------------------------------------------


def run(now=None):
    """Clears, marks and warns; unless ``STALE_TODOS``, only withdraws the
    warnings, so that turned on again they're warned again before
    anything is marked obsolete (decided 2026-11-28 by the user). Returns
    ``(cleared, marked, warned)``."""
    if not is_on():
        warned = Todo.objects.filter(stale_warned_at__isnull=False)
        return (
            _per_project(warned, lambda todos: todos.update(stale_warned_at=None)),
            0,
            0,
        )
    now = now or timezone.now()
    cleared = clear_warnings(now)
    marked = mark_warned(now)
    warned = warn(now)
    return (cleared, marked, warned)


def clear_warnings(now):
    """Warned to-dos which aren't stale any more (touched since, a due or
    start date moved, kept for a year now) or aren't open any more: no
    warning. Their unsent mails are dropped when sending."""
    stale = stale_todos(now).values("pk")
    cleared = Todo.objects.filter(stale_warned_at__isnull=False).exclude(item__in=stale)
    return _per_project(cleared, lambda todos: todos.update(stale_warned_at=None))


def _per_project(todos, change):
    """``change(todos)`` per project, in a transaction of its own under its
    project's lock, the to-dos read again under it; how many it changed
    (no lock over all projects: decided 2026-11-29 by the user,
    verification round 10)"""
    count = 0
    projects = set(todos.order_by().values_list("item__project", flat=True))
    for project in sorted(projects):
        with transaction.atomic():
            locks.lock_projects(project)
            count += change(todos.filter(item__project=project))
    return count


def mark_warned(now):
    """Marks the to-dos still stale obsolete on the day ``obsolete_on()``
    promised (the local date of the warning plus ``WARNING`` days), as
    Biwak (no actor): warned before the start of the local day ``WARNING
    - 1`` days ago, whatever the time of the run or a DST change."""
    from biwak.items.operations import MovedAway

    day = timezone.localdate(now) - dt.timedelta(days=WARNING - 1)
    before = timezone.make_aware(dt.datetime.combine(day, dt.time.min))
    count = 0
    for item in Item.objects.filter(
        pk__in=_to_mark(now, before).values("pk")
    ).select_related("project"):
        try:
            with transaction.atomic():
                count += _mark(item, now, before)
        except MovedAway:
            # Moved to another project meanwhile: the next run decides
            # there (decided 2026-11-29 by the user, verification round
            # 11: as ``ask_due()`` skips, no error)
            continue
        except Exception:
            logger.exception("Marking a stale to-do obsolete failed")
    return count


def _to_mark(now, before):
    return stale_todos(now).filter(todo__stale_warned_at__lt=before)


def _mark(item, now, before):
    """Marks the to-do obsolete if it's still to be marked, checked again
    under its lock (``_locked_todo()``, as editing, completing and moving
    lock it): touched since it was selected, it stays (found 2026-11-29,
    after verification round 6). Whether it was marked."""
    from biwak.items import operations as ops

    todo = ops._locked_todo(item)
    if not _to_mark(now, before).filter(pk=item.pk).exists():
        return False
    ops.mark_obsolete(item, actor=None, warned=warned(item, todo.stale_warned_at))
    Todo.objects.filter(item=item).update(stale_warned_at=None)
    return True


def warned(item, warned_at):
    """The IDs of the people warned about the to-do at ``warned_at`` (its
    ``StaleWarning`` rows of that warning, kept once mailed or dropped),
    but those who unsubscribed from it since: told when it's marked
    obsolete as its subscribers are, not subscribed (decided 2026-12-03
    by the user, verification round 14); nor list watchers who stopped
    watching it (``stopped_watching()``, decided by the building agent
    2026-12-07, like their mail). Who of them is active staff seeing it
    then, ``notify()`` decides."""
    from biwak.activity.models import Unsubscription

    people = set(
        StaleWarning.objects
        .filter(item=item, created_at=warned_at)
        .exclude(user__in=Unsubscription.objects.filter(item=item).values("user"))
        .values_list("user", flat=True)
    )
    return sorted(
        user.pk
        for user in User.objects.filter(pk__in=people)
        if not stopped_watching(user, [item], warned_at=warned_at)
    )


def warn(now):
    """Warns about stale to-dos not warned yet, at most
    ``WARNINGS_PER_PROJECT`` per project, the oldest first: sets
    ``stale_warned_at`` and writes a ``StaleWarning`` for each person to
    tell. Each project in a transaction of its own under its lock, its
    to-dos chosen under it (found 2026-11-29, verification round 10: chosen
    before ``lock_everything()``, which held every project while it
    computed the recipients; decided by the user: no lock over all
    projects)."""
    candidates = stale_todos(now).filter(todo__stale_warned_at__isnull=True)
    count = 0
    projects = set(candidates.order_by().values_list("project", flat=True))
    for project in sorted(projects):
        with transaction.atomic():
            locks.lock_projects(project)
            chosen = list(
                candidates.filter(project=project).select_related("project")[
                    :WARNINGS_PER_PROJECT
                ]
            )
            for item in chosen:
                Todo.objects.filter(item=item).update(stale_warned_at=now)
                people, watching = _recipients(item)
                StaleWarning.objects.bulk_create(
                    StaleWarning(
                        user=user,
                        item=item,
                        created_at=now,
                        watching=watching,
                        todolist_id=item.parent_id if watching else None,
                    )
                    for user in people
                )
            count += len(chosen)
    return count


def recipients(item):
    """Who is warned about the to-do: its subscribers who are staff (own or
    externals), active and see it; never clients (decided 2026-11-26).
    None of them: in this order, its list's watchers who are such staff
    (``notify.watchers()``), else the list's creator if they are, else the
    project's members who are (decided 2026-12-03 by the user,
    verification round 14: a to-do of only clients warned nobody). The
    fallback is warned only, not subscribed, and leaves out who
    unsubscribed from the to-do, the next in the order coming in their
    place (decided 2026-12-07 by the user, verification round 19)."""
    return _recipients(item)[0]


def _recipients(item):
    """``(recipients(), whether they're the list's watchers)``"""
    from biwak.activity.models import Unsubscription
    from biwak.activity.notify import watchers

    todolist = item.parent
    unsubscribed = set(
        Unsubscription.objects.filter(item=item).values_list("user", flat=True)
    )
    for people, watching in (
        (lambda: User.objects.filter(subscriptions__item=item), False),
        (lambda: watchers(todolist), True),
        (lambda: [todolist.creator] if todolist.creator_id else [], False),
        (lambda: User.objects.filter(memberships__project=item.project_id), False),
    ):
        found = _warnable(
            [user for user in people() if user.pk not in unsubscribed], item
        )
        if found:
            return found, watching
    return [], False


def _warnable(people, item):
    """``people`` who are active staff and see the to-do, by ID; not
    integrations (decided 2026-12-17 by the user, issue #15)"""
    return sorted(
        (
            user
            for user in people
            if user.is_active
            and not user.is_client
            and not user.is_integration
            and Item.objects.visible_to(user).filter(pk=item.pk).exists()
        ),
        key=lambda user: user.pk,
    )


def stopped_watching(user, items, *, warned_at=None):
    """The IDs of the to-dos among ``items`` the person was warned about as
    a watcher of the list (at the warning now or ``warned_at``,
    ``StaleWarning.watching``) who doesn't watch it any more nor is
    subscribed to the to-do: not
    named in the mail, not told when it's marked obsolete (decided
    2026-12-07 by the user, verification round 19). The list they were
    warned for counts (``StaleWarning.todolist``), not the one the to-do
    is in now: a merge moves it without being activity (a risk of
    verification round 20, decided 2026-12-08)."""
    from biwak.activity.models import Subscription
    from biwak.activity.notify import watchers

    stopped = set()
    for item in items:
        warning = (
            StaleWarning.objects
            .filter(
                user=user,
                item=item,
                created_at=warned_at or item.todo.stale_warned_at,
                watching=True,
            )
            .select_related("todolist")
            .first()
        )
        if (
            warning is not None
            and not Subscription.objects.filter(user=user, item=item).exists()
            and user not in watchers(warning.todolist or item.parent)
        ):
            stopped.add(item.pk)
    return stopped


def report(now=None, *, project=None):
    """What ``./manage.py stale_todos`` shows: per project the counts and
    the stale to-dos, the oldest first, each with its ``state``: "warned"
    (``obsolete_on``), "to_warn" (by the next run) or "later" (over the
    day's limit)"""
    now = now or timezone.now()
    todos = stale_todos(now).select_related("project", "parent", "todo__group")
    if project is not None:
        todos = todos.filter(project=project)
    projects = {}
    for item in todos:
        entry = projects.setdefault(
            item.project, {"stale": 0, "warned": 0, "to_warn": 0, "todos": []}
        )
        entry["stale"] += 1
        if item.todo.stale_warned_at is not None:
            entry["warned"] += 1
            state = "warned"
        elif entry["to_warn"] < WARNINGS_PER_PROJECT:
            entry["to_warn"] += 1
            state = "to_warn"
        else:
            state = "later"
        entry["todos"].append({"item": item, "state": state})
    return projects


# Keeping --------------------------------------------------------------------


@transaction.atomic
def keep(item, *, actor):
    """ "Keep open": an internal event telling nobody, which starts the
    clock again; the warning goes. Its project's lock first
    (``_locked_todo()``). Staff only, like the warning (decided 2026-12-04
    by the user)."""
    from biwak.items import operations as ops

    refuse_clients(actor)
    ops._locked_todo(item)
    Todo.objects.filter(item=item).update(stale_warned_at=None)
    record(
        actor=actor, action=Action.KEPT, project=item.project, item=item, internal=True
    )


@transaction.atomic
def keep_todos(items, *, actor):
    """``keep()`` for several to-dos (the API's ``todos/keep/``): all their
    projects' locks first (``lock_todo_lists()``, as
    ``ops.mark_obsolete_todos()``)"""
    from biwak.items import operations as ops

    refuse_clients(actor)
    items = list(items)
    ops.lock_todo_lists(items)
    for item in items:
        keep(item, actor=actor)


def refuse_clients(actor):
    """Keeping is staff's; the page and the API refuse clients before"""
    if actor.is_client:
        raise PermissionError(_("Only staff keep to-dos open."))


_SALT = "biwak.stale.keep"


def keep_token(user, item):
    return signing.dumps([user.pk, item.pk], salt=_SALT)


def read_keep_token(token):
    """``(person ID, item ID)``, or None for a token we didn't sign"""
    try:
        user_pk, item_pk = signing.loads(token, salt=_SALT)
    except signing.BadSignature, ValueError, TypeError:
        return None
    return user_pk, item_pk


def keep_url(user, item):
    return absolute(reverse("todo_keep_link", args=[keep_token(user, item)]))


# The mail -------------------------------------------------------------------


def _due(user, local):
    """From 07:00 (``DIGEST_AT``), with quiet hours in the working time"""
    from biwak.activity.mails import DIGEST_AT

    if user.quiet_hours:
        return in_working_time(user, local)
    return local.time() >= DIGEST_AT


def still_warned(user, pks, now):
    """The warned to-dos among ``pks`` the person still sees which are
    still stale at ``now`` (the run's rule): not commented on, kept,
    completed or archived since the run; none for clients (found
    2026-12-04, verification round 17: staff made a client after the run
    got the mail), nor unsubscribed from by them since the warning
    (decided 2026-12-05 by the user, verification round 18), nor whose
    list they were warned as watchers of and stopped watching
    (``stopped_watching()``, decided 2026-12-07 by the user, verification
    round 19).

    Clears the warnings of those among ``pks`` that aren't stale at
    ``now`` (``clear_unstale()``): a mail about them is dropped, so they
    are warned again when they're stale again."""
    from biwak.activity.models import Unsubscription

    clear_unstale(pks, now)
    if user.is_client:
        return []
    items = list(
        Item.objects
        .visible_to(user)
        .filter(
            pk__in=pks,
            todo__stale_warned_at__isnull=False,
        )
        .filter(pk__in=stale_todos(now).values("pk"))
        .exclude(
            Exists(
                Unsubscription.objects.filter(
                    user=user,
                    item=OuterRef("pk"),
                    created_at__gte=OuterRef("todo__stale_warned_at"),
                )
            )
        )
        .select_related("project", "parent", "todo")
        .order_by("project__name", "project_id", "parent__position", "position")
    )
    left_out = stopped_watching(user, items)
    return [item for item in items if item.pk not in left_out]


def clear_unstale(pks, now):
    """Clears the warnings of the to-dos among ``pks`` which aren't stale at
    ``now`` (commented on, completed, their list or project archived or
    trashed), as the daily run does (``clear_warnings()``), at once: their
    mail is dropped, so the next run warns again about those stale again
    by then (decided 2026-12-07 by the user, verification round 19: a
    to-do whose list was archived at mail time and unarchived before the
    next run was marked obsolete without its warning ever mailed). For
    every person warned about it, also who was mailed already: the
    warning is the to-do's. Rows dropped because of the person (no mails,
    away, made a client, unsubscribed, not seeing it) don't clear it."""
    return (
        Todo.objects
        .filter(item__in=pks, stale_warned_at__isnull=False)
        .exclude(item__in=stale_todos(now).values("pk"))
        .update(stale_warned_at=None)
    )


def warning_mail(user, items):
    """The mail about ``items``, by project and list"""
    from biwak.activity.mails import build_mail, unsubscribe_headers

    count = len(items)
    day = min(obsolete_on(item.todo) for item in items)
    sections = []
    for item in items:
        key = (item.project, item.parent)
        if not sections or sections[-1][0] != key:
            sections.append((key, []))
        sections[-1][1].append({
            "title": mentions.title(item.title, item),
            "url": absolute(item.get_absolute_url()),
            "reason": reason_text(item),
            "keep_url": keep_url(user, item),
        })
    heading = ngettext(
        "%(count)d to-do will be marked as obsolete on %(day)s",
        "%(count)d to-dos will be marked as obsolete on %(day)s",
        count,
    ) % {"count": count, "day": date_format(day, "DATE_FORMAT")}
    subject = ngettext(
        "[Biwak] %(count)d to-do will be marked as obsolete",
        "[Biwak] %(count)d to-dos will be marked as obsolete",
        count,
    ) % {"count": count}
    settings_url = absolute(reverse("settings"))
    context = {
        "user": user,
        "heading": heading,
        "sections": [
            {"project": project, "list": todolist, "todos": todos}
            for (project, todolist), todos in sections
        ],
        "settings_url": settings_url,
    }
    return build_mail(
        user,
        subject=subject,
        template="mails/stale",
        context=context,
        headers=unsubscribe_headers(settings_url, one_click=False),
    )


def _deliverable(user):
    """Active staff getting mails (``still_warned()`` also leaves clients
    out)"""
    return (
        user.is_active
        and not user.is_client
        and user.mail_undeliverable_at is None
        and user.mail_delivery != MailDelivery.NONE
    )


def send_warnings(now):
    """The warning mails due now, one per person; returns how many.
    Warnings of people who get no mail (no mails, inactive, bounced, away)
    or about to-dos not warned or not stale any more are dropped."""
    local = timezone.localtime(now)
    pending = {}
    for user_id, pk in StaleWarning.objects.filter(sent_at__isnull=True).values_list(
        "user", "pk"
    ):
        pending.setdefault(user_id, []).append(pk)
    count = 0
    for user in User.objects.filter(pk__in=pending):
        pks = pending[user.pk]
        if _deliverable(user) and not _due(user, local):
            continue
        try:
            with transaction.atomic():
                count += _send(user, pks, now, local)
        except Exception:
            logger.exception("Building the stale to-dos mail failed")
    return count


def _send(user, pks, now, local):
    """Marks the warnings sent and puts the mail into the outbox; another
    run marking them first wins. Only the rows it claimed: those another
    run holds stay theirs, unsent if that run fails (found 2026-11-29,
    verification)"""
    rows = dict(
        StaleWarning.objects
        .select_for_update(skip_locked=True)
        .filter(pk__in=pks, sent_at__isnull=True)
        .values_list("pk", "item")
    )
    StaleWarning.objects.filter(pk__in=list(rows)).update(sent_at=now)
    claimed = list(rows.values())
    if not claimed or not _deliverable(user) or is_away(user, local.date()):
        return 0
    with translation.override(language_for(user)), mentions.reading_as(user):
        items = still_warned(user, claimed, now)
        if not items:
            return 0
        message = warning_mail(user, items)
    _queue(user, message, items)
    return 1


def _queue(user, message, items, **kwargs):
    """Into the outbox; a retry checks the to-dos and builds it again
    (``outbox.sending._rebuild_from_source()``)"""
    outbox.send(
        message,
        MailKind.STALE,
        person=user,
        source={"todos": [item.pk for item in items]},
        **kwargs,
    )


def mail_again(user, items, *, now, held_until=None, tried_for=None):
    """The mail about ``items`` (``still_warned()``) built again for a
    retry (``outbox.sending._rebuild_stale()``), not sent before
    ``held_until``, given up after 24 hours of trying with ``tried_for``
    (how long the mail it continues was tried)"""
    with translation.override(language_for(user)), mentions.reading_as(user):
        message = warning_mail(user, items)
    _queue(
        user,
        message,
        items,
        now=now,
        held_until=held_until,
        tried_for=tried_for,
    )
