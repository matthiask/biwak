from django.apps import AppConfig


class ImporterConfig(AppConfig):
    name = "biwak.importer"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from biwak.importer.models import twins
        from biwak.items import operations

        # The "(internal)" twins follow their originals into the trash
        operations.FOLLOWERS.append(twins)
