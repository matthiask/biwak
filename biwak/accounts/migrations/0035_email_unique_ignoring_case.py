from django.db import migrations, models
from django.db.models import Count
from django.db.models.functions import Lower


def check_case_twins(apps, schema_editor):
    """Stops with the addresses differing only in case: merge those accounts
    first (decided 2026-12-04 by the user, verification round 15)"""
    User = apps.get_model("accounts", "User")
    twins = list(
        User.objects
        .annotate(lower=Lower("email"))
        .values("lower")
        .annotate(count=Count("pk"))
        .filter(count__gt=1)
        .order_by("lower")
        .values_list("lower", flat=True)
    )
    if not twins:
        return
    lines = [
        f"{lower}: "
        + ", ".join(
            sorted(
                User.objects.filter(email__iexact=lower).values_list("email", flat=True)
            )
        )
        for lower in twins
    ]
    raise RuntimeError(
        "Addresses must be unique ignoring case, but these accounts' addresses"
        " differ only in case; merge or change them first, then migrate"
        " again:\n" + "\n".join(lines)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0034_invitation_message"),
        ("organizations", "0009_short_kind_labels"),
    ]

    operations = [
        migrations.RunPython(check_case_twins, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="user",
            name="email",
            field=models.EmailField(
                error_messages={
                    "unique": "Another account has this address already (capitals"
                    " don't count)."
                },
                max_length=254,
                unique=True,
                verbose_name="email",
            ),
        ),
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                Lower("email"),
                name="accounts_user_email_ci",
                violation_error_code="email_taken",
                violation_error_message="Another account has this address already"
                " (capitals don't count).",
            ),
        ),
    ]
