"""The item history leaves out the import's own stamping right after
creating an imported item (decided 2026-11-28 by the user, verification
round 2; specs/auditing.md)"""

from django.db.models import F
from django.utils import timezone

from biwak.accounts.middleware import set_user_name
from biwak.activity.history import history
from biwak.audit.models import IMPORT_USER_NAME, LoggedAction
from biwak.importer.test_importer import ImportCase
from biwak.items import operations as ops


class ImportedHistoryTest(ImportCase):
    def setUp(self):
        super().setUp()
        LoggedAction.objects.all().delete()
        set_user_name(IMPORT_USER_NAME)
        self.addCleanup(set_user_name, "manage.py test")

    def labels(self, item):
        return [(c.label, c.user_name or str(c.user)) for c in history(item, self.ada)]

    def test_created_and_assigned_without_the_stamping(self):
        self.run_import()
        item = self.item("Pick a camp date")
        self.assertEqual(
            self.labels(item),
            [("Assigned", IMPORT_USER_NAME), ("Created", IMPORT_USER_NAME)],
        )

    def test_later_changes_show(self):
        self.run_import()
        item = self.item("Pick a camp date")
        # A person's change afterwards, then the import's again
        set_user_name(self.ada)
        ops.reopen(item, actor=self.ada)
        set_user_name(IMPORT_USER_NAME)
        ops.complete(item, actor=self.ada)
        self.assertEqual(
            [label for label, _who in self.labels(item)][:2], ["Completed", "Reopened"]
        )

    def test_a_later_run_shows(self):
        self.run_import()
        item = self.item("Pick a camp date")
        # The audit log has the database's time: the run an hour ago
        LoggedAction.objects.update(
            created_at=F("created_at") - timezone.timedelta(hours=1)
        )
        ops.reopen(item, actor=self.ada)
        self.assertEqual(self.labels(item)[0], ("Reopened", IMPORT_USER_NAME))

    def test_only_the_imports_own(self):
        set_user_name("manage.py something")
        self.run_import()
        labels = [label for label, _who in self.labels(self.item("Pick a camp date"))]
        self.assertIn("Completed", labels)
