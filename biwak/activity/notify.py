"""Who gets told about an event (specs/notifications.md)

``record()`` calls ``notify()`` after the commit. It writes one
``Notification`` per person; ``./manage.py send_mails`` turns them into
mails, merged per item or as a daily digest.
"""

import datetime as dt
from functools import partial

from django.db import models, transaction
from django.db.models import Case, F, Q, When
from django.utils import timezone
from django.utils.text import get_text_list
from django.utils.translation import gettext, ngettext

from biwak.accounts.models import NotificationLevel, User, own_staff
from biwak.activity.models import (
    Action,
    Event,
    LevelOverride,
    Mention,
    Notification,
    Subscription,
    Unsubscription,
)
from biwak.activity.operations import subscribe
from biwak.items.models import Comment, Item, Kind, Status
from biwak.live import announce as live


# Events which tell nobody: pinning (specs/files.md), taking somebody off a
# to-do (specs/timeline.md: the timeline and the feed say it), archiving a
# list (specs/archiving.md), public links (specs/public-links.md), moving
# (to-dos, files, lists and messages to another project; decided
# 2026-11-22, specs/handover.md: the feed and the history say it), except
# moving a to-do into another group of its list (``column_move()``) and
# into another list (``moved_in()``)
SILENT = {
    Action.MOVED,
    # "Keep open" on a stale to-do (specs/stale-todos.md)
    Action.KEPT,
    Action.PINNED,
    Action.UNPINNED,
    Action.UNASSIGNED,
    Action.ARCHIVED,
    Action.UNARCHIVED,
    Action.SHARED_PUBLICLY,
    Action.STOPPED_SHARING,
    # Merging projects and lists (specs/merging-projects.md,
    # specs/merging-lists.md): the feeds say it
    Action.MERGED,
    # Pausing and resuming a check-in (decided 2026-12-13 by the user,
    # verification round 28: "Ada changed it."): the feed says it
    Action.PAUSED,
    Action.RESUMED,
    # Restoring from the trash, like trashing (decided 2026-12-17 by the
    # user, review of the notification code): the feed says it
    Action.RESTORED,
}

# Told in the lantern only, never mailed or pushed: reactions (decided
# 2026-12-03 by the user, verification round 14: they reached mails and
# digests, and a mail's retry the text of a comment deleted since)
LANTERN_ONLY = {Action.REACTED}


def column_move(event):
    """Whether the event moved a to-do into another group of its list (a
    board's column, ``move_todos()``): told, unlike other moves (decided
    2026-11-26, specs/notifications.md, "Watching a list")"""
    return event.action == Action.MOVED and "group" in event.data


def moved_in(event):
    """Whether the event moved a to-do into another list (from another
    project too, ``move_todos()``): its watchers are told, nobody else
    (decided 2026-11-28, specs/notifications.md, "Watching a list"). Not
    when its list was merged into another one (``merged``): the merge's
    event says it, nobody is told (specs/merging-lists.md)"""
    return (
        event.action == Action.MOVED
        and "to_id" in event.data
        and not event.data.get("merged")
    )


def watchers(todolist):
    """The active people watching the list: subscribed to it, their level
    for it "everything" (specs/notifications.md, "Watching a list"); who
    of them sees what's in it is the caller's to check"""
    people = list(User.objects.active().filter(subscriptions__item=todolist))
    levels = effective_levels(people, todolist)
    return [user for user in people if levels[user.pk] == NotificationLevel.EVERYTHING]


def people_asked_changed(event):
    """A change of a check-in's people asked (``checkins.operations
    .set_people()``), told only to who was added or removed"""
    return event.action == Action.EDITED and "people_was" in event.data


def can_see(user, item):
    """The one check (specs/access.md), now, not when the event happened"""
    return Item.objects.visible_to(user).filter(pk=item.pk).exists()


def people_who_see(project, visible, *, active=True):
    """The active people who see an item of ``project``, visible to clients
    or not, that isn't trashed (it may not exist yet):
    ``Item.objects.visible_to()`` in reverse, for everybody at once.
    ``test_notify.WhoCanSeeTest`` compares the two so they can't drift.
    ``active=False``: inactive people too, who would see it if they were
    active (mentions of people deactivated later, specs/people.md)."""
    members = models.Q(memberships__project=project)
    can_see = models.Q(is_client=False) & members
    if project.is_all_access:
        # Not externals: own staff (specs/access.md)
        can_see |= own_staff()
    if visible:
        can_see |= models.Q(is_client=True, memberships__project=project)
    people = User.objects.active() if active else User.objects.all()
    return people.filter(can_see).distinct()


def who_can_see(item, *, even_trashed=False):
    """The people who can see the item now: ``can_see()`` for everybody; a
    draft only its creator, as ``visible_to(drafts=True)``: nobody else is
    told of it (decided 2026-11-29 by the user, verification round 5).
    ``even_trashed``: who would see it restored (a check-in summary waiting
    for its question in the trash, found 2026-12-07, verification round
    19)."""
    if item.status == Status.TRASHED and not even_trashed:
        return User.objects.none()
    people = people_who_see(item.project, item.is_client_visible)
    if item.is_draft:
        people = people.filter(pk=item.creator_id)
    return people


def _paths(items):
    """``{item ID: [root ID, …, item ID]}``, one query for all"""
    if not items:
        return {}
    return {
        item.pk: item.tree_path
        for item in Item.objects
        .with_tree_fields()
        .tree_filter(project__in={item.project_id for item in items})
        .filter(pk__in=[item.pk for item in items])
    }


def _level(overrides, path, project_id, default):
    """The override of the item or the nearest container it's in (``path``,
    the root first), else the project's, else ``default``; ``overrides``
    are one person's, ``{("item" or "project", ID): level}``"""
    for pk in reversed(path):
        if ("item", pk) in overrides:
            return overrides["item", pk]
    return overrides.get(("project", project_id), default)


def _overrides(people, items, projects):
    """``{person ID: {("item" or "project", ID): level}}``, one query"""
    found = {}
    for user, item, project, level in LevelOverride.objects.filter(
        models.Q(item__in=items) | models.Q(project__in=projects),
        user__in=people,
    ).values_list("user", "item", "project", "level"):
        key = ("item", item) if item else ("project", project)
        found.setdefault(user, {})[key] = level
    return found


def effective_levels(people, item=None, *, project=None):
    """``{person ID: level}``: for each, the override of the item or the
    nearest container it's in, else the project's, else their level"""
    project_id = project.pk if project else item.project_id
    path = _paths([item])[item.pk] if item is not None else []
    overrides = _overrides([user.pk for user in people], path, [project_id])
    return {
        user.pk: _level(
            overrides.get(user.pk, {}), path, project_id, user.notification_level
        )
        for user in people
    }


def effective_level(user, item=None, *, project=None):
    """The same for one person"""
    return effective_levels([user], item, project=project)[user.pk]


def wanting(people, event):
    """Those of ``people`` (the candidates) who are told (specs/notifications.md,
    "Who gets told": subscribing is the switch): everybody subscribed to the
    item, whatever their level, and those this event assigns; the people newly
    mentioned; the subscribers of the container hear about what's new in it
    (``created``, to-dos added from text) on "everything". Reactions and sharing tell on every
    level, like a mention."""
    item = event.item
    if (
        event.action in {Action.REACTED, Action.SHARED}
        or moved_in(event)
        or people_asked_changed(event)
    ):
        # A move into a list: its watchers (``candidates()``); a change of
        # the people asked: who was added or removed
        return list(people)
    mentioned = set(event.data.get("mentioned", ()))
    if item.kind == Kind.ANSWER and event.action == Action.CREATED:
        # A check-in's answers: to the question's subscribers whatever their
        # level (decided 2026-11-21), a mail each only for those who chose
        # it (specs/checkins.md); the others get the summary the morning
        # after. "Each" counts only while subscribed to the question (a
        # stale choice doesn't override unsubscribing, decided 2026-11-21).
        # Mentioned: always.
        from biwak.checkins.models import DEFAULT_MODE, Mode, QuestionMail

        modes = dict(
            QuestionMail.objects.filter(
                question_id=item.parent_id, user__in=people
            ).values_list("user", "mode")
        )
        subscribed = set(
            Subscription.objects.filter(
                item_id=item.parent_id, user__in=people
            ).values_list("user", flat=True)
        )
        return [
            user
            for user in people
            if (
                user.pk in subscribed
                and Mode(modes.get(user.pk, DEFAULT_MODE)) == Mode.EACH
            )
            or user.pk in mentioned
        ]
    if event.action == Action.ADDED_TODOS:
        # To-dos added from text, one event on the list: its watchers, like
        # new to-dos one by one (decided 2026-11-28), not its subscribers on
        # "only what concerns me"
        levels = effective_levels(people, item)
        return [
            user
            for user in people
            if levels[user.pk] == NotificationLevel.EVERYTHING or user.pk in mentioned
        ]
    subscribed = set(
        Subscription.objects.filter(item=item, user__in=people).values_list(
            "user", flat=True
        )
    )
    if event.action == Action.ASSIGNED:
        subscribed |= set(event.data.get("assignees", ()))
    # Warned about a stale to-do: told of its marking as obsolete like its
    # subscribers (specs/stale-todos.md)
    subscribed |= set(event.data.get("warned", ()))
    levels = effective_levels(people, item)
    # Subscribed to the item or mentioned; on "everything" subscribed to the
    # container: something new in it
    return [
        user
        for user in people
        if user.pk in subscribed
        or user.pk in mentioned
        or levels[user.pk] == NotificationLevel.EVERYTHING
    ]


def reacted_author(event):
    """The ID of the author of the thing reacted to: of the comment, the
    person who completed the to-do (a reaction to the completing), or the
    item's creator"""
    if comment := event.data.get("comment"):
        return (
            Comment.objects.filter(pk=comment).values_list("author", flat=True).first()
        )
    if completed := event.data.get("event"):
        return (
            Event.objects.filter(pk=completed).values_list("actor", flat=True).first()
        )
    return event.item.creator_id


def candidates(event):
    """Subscribers of the item (for new items also of its container) and the
    people this event assigned or mentioned, or who were warned about the
    stale to-do it marks obsolete"""
    item = event.item
    if event.action == Action.REACTED:
        # Nobody else, never the subscribers (specs/reactions.md)
        author = reacted_author(event)
        if author is None or author == event.actor_id:
            return User.objects.none()
        return User.objects.active().filter(pk=author)
    if people_asked_changed(event):
        # Only who was added or removed, never the question's subscribers
        # (decided 2026-11-29 by the user, verification round 4); merged,
        # from the first people to the last
        ids = set(event.data["people_was"]) ^ set(event.data.get("people", ()))
        ids.discard(event.actor_id)
        return User.objects.active().filter(pk__in=ids)
    if event.action == Action.SHARED:
        # Only those it was shared with, never the other subscribers
        ids = set(event.data.get("people", ()))
        ids.discard(event.actor_id)
        return User.objects.active().filter(pk__in=ids)
    if moved_in(event):
        # The watchers of the list it came into, unless they unsubscribed
        # from the to-do; nobody else
        todolist = Item.objects.filter(pk=event.data["to_id"]).first()
        if todolist is None:
            return User.objects.none()
        ids = {user.pk for user in watchers(todolist)} - set(
            Unsubscription.objects.filter(item=item).values_list("user", flat=True)
        )
        ids.discard(event.actor_id)
        return User.objects.active().filter(pk__in=ids)
    items = [item.pk]
    # A doc written from a draft is quiet (specs/files.md, "Docs"):
    # its creator tells people at "Done"
    if (
        event.action == Action.CREATED
        and item.parent_id
        and not event.data.get("quiet")
    ):
        items.append(item.parent_id)
    ids = set(
        Subscription.objects.filter(item__in=items).values_list("user", flat=True)
    )
    if column_move(event):
        # Its list's watchers, also of to-dos older than their watching,
        # unless they unsubscribed from the to-do (decided 2026-11-28)
        ids |= {user.pk for user in watchers(item.parent)} - set(
            Unsubscription.objects.filter(item=item).values_list("user", flat=True)
        )
    ids |= set(event.data.get("mentioned", ()))
    ids |= set(event.data.get("warned", ()))
    # Mentioned and removed again before the mail: not told by this event
    # (``forget_mentions()``), unless mentioned again since. To-dos added
    # from text: still told as watchers of the list it's on now, carried
    # by a merge to one they watch (found 2026-12-10, verification round
    # 24: a watcher of the target was never told)
    unmentioned = set(event.data.get("unmentioned", ())) - set(
        event.data.get("mentioned", ())
    )
    if event.action == Action.ADDED_TODOS:
        unmentioned -= {user.pk for user in watchers(item)}
    ids -= unmentioned
    if event.action == Action.ASSIGNED:
        ids |= set(event.data.get("assignees", ()))
        # Taken off again within the creation's minute: told only of a
        # mention (``forget_taken_off()``)
        ids -= set(event.data.get("taken_off", ())) - set(
            event.data.get("mentioned", ())
        )
    else:
        # Assigned and mentioned by the same change: the assignment tells
        # them (``items.operations.assign()``)
        # (unless mentioned again since: a merged edit)
        ids -= set(event.data.get("assigned", ())) - set(
            event.data.get("mentioned", ())
        )
    # Taken off within the creation's minute by this change, or replaced
    # by this assignment: not told of it unless mentioned (``keep_out()``)
    ids -= set(event.data.get("replaced", ())) - set(event.data.get("mentioned", ()))
    ids.discard(event.actor_id)
    return User.objects.active().filter(pk__in=ids)


def notify(event_pk, *, only=None, even_trashed=False):
    """Writes the notifications of an event; returns the people told.
    Never the actor, inactive people, people who can't see the item now or
    clients when the event is internal.
    A merged edit (``record()``) notifies again: unsent notifications move
    forward (also those marked sent without a mail), mailed ones only get a
    new one for people mentioned since. ``only``: these people (IDs) and
    nobody else, those an edited comment newly mentions
    (``items.operations.edit_comment()``, decided 2026-12-02).
    ``even_trashed``: also about an item in the trash, to those who would
    see it restored (``who_can_see()``; the mail waits or is skipped as
    for one trashed after its notification). The same number of queries
    for any number of people."""
    event = Event.objects.select_related("item", "project").filter(pk=event_pk).first()
    if event is None or event.item is None:
        return []
    if event.action in SILENT and not (column_move(event) or moved_in(event)):
        return []
    if event.project.is_template:
        # Nothing that happens inside a template tells anybody
        # (specs/templates.md)
        return []
    if people_asked_changed(event):
        # Added and removed again in one session (a merged change): what
        # waited for them goes, it no longer concerns them (found
        # 2026-11-29, verification round 4: it was never sent), also when
        # marked sent without a mail (``skipped``: unread in the lantern
        # otherwise; found 2026-12-02, verification round 13)
        Notification.objects.filter(
            Q(sent_at=None) | Q(skipped=True), event=event
        ).exclude(user__in=candidates(event)).delete()
    seeing = who_can_see(event.item, even_trashed=even_trashed)
    if not event.is_client_visible:
        # The event happened while the item was internal: clients never
        # hear of it, whatever the item's visibility is now (specs/access.md)
        seeing = seeing.filter(is_client=False)
    # Integrations are never told (decided 2026-12-17 by the user, issue #15)
    people = (
        candidates(event)
        .filter(pk__in=seeing.values("pk"))
        .exclude(is_integration=True)
    )
    if only is not None:
        people = people.filter(pk__in=only)
    people = list(people)
    if not people:
        return []
    return _tell(wanting(people, event), event)


def event_mentions(event):
    """The mentions an event tells of: its comment's for ``commented``
    (``data["comment"]``, its ID), those of the to-dos added from text
    for ``added_todos`` (``data["mentioning"]``) not trashed, wherever
    they are now (``forget_left()``; who sees them there,
    ``still_mentioned()``), the item's own texts' for the others"""
    if event.action == Action.ADDED_TODOS:
        return Mention.objects.filter(
            item__in=event.data.get("mentioning", ()), comment=None
        ).exclude(item__status=Status.TRASHED)
    comment = event.data.get("comment") if event.action == Action.COMMENTED else None
    return Mention.objects.filter(item=event.item_id, comment=comment)


def still_mentioned(event, users, *, besides=None):
    """The IDs of ``users`` the event's mentions (``event_mentions()``)
    still tell of, but those of ``besides`` (an item): for ``added_todos``
    only by a to-do of the adding the person sees now, wherever it is
    (mentions follow the to-do, decided 2026-12-08 by the user,
    verification round 21)"""
    found = event_mentions(event).filter(user__in=users)
    if besides is not None:
        found = found.exclude(item=besides)
    if event.action != Action.ADDED_TODOS:
        return set(found.values_list("user", flat=True))
    items = {}
    for user_id, item_id in found.values_list("user", "item"):
        items.setdefault(user_id, set()).add(item_id)
    return {
        user.pk
        for user in User.objects.filter(pk__in=items)
        if Item.objects.visible_to(user).filter(pk__in=items[user.pk]).exists()
    }


def answers_not_wanted(user, notifications):
    """The IDs of the person's notifications of new check-in answers they
    don't get a mail each for any more: switched the question to the
    summary or to none since; not those mentioning them (decided
    2026-12-05 by the user, verification round 18, like summaries'
    retries). Unsubscribing is ``operations._skip_waiting()``'s: those
    subscribed to the answer itself still get it (decided 2026-11-29).
    Nor those of late answers, given after their occurrence was
    summarized, unless its summary waits for the person (``HeldSummary``):
    no summary carries them (decided 2026-12-07 by the user, verification
    round 19)."""
    from biwak.checkins.models import (
        DEFAULT_MODE,
        Answer,
        HeldSummary,
        Mode,
        QuestionMail,
    )

    created = [
        n
        for n in notifications
        if n.event.action == Action.CREATED
        and user.pk not in n.event.data.get("mentioned", ())
    ]
    # Answer ID: its question's
    answers = dict(
        Item.objects.filter(
            pk__in={n.event.item_id for n in created}, kind=Kind.ANSWER
        ).values_list("pk", "parent_id")
    )
    if not answers:
        return set()
    questions = set(answers.values())
    modes = dict(
        QuestionMail.objects.filter(question__in=questions, user=user).values_list(
            "question", "mode"
        )
    )
    summarized = set(
        Answer.objects
        .filter(
            item__in=answers,
            item__created_at__gt=F("occurrence__summarized_at"),
        )
        .exclude(
            occurrence__in=HeldSummary.objects.filter(user=user).values("occurrence")
        )
        .values_list("item", flat=True)
    )
    return {
        n.pk
        for n in created
        if (question := answers.get(n.event.item_id))
        and n.event.item_id not in summarized
        and Mode(modes.get(question, DEFAULT_MODE)) != Mode.EACH
    }


def told_anyway(event, user_id, since):
    """Whether the event tells the person without mentioning them, who was
    mentioned at ``since`` (``forget_mentions()``): subscribed to the item
    no later than the mention (not by it: the subscription a mention made
    stays, decided 2026-12-02) or, about a new item, through its container
    as ``wanting()`` says (on "everything"; a check-in's answers to those
    wanting a mail each). Assignments tell those they assigned by
    themselves, unless taken off again within the minute. A comment's mention added by an edit is later than its event:
    subscribed after the comment was posted, the person was never told of
    it, so it's the event's time that counts (found 2026-12-02,
    verification round 12). Other events move forward when edits merge,
    and posting subscribes those told by default after its event but
    before the mentions: the mention's time. Never those the event
    leaves out but for a mention (``replaced``, ``keep_out()``; found
    2026-12-16 in verification round 33: replaced, then mentioned and the
    mention edited out again, the subscription of the assignment taken
    back kept "Ada changed it.")."""
    item = event.item
    if user_id in event.data.get("replaced", ()):
        return False
    if event.action == Action.ASSIGNED:
        # Those it assigned, unless taken off again within the creation's
        # minute (``forget_taken_off()``)
        return user_id in set(event.data.get("assignees", ())) - set(
            event.data.get("taken_off", ())
        )
    if event.action == Action.ADDED_TODOS:
        # The list's watchers (``wanting()``), watching before the mention;
        # carried by a merge, those of the lists it was carried from (the
        # merge subscribed them to the target later: found 2026-12-09,
        # verification round 23), and those of the target before the carry
        # (``carried_at``), whom the carry tells when their mention is gone
        # before it (found 2026-12-11, verification round 25: the to-dos
        # came into the target at the merge, a watcher since the mention
        # was told or not depending on the order). ``carried_at`` is when the
        # merge began: a watcher it made, watching the source only since
        # the adding, doesn't count (decided 2026-12-11 by the user,
        # verification round 26), as ``_tell_carried()`` decides
        target_since = since
        if carried_at := event.data.get("carried_at"):
            target_since = max(since, dt.datetime.fromisoformat(carried_at))
        watching = Subscription.objects.filter(user=user_id).filter(
            Q(item__in=event.data.get("carried_from", ()), created_at__lte=since)
            | Q(item=item, created_at__lte=target_since)
        )
        user = User.objects.get(pk=user_id)
        return any(
            effective_level(user, watched) == NotificationLevel.EVERYTHING
            for watched in Item.objects.filter(pk__in=watching.values("item"))
        )
    if event.action == Action.COMMENTED:
        since = min(since, event.created_at)
    created = (
        event.action == Action.CREATED
        and item.parent_id is not None
        and not event.data.get("quiet")
    )
    in_container = (
        created
        and Subscription.objects.filter(item_id=item.parent_id, user=user_id).exists()
    )
    if item.kind == Kind.ANSWER and event.action == Action.CREATED:
        from biwak.checkins.models import DEFAULT_MODE, Mode, QuestionMail

        if not in_container:
            return False
        mode = (
            QuestionMail.objects
            .filter(question_id=item.parent_id, user=user_id)
            .values_list("mode", flat=True)
            .first()
        )
        return Mode(DEFAULT_MODE if mode is None else mode) == Mode.EACH
    if Subscription.objects.filter(
        item=item, user=user_id, created_at__lte=since
    ).exists():
        return True
    if not in_container:
        return False
    user = User.objects.get(pk=user_id)
    return effective_level(user, item) == NotificationLevel.EVERYTHING


def forget_left(todos, *, moved=False):
    """To-dos added from text trashed before the mail: the list's
    ``added_todos`` event drops their mentions as if they had been removed
    (``forget_mentions()``), unless another to-do of the adding the person
    sees still mentions them (decided 2026-12-08 by the user, verification
    round 20). ``moved``: moved to another list or project, mentions follow
    the to-do, as a form's to-do's do: dropped only for those who can't see
    it there (decided 2026-12-08 by the user, verification round 21,
    replacing round 20's "moved away drops its mentions"; a client was
    still told after the to-do moved into an internal list)"""
    removed = {}
    for item_id, user_id, at in Mention.objects.filter(
        item__in=[todo.pk for todo in todos], comment=None
    ).values_list("item", "user", "created_at"):
        removed.setdefault(item_id, {})[user_id] = at
    if moved:
        for todo in Item.objects.filter(pk__in=removed):
            seeing = set(
                who_can_see(todo)
                .filter(pk__in=removed[todo.pk])
                .values_list("pk", flat=True)
            )
            removed[todo.pk] = {
                user_id: at
                for user_id, at in removed[todo.pk].items()
                if user_id not in seeing
            }
    # All their addings' events locked at once, in ID order, as a merge
    # carrying them does (``items.operations._carry_additions()``), before
    # ``forget_mentions()`` and ``forget_emptied()`` lock them again (found
    # 2026-12-11, verification round 26: locked per to-do, the to-dos of
    # two addings moved together deadlocked against the merge of their
    # old list)
    _lock_addings(todos)
    for todo in todos:
        if mentioned := removed.get(todo.pk):
            forget_mentions(
                todo,
                mentioned,
                only=Event.objects.filter(
                    action=Action.ADDED_TODOS, data__mentioning__contains=[todo.pk]
                ),
            )
    forget_emptied(todos)


def _lock_addings(todos):
    """Locks the ``added_todos`` events of these to-dos (those that added
    them and those telling of their mentions) in the order of their IDs"""
    if not todos:
        return
    found = Q()
    for todo in todos:
        found |= Q(data__added__contains=[todo.pk])
        found |= Q(data__mentioning__contains=[todo.pk])
    list(
        Event.objects
        .filter(found, action=Action.ADDED_TODOS)
        .select_for_update()
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def forget_emptied(todos):
    """The ``added_todos`` events of these to-dos (trashed or moved away):
    their notifications that haven't told yet (not mailed, pushed, read
    nor marked unread) go for those with nothing of the adding left
    (``mails.adding_left()``): nothing is told, also after a restore or a
    move back (decided 2026-12-08 by the user, verification round 21;
    found 2026-12-09, verification round 23: only the notifications a mail
    claimed were deleted, so for people without mails, or waiting for
    their digest, the adding came back unread in the lantern). Its list
    hidden from them for now, what's left in it counts: it comes back
    unread with the list (decided 2026-12-10 by the user, verification
    round 24). Nothing of it left in its list, the event notes it
    (``emptied``): a merge carrying it later doesn't take it for one not
    mailed yet, restored to-dos tell nobody, the target's watchers neither
    (``items.operations._carry_additions()``; found 2026-12-11,
    verification round 25, decided 2026-12-11 by the user)."""
    from biwak.activity.mails import adding_left, left_in_list

    if not todos:
        return
    added = Q()
    for todo in todos:
        added |= Q(data__added__contains=[todo.pk])
    # Locked, then read, as ``forget_mentions()`` does: a merge of the
    # adding's list carries it (``items.operations._carry_additions()``,
    # under its project's lock, not the to-do's when it was moved to
    # another project; found 2026-12-11, verification round 25: read
    # unlocked, it was counted against the trashed source and a
    # notification the carry skipped as told was deleted)
    locked = list(
        Event.objects
        .filter(added, action=Action.ADDED_TODOS)
        .select_for_update()
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    events = Event.objects.filter(pk__in=locked).select_related("item").order_by("pk")
    for event in events:
        untold = (
            Notification.objects
            .filter(
                Q(sent_at=None) | Q(skipped=True) | Q(mail__given_up_at__isnull=False),
                event=event,
                read_at=None,
                marked_unread_at=None,
            )
            .exclude(pushed_at__isnull=False, push_skipped=False)
            .select_related("user")
        )
        if (
            "added" in event.data
            and not event.data.get("emptied")
            and not left_in_list(event)
        ):
            event.data["emptied"] = True
            event.save(update_fields=["data"])
        gone = [n for n in untold if not adding_left(event, n.user)]
        if gone:
            Notification.objects.filter(pk__in=[n.pk for n in gone]).delete()
            live.lantern_changed(
                {n.user_id for n in gone},
                item=event.item,
                visible=event.is_client_visible,
            )


def forget_mentions(item, removed, *, comment=None, events=(), only=None):
    """A save removed these mentions (``{person ID: when mentioned}``,
    ``mentions.update()``) from the item's texts or from ``comment``: what
    waits to tell them about it goes, nothing is mailed (decided
    2026-12-02 by the user). The events telling of them (the comment's
    ``commented``; else the item's events but comments, assignments only
    for those taken off again within the minute): unless their notification has been seen
    since the mention (mailed, pushed, read or marked unread in the
    lantern: it stays, and so does "mentioned"; decided 2026-12-02 by the
    user, verification round 12), they're no longer "mentioned", and their
    unmailed notification (unsent, or marked sent without a mail:
    ``skipped``, verification round 13) is deleted unless the event tells
    them anyway
    (``told_anyway()``); then the event leaves them out from then on
    (``unmentioned``: a merged edit tells its subscribers again, until
    ``operations.bring_back()``). Mailed before the mention, the
    notification waiting since, which only the mention brought
    (``_tell()``), goes; the mail was about the event, not the mention
    (found 2026-12-02, verification round 12). The subscription the
    mention made stays (decided 2026-12-02: undoing it would need more
    stored data). ``events``: this save's instances, changed in place;
    ``only``: these events alone (``forget_after_mail()``,
    ``forget_left()``)."""
    if not removed:
        return
    own = {event.pk: event for event in events if event is not None}
    # Locked, then read: a merge carrying an adding
    # (``items.operations._carry_additions()``) changes its ``data`` and
    # item too, holding another project's lock when the to-do was moved
    # there (the risks of verification round 24); locked with the item
    # joined, the join isn't read again (as ``items.operations.lock_lists()``)
    locked = list(
        _telling(item, comment, only)
        .select_for_update()
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    # Read once: ``_tell_instead()`` changes those still to come in place
    telling = [
        own.setdefault(stored.pk, stored)
        for stored in Event.objects
        .filter(pk__in=locked)
        .select_related("item")
        .order_by("pk")
    ]
    for event in telling:
        ids = set(event.data.get("mentioned", ())) & set(removed)
        if event.action == Action.ASSIGNED:
            # Only those taken off again within the creation's minute: for
            # those still assigned the notification stays as it was, "(and
            # mentioned you)" too (decided 2026-12-14 by the user,
            # verification round 30); taken off later, ``forget_taken_off()``
            # asks whether the texts still mention them
            ids &= set(event.data.get("taken_off", ()))
        if ids and event.item_id != item.pk:
            # Still mentioned by another to-do of the adding they see:
            # still told
            ids -= still_mentioned(event, ids, besides=item)
        if not ids:
            continue
        notifications = Notification.objects.filter(event=event, user__in=ids)
        seen, mailed_before = set(), set()
        waiting = {}
        for pk, user_id, pending, mailed, pushed, *looked in notifications.values_list(
            "pk",
            "user",
            Q(mail__sent_at=None, mail__given_up_at=None, mail__isnull=False),
            # A mail given up counts as never sent (decided 2026-12-03)
            Case(When(skipped=False, mail__given_up_at=None, then="sent_at")),
            Case(When(push_skipped=False, then="pushed_at")),
            "read_at",
            "marked_unread_at",
        ):
            since = _told_mention_at(event, removed[user_id])
            if any(at is not None and at >= since for at in [pushed, *looked]):
                seen.add(user_id)
            elif mailed is not None and mailed >= since:
                seen.add(user_id)
                if pending:
                    # Its mail waits for a retry: forgotten if that's
                    # given up or built again (``forget_after_mail()``)
                    waiting[pk] = since
            elif mailed is not None:
                mailed_before.add(user_id)
        for pk, since in waiting.items():
            Notification.objects.filter(pk=pk).update(removed_mention_at=since)
        mailed_before -= seen
        unmentioned = {
            user_id
            for user_id in ids - seen - mailed_before
            if not told_anyway(event, user_id, removed[user_id])
        }
        gone = mailed_before | unmentioned
        # Not mailed: unsent, or marked sent without a mail (``skipped``:
        # the item trashed or hidden from them at the time; found
        # 2026-12-02, verification round 13)
        unmailed = notifications.filter(
            Q(sent_at=None) | Q(skipped=True) | Q(mail__given_up_at__isnull=False),
            user__in=gone,
        )
        deleted = set(unmailed.values_list("user", flat=True))
        unmailed.delete()
        if event.action == Action.ASSIGNED:
            _assignment_forgotten(event, deleted - mailed_before, own)
        mentioned = sorted(set(event.data["mentioned"]) - (ids - seen))
        if mentioned:
            event.data["mentioned"] = mentioned
        else:
            del event.data["mentioned"]
        if unmentioned:
            event.data["unmentioned"] = sorted(
                set(event.data.get("unmentioned", ())) | unmentioned
            )
        event.save(update_fields=["data"])
        live.lantern_changed(deleted, item=item, visible=event.is_client_visible)


def _told_mention_at(event, since):
    """When the mention the event told of was made, ``since`` the one
    removed: an assignment told of the mention at its time, never of a
    later one, so mentioned again since (removed and made anew) its
    notification seen before that counts all the same (found 2026-12-16 in
    verification round 33: a read one was deleted, judged by the new
    mention's time)"""
    if event.action == Action.ASSIGNED:
        return min(since, event.created_at)
    return since


def _assignment_forgotten(event, people, own):
    """The notifications of an assignment went for ``people`` (IDs), taken
    off within the creation's minute (``forget_mentions()``): told of what
    it told them of in place of its change's event, as without it. Its
    ``taken_off`` says they were, however old the creation is when the
    mention goes (found 2026-12-14 in verification round 32: asked at the
    edit's time, a mention edited out after the minute told nothing
    instead)"""
    if people and (creation := _creation(event.item)):
        _tell_instead(event.item, creation, people, own)


def forget_taken_off(item, removed):
    """``removed`` (IDs) were taken off the to-do within the minute of its
    creation (``feed.WITH_CREATION``): the assignments made with the
    creation (``feed.joined_with()``) that assigned them say so
    (``taken_off``), and they're told of those only where they mention
    them, "Ada added it (and mentioned you)." (``mails._assignment()``);
    else their unmailed notifications of them go, and of the creation too
    when only the assignment's subscription told them of it (not told of
    it otherwise, ``_told_of_creation()``; decided 2026-12-13 by the user,
    verification round 29: no mail, no lantern entry, no push), and what
    the assignment told them of in place of its change's event tells them
    as without it (``_tell_instead()``). Read, marked unread or pushed,
    a notification stays, nothing told in its place (decided 2026-12-14
    by the user, verification round 32, as ``forget_mentions()``). The
    subscription stays, as a removed mention's. Returns the IDs of those
    taken off (``keep_out()``). A query after a creation's minute, a few
    within it."""
    from biwak.activity import feed

    taken = set()
    creation = _creation_within_the_minute(item)
    if creation is None:
        return taken
    assignments = Event.objects.filter(
        item=item,
        action=Action.ASSIGNED,
        actor=creation.actor_id,
        created_at__range=(
            creation.created_at,
            creation.created_at + feed.WITH_CREATION,
        ),
    ).select_for_update()
    joined, _left_out = feed.joined_with(
        creation,
        list(assignments.order_by("pk")),
        feed.removals([creation]).get(item.pk, ()),
    )
    still_in_texts = set(
        Mention.objects.filter(item=item, comment=None, user__in=removed).values_list(
            "user", flat=True
        )
    )
    # Mentioned by the to-do's events (before this edits them), whose
    # mentions subscribed them as well
    ever_mentioned = set(still_in_texts)
    for data in Event.objects.filter(item=item).values_list("data", flat=True):
        ever_mentioned |= set(data.get("mentioned", ())) | set(
            data.get("unmentioned", ())
        )
    gone = {}
    for event in joined:
        people = set(event.data.get("assignees", ())) & set(removed)
        if not people:
            continue
        taken |= people
        event.data["taken_off"] = sorted(set(event.data.get("taken_off", ())) | people)
        # Told only of a mention the texts still have: one edited out while
        # they were assigned is gone (found 2026-12-14 in verification
        # round 30), from the event too
        mentioned = set(event.data.get("mentioned", ()))
        edited_out = (mentioned & people) - still_in_texts
        if edited_out:
            mentioned -= edited_out
            if mentioned:
                event.data["mentioned"] = sorted(mentioned)
            else:
                del event.data["mentioned"]
        event.save(update_fields=["data"])
        gone[event] = people - mentioned
    untold = set().union(*gone.values()) if gone else set()
    if untold:
        gone[creation] = untold - _told_of_creation(item, creation, untold)
    forgotten = set()
    for event, people in gone.items():
        if not people:
            continue
        # Not mailed: unsent, or marked sent without a mail (as
        # ``forget_mentions()``); nor seen: read, marked unread or pushed,
        # it stays and nothing is told in its place, as a removed
        # mention's (decided 2026-12-14 by the user, verification round 32:
        # a read one went, a new unread "Ada added it." in its place)
        unmailed = _unseen_unmailed().filter(event=event, user__in=people)
        deleted = set(unmailed.values_list("user", flat=True))
        unmailed.delete()
        live.lantern_changed(deleted, item=item, visible=event.is_client_visible)
        if event is not creation:
            forgotten |= deleted
    _forget_told_meanwhile(item, creation, taken - ever_mentioned)
    _tell_instead(item, creation, forgotten)
    return taken


def _forget_told_meanwhile(item, creation, people):
    """``people`` (IDs) taken off within the creation's minute lose the
    unseen notifications that only the assignment's subscription brought
    meanwhile (a comment, an edit, another assignment), as if it hadn't
    been made: not those an event tells them by itself (mentioned,
    assigned, warned, reacted to, shared with, a list's watchers), nor
    those of people subscribed no later than the creation
    (``_told_of_creation()``'s rule) or mentioned by the to-do, whose
    mention subscribed them too (the caller leaves them out; an edit
    through the subscription kept, decided 2026-12-14 by the user,
    verification round 30). Decided 2026-12-16 by the user, verification
    round 33 (an edit merging into one that told them kept "Ada changed
    it.")."""
    people = set(people) - _told_of_creation(item, creation, people)
    if not people:
        return
    deleted = {}
    for notification in (
        _unseen_unmailed()
        .filter(event__item=item, user__in=people)
        .exclude(event=creation)
        .select_related("event")
    ):
        event = notification.event
        user_id = notification.user_id
        told_by_itself = (
            event.action in {Action.REACTED, Action.SHARED}
            or moved_in(event)
            or user_id in event.data.get("mentioned", ())
            or user_id in event.data.get("assignees", ())
            or user_id in event.data.get("warned", ())
        )
        if not told_by_itself:
            deleted.setdefault(event.is_client_visible, {})[notification.pk] = user_id
    for visible, found in deleted.items():
        Notification.objects.filter(pk__in=found).delete()
        live.lantern_changed(set(found.values()), item=item, visible=visible)


def _unseen_unmailed():
    """Notifications not mailed (unsent, marked sent without a mail, their
    mail given up) nor seen (read, marked unread or pushed)"""
    return Notification.objects.filter(
        Q(sent_at=None) | Q(skipped=True) | Q(mail__given_up_at__isnull=False),
        read_at=None,
        marked_unread_at=None,
    ).exclude(pushed_at__isnull=False, push_skipped=False)


def keep_out(events, people):
    """``people`` (IDs), taken off within the creation's minute
    (``forget_taken_off()``), aren't told of ``events``: the change taking
    them off (an edit replacing them, "Assign…" with "Instead of") and the
    assignment replacing them in it (``replaced``, unless they mention them;
    decided 2026-12-14 by the user, verification round 32: subscribed by
    the assignment taken back, they got "Ada assigned Dan."). Read again
    first: ``_tell_instead()`` may have changed them."""
    if not people:
        return
    for event in events:
        event.data = Event.objects.values_list("data", flat=True).get(pk=event.pk)
        event.data["replaced"] = sorted(set(event.data.get("replaced", ())) | people)
        event.save(update_fields=["data"])


def _creation(item):
    """The to-do's creation event, or None"""
    return (
        Event.objects
        .filter(item=item, action=Action.CREATED)
        .order_by("created_at", "pk")
        .first()
    )


def _creation_within_the_minute(item):
    """The to-do's creation event, if it was within the minute
    (``feed.WITH_CREATION``), else None"""
    from biwak.activity import feed

    creation = _creation(item)
    if creation is None or timezone.now() - creation.created_at > feed.WITH_CREATION:
        return None
    return creation


def _told_of_creation(item, creation, people):
    """Those of ``people`` (IDs) the to-do's creation tells without the
    assignments made with it: mentioned by it, or subscribed to the to-do
    no later than its creation, as its list's watchers
    (``items.operations.subscribe_watchers()``, before the event) and the
    subscribers a repeating one's next to-do copies; not those the
    assignment or a mention subscribed. A subscription older than the
    assignment counts, its ``created_at`` deciding as in ``told_anyway()``,
    whatever the person watches now (decided 2026-12-14 by the user,
    verification round 31: the next to-do of a repeating one lost its
    creation; only its list's watchers counted, read when taken off)"""
    told = set(creation.data.get("mentioned", ())) & set(people)
    told |= set(
        Subscription.objects.filter(
            item=item,
            user__in=set(people) - told,
            created_at__lte=creation.created_at,
        ).values_list("user", flat=True)
    )
    return told


def _tell_instead(item, creation, people, own=None):
    """``people`` (IDs), taken off within the creation's minute, lost the
    notification of an assignment made with it. Assigned and mentioned by
    the same change, the assignment had told them in place of the change's
    event (``assigned``, ``items.operations.assign()``): that event tells
    them now as without the assignment, the creation those it tells
    otherwise (``_told_of_creation()``), an edit through the subscription
    kept (decided 2026-12-14 by the user, verification round 30; found in
    round 31: a list's watcher assigned and mentioned at the creation was
    told nothing). After the commit, as ``record()``. ``own``: the
    instances of the change saving, changed in place."""
    if not people:
        return
    own = own or {}
    told = _told_of_creation(item, creation, people)
    # Only the changes up to the assignments that took them off: a later
    # change assigning and mentioning them again is told by its own
    # assignment (found 2026-12-16 in verification round 33: a later edit
    # told "Ada changed it." next to "assigned you")
    until = {}
    for pk, data in Event.objects.filter(
        item=item, action=Action.ASSIGNED, data__has_key="taken_off"
    ).values_list("pk", "data"):
        for user_id in set(data["taken_off"]) & set(people):
            until[user_id] = max(until.get(user_id, pk), pk)
    assigned = Q(pk__in=[])
    for pk in people:
        assigned |= Q(data__assigned__contains=[pk])
    locked = list(
        Event.objects
        .filter(assigned, item=item)
        .select_for_update()
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    for stored in Event.objects.filter(pk__in=locked).order_by("pk"):
        event = own.get(stored.pk, stored)
        ids = {
            user_id
            for user_id in set(event.data.get("assigned", ())) & set(people)
            if event.pk < until.get(user_id, 0)
        }
        if event.pk == creation.pk:
            ids &= told
        if not ids:
            continue
        rest = sorted(set(event.data["assigned"]) - ids)
        if rest:
            event.data["assigned"] = rest
        else:
            del event.data["assigned"]
        event.save(update_fields=["data"])
        transaction.on_commit(partial(notify, event.pk, only=ids), robust=True)


def _telling(item, comment, only):
    """The events telling of the mentions ``forget_mentions()`` forgets"""
    if only is not None:
        return only.filter(data__has_key="mentioned")
    found = Event.objects.filter(item=item, data__has_key="mentioned")
    if comment is not None:
        return found.filter(action=Action.COMMENTED, data__comment=comment.pk)
    # Assignments too, for those taken off again within the creation's
    # minute, told by the mention alone (``forget_taken_off()``; found
    # 2026-12-14 in verification round 30: skipped, "Ada added it (and
    # mentioned you)." stayed). Nor a
    # list's ``added_todos``: it tells of its to-dos' mentions, not
    # of the description's (found 2026-12-11, verification round 25: the
    # description's mention removed forgot the adding's, a to-do still
    # mentioning them; a carried adding's, the target's description)
    found = found.exclude(action__in=[Action.COMMENTED, Action.ADDED_TODOS])
    if item.kind == Kind.TODO:
        # A to-do added from text: the event of the list it was added to
        # told of its mentions (``event_mentions()``), wherever it is now
        # (found 2026-12-08, verification round 20: looked for on its list
        # now, a to-do moved since wasn't forgotten)
        found = found | Event.objects.filter(
            action=Action.ADDED_TODOS, data__mentioning__contains=[item.pk]
        )
    return found


def forget_after_mail(pks):
    """The notifications of a mail given up or built again (``pks``,
    ``outbox.sending._give_up()``) count as never mailed: those whose
    mention was removed while the mail waited (``removed_mention_at``,
    ``forget_mentions()``) go now as unmailed ones would, unless the person
    is mentioned again since (decided 2026-12-03 by the user, verification
    round 14)"""
    found = Notification.objects.filter(
        pk__in=pks, removed_mention_at__isnull=False
    ).select_related("event__item")
    for notification in found:
        event = notification.event
        Notification.objects.filter(pk=notification.pk).update(removed_mention_at=None)
        if still_mentioned(event, [notification.user_id]):
            continue
        comment = (
            Comment(pk=event.data.get("comment"))
            if event.action == Action.COMMENTED
            else None
        )
        # Only the notification's event: for the list's ``added_todos``
        # the list's own events would lose a still valid mention of its
        # description (found 2026-12-08, after verification round 20)
        forget_mentions(
            event.item,
            {notification.user_id: notification.removed_mention_at},
            comment=comment,
            only=Event.objects.filter(pk=event.pk),
        )


@transaction.atomic
def _tell(people, event):
    """One unsent notification per person and event (a constraint, so two
    notify() at once can't tell anybody twice): an unsent one moves
    forward, so does one marked sent without a mail; after a mailed one,
    only a mention since tells again"""
    if not people:
        return []
    now = timezone.now()
    ids = [user.pk for user in people]
    existing = Notification.objects.filter(event=event, user__in=ids)
    unsent = set(existing.filter(sent_at=None).values_list("user", flat=True))
    # The last sent one per person: mailed, or marked sent without a mail
    # (``skipped``), which this change brings back as waiting (decided
    # 2026-11-29 by the user, verification round 5: it doesn't end the
    # edit session either, ``operations.record()``)
    last_sent = {}
    revived = {}
    for user, pk, skipped, created_at in (
        existing
        .filter(sent_at__isnull=False)
        .exclude(user__in=unsent)
        .order_by("user", "-created_at", "-pk")
        .distinct("user")
        .values_list("user", "pk", "skipped", "created_at")
    ):
        if skipped:
            revived[user] = pk
        else:
            last_sent[user] = created_at
    seen_pushes = _seen_pushes(event, existing.filter(user__in=unsent | set(revived)))
    if revived:
        # A new mail: its own 24 hours of trying, as its push gets its own
        # (found 2026-12-05, verification round 18: it kept how long the
        # mail before was tried, ``outbox.sending.tried()``)
        Notification.objects.filter(pk__in=revived.values()).update(
            sent_at=None,
            skipped=False,
            created_at=now,
            waiting_since=now,
            read_at=None,
            held_at=None,
            tried_for=dt.timedelta(),
            pushed_at=None,
            push_tried_at=None,
            push_skipped=False,
            push_dropped=False,
        )
    mentioned_since = {
        user
        for user, created_at in event_mentions(event)
        .filter(user__in=last_sent)
        .values_list("user", "created_at")
        if created_at > last_sent[user]
    }
    # Sent meanwhile (send_mails claimed it): that mail has the change
    # already, which is told before this notify() runs. Read in the lantern
    # meanwhile: unread again, the change is new (specs/lantern.md).
    # Read: what's new waits from now (``mails.WAIT_AT_MOST``), a new mail
    # with its own 24 hours of trying, as when revived (found 2026-12-07,
    # verification round 19: one put back kept how long it was tried)
    existing.filter(user__in=unsent, sent_at=None, read_at__isnull=False).update(
        waiting_since=now, tried_for=dt.timedelta()
    )
    existing.filter(user__in=unsent, sent_at=None).update(created_at=now, read_at=None)
    # Marked unread by hand (never mailed): a first mention merged in since
    # tells them, mailed and pushed (decided 2026-11-28, specs/lantern.md)
    marked = dict(
        existing.filter(
            user__in=unsent, sent_at=None, marked_unread_at__isnull=False
        ).values_list("user", "marked_unread_at")
    )
    if marked:
        mentioned_after_marking = {
            user
            for user, created_at in event_mentions(event)
            .filter(user__in=marked)
            .values_list("user", "created_at")
            if created_at > marked[user]
        }
        # Its own 12 hours of trying, as when revived (found 2026-11-29,
        # verification), and its mail its own 24 (2026-12-07, round 19)
        existing.filter(user__in=mentioned_after_marking, sent_at=None).update(
            marked_unread_at=None,
            pushed_at=None,
            push_tried_at=None,
            waiting_since=now,
            tried_for=dt.timedelta(),
        )
    for pk, seen_at in seen_pushes.items():
        if seen_at is None:
            # A mention new since: its own 12 hours of trying, as when
            # marked unread
            Notification.objects.filter(pk=pk).update(
                pushed_at=None,
                push_tried_at=None,
                push_skipped=False,
                push_dropped=False,
            )
        else:
            Notification.objects.filter(pk=pk).update(
                pushed_at=seen_at, push_skipped=False, push_dropped=False
            )
    new = [
        user
        for user in people
        if user.pk not in unsent
        and user.pk not in revived
        and (user.pk not in last_sent or user.pk in mentioned_since)
    ]
    # In the lantern only: marked sent and pushed without a mail
    # (``skipped``), nothing waits to be mailed or pushed
    lantern_only = (
        {"sent_at": now, "skipped": True, "pushed_at": now}
        if event.action in LANTERN_ONLY
        else {}
    )
    Notification.objects.bulk_create(
        [
            Notification(
                user=user,
                event=event,
                created_at=now,
                waiting_since=now,
                **lantern_only,
            )
            for user in new
        ],
        ignore_conflicts=True,
    )
    told = [
        user
        for user in people
        if user.pk in unsent or user.pk in revived or user in new
    ]
    live.lantern_changed(
        [user.pk for user in told], item=event.item, visible=event.is_client_visible
    )
    return told


def _seen_pushes(event, notifications):
    """The notifications told again whose mention isn't to be pushed (any
    more), with their ``pushed_at`` from then on, and None for those to
    push again: a merged edit pushes only a mention new since the last
    push or reading in the lantern, and one made after the person's first
    device subscribed (found 2026-11-29, verification round 6: reading,
    or being marked sent without a mail, made the edit push the old
    mention again, also one from before subscribing, and pushed a revived
    one twice). The event's mentions (``event_mentions()``): the item's
    own texts', or its comment's (edited, decided 2026-12-02). A push
    claimed but never delivered (``push_skipped``) wasn't one: pushed now
    (decided 2026-11-29 by the user, verification round 7). One dropped
    while the person was away (``push_dropped``) is no push either, but
    isn't pushed later (the lantern has it): it stays as it is unless
    read or mentioned anew since (verification round 13)."""
    from biwak.accounts.models import PushSubscription

    rows = list(
        notifications.values_list(
            "pk", "user", "pushed_at", "read_at", "push_skipped", "push_dropped"
        )
    )
    users = {row[1] for row in rows}
    mentioned = dict(
        event_mentions(event).filter(user__in=users).values_list("user", "created_at")
    )
    devices = dict(
        PushSubscription.objects
        .filter(user__in=users)
        .values("user")
        .annotate(first=models.Min("created_at"))
        .values_list("user", "first")
    )
    now = timezone.now()
    result = {}
    for pk, user, pushed_at, read_at, push_skipped, dropped in rows:
        undelivered = push_skipped and not dropped
        pushed = None if undelivered else pushed_at
        seen_at = max((at for at in [pushed, read_at] if at), default=None)
        mention_at = mentioned.get(user)
        if mention_at is not None and (
            user not in devices or devices[user] > mention_at
        ):
            # From before subscribing
            result[pk] = seen_at or now
        elif mention_at is not None and seen_at and mention_at > seen_at:
            result[pk] = None
        elif seen_at:
            result[pk] = seen_at
        elif undelivered and mention_at is not None:
            result[pk] = None
        if dropped and pk in result and result[pk] == pushed_at:
            # Still dropped
            del result[pk]
    return result


def everybody(project, item=None, *, visible):
    """The project's active members who see an item there (``visible`` to
    clients or not) and whose level for ``item`` is "everything"
    (specs/notifications.md, "Subscriptions"). ``item`` is the new item
    or, before it exists, the container it goes into (``None`` at the
    top): it has no level of its own yet."""
    people = list(
        people_who_see(project, visible)
        .filter(memberships__project=project)
        .exclude(is_integration=True)
    )
    levels = effective_levels(people, item, project=project)
    return [user for user in people if levels[user.pk] == NotificationLevel.EVERYTHING]


def told_by_default(project, container=None, *, visible, actor=None):
    """Whom something new posted into ``container`` (a folder, or ``None``
    at the top) is told about without the poster choosing (decided
    2026-11-21, notifications are additive): those who want to hear, the
    container's subscribers and the members whose level for it is
    "everything" (``everybody()``), of those who see it (``visible`` to
    clients or not); never the poster. Sorted by name. The one rule for
    posting (``notify_people()``) and for the forms' line saying who will
    be told (``files.common.NotifyForm``, ``docs.TellForm``)."""
    people = {user.pk: user for user in everybody(project, container, visible=visible)}
    if container is not None:
        for user in people_who_see(project, visible).filter(
            subscriptions__item=container, is_integration=False
        ):
            people.setdefault(user.pk, user)
    if actor is not None:
        people.pop(actor.pk, None)
    return sorted(people.values(), key=lambda u: (u.full_name.lower(), u.email or ""))


def told_line(people, project, user):
    """ "Ada, Bob and 3 others will be told.": the people told by default,
    by the names ``user`` may know (``people_known_to()``, the others
    counted)"""
    from biwak.organizations.names import display_name

    known = {u.pk for u in project.people_known_to(user, people)}
    names = [display_name(u, user) for u in people if u.pk in known]
    if not people:
        return gettext("Nobody is told unless you add people.")
    shown = names[:3] if len(people) <= 3 else names[:2]
    rest = len(people) - len(shown)
    if not rest:
        # The same in English; German says "wird" or "werden"
        return ngettext(
            "%(people)s will be told.", "%(people)s will be told.", len(shown)
        ) % {"people": get_text_list(shown, gettext("and"))}
    if not shown:
        return ngettext(
            "%(count)d person will be told.", "%(count)d people will be told.", rest
        ) % {"count": rest}
    return ngettext(
        "%(people)s and %(count)d other will be told.",
        "%(people)s and %(count)d others will be told.",
        rest,
    ) % {"people": ", ".join(shown), "count": rest}


def notify_people(item, *, actor, also=()):
    """Posting a message, doc or file (specs/notifications.md, decided
    2026-11-21: additive): subscribes those told by default
    (``told_by_default()``) and ``also`` (people the poster adds, whatever
    their level), of those who can see the item, so the ``created`` event
    tells them. Not inside ``importing()``: the importer brings its own
    subscriptions. Returns them."""
    from biwak.activity.operations import is_importing

    if item.project.is_template:
        # Nobody hears about a template's items (specs/templates.md)
        return []
    people = (
        []
        if is_importing()
        else told_by_default(
            item.project, item.parent, visible=item.is_client_visible, actor=actor
        )
    )
    people += [user for user in also if user.is_active]
    chosen = [
        user for user in dict.fromkeys(people) if user != actor and can_see(user, item)
    ]
    for user in chosen:
        subscribe(user, item, added_by=actor)
    return chosen


# The forms of the levels ---------------------------------------------------


def level_choices(default):
    return [
        (
            "",
            gettext("As usual (%(level)s)")
            % {"level": NotificationLevel(default).label},
        ),
        *NotificationLevel.choices,
    ]


def item_level_context(user, item):
    """For a list's form (lists have levels, other items don't)"""
    override = LevelOverride.objects.filter(user=user, item=item).first()
    default = effective_level(user, item.parent, project=item.project)
    return {
        "level": override.level if override else "",
        "level_choices": level_choices(default),
    }
