r"""Group titles 0034 made from a mention whose label was an address (or
the local part of a person without a name) get the neutral name instead
("Ask @Someone at Example Ltd", ``mentions.written_label()``), as headings
give since (found 2026-12-08, verification round 21: 0034 left the
address in titles clients read). The audit log keeps each title before
0034 with the person's ID (its rows by "manage.py migrate",
specs/auditing.md); only titles still exactly as 0034 left them change.
Also a title 0034 ran together from an escaped "\[@" to a later mention
(0036). In the installation's language, as nobody's request reads it.
Groups made from headings after 0034 kept the label alone ("Ask @zed"),
without the person's ID: not guessed from the local part (any word after
an "@" could be one), they stay."""

from importlib import import_module

from django.conf import settings
from django.db import migrations
from django.utils import translation
from django.utils.translation import gettext


# The field's length (``Group.title``)
GROUP_LENGTH = 200


class _Person:
    """What ``names.mention_label()`` reads of a person, from the
    migration's model (``User.someone()``)"""

    def __init__(self, user):
        self.email = user.email
        self.full_name = user.full_name
        self.short_name = user.short_name
        self.organization = user.organization

    def someone(self):
        if self.organization is not None:
            return gettext("Someone at %(organization)s") % {
                "organization": self.organization.name
            }
        return gettext("Someone")


def made_by_0034(title, pattern):
    from biwak.activity.mentions import clean_label

    return pattern.sub(lambda m: "@" + clean_label(m[1]).replace("\\", ""), title)


def neutral(title, people):
    """``title`` (with the syntax) as a group's title: a mention is its
    label, an address the neutral name (``people``: ``{ID: _Person}``)"""
    from biwak.activity.mentions import MENTION, clean_label, written_label

    def label(match):
        written = clean_label(match[1]).replace("\\", "")
        if person := people.get(int(match[2])):
            written = written_label(person, written)
        return f"@{written}"

    return MENTION.sub(label, title)[:GROUP_LENGTH].strip()


def neutral_titles(apps, schema_editor):
    from biwak.activity.mentions import mentioned_ids

    restored = import_module("biwak.items.migrations.0036_mention_labels_restored")
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('audit_logged_actions') IS NOT NULL")
        if not cursor.fetchone()[0]:
            return
        cursor.execute(
            """
            SELECT row_data -> 'id', row_data -> 'title', changed_fields -> 'title'
            FROM audit_logged_actions
            WHERE table_name = 'items_group' AND action = 'U'
            AND user_name LIKE 'manage.py migrate%%'
            AND exist(changed_fields, 'title')
            ORDER BY event_id
            """
        )
        rows = cursor.fetchall()
    Group = apps.get_model("items", "Group")
    User = apps.get_model("accounts", "User")
    with translation.override(settings.LANGUAGE_CODE):
        for pk, old, made in rows:
            if old is None or made is None:
                continue
            if made_by_0034(old, restored.MENTION_BEFORE) != made:
                continue
            people = {
                user.pk: _Person(user)
                for user in User.objects.filter(
                    pk__in=mentioned_ids(old)
                ).select_related("organization")
            }
            if (title := neutral(old, people)) and title != made:
                Group.objects.filter(pk=pk, title=made).update(title=title)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0035_email_unique_ignoring_case"),
        ("items", "0036_mention_labels_restored"),
    ]

    operations = [
        migrations.RunPython(neutral_titles, migrations.RunPython.noop),
    ]
