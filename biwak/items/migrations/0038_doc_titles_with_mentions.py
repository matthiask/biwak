r"""A doc's title keeps a mention's syntax and escapes the syntax that
isn't one (decided 2026-12-10 by the user, verification round 24,
``files.titles.doc_title()``): titles made before were the first line as
the one saving read it, a mention as the name they saw ("@quin" for
clients, the old name after a rename), the escaped syntax or one in code
as a mention. Docs whose stored title isn't what their text gives now
get it, and their newest version with them (it equals the doc); without
touching ``updated_at``. Only docs with the syntax in their first line
change: other titles come out the same."""

from django.db import migrations


def titles_again(apps, schema_editor):
    from biwak.files.titles import doc_title

    Doc = apps.get_model("items", "Doc")
    Item = apps.get_model("items", "Item")
    DocVersion = apps.get_model("items", "DocVersion")
    docs = Doc.objects.filter(content__contains="](person:").select_related("item")
    for doc in docs.iterator():
        title = doc_title(doc.content)
        if title == doc.item.title:
            continue
        newest = DocVersion.objects.filter(doc=doc).order_by("-created_at", "-pk")
        newest = newest.first()
        if newest is not None and newest.title == doc.item.title:
            DocVersion.objects.filter(pk=newest.pk).update(title=title)
        Item.objects.filter(pk=doc.pk).update(title=title)


class Migration(migrations.Migration):
    dependencies = [("items", "0037_group_titles_neutral_labels")]

    operations = [migrations.RunPython(titles_again, migrations.RunPython.noop)]
