import re

from django.contrib.postgres.fields import HStoreField
from django.db import models
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _


# The audit log's name of the Basecamp import (specs/auditing.md): the
# history leaves out its own stamping right after it created an item
IMPORT_USER_NAME = "Basecamp import"


def audit_user_id(user_name):
    """The person of ``user-<id>-<short name>``, else None. Not with ", "
    in it: several typists were logged by their short names joined so
    before 2026-11-29, and the first could look like ``user-<id>-`` (found
    2026-11-29, verification round 4); single names have no comma since
    (``set_user_name()``)."""
    match = re.search(r"^user-([0-9]+)-(?!.*, )", user_name or "")
    return int(match.groups()[0]) if match else None


def audit_user_ids(user_name):
    """The people of a name: one (``audit_user_id()``) or several typists
    (``users-5,7``, ``set_user_name()``); none for anything else (a job,
    and the short names several typists were logged by before 2026-11-29,
    which stay text)"""
    if match := re.fullmatch(r"users-([0-9]+(?:,[0-9]+)*)", user_name or ""):
        return [int(pk) for pk in match.groups()[0].split(",")]
    pk = audit_user_id(user_name)
    return [pk] if pk else []


class LoggedAction(models.Model):
    """Filled by the trigger in ``audit.sql``, see ``audit_audit_table()``"""

    ACTION_TYPES = (
        ("I", "INSERT"),
        ("U", "UPDATE"),
        ("D", "DELETE"),
        ("T", "TRUNCATE"),
    )

    event_id = models.IntegerField(primary_key=True)
    table_name = models.TextField()
    user_name = models.TextField(null=True)  # noqa: DJ001
    created_at = models.DateTimeField()
    action = models.CharField(max_length=1, choices=ACTION_TYPES)
    row_data = HStoreField(null=True)
    changed_fields = HStoreField(null=True)

    class Meta:
        managed = False
        db_table = "audit_logged_actions"
        ordering = ["event_id"]
        verbose_name = _("logged action")
        verbose_name_plural = _("logged actions")

    def __str__(self):
        return f"{self.get_action_display()} {self.table_name} by {self.user_name} at {self.created_at}"

    @cached_property
    def user_id(self):
        return audit_user_id(self.user_name)

    @cached_property
    def user_ids(self):
        return audit_user_ids(self.user_name)
