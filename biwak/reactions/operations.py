"""Reactions (specs/reactions.md). Visibility is the caller's: it found
the item through ``item_for()``."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q, prefetch_related_objects
from django.utils.translation import gettext as _

from biwak.activity.models import Action, Event, Notification
from biwak.activity.operations import read_by_acting, record
from biwak.live import announce as live
from biwak.projects.locks import lock_projects_of
from biwak.reactions.emoji import MAX_LENGTH
from biwak.reactions.models import Reaction, can_react


def clean_content(content):
    content = " ".join(content.split())
    if not content:
        raise ValidationError(_("The reaction is empty."))
    if len(content) > MAX_LENGTH:
        raise ValidationError(
            _("A reaction has at most %(max)d characters.") % {"max": MAX_LENGTH}
        )
    return content


def _target(item, comment, event=None):
    """The item of the thing reacted to: the item itself, a comment or a
    to-do's ``completed`` event (exactly one of them)"""
    if [item, comment, event].count(None) != 2:
        raise ValueError("A reaction is on an item, a comment or an event.")
    if comment is not None:
        item = comment.item
    elif event is not None:
        item = event.item
    if not can_react(item, comment, event):
        raise ValidationError(_("You can't react to this."))
    return item


def _event_data(content, comment, event):
    return (
        {"content": content}
        | ({"comment": comment.pk} if comment else {})
        | ({"event": event.pk} if event else {})
    )


@transaction.atomic
def add_reaction(user, content, *, item=None, comment=None, event=None):
    """Idempotent; returns whether it was added. Records the event the
    author is told about (collected into their next mail or the digest,
    biwak.activity.notify); on a to-do's completing (``event``), the
    person who completed it. A reaction to a completing clients didn't see
    is internal too. ``Gone`` when the person doesn't see the item any
    more, checked under its project's lock, like comments (found
    2026-11-29, verification round 10); a comment deleted meanwhile too,
    read again under the lock (``delete_comment()`` holds it; found
    2026-12-02, verification round 12)."""
    from biwak.items.models import Comment
    from biwak.items.operations import refuse_unseen

    content = clean_content(content)
    item = _target(item, comment, event)
    lock_projects_of(item)
    refuse_unseen(item, user)
    if comment is not None:
        comment = Comment.objects.filter(pk=comment.pk).first()
        if comment is None or not can_react(item, comment):
            raise ValidationError(_("You can't react to this."))
    _reaction, created = Reaction.objects.get_or_create(
        user=user, item=item, comment=comment, event=event, content=content
    )
    if created:
        record(
            actor=user,
            action=Action.REACTED,
            project=item.project,
            item=item,
            internal=event is not None and not event.is_client_visible,
            **_event_data(content, comment, event),
        )
        read_by_acting(user, item)
    return created


@transaction.atomic
def remove_reaction(user, content, *, item=None, comment=None, event=None):
    """Only your own; returns whether there was one. Records nothing and
    takes the reaction out of the feed and out of the author's mail, if it
    isn't sent yet (the event and its notifications go; a sent mail stays
    sent)."""
    content = " ".join(content.split())
    item = _target(item, comment, event)
    lock_projects_of(item)
    deleted, _rows = Reaction.objects.filter(
        user=user, item=item, comment=comment, event=event, content=content
    ).delete()
    if deleted:
        events = Event.objects.filter(
            actor=user, item=item, action=Action.REACTED, data__content=content
        )
        for key, target in [("comment", comment), ("event", event)]:
            if target is None:
                events = events.filter(**{f"data__{key}__isnull": True})
            else:
                events = events.filter(**{f"data__{key}": target.pk})
        _drop_events(events, item)
        live.changed(
            item,
            action=Action.REACTED,
            actor=user,
            # Clients' pages don't hear of a completing they didn't see
            visible=False
            if event is not None and not event.is_client_visible
            else None,
        )
    return bool(deleted)


def _drop_events(events, item):
    """Deletes the ``reacted`` events and their notifications (a mail sent
    stays sent), the lanterns of those told updating"""
    # Those who see the item, clients only about events they saw
    told = (
        Notification.objects
        .filter(event__in=events)
        .filter(Q(user__is_client=False) | Q(event__is_client_visible=True))
        .values_list("user", flat=True)
    )
    live.lantern_changed(list(told), item=item)
    events.delete()


def drop_comment_reactions(comment):
    """A deleted comment's reactions and their events, as removing each
    does (``delete_comment()``, found 2026-12-02, verification round 12:
    the events stayed in the feed and the lantern)"""
    Reaction.objects.filter(comment=comment).delete()
    _drop_events(
        Event.objects.filter(
            item=comment.item_id, action=Action.REACTED, data__comment=comment.pk
        ),
        comment.item,
    )


@transaction.atomic
def toggle_reaction(user, content, *, item=None, comment=None, event=None):
    """The same reaction again removes it; returns whether it's there now"""
    content = clean_content(content)
    target = {"item": item, "comment": comment, "event": event}
    if remove_reaction(user, content, **target):
        return False
    add_reaction(user, content, **target)
    return True


def summary(item, comment, user, event=None):
    """What's shown under the thing (the item, a comment or a completing):
    one entry per distinct content, in the order of the first reaction:
    ``{content, count, people, mine, words}`` (``words``: a few words
    rather than emojis, shown at the text's size)"""
    found = {}
    comment_id = comment.pk if comment else None
    event_id = event.pk if event else None
    rows = item.reactions.all()
    if "reactions" not in getattr(item, "_prefetched_objects_cache", {}):
        rows = rows.select_related("user__organization")
    for reaction in rows:
        if reaction.comment_id != comment_id or reaction.event_id != event_id:
            continue
        entry = found.setdefault(
            reaction.content,
            {
                "content": reaction.content,
                "count": 0,
                "people": [],
                "mine": False,
                "words": any(c.isalnum() for c in reaction.content),
            },
        )
        entry["count"] += 1
        entry["people"].append(reaction.user)
        entry["mine"] |= reaction.user_id == user.pk
    return list(found.values())


def prefetch(*items):
    """Loads the reactions of items (or of the item of its comments) with
    one query, so ``reactions_out()`` doesn't query for each"""
    prefetch_related_objects(
        items,
        Prefetch(
            "reactions", queryset=Reaction.objects.select_related("user__organization")
        ),
    )
