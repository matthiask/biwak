from django.db import migrations, models
from django.db.models import Q


def fill_kind(apps, schema_editor):
    """From what was derived until now (decided 2026-11-28 by the user): the
    own one, external where staff belong to it, client otherwise"""
    Organization = apps.get_model("organizations", "Organization")
    User = apps.get_model("accounts", "User")
    Organization.objects.filter(is_own=True).update(kind="own")
    staff = User.objects.filter(is_client=False, organization__isnull=False).values(
        "organization"
    )
    Organization.objects.filter(is_own=False, pk__in=staff).update(kind="external")


def fill_is_own(apps, schema_editor):
    Organization = apps.get_model("organizations", "Organization")
    Organization.objects.filter(kind="own").update(is_own=True)


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0007_external_help_text"),
        ("accounts", "0012_organizations"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="organization", name="one_own_organization"
        ),
        migrations.AddField(
            model_name="organization",
            name="kind",
            field=models.CharField(
                choices=[
                    ("own", "your own organization"),
                    ("client", "client organization"),
                    ("external", "external organization"),
                ],
                default="client",
                help_text="A client organization has only clients, an external one only staff, who see only the projects they're members of; your own organization's staff see all-access projects.",
                max_length=20,
                verbose_name="kind",
            ),
        ),
        migrations.RunPython(fill_kind, fill_is_own),
        migrations.RemoveField(model_name="organization", name="is_own"),
        migrations.AddConstraint(
            model_name="organization",
            constraint=models.UniqueConstraint(
                condition=Q(kind="own"),
                fields=("kind",),
                name="one_own_organization",
            ),
        ),
    ]
