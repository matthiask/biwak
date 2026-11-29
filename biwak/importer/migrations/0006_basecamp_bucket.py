"""The Basecamp project (bucket) a recording came from (decided 2026-11-29
by the user, verification round 4, specs/import-basecamp.md): only its
listings decide whether the recording is missing there. Filled where it
can be told: a project's or template's own ID; an item's (a group's: its
list's) from the project it was in before its (or its top-level
ancestor's) first move to another project, else its project's."""

from django.db import migrations, models


PROJECTS = ("Project", "Template")


def forwards(apps, schema_editor):
    ImportedObject = apps.get_model("importer", "ImportedObject")
    ContentType = apps.get_model("contenttypes", "ContentType")
    Item = apps.get_model("items", "Item")
    Group = apps.get_model("items", "Group")
    Event = apps.get_model("activity", "Event")
    ImportedObject.objects.filter(basecamp_type__in=PROJECTS).update(
        basecamp_bucket=models.F("basecamp_id")
    )
    try:
        item_type = ContentType.objects.get(app_label="items", model="item")
        group_type = ContentType.objects.get(app_label="items", model="group")
        project_type = ContentType.objects.get(app_label="projects", model="project")
    except ContentType.DoesNotExist:
        return  # A fresh database: nothing imported
    buckets = dict(
        ImportedObject.objects.filter(
            basecamp_type__in=PROJECTS, content_type=project_type
        ).values_list("object_id", "basecamp_id")
    )
    if not buckets:
        return
    items = {
        pk: (parent, project)
        for pk, parent, project in Item.objects.values_list(
            "pk", "parent_id", "project_id"
        )
    }
    first_move = {}
    for item_id, data in (
        Event.objects
        .filter(action="moved", item__isnull=False)
        .order_by("created_at", "pk")
        .values_list("item_id", "data")
    ):
        if "from_project_id" in data:
            first_move.setdefault(item_id, data["from_project_id"])

    def bucket(pk):
        if pk not in items:
            return None
        project = items[pk][1]
        seen = set()
        while pk is not None and pk not in seen:
            seen.add(pk)
            if pk in first_move:
                project = first_move[pk]
                break
            pk = items.get(pk, (None, None))[0]
        return buckets.get(project)

    lists = dict(Group.objects.values_list("pk", "todolist_id"))
    changed = []
    for mapped in ImportedObject.objects.filter(
        basecamp_bucket=None, content_type__in=[item_type, group_type]
    ):
        pk = mapped.object_id
        if mapped.content_type_id == group_type.pk:
            pk = lists.get(pk)
        if (found := bucket(pk)) is not None:
            mapped.basecamp_bucket = found
            changed.append(mapped)
    ImportedObject.objects.bulk_update(changed, ["basecamp_bucket"], batch_size=1000)


class Migration(migrations.Migration):
    dependencies = [
        ("importer", "0005_answers_authors_asked"),
        ("activity", "0026_notification_waiting_since"),
        ("items", "0028_doc_version_saves"),
        ("projects", "0006_project_is_template"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="importedobject",
            name="basecamp_bucket",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
