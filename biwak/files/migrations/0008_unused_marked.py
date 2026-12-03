import re

from django.db import migrations
from django.utils import timezone


# As of this migration, kept here: the app's code changes later
# (``files.models.REFERENCE``, ``items.operations.TEXT_FIELDS``)
REFERENCE = re.compile(r"attachment:([abcdefghijklmnopqrstuvwxyz0123456789]{16})")
TEXT_FIELDS = {
    "todo": ("items", "Todo", "notes"),
    "message": ("items", "Message", "content"),
    "file": ("items", "Upload", "description"),
    "answer": ("checkins", "Answer", "content"),
    "list": ("items", "TodoList", "description"),
}


def mark(apps, schema_editor):
    """Marks the attachments no text of their item uses as unused since
    now, so ``delete_unused()`` deletes them a day later (decided
    2026-12-03 by the user, the risks after verification round 14: files
    edited out of to-dos, messages, comments, answers, lists and files'
    descriptions before then were never marked). The texts as
    ``items.operations.texts_of()`` reads them: the item's own and its
    comments. Not docs: their typing not saved yet is a Yjs state only the
    app reads; their versions are unchecked (``DocVersion.files_checked``),
    so ``files.operations.mark_unused_docs()`` reads each once, the next
    night. ``delete_unused()`` reads the texts again before deleting."""
    Attachment = apps.get_model("files", "Attachment")
    Comment = apps.get_model("items", "Comment")
    Item = apps.get_model("items", "Item")
    now = timezone.now()
    items = (
        Attachment.objects
        .filter(item__isnull=False, unused_since=None)
        .exclude(item__kind="doc")
        .order_by("item")
        .values_list("item", flat=True)
        .distinct()
    )
    kinds = dict(Item.objects.filter(pk__in=items).values_list("pk", "kind"))
    for pk, kind in sorted(kinds.items()):
        texts = list(Comment.objects.filter(item=pk).values_list("content", flat=True))
        if kind in TEXT_FIELDS:
            app, model, field = TEXT_FIELDS[kind]
            texts += (
                apps
                .get_model(app, model)
                .objects.filter(item=pk)
                .values_list(field, flat=True)
            )
        used = {key for text in texts for key in REFERENCE.findall(text or "")}
        Attachment.objects.filter(item=pk, unused_since=None).exclude(
            key__in=used
        ).update(unused_since=now)


class Migration(migrations.Migration):
    dependencies = [
        ("files", "0007_attachment_unused_since"),
        ("items", "0031_doc_version_files_checked"),
        ("checkins", "0009_imported_occurrences"),
    ]

    operations = [
        migrations.RunPython(mark, migrations.RunPython.noop, elidable=True),
    ]
