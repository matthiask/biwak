"""Creating and stopping public links (specs/public-links.md); views, the
API and the CLI call these. Trashing an item and archiving a project end
them for good (``end_links()``)."""

import datetime as dt

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from biwak.activity.models import Action
from biwak.activity.operations import record
from biwak.items.models import SHAREABLE, Item, Status
from biwak.projects.locks import lock_projects_of
from biwak.public_links.models import DAYS, PublicLink


class Archived(ValueError):
    """The item's project or list is archived: nothing there can be shared
    (decided 2026-11-29 by the user, verification), also when archived
    since the request read it (found 2026-11-29, verification round 7: a
    bare 403)"""

    def __init__(self):
        super().__init__(
            gettext("Nothing in an archived project or list can be shared.")
        )


def is_archived(item):
    """Whether ``item``'s project or list is archived"""
    return item.project.archived_at is not None or bool(
        item.parent_id and item.parent.status == Status.ARCHIVED
    )


def can_share(user, item):
    """Staff, on any leaf they see (internal or visible to clients);
    clients never, like the visibility switches (decided 2026-11-22);
    nothing in templates (``is_shareable``, specs/templates.md)"""
    return not user.is_client and item.is_shareable


@transaction.atomic
def create_public_link(item, *, days, actor):
    """A new link for ``days`` (one of ``DAYS``), replacing the live one;
    the event tells nobody (``notify.SILENT``). Decides on the item read
    again under its project's lock, which archiving the project takes
    first: archived (or the item trashed, its list archived) since the
    request read it, refused like before (found 2026-11-29, after
    verification round 6: the link outlived the archiving and came back
    alive with the project), archived with the reason (``Archived``),
    trashed with ``Gone``; also when its list was archived (verification
    round 9). Moved meanwhile to a project the person can't open, it's
    refused too (its project's lock taken where it is now,
    ``lock_projects_of()``)."""
    from biwak.items.operations import Gone

    if days not in DAYS:
        raise ValueError(f"A public link lives {', '.join(map(str, DAYS))} days.")
    if not lock_projects_of(item):
        # Deleted for good meanwhile
        raise Gone
    item = Item.objects.select_related("project", "parent").get(pk=item.pk)
    if actor.is_client:
        raise PermissionDenied
    if (
        item.status == Status.TRASHED
        # Moved meanwhile to a project the person can't open
        or not Item.objects.visible_to(actor).filter(pk=item.pk).exists()
    ):
        # Gone meanwhile: 410 in the API (decided 2026-11-29 by the user,
        # verification round 8; a bare 403 before)
        raise Gone
    if item.kind in SHAREABLE and is_archived(item):
        raise Archived
    if not can_share(actor, item):
        raise PermissionDenied
    PublicLink.objects.filter(item=item).delete()
    now = timezone.now()
    link = PublicLink.objects.create(
        item=item,
        created_by=actor,
        created_at=now,
        expires_at=now + dt.timedelta(days=days),
    )
    record(
        actor=actor,
        action=Action.SHARED_PUBLICLY,
        project=item.project,
        item=item,
        days=days,
        expires_at=link.expires_at.isoformat(),
    )
    return link


@transaction.atomic
def stop_public_link(item, *, actor):
    """Ends the item's link; returns it (unsaved), or None if there was
    none (a double click: nothing happens, no event)"""
    if not can_share(actor, item):
        raise PermissionDenied
    lock_projects_of(item)
    link = PublicLink.objects.filter(item=item).first()
    if link is None:
        return None
    link.delete()
    record(actor=actor, action=Action.STOPPED_SHARING, project=item.project, item=item)
    return link


def _links(*, item=None, items=None, project=None):
    if item is not None:
        return PublicLink.objects.filter(
            item__in=Item.objects.descendants(item, include_self=True)
        )
    if items is not None:
        return PublicLink.objects.filter(item__in=items)
    return PublicLink.objects.filter(item__project=project)


def end_links(*, item=None, project=None):
    """Trashing an item (with what's in it) or archiving its project ends
    the links for good: restoring or unarchiving doesn't bring them back
    (decided 2026-11-22). No events of their own, the trashing or
    archiving says it."""
    return _links(item=item, project=project).delete()[0]


def delete_expired(*, now=None):
    """``fairy_tasks``: deletes the expired links; returns how many"""
    return PublicLink.objects.filter(expires_at__lte=now or timezone.now()).delete()[0]
