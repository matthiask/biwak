from django.urls import path

from biwak.integrations import views


urlpatterns = [
    path("integrations/", views.integration_list, name="integrations"),
    path("integrations/new/", views.integration_create, name="integration_create"),
    path("integrations/<int:pk>/", views.integration_detail, name="integration"),
    path(
        "integrations/<int:pk>/edit/", views.integration_edit, name="integration_edit"
    ),
    path(
        "integrations/<int:pk>/tokens/new/",
        views.token_create,
        name="integration_token_create",
    ),
    path(
        "integrations/<int:pk>/tokens/<int:token_pk>/revoke/",
        views.token_revoke,
        name="integration_token_revoke",
    ),
    path(
        "integrations/<int:pk>/deactivate/",
        views.integration_deactivate,
        name="integration_deactivate",
    ),
    path(
        "integrations/<int:pk>/activate/",
        views.integration_activate,
        name="integration_activate",
    ),
]
