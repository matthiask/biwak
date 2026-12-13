"""Items: everything other features point at (specs/core.md)

Delegated types like Basecamp's recordings and recordables: ``Item`` holds
what every item has, one detail model per kind the rest, sharing the
item's primary key. Create items through ``biwak.items.operations``, which
writes both rows, the event and the subscriptions.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from tree_queries.models import TreeNode
from tree_queries.query import TreeQuerySet

from biwak import schedules
from biwak.accounts.models import Color
from biwak.projects.models import FilesOrdering, Project


class Kind(models.TextChoices):
    LIST = "list", _("to-do list")
    TODO = "todo", _("to-do")
    MESSAGE = "message", _("message")
    FOLDER = "folder", _("folder")
    DOC = "doc", _("doc")
    QUESTION = "question", _("check-in question")
    ANSWER = "answer", _("check-in answer")
    FILE = "file", _("file")


# Allowed parents per kind; None is the project's top level (lists, the
# message board, the root folder)
ALLOWED_PARENTS = {
    Kind.LIST: {None},
    Kind.TODO: {Kind.LIST},
    Kind.MESSAGE: {None},
    Kind.FOLDER: {None, Kind.FOLDER},
    Kind.DOC: {None, Kind.FOLDER},
    Kind.QUESTION: {None},
    Kind.ANSWER: {Kind.QUESTION},
    Kind.FILE: {None, Kind.FOLDER},
}

# Kinds with a "visible to clients" switch when at the top level; their
# descendants inherit it (specs/access.md)
SWITCHABLE = {
    Kind.LIST,
    Kind.MESSAGE,
    Kind.FOLDER,
    Kind.DOC,
    Kind.FILE,
    Kind.QUESTION,
}

SWITCH_MESSAGE = _(
    "Only top-level lists, folders, messages, docs, files and check-ins have a switch."
)

# Kinds people can comment on (no comments on lists and folders)
COMMENTABLE = {Kind.TODO, Kind.MESSAGE, Kind.DOC, Kind.FILE, Kind.ANSWER}

# Kinds with public links (specs/public-links.md): leaves only, a container
# would show whatever is added to it later; not check-in answers (decided
# 2026-11-22)
SHAREABLE = {Kind.TODO, Kind.MESSAGE, Kind.DOC, Kind.FILE}


class Status(models.TextChoices):
    # Archived is for lists only; ``operations.archive()`` is the one check
    # (specs/archiving.md)
    ACTIVE = "active", _("active")
    ARCHIVED = "archived", _("archived")
    TRASHED = "trashed", _("trashed")


class ItemQuerySet(TreeQuerySet):
    def visible_to(self, user, *, with_trashed=False, drafts=False):
        """The only place deciding who sees which item (specs/access.md):
        items of accessible projects, not trashed (unless ``with_trashed``,
        for the trash), and for clients only those visible to clients. A
        filter on stored columns, no recursive query. Drafts (new docs
        nobody wrote in yet, specs/files.md, "Docs") are nobody's
        business: only with ``drafts``, and then only the person's own (the
        editor's page and its websocket)."""
        if not user.is_authenticated or not user.is_active:
            return self.none()
        qs = self.filter(project__in=Project.objects.accessible_to(user))
        if drafts:
            qs = qs.filter(models.Q(is_draft=False) | models.Q(creator=user))
        else:
            qs = qs.filter(is_draft=False)
        if not with_trashed:
            qs = qs.exclude(status=Status.TRASHED)
        if user.is_client:
            qs = qs.filter(is_client_visible=True)
        return qs


class Item(TreeNode):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("project"),
    )
    kind = models.CharField(_("kind"), max_length=20, choices=Kind)
    # Within the parent; to-dos within their list and group
    position = models.PositiveIntegerField(_("position"), default=0)
    # Empty only for a doc without a first line (shown as "Untitled")
    title = models.CharField(_("title"), max_length=500, blank=True)
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name=_("creator"),
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    updated_at = models.DateTimeField(_("updated at"), default=timezone.now)
    status = models.CharField(
        _("status"), max_length=20, choices=Status, default=Status.ACTIVE
    )
    trashed_at = models.DateTimeField(_("trashed at"), null=True, blank=True)
    # Restoring brings an archived item back archived (ops.restore())
    archived_when_trashed = models.BooleanField(
        _("archived when trashed"), default=False, editable=False
    )
    # The switch, only meaningful on SWITCHABLE kinds at the top level
    visible_to_clients = models.BooleanField(_("visible to clients"), default=False)
    # The effective visibility, stored (biwak.items.visibility)
    is_client_visible = models.BooleanField(
        _("is visible to clients"), default=False, editable=False
    )
    # A new doc until somebody writes in it: only its creator's
    # (``visible_to()``, specs/files.md, "Docs")
    is_draft = models.BooleanField(_("draft"), default=False, editable=False)

    objects = ItemQuerySet.as_manager()

    class Meta:
        ordering = ["position", "pk"]
        indexes = [
            models.Index(fields=["project", "kind", "status"]),
            models.Index(fields=["parent", "position"]),
        ]
        verbose_name = _("item")
        verbose_name_plural = _("items")

    def __str__(self):
        return self.shown_title

    @property
    def shown_title(self):
        """The title as the reader reads it: its mentions as ``@`` and the
        current name (``mentions.title()``, plain text), "Untitled" in the
        reader's language for a doc without one (stored empty,
        specs/files.md). What ``{{ item }}`` and ``str()`` show (found
        2026-12-11, verification round 25: lists' and docs' titles showed
        the syntax wherever they named the item); ``title`` is the stored
        one, for forms and the API."""
        from biwak.activity import mentions

        return mentions.title(self.title, self)

    def get_absolute_url(self):
        """An answer's needs its occurrence: lists of items load it with
        ``select_related("answer")`` (or ``"item__answer"``)"""
        if self.kind == Kind.ANSWER:
            # The occurrence's page, at the answer (specs/checkins.md)
            return (
                reverse("question", kwargs={"pk": self.parent_id})
                + f"?occurrence={self.answer.occurrence_id}#answer-{self.pk}"
            )
        return reverse(self.kind, kwargs={"pk": self.pk})

    @property
    def has_switch(self):
        """Whether the item has a visibility switch of its own"""
        return self.kind in SWITCHABLE and self.parent_id is None

    @property
    def is_commentable(self):
        return self.kind in COMMENTABLE

    @property
    def is_shareable(self):
        """Whether it can have a public link (specs/public-links.md): not
        in templates (decided 2026-11-22, specs/templates.md), not in
        archived projects and lists (decided 2026-11-28 by the user,
        verification round 2), where the link's page is closed"""
        return (
            self.kind in SHAREABLE
            and not self.is_draft
            and not self.project.is_template
            and self.project.archived_at is None
            and not (self.parent_id and self.parent.status == Status.ARCHIVED)
        )

    @property
    def detail(self):
        """The kind's detail model"""
        return getattr(
            self, {Kind.LIST: "todolist", Kind.FILE: "upload"}.get(self.kind, self.kind)
        )

    def clean(self):
        super().clean()
        parent_kind = self.parent.kind if self.parent_id else None
        if parent_kind not in ALLOWED_PARENTS[self.kind]:
            raise ValidationError(
                _("A %(kind)s can't be inside a %(parent)s.")
                % {
                    "kind": Kind(self.kind).label,
                    "parent": Kind(parent_kind).label if parent_kind else _("project"),
                }
            )
        if self.parent_id and self.parent.project_id != self.project_id:
            raise ValidationError(_("The parent belongs to another project."))
        if self.visible_to_clients and not self.has_switch:
            raise ValidationError(SWITCH_MESSAGE)

    # What clean() checks: the tree and the switch
    TREE_FIELDS = {"project", "parent", "kind", "visible_to_clients"}

    def save(self, *args, update_fields=None, **kwargs):
        # Enforced in the model, not only in forms (specs/core.md). Saving
        # some fields (status, position) checks only those, the tree only
        # when it's among them: no query per save for the parent.
        if update_fields is None:
            self.full_clean(validate_unique=False, validate_constraints=False)
        else:
            fields = set(update_fields)
            self.clean_fields(
                exclude=[f.name for f in self._meta.fields if f.name not in fields]
            )
            if fields & self.TREE_FIELDS:
                self.clean()
        # Only a doc may be without a title (its first line, specs/files.md)
        checked = update_fields is None or "title" in update_fields
        if checked and not self.title and self.kind != Kind.DOC:
            field = self._meta.get_field("title")
            raise ValidationError({"title": field.error_messages["blank"]})
        super().save(*args, update_fields=update_fields, **kwargs)


class Detail(models.Model):
    """Shares the item's primary key"""

    item = models.OneToOneField(
        Item,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="%(class)s",
        verbose_name=_("item"),
    )

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.item)


class Editing(models.Model):
    """Somebody has the item's edit form open (specs/editor.md): set when
    the form opens, renewed by it every minute, gone when it's saved or
    cancelled; it counts for ``biwak.items.editing.TTL`` after the last
    renewal. Transient, so not in the audit log. ``comment``: the edit form
    of one of the item's comments, which holds only that comment's boxes
    (verification round 12)."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="editing")
    comment = models.ForeignKey(
        "Comment", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["item", "user"],
                condition=models.Q(comment=None),
                name="editing_unique",
            ),
            models.UniqueConstraint(
                fields=["comment", "user"],
                condition=models.Q(comment__isnull=False),
                name="editing_comment_unique",
            ),
        ]
        indexes = [models.Index(fields=["seen_at"])]

    def __str__(self):
        return f"{self.user} edits {self.item}"


class Checklist(models.Model):
    """For details whose text may have a task list (specs/editor.md): the
    count is stored when the text is saved, so rows show it without parsing
    anything. ``checklist_text`` names the text field."""

    checklist_text = "content"
    checklist_done = models.PositiveSmallIntegerField(default=0, editable=False)
    checklist_total = models.PositiveSmallIntegerField(default=0, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, update_fields=None, **kwargs):
        from biwak.richtext import checklists

        if update_fields is None or self.checklist_text in update_fields:
            self.checklist_done, self.checklist_total = checklists.count(
                getattr(self, self.checklist_text)
            )
            if update_fields is not None:
                update_fields = [
                    *update_fields,
                    "checklist_done",
                    "checklist_total",
                ]
        super().save(*args, update_fields=update_fields, **kwargs)


class TodoList(Detail):
    class View(models.TextChoices):
        LIST = "list", _("list")
        BOARD = "board", _("board")

    description = models.TextField(_("description"), blank=True)
    view = models.CharField(
        _("view"), max_length=10, choices=View.choices, default=View.LIST
    )

    class Meta:
        verbose_name = _("to-do list")
        verbose_name_plural = _("to-do lists")


# To-dos untouched this many days are stale (specs/stale-todos.md, decided
# 2026-11-26); a group may keep its to-dos for a year instead
STALE_AFTER = 90
STALE_AFTER_LONG = 365


class Group(models.Model):
    """A heading within a list; not an item (specs/core.md). To-dos point at
    it and are ordered within it; ungrouped to-dos come first."""

    todolist = models.ForeignKey(
        TodoList,
        on_delete=models.CASCADE,
        related_name="groups",
        verbose_name=_("to-do list"),
    )
    title = models.CharField(_("title"), max_length=200)
    position = models.PositiveIntegerField(_("position"), default=0)
    # Tells groups apart on the list and the board; none unless chosen
    # (specs/core.md, "Group colors")
    color = models.CharField(
        _("color"),
        max_length=10,
        blank=True,
        choices=Color,
        help_text=_("Marks the group's card and heading."),
    )
    # Days without activity before its to-dos are stale and get marked
    # obsolete after a warning: STALE_AFTER or, for a backlog,
    # STALE_AFTER_LONG (specs/stale-todos.md)
    stale_after = models.PositiveSmallIntegerField(
        _("stale after days"), default=STALE_AFTER
    )

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = _("group")
        verbose_name_plural = _("groups")

    def __str__(self):
        return self.title

    @property
    def color_label(self):
        """The color's name, empty without a color (``{% project_dot %}``)"""
        return self.get_color_display() if self.color else ""


class Assignment(models.Model):
    """Somebody assigned to a to-do, and who assigned them
    (specs/todos.md, "Assignees"). ``assigned_by`` is empty for
    assignments from before it was stored, imported ones and people who
    were deleted since."""

    todo = models.ForeignKey("Todo", on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("assigned by"),
    )
    assigned_at = models.DateTimeField(_("assigned at"), default=timezone.now)

    class Meta:
        # The table the automatic many-to-many one had
        db_table = "items_todo_assignees"
        constraints = [
            models.UniqueConstraint(
                fields=["todo", "user"], name="items_assignment_todo_user_uniq"
            )
        ]

    def __str__(self):
        return f"{self.user_id} on {self.todo_id}"


class Todo(Checklist, Detail):
    checklist_text = "notes"
    notes = models.TextField(_("notes"), blank=True)
    group = models.ForeignKey(
        Group,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="todos",
        verbose_name=_("group"),
    )
    starts_on = models.DateField(_("starts on"), null=True, blank=True)
    due_on = models.DateField(_("due on"), null=True, blank=True)
    completed_at = models.DateTimeField(_("completed at"), null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("completed by"),
    )
    # Completed as obsolete, not done (specs/stale-todos.md): by hand, or
    # by Biwak after a warning (``completed_by`` empty)
    obsolete = models.BooleanField(_("obsolete"), default=False)
    # Warned it'll be marked obsolete (specs/stale-todos.md); activity
    # after it clears it
    stale_warned_at = models.DateTimeField(
        _("stale warning at"), null=True, blank=True, editable=False
    )
    assignees = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="Assignment",
        through_fields=("todo", "user"),
        blank=True,
        related_name="assigned_todos",
        verbose_name=_("assignees"),
    )
    # Recurrence (specs/todos.md): an RRULE (biwak.schedules), empty for
    # none; completing creates the next to-do
    recurrence = models.CharField(_("repeats"), max_length=200, blank=True)
    recurrence_ends_on = models.DateField(_("repeats until"), null=True, blank=True)
    # The date the series counts from (decided 2026-11-28 by the user,
    # verification round 2): the due date when the rule was set, carried to
    # the next one, so postponing one doesn't shift the rest
    recurrence_anchor = models.DateField(
        _("repeats counting from"), null=True, blank=True, editable=False
    )
    # How many more to-dos are created after this one, None: no limit
    recurrence_count = models.PositiveIntegerField(
        _("repeats left"), null=True, blank=True
    )
    previous = models.ForeignKey(
        Item,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="following",
        verbose_name=_("previous"),
    )

    class Meta:
        verbose_name = _("to-do")
        verbose_name_plural = _("to-dos")

    @property
    def is_completed(self):
        return self.completed_at is not None

    @property
    def stale_after(self):
        """The days without activity after which it's stale: its group's"""
        return self.group.stale_after if self.group_id else STALE_AFTER

    @property
    def recurrence_description(self):
        return schedules.describe(self.recurrence)


class StaleWarning(models.Model):
    """A person to warn that a to-do will be marked obsolete
    (specs/stale-todos.md): written by the daily run, mailed by
    ``send_mails`` (one mail per person and day), or dropped"""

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
        verbose_name=_("to-do"),
    )
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Mailed, or dropped (no mails, away, kept meanwhile)
    sent_at = models.DateTimeField(_("sent at"), null=True, blank=True)
    # Warned as a watcher of the to-do's list (``stale.recipients()``'
    # fallback): not named once they stop watching it
    watching = models.BooleanField(_("watching the list"), default=False)
    # The list they were warned as watchers of: what counts, wherever the
    # to-do is now (a risk of verification round 20, decided 2026-12-08);
    # empty for warnings from before, the to-do's list then
    todolist = models.ForeignKey(
        Item,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("list"),
    )

    class Meta:
        indexes = [
            models.Index(
                fields=["user"],
                condition=models.Q(sent_at__isnull=True),
                name="unsent_stale_warnings",
            )
        ]
        verbose_name = _("stale warning")
        verbose_name_plural = _("stale warnings")

    def __str__(self):
        return f"{self.user}: {self.item}"


class MessageCategory(models.Model):
    """One list for the installation, edited by admins (specs/files.md)"""

    name = models.CharField(_("name"), max_length=100)
    emoji = models.CharField(_("emoji"), max_length=20, blank=True)
    position = models.PositiveIntegerField(_("position"), default=0)

    class Meta:
        ordering = ["position", "name", "pk"]
        verbose_name = _("message category")
        verbose_name_plural = _("message categories")

    def __str__(self):
        return f"{self.emoji} {self.name}".strip()


class Message(Checklist, Detail):
    content = models.TextField(_("content"), blank=True)
    category = models.ForeignKey(
        MessageCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="messages",
        verbose_name=_("category"),
    )
    # Pinned for everybody, by staff; the latest pinned first. Kept when
    # the message is trashed, so restoring brings the pin back.
    pinned_at = models.DateTimeField(_("pinned at"), null=True, blank=True)
    # The later of posting and the latest comment, for the board's "Latest
    # update" order (specs/files.md); edits don't count. Kept by
    # ``operations.refresh_message_activity()``.
    last_activity_at = models.DateTimeField(
        _("last activity at"), default=timezone.now, editable=False
    )
    # Who wrote the latest comment, shown in that order
    last_commenter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
        verbose_name=_("last commenter"),
    )

    class Meta:
        verbose_name = _("message")
        verbose_name_plural = _("messages")

    @property
    def is_pinned(self):
        return self.pinned_at is not None


class Folder(Detail):
    # The order of its contents for everybody (specs/files.md, "Folders")
    ordering = models.CharField(
        _("order"),
        max_length=20,
        choices=FilesOrdering,
        default=FilesOrdering.ALPHABETICAL,
        editable=False,
    )

    # Tells folders apart on their tile and page; none unless chosen
    # (specs/files.md, "Folder colors")
    color = models.CharField(
        _("color"),
        max_length=10,
        blank=True,
        choices=Color,
        help_text=_("Tints the folder's tile and icon."),
    )

    class Meta:
        verbose_name = _("folder")
        verbose_name_plural = _("folders")


class Doc(Checklist, Detail):
    content = models.TextField(_("content"), blank=True)
    # Edited live (specs/collaboration.md); read-only for everybody until
    # staff turn it off
    read_only = models.BooleanField(_("read-only"), default=False)
    # A doc begun as a draft asks its creator once, at the first "Done",
    # whom to tell (specs/files.md, "Docs")
    tell_pending = models.BooleanField(
        _("telling people pending"), default=False, editable=False
    )

    class Meta:
        verbose_name = _("doc")
        verbose_name_plural = _("docs")


class DocVersion(models.Model):
    """What a doc said at some point; the newest equals the doc's content"""

    doc = models.ForeignKey(
        Doc,
        on_delete=models.CASCADE,
        related_name="versions",
        verbose_name=_("doc"),
    )
    title = models.CharField(_("title"), max_length=500, blank=True)
    content = models.TextField(_("content"), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name=_("created by"),
    )
    # Others whose typing was merged into it: a whole-text save from an
    # older version would overwrite their typing too (specs/files.md)
    coauthors = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="+",
        verbose_name=_("co-authors"),
    )
    # "Save as a version": the next save doesn't update it
    kept = models.BooleanField(_("kept"), default=False)
    # Who typed in it when: ``{person's ID: the version's ID their last save
    # made}`` (a save updating the version makes a new row), so a whole-text
    # save from an older version is refused only for typing of others
    # since (found 2026-11-28, verification round 2). Empty for versions
    # from before; their creator and co-authors count then.
    saves = models.JSONField(_("saves"), default=dict, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Its window over, the doc's files no text uses marked unused once
    # (``files.operations.mark_unused_docs()``, fairy_tasks)
    files_checked = models.BooleanField(
        _("files checked"), default=False, editable=False
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            # The nightly job's versions to check
            models.Index(
                fields=["created_at"],
                name="items_docversion_unchecked",
                condition=models.Q(files_checked=False),
            ),
        ]
        verbose_name = _("doc version")
        verbose_name_plural = _("doc versions")

    def __str__(self):
        return f"{self.title or _('Untitled')} ({self.created_at:%Y-%m-%d %H:%M})"


class Upload(Checklist, Detail):
    """The detail of a file; its versions (``biwak.files.models.FileVersion``)
    hold the files themselves, the newest is the current one"""

    checklist_text = "description"

    description = models.TextField(_("description"), blank=True)

    class Meta:
        verbose_name = _("file")
        verbose_name_plural = _("files")


class Comment(models.Model):
    """On to-dos, messages and docs; visible wherever the item is"""

    item = models.ForeignKey(
        Item,
        on_delete=models.CASCADE,
        related_name="comments",
        verbose_name=_("item"),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name=_("author"),
    )
    # Empty once deleted (``deleted_at``)
    content = models.TextField(_("content"), blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    # Every change of the text, ticking a box too
    updated_at = models.DateTimeField(_("updated at"), default=timezone.now)
    # The author's last edit ("edited" on the page), not ticking boxes
    # (decided 2026-12-02, GitHub issue #12, specs/core.md)
    edited_at = models.DateTimeField(_("edited at"), null=True, blank=True)
    # Deleted by its author: the row stays, the text, reactions and
    # attachments go (decided 2026-12-02)
    deleted_at = models.DateTimeField(_("deleted at"), null=True, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = _("comment")
        verbose_name_plural = _("comments")

    def __str__(self):
        return f"{self.author} on {self.item}"

    def save(self, *args, **kwargs):
        self.full_clean(validate_unique=False, validate_constraints=False)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        """The item's page at the comment (an answer's page is at the
        answer otherwise)"""
        return f"{self.item.get_absolute_url().split('#')[0]}#comment-{self.pk}"

    def clean(self):
        if not self.item.is_commentable:
            raise ValidationError(_("Lists and folders have no comments."))
