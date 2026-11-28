"""A repeating series counts from its own date (specs/todos.md, decided
2026-11-28 by the user, verification round 2): existing ones from their
due date, as they did"""

from django.db import migrations, models
from django.db.models import F


def forwards(apps, schema_editor):
    Todo = apps.get_model("items", "Todo")
    Todo.objects.exclude(recurrence="").filter(
        recurrence_anchor__isnull=True, due_on__isnull=False
    ).update(recurrence_anchor=F("due_on"))


class Migration(migrations.Migration):
    dependencies = [("items", "0026_doc_version_kept")]

    operations = [
        migrations.AddField(
            model_name="todo",
            name="recurrence_anchor",
            field=models.DateField(
                blank=True,
                editable=False,
                null=True,
                verbose_name="repeats counting from",
            ),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
