from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class ProjectsConfig(AppConfig):
    name = "biwak.projects"
    verbose_name = _("projects")

    def ready(self):
        from django.conf import settings

        from biwak.projects.locks import install_judging, install_logging

        install_logging()
        install_judging()
        if settings.CHECK_LOCK_ORDER:
            from biwak.projects.locks import install_order_check

            install_order_check()
