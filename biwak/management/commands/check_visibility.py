from django.core.mail import mail_admins
from django.core.management.base import BaseCommand

from biwak.items import visibility


class Command(BaseCommand):
    help = (
        "Compares the stored visibility of all items with the tree"
        " (specs/access.md) and every item's project with its parent's;"
        " mails admins about differences with --mail"
    )

    def add_arguments(self, parser):
        parser.add_argument("--mail", action="store_true")

    def handle(self, *args, **options):
        differences = visibility.check()
        projects = visibility.check_projects()
        if not differences and not projects:
            self.stdout.write("No differences.")
            return
        lines = [
            f"Item {item.pk} ({item.kind}, project {item.project_id}):"
            f" stored {stored}, expected {expected}"
            for item, stored, expected in differences
        ] + [
            f"Item {item.pk} ({item.kind}): in project {item.project_id},"
            f" its parent in {parent}"
            for item, parent in projects
        ]
        self.stdout.write("\n".join(lines))
        if options["mail"]:
            mail_admins(
                f"{len(lines)} items with wrong visibility or project",
                "\n".join(lines),
            )
