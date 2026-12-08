r"""Texts 0033 changed by mistake get back what they said (decided
2026-12-08 by the user, verification round 21): its pattern matched from
an escaped "\[@" (or a label ending in a backslash) to the next mention on
the line and stripped the backticks between. The audit log keeps each
text before 0033 (its rows by "manage.py migrate", ``PGAPPNAME``,
specs/auditing.md): a text still exactly as 0033 left it gets the old
value cleaned the right way (``mentions.MENTION`` since). Updated row by
row without touching ``updated_at``. Doc versions aren't in the audit
log: what 0033 did to them stays. Nothing without the audit log's rows (a
new installation, a copy without them)."""

import re
from importlib import import_module

from django.db import migrations


# The pattern 0033 ran with (``mentions.MENTION`` until 2026-12-08)
MENTION_BEFORE = re.compile(r"\[@((?:[^\]\n\\]|\\.)*)\]\(person:(\d+)\)")


def restored(old, now):
    """What the text should be, or None to leave it: ``old`` (the text
    before 0033) cleaned the right way, if ``now`` is still what 0033 made
    of it and that differs"""
    migration = import_module("biwak.items.migrations.0033_mention_labels_cleaned")
    if old is None or now is None:
        return None
    if migration.cleaned(old, MENTION_BEFORE) != now:
        return None
    right = migration.cleaned(old)
    return right if right != now else None


def restore(apps, schema_editor):
    migration = import_module("biwak.items.migrations.0033_mention_labels_cleaned")
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('audit_logged_actions') IS NOT NULL")
        if not cursor.fetchone()[0]:
            return
    for app, model_name, field in migration.TEXTS:
        model = apps.get_model(app, model_name)
        column = model._meta.get_field(field).column
        pk_column = model._meta.pk.column
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT row_data -> %s, row_data -> %s, changed_fields -> %s
                FROM audit_logged_actions
                WHERE table_name = %s AND action = 'U'
                AND user_name LIKE 'manage.py migrate%%'
                AND exist(changed_fields, %s)
                ORDER BY event_id
                """,
                [pk_column, column, column, model._meta.db_table, column],
            )
            rows = cursor.fetchall()
        for pk, old, made in rows:
            if (right := restored(old, made)) is None:
                continue
            # Only where the text is still what 0033 left
            model.objects.filter(pk=pk, **{field: made}).update(**{field: right})


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0005_emptied_rows_deleted"),
        ("checkins", "0011_tried_for"),
        ("items", "0035_stale_warning_list"),
    ]

    operations = [
        migrations.RunPython(restore, migrations.RunPython.noop),
    ]
