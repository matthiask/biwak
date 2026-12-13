"""Check-in questions', folders' and answers' titles get ``Mention`` rows
(decided 2026-12-13 by the user, verification round 28: search found
them by the stored labels only). Those made before get them silently,
nobody told or subscribed: questions' and folders' as their creator's
save would have stored them (who sees the item and whom the creator may
know), answers' their question's, as ``copied`` (``mentions.carried()``).
Only items with the syntax in their title; templates store none."""

from django.db import migrations


def stored(apps, schema_editor):
    # Asked of the model as it is at this migration: a new database has
    # nothing to store, and today's models (below) may have columns it
    # doesn't have yet
    if not (
        apps
        .get_model("items", "Item")
        .objects.filter(kind__in=["question", "folder"], title__contains="](person:")
        .exists()
    ):
        return

    from biwak.activity import mentions
    from biwak.activity.models import Mention
    from biwak.items.models import Item, Kind

    items = (
        Item.objects
        .filter(kind__in=[Kind.QUESTION, Kind.FOLDER], title__contains="](person:")
        .exclude(project__is_template=True)
        .select_related("project", "creator")
    )
    for item in items.iterator():
        ids = mentions.mentioned_ids(item.title, markdown=False)
        people = mentions.known_to(
            mentions.mentionable_people(item).filter(pk__in=ids),
            item.project,
            item.creator,
        )
        Mention.objects.bulk_create(
            [Mention(item=item, user=user) for user in people],
            ignore_conflicts=True,
        )
        if item.kind == Kind.QUESTION:
            answers = Item.objects.filter(parent=item, kind=Kind.ANSWER)
            mentions.carried(
                item,
                [
                    (answer, answer.answer.content)
                    for answer in answers.select_related("answer")
                ],
            )


class Migration(migrations.Migration):
    dependencies = [
        ("activity", "0037_mention_copied"),
        ("accounts", "0038_user_accent_lake"),
        ("checkins", "0012_resumed_at"),
        ("items", "0038_doc_titles_with_mentions"),
        ("projects", "0008_merged_at"),
    ]

    operations = [migrations.RunPython(stored, migrations.RunPython.noop)]
