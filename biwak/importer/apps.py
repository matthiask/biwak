from django.apps import AppConfig


class ImporterConfig(AppConfig):
    name = "biwak.importer"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from biwak.importer.models import list_merged, twins
        from biwak.items import operations

        # The "(internal)" twins follow their originals into the trash
        operations.FOLLOWERS.append(twins)
        # The import follows a list merged in Biwak
        operations.LISTS_MERGED.append(list_merged)
