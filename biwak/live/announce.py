"""Telling the open pages that something changed (specs/lantern.md)

Never content: only "this item changed" with the IDs and the kind of
change, after the commit. The pages fetch what changed through the normal
views, with their permission checks (``frontend/live.js``).

A page showing an item joins the item's group for staff or for clients
(``consumers.LiveConsumer`` checks that the person sees the item). What
happened while the item wasn't visible to clients goes to the staff group
only: a client's page never hears of an internal change, not even that
there was one.
"""

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from biwak.items.models import Item


def item_group(pk, *, clients):
    return f"live-item-{pk}-{'clients' if clients else 'staff'}"


def person_group(pk):
    """The lantern's count of a person's tabs"""
    return f"live-person-{pk}"


def _send(groups, message):
    layer = get_channel_layer()
    if layer is None:
        return
    for group in groups:
        async_to_sync(layer.group_send)(group, message)


def changed(item, *, action, actor=None, visible=None, also=()):
    """After the commit: the item changed (``action``: what happened, an
    event's action or e.g. "reordered"), for the pages showing it and its
    parent (a to-do's list, an answer's question), and ``also`` (IDs of
    more items, e.g. the list a to-do left). ``visible``: whether it
    happened while clients saw the item (an event's
    ``is_client_visible``); else the item's visibility now. Clients'
    pages hear of it only if that is so and they see the page's item
    then. ``actor``'s
    own pages aren't told: their change is on them already."""
    if visible is None:
        visible = item.is_client_visible
    pks = {item.pk, item.parent_id, *also} - {None}
    message = {
        "type": "live.changed",
        "item": item.pk,
        "action": str(action),
        "actor": actor.pk if actor is not None else None,
    }

    def send():
        # Clients' pages only of what clients saw, on pages clients see
        shown = (
            set(
                Item.objects.filter(pk__in=pks, is_client_visible=True).values_list(
                    "pk", flat=True
                )
            )
            if visible
            else set()
        )
        for pk in pks:
            _send(
                [item_group(pk, clients=False)]
                + ([item_group(pk, clients=True)] if pk in shown else []),
                message | {"watched": pk},
            )

    transaction.on_commit(send, robust=True)


def lantern_changed(people, *, item=None, visible=True):
    """After the commit: the lantern of these people (IDs) changed, their
    tabs fetch the count. About ``item``: only to those who see it then
    (``notify.who_can_see()``), and to clients only if ``visible`` (it
    happened while clients saw the item, an event's
    ``is_client_visible``): not even a ping tells of what one can't see."""
    people = set(people)
    if not people:
        return

    def send():
        told = people
        if item is not None:
            from biwak.activity.notify import who_can_see

            now = Item.objects.select_related("project").filter(pk=item.pk).first()
            if now is None:
                return
            seeing = who_can_see(now)
            if not visible:
                seeing = seeing.filter(is_client=False)
            told = set(seeing.filter(pk__in=people).values_list("pk", flat=True))
        _send([person_group(pk) for pk in told], {"type": "lantern.changed"})

    transaction.on_commit(send, robust=True)


def lantern_lost(items, *, people=None):
    """Before a change which may take these items (IDs, or a queryset) from
    people's sight (trashed, made internal, moved to another project, the
    person removed from the project or it limited): after the commit, the
    tabs of those whose lantern lists unread notifications about them now
    and not all of them then are pinged, without the item, so the badge and
    the favicon update (decided 2026-12-10 by the user, verification round
    24: they kept the dot until the next page). ``people``: only these
    (IDs). Two queries per person with unread notifications about them, one
    without any."""
    _lantern_sight(items, people=people, lost=True)


def lantern_found(items, *, people=None):
    """The mirror of ``lantern_lost()``, before a change which may bring
    these items back into people's sight (restored, made visible to
    clients again, moved back into a project, the person added back to
    the project or it open to all staff again): after the commit, the tabs
    of those whose lantern lists unread notifications about them it
    didn't list before are pinged, without the item (decided 2026-12-11 by
    the user, verification round 25: an unread item coming back pinged
    nobody). Two queries per person with unread notifications about them,
    one without any."""
    _lantern_sight(items, people=people, found=True)


def lantern_moved(items, *, people=None):
    """Both, before a move which may take these items from some people's
    sight and bring them into others' (to another project, into another
    list)"""
    _lantern_sight(items, people=people, lost=True, found=True)


def _lantern_sight(items, *, people, lost=False, found=False):
    """Pings, after the commit, the tabs of those whose lantern lost
    (``lost``) or gained (``found``) unread notifications about ``items``"""
    from biwak.accounts.models import User
    from biwak.activity.lantern import notifications_for
    from biwak.activity.models import Notification

    if isinstance(items, (list, set, tuple)) and not items:
        return
    unread = Notification.objects.filter(event__item__in=items, read_at=None)
    if people is not None:
        unread = unread.filter(user__in=people)

    def listed(user):
        return set(
            notifications_for(user, unread=True)
            .filter(event__item__in=items)
            .values_list("pk", flat=True)
        )

    # Those listing none can only gain
    before = {
        user.pk: shown
        for user in User.objects.filter(pk__in=unread.values("user"))
        if (shown := listed(user)) or found
    }
    if not before:
        return

    def send():
        told = []
        for user in User.objects.filter(pk__in=before):
            now = listed(user)
            if (lost and before[user.pk] - now) or (found and now - before[user.pk]):
                told.append(user.pk)
        _send([person_group(pk) for pk in told], {"type": "lantern.changed"})

    transaction.on_commit(send, robust=True)
