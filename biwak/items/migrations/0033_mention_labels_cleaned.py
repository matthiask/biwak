r"""Stored mention labels lose their backticks and backslashes (decided
2026-12-08 by the user, verification round 20: a label with a backtick
made code of the rest of its paragraph, files referenced there were never
linked and deleted). Labels only: the rest of the text stays as it is, and
so do mentions in code and "[@Bob\](person:1)", which is text. Every text
that can hold mentions: items' titles, lists' descriptions, to-dos' notes,
messages', docs' and their versions', comments' and check-in answers'
texts, files' descriptions. Updated row by row without touching
``updated_at``; the audit log names "manage.py migrate" (``PGAPPNAME``,
specs/auditing.md). Docs edited live follow their content (their state's
labels are written without them anyway, ``richtext/serialize.py``)."""

from django.db import migrations
from django.db.models import Q


TEXTS = [
    ("items", "Item", "title"),
    ("items", "TodoList", "description"),
    ("items", "Todo", "notes"),
    ("items", "Message", "content"),
    ("items", "Doc", "content"),
    ("items", "DocVersion", "title"),
    ("items", "DocVersion", "content"),
    ("items", "Upload", "description"),
    ("items", "Comment", "content"),
    ("checkins", "Answer", "content"),
]


def cleaned(text, pattern=None):
    r"""``text`` with its labels' backticks and backslashes left out; a
    mention starting in code isn't one. Again until nothing changes: a
    label's backtick can make code of the next mention. ``pattern``:
    the mentions' (``mentions.MENTION`` by default; 0036 passes the one
    this ran with, which matched from an escaped "\\[@")."""
    from biwak.activity.mentions import MENTION, clean_label
    from biwak.files.references import _code, _in

    pattern = pattern or MENTION

    for _round in range(20):
        ranges = _code(text)

        def label(match, ranges=ranges):
            clean = clean_label(match[1])
            if clean == match[1] or _in(ranges, match.start()):
                return match[0]
            return f"[@{clean}](person:{match[2]})"

        changed = pattern.sub(label, text)
        if changed == text:
            return text
        text = changed
    return text


def clean_labels(apps, schema_editor):
    for app, model_name, field in TEXTS:
        model = apps.get_model(app, model_name)
        rows = (
            model.objects
            .filter(**{f"{field}__contains": "](person:"})
            .filter(
                Q(**{f"{field}__contains": "`"}) | Q(**{f"{field}__contains": "\\"})
            )
            .values_list("pk", field)
        )
        for pk, text in rows.iterator(chunk_size=500):
            if (new := cleaned(text)) != text:
                model.objects.filter(pk=pk).update(**{field: new})


class Migration(migrations.Migration):
    dependencies = [
        ("checkins", "0011_tried_for"),
        ("items", "0032_stale_warning_watching"),
    ]

    operations = [
        migrations.RunPython(clean_labels, migrations.RunPython.noop),
    ]
