"""Events and subscriptions (specs/notifications.md)

Every change worth telling anybody about writes an event; the activity
feed and the notifications come from them. Events respect visibility like
their item: they're filtered through ``Item.objects.visible_to()``, and
clients only see events of the time the item was visible to them
(``Event.is_client_visible``, specs/access.md).
"""

import datetime as dt

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy as _, pgettext_lazy

from biwak.accounts.models import NotificationLevel
from biwak.items.models import Item
from biwak.projects.models import Project


class Action(models.TextChoices):
    # A context of their own: the filters' labels, not the feed's sentences
    # (activity/_event.html), and "left" isn't the rule widget's
    CREATED = "created", pgettext_lazy("action", "created")
    EDITED = "edited", pgettext_lazy("action", "edited")
    COMPLETED = "completed", pgettext_lazy("action", "completed")
    # Completed as obsolete, not done (specs/stale-todos.md)
    MARKED_OBSOLETE = "marked_obsolete", pgettext_lazy("action", "marked obsolete")
    # "Keep open" on a stale to-do (specs/stale-todos.md)
    KEPT = "kept", pgettext_lazy("action", "kept open")
    REOPENED = "reopened", pgettext_lazy("action", "reopened")
    ASSIGNED = "assigned", pgettext_lazy("action", "assigned")
    UNASSIGNED = "unassigned", pgettext_lazy("action", "unassigned")
    COMMENTED = "commented", pgettext_lazy("action", "commented")
    REACTED = "reacted", pgettext_lazy("action", "reacted")
    MOVED = "moved", pgettext_lazy("action", "moved")
    VISIBILITY_CHANGED = (
        "visibility_changed",
        pgettext_lazy("action", "visibility changed"),
    )
    ARCHIVED = "archived", pgettext_lazy("action", "archived")
    UNARCHIVED = "unarchived", pgettext_lazy("action", "unarchived")
    EDITED_PROJECT = "edited_project", pgettext_lazy("action", "edited the project")
    TRASHED = "trashed", pgettext_lazy("action", "trashed")
    RESTORED = "restored", pgettext_lazy("action", "restored")
    JOINED = "joined", pgettext_lazy("action", "joined")
    ADDED = "added", pgettext_lazy("action", "added")
    REMOVED = "removed", pgettext_lazy("action", "removed")
    LEFT = "left", pgettext_lazy("action", "left")
    PINNED = "pinned", pgettext_lazy("action", "pinned")
    UNPINNED = "unpinned", pgettext_lazy("action", "unpinned")
    SHARED = "shared", pgettext_lazy("action", "shared")
    SHARED_PUBLICLY = "shared_publicly", pgettext_lazy("action", "shared publicly")
    STOPPED_SHARING = (
        "stopped_sharing",
        pgettext_lazy("action", "stopped sharing publicly"),
    )
    # To-dos added to a list from a text, one event for all
    # (specs/todos-from-text.md)
    ADDED_TODOS = "added_todos", pgettext_lazy("action", "added to-dos")
    # A project merged into another one, in both (specs/merging-projects.md)
    MERGED = "merged", pgettext_lazy("action", "merged")
    # A check-in question paused and resumed (specs/checkins.md)
    PAUSED = "paused", pgettext_lazy("action", "paused")
    RESUMED = "resumed", pgettext_lazy("action", "resumed")


class EventQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Events of items the person can see; for clients only those of
        the time the item was visible to them (they store the title at the
        time, assignees, people mentioned); project events (joining) only
        for staff with access"""
        items = Item.objects.visible_to(user)
        if user.is_client:
            return self.filter(item__in=items, is_client_visible=True)
        return self.filter(
            models.Q(item__in=items)
            | models.Q(
                item__isnull=True, project__in=Project.objects.accessible_to(user)
            )
        )


class Event(models.Model):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="events",
        verbose_name=_("project"),
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="events",
        verbose_name=_("item"),
    )
    # None: Biwak itself did it, e.g. marking a stale to-do obsolete
    # (specs/stale-todos.md); everywhere it's read, it says "Biwak"
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("actor"),
    )
    action = models.CharField(_("action"), max_length=30, choices=Action)
    # The item's title at the time, and what changed (e.g. assignees)
    data = models.JSONField(_("data"), default=dict, blank=True)
    # Whether the item was visible to clients when it happened; clients
    # only see these (decided 2026-11-20, specs/access.md)
    is_client_visible = models.BooleanField(_("visible to clients"), default=False)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)

    objects = EventQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["project", "-created_at"]),
            # The feed across projects, newest first (specs/feed.md)
            models.Index(fields=["-created_at", "-id"], name="event_created_idx"),
        ]
        verbose_name = _("event")
        verbose_name_plural = _("events")

    def __str__(self):
        return f"{self.actor_name} {self.action} {self.data.get('title', '')}"

    @property
    def actor_name(self):
        """Who did it, as text: the person, or "Biwak" for none"""
        return str(self.actor) if self.actor_id else gettext("Biwak")


class Subscription(models.Model):
    """A person following an item; for lists and folders also the items
    created in them later. Automatic for authors, assignees, people
    mentioned and commenting; cancellable any time."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subscriptions",
        verbose_name=_("person"),
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="subscriptions",
        verbose_name=_("item"),
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Who subscribed them, if somebody else
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("added by"),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "item"], name="unique_subscription")
        ]
        verbose_name = _("subscription")
        verbose_name_plural = _("subscriptions")

    def __str__(self):
        return f"{self.user} → {self.item}"


class Unsubscription(models.Model):
    """Somebody unsubscribed: automatic subscriptions (commenting) don't
    bring them back, only being mentioned or assigned again"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=_("person"),
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=_("item"),
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "item"], name="unique_unsubscription"
            )
        ]

    def __str__(self):
        return f"{self.user} ↛ {self.item}"


class Mention(models.Model):
    """Somebody mentioned in an item's text (``comment`` empty: the item's
    own texts, e.g. a to-do's title and notes) or in a comment
    (biwak.activity.mentions). Only people who could see the item when it
    was written."""

    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="mentions",
        verbose_name=_("item"),
    )
    comment = models.ForeignKey(
        "items.Comment",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="mentions",
        verbose_name=_("comment"),
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=_("person"),
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Stored silently with a copy (``mentions.copied()``), nobody told: it
    # doesn't count as known, so a mention typed there tells them (decided
    # 2026-12-13 by the user, verification round 28)
    copied = models.BooleanField(_("copied"), default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["item", "comment", "user"],
                name="unique_mention",
                nulls_distinct=False,
            )
        ]
        verbose_name = _("mention")
        verbose_name_plural = _("mentions")

    def __str__(self):
        return f"@{self.user} in {self.item}"


class LevelOverride(models.Model):
    """A person's notification level for one project or one item (and
    what's in it), instead of ``User.notification_level``"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="level_overrides",
        verbose_name=_("person"),
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("project"),
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("item"),
    )
    level = models.CharField(
        _("notifications"), max_length=20, choices=NotificationLevel
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(project__isnull=True) ^ models.Q(item__isnull=True),
                name="override_project_or_item",
            ),
            models.UniqueConstraint(
                fields=["user", "project"],
                condition=models.Q(project__isnull=False),
                name="unique_project_override",
            ),
            models.UniqueConstraint(
                fields=["user", "item"],
                condition=models.Q(item__isnull=False),
                name="unique_item_override",
            ),
        ]
        verbose_name = _("notification level override")
        verbose_name_plural = _("notification level overrides")

    def __str__(self):
        return f"{self.user}: {self.level} for {self.project or self.item}"


class Notification(models.Model):
    """An event a person is told about (biwak.activity.notify): in the
    lantern (biwak.activity.lantern, specs/lantern.md) and by mail, which
    ``send_mails`` sends and marks; read in the lantern before that, it
    isn't mailed"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name=_("person"),
    )
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name=_("event"),
    )
    # Moved forward when a merged edit notifies again before sending
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Since when its mail waits, not moved forward by a merged edit (again
    # from then when it was read): mailed at the latest ``mails.WAIT_AT_MOST``
    # after it (decided 2026-11-28, specs/notifications.md)
    waiting_since = models.DateTimeField(_("waiting since"), default=timezone.now)
    sent_at = models.DateTimeField(_("sent at"), null=True, blank=True)
    # The mail telling about it (``mails._prepare()``), which a retry
    # checks it against (``outbox.sending._mailed()``; found 2026-12-03,
    # verification round 14: found by ``sent_at``, two mails of one run
    # took each other's)
    mail = models.ForeignKey(
        "outbox.OutgoingMail",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
        verbose_name=_("mail"),
    )
    # A mention, made then, removed while the mail was waiting for a retry
    # (``notify.forget_mentions()``): the mail given up or built again
    # counts as never mailed, so the notification goes then as an unmailed
    # one would (``notify.forget_after_mail()``; decided 2026-12-03 by the
    # user, verification round 14)
    removed_mention_at = models.DateTimeField(
        _("removed mention at"), null=True, blank=True
    )
    # Marked sent without a mail (unsubscribing, an item hidden from them,
    # an address which bounced): not mailed, so it doesn't end an edit
    # session (``operations.record()``), and a later change to the event
    # tells them again (``notify._tell()``; decided 2026-11-29 by the user,
    # verification round 5)
    skipped = models.BooleanField(_("skipped"), default=False)
    # Read in the lantern, or the item opened (null: unread)
    read_at = models.DateTimeField(_("read at"), null=True, blank=True)
    # Marked unread by hand in the lantern: never mailed afterwards
    # (decided 2026-11-21)
    marked_unread_at = models.DateTimeField(
        _("marked unread at"), null=True, blank=True
    )
    # Waiting for the person's working time or return (specs/quiet-hours.md):
    # what waited goes out as one mail
    held_at = models.DateTimeField(_("held at"), null=True, blank=True)
    # How long the mail it continues was tried before it was put back (held
    # or rebuilt by the outbox): the mail built from it carries it on, given
    # up after 24 hours of trying in all (``outbox.sending.tried()``)
    tried_for = models.DurationField(_("tried for"), default=dt.timedelta)
    # Pushed to the person's devices, or not to be pushed any more (quiet
    # hours, away: nothing later; specs/web-push.md)
    pushed_at = models.DateTimeField(_("pushed at"), null=True, blank=True)
    # The first try to push it, which the push's 12 hours of trying count
    # from (decided 2026-11-29 by the user, verification round 4)
    push_tried_at = models.DateTimeField(_("push tried at"), null=True, blank=True)
    # Claimed but nothing delivered (the item trashed or hidden before the
    # push went): ``pushed_at`` doesn't count as pushed, a merged edit
    # telling it again pushes it (decided 2026-11-29 by the user,
    # verification round 7)
    push_skipped = models.BooleanField(_("push skipped"), default=False)
    # Dropped while the person was away (``push.send_due()``): skipped, not
    # a push, so a mention removed since goes (found 2026-12-02,
    # verification round 13), but not pushed later either (the lantern
    # has it), not even by a merged edit (``notify._seen_pushes()``)
    push_dropped = models.BooleanField(_("push dropped"), default=False)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [
            models.Index(
                fields=["user", "created_at"],
                condition=models.Q(sent_at__isnull=True),
                name="unsent_notifications",
            ),
            # The lantern, newest first
            models.Index(
                fields=["user", "-created_at", "-id"], name="lantern_notifications"
            ),
        ]
        constraints = [
            # One unsent notification per person and event, even when two
            # notify() run at once (biwak.activity.notify)
            models.UniqueConstraint(
                fields=["user", "event"],
                condition=models.Q(sent_at__isnull=True),
                name="one_unsent_notification",
            )
        ]
        verbose_name = _("notification")
        verbose_name_plural = _("notifications")

    def __str__(self):
        return f"{self.user}: {self.event}"
