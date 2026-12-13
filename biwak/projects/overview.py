"""The projects page and the API's list (specs/projects-overview.md):
active projects with favorites first, ordered by activity or name, in a
fixed number of queries however many projects there are; and the ones to
discover."""

from django.db import models
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from biwak import schedules
from biwak.bookmarks.models import Bookmark
from biwak.items import due
from biwak.projects.models import Membership, Project


class ProjectOrder(models.TextChoices):
    ACTIVITY = "activity", _("Activity")
    NAME = "name", _("A–Z")


def activity_column(user):
    """Clients see and sort by the time of what they see; staff by all"""
    return "last_client_activity_at" if user.is_client else "last_activity_at"


def with_members(projects):
    """``card_members``: the active members' memberships with their people,
    by name, for the cards' marks (decided 2026-12-13 by the user, UI
    review)"""
    return projects.prefetch_related(
        Prefetch(
            "memberships",
            queryset=Membership.objects
            .filter(user__is_active=True)
            .select_related("user")
            .order_by(Lower("user__full_name"), "user__email"),
            to_attr="card_members",
        )
    )


def _annotated(user, projects):
    return projects.annotate(
        is_bookmarked=Exists(
            Bookmark.objects.filter(user=user, project=OuterRef("pk"))
        ),
        activity=F(activity_column(user)),
        user_is_member=Exists(
            Membership.objects.filter(project=OuterRef("pk"), user=user)
        ),
    )


def _active(user):
    return _annotated(user, Project.objects.accessible_to(user).active())


def _archived(user):
    return _annotated(
        user,
        Project.objects.accessible_to(user).filter(
            archived_at__isnull=False, is_template=False
        ),
    )


def yours(projects):
    """The projects the person is a member of or bookmarked (decided
    2026-11-29 by the user: the others are to discover)"""
    return projects.filter(Q(user_is_member=True) | Q(is_bookmarked=True))


def archived(user):
    """The archived projects the person is a member of or bookmarked, by
    name, bookmarked ones first; the others are to discover too (decided
    2026-11-29 by the user)"""
    return yours(_archived(user)).order_by("-is_bookmarked", Lower("name"), "pk")


def discover(user, *, archived=False):
    """The active (``archived``: archived) projects the person can open
    without being a member and hasn't bookmarked, by name, with the
    annotations of ``overview()``'s projects but the counts: the all-access
    projects to join (decided 2026-11-29 by the user). Only for people who
    see all-access projects; clients and externals are members of
    everything they open."""
    if not user.sees_all_access:
        return Project.objects.none()
    return with_members(
        (_archived(user) if archived else _active(user))
        .filter(user_is_member=False, is_bookmarked=False)
        .order_by(Lower("name"), "pk")
    )


def newest_bookmark_first(user, projects):
    """Those of ``projects`` the person bookmarked, the newest bookmark
    first (Home's cards, the bookmarks page)"""
    marked = dict(
        Bookmark.objects.filter(user=user, project__isnull=False).values_list(
            "project", "created_at"
        )
    )
    return sorted(
        (p for p in projects if p.pk in marked),
        key=lambda p: (marked[p.pk], p.pk),
        reverse=True,
    )


def bookmarked(user):
    """``(active, others)``: the projects the person bookmarked and may
    open, the newest bookmark first (the bookmarks page). ``active`` are
    ``overview()``'s, for cards; ``others`` the archived ones and templates,
    with ``_annotated()``'s annotations, for rows like the archive's
    (decided 2026-11-30 by the user)."""
    active = newest_bookmark_first(user, overview(user))
    others = _annotated(
        user,
        Project.objects
        .accessible_to(user)
        .filter(bookmarks__user=user)
        .filter(Q(archived_at__isnull=False) | Q(is_template=True)),
    )
    return active, newest_bookmark_first(user, others)


def overview(user, order=None):
    """Active projects the person is a member of or bookmarked (decided
    2026-11-29 by the user: the others are to discover, ``discover()``)
    with ``is_bookmarked``, ``activity`` (the time matching the person),
    ``has_clients`` (staff only, clients who left not counted; always false
    for clients) and the person's
    ``open_count`` and ``overdue_count`` of to-dos, which are zero when
    there are none."""
    order = order or ProjectOrder.ACTIVITY
    projects = yours(_active(user))
    if user.is_client:
        has_clients = False
    else:
        projects = projects.annotate(
            has_clients=Exists(
                # Not clients who left, as ``client_members()`` (decided
                # 2026-12-13 by the user, verification round 27)
                Membership.objects.filter(
                    project=OuterRef("pk"), user__is_client=True, user__left_at=None
                )
            )
        )
    if order == ProjectOrder.NAME:
        projects = projects.order_by("-is_bookmarked", Lower("name"), "pk")
    else:
        # Projects without events last, by name
        projects = projects.order_by(
            "-is_bookmarked", F("activity").desc(nulls_last=True), Lower("name"), "pk"
        )
    projects = list(with_members(projects))
    counts = {
        row["project_id"]: row
        for row in due
        .todos(user, assignee="me")
        # Like "My to-dos": not those starting later (decided 2026-11-29 by
        # the user, verification round 4)
        .filter(due.started(schedules.today()))
        .order_by()
        .values("project_id")
        .annotate(
            open=Count("pk", distinct=True),
            overdue=Count(
                "pk", distinct=True, filter=Q(todo__due_on__lt=schedules.today())
            ),
        )
    }
    for project in projects:
        row = counts.get(project.pk, {})
        project.open_count = row.get("open", 0)
        project.overdue_count = row.get("overdue", 0)
        if user.is_client:
            project.has_clients = has_clients
    return projects
