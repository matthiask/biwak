"""Groups made from headings with a mention since 2026-12-07 were titled
with the syntax, the person's ID in it ("Ask [@Bob](person:12)"): their
titles get the label instead ("Ask @Bob"), as headings give since
(decided 2026-12-08 by the user, verification round 20)."""

from django.db import migrations


def plain_titles(apps, schema_editor):
    from biwak.activity.mentions import MENTION, clean_label

    Group = apps.get_model("items", "Group")
    for group in Group.objects.filter(title__contains="](person:"):
        title = MENTION.sub(
            lambda m: "@" + clean_label(m[1]).replace("\\", ""), group.title
        )
        if title != group.title:
            Group.objects.filter(pk=group.pk).update(title=title)


class Migration(migrations.Migration):
    dependencies = [
        ("items", "0033_mention_labels_cleaned"),
    ]

    operations = [
        migrations.RunPython(plain_titles, migrations.RunPython.noop),
    ]
