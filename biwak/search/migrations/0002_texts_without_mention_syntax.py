from django.db import migrations


# The texts as the pages show them, never the mentions' syntax (decided
# 2026-12-11 by the user, verification round 26): ``[@Bob](person:12)`` is
# indexed as "@Bob", so "person" and the ID find nothing.
# ``biwak.search.queries.shown_vector()`` has to use the same expression;
# ``MENTION_SQL`` is copied here, so later changes there need a migration.
MENTION_SQL = r"\[@((?:[^][\n\\]|\\.)*)\]\(person:\d+\)"

TEXTS = [
    ("items_item", "title"),
    ("items_todolist", "description"),
    ("items_todo", "notes"),
    ("items_message", "content"),
    ("items_doc", "content"),
    ("items_upload", "description"),
    ("checkins_answer", "content"),
    ("items_comment", "content"),
]


def shown(column):
    return (
        f"to_tsvector('simple', regexp_replace({column}, '{MENTION_SQL}', '@\\1', 'g'))"
    )


def plain(column):
    return f"to_tsvector('simple', {column})"


class Migration(migrations.Migration):
    dependencies = [
        ("search", "0001_indexes"),
    ]

    operations = [
        migrations.RunSQL(
            [
                f"DROP INDEX search_{table}_{column}",
                (
                    f"CREATE INDEX search_{table}_{column} ON {table}"
                    f" USING gin ({shown(column)})"
                ),
            ],
            reverse_sql=[
                f"DROP INDEX search_{table}_{column}",
                (
                    f"CREATE INDEX search_{table}_{column} ON {table}"
                    f" USING gin ({plain(column)})"
                ),
            ],
        )
        for table, column in TEXTS
    ]
