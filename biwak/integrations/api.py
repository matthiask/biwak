"""Integrations (``biwak integrations``, ``biwak integration-tokens``,
specs/integrations.md): admins only, the pages' rules; 404 for clients,
externals and integrations, 403 for other staff"""

import datetime as dt
from typing import Literal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext as _
from ninja import Field, File, Router, Schema, Status, UploadedFile
from ninja.errors import HttpError

from biwak.accounts import operations as accounts_ops
from biwak.accounts.models import APIToken
from biwak.api_conventions import PersonOut, absolute, person_out
from biwak.integrations import operations as ops
from biwak.organizations import activation
from biwak.projects.models import Project


router = Router(tags=["integrations"])


def admins_only(request):
    if not ops.can_manage(request.user):
        if not request.user.sees_all_access:
            raise HttpError(404, _("Not found."))
        raise HttpError(403, _("Only admins manage integrations."))


def integration_for(request, pk):
    admins_only(request)
    return get_object_or_404(ops.integrations(), pk=pk)


def changing(function, *args, **kwargs):
    """The operation, a refusal (an empty name, an image it can't read) a
    400"""
    try:
        return function(*args, **kwargs)
    except ValidationError as exc:
        raise HttpError(400, " ".join(exc.messages)) from exc
    except accounts_ops.InvalidImage as exc:
        raise HttpError(400, str(exc)) from exc


class IntegrationTokenOut(Schema):
    id: int
    integration_id: int
    title: str
    access: Literal["read", "write"]
    created_at: dt.datetime
    created_by: PersonOut | None = Field(
        description="The admin who made it; null when they were deleted."
    )
    last_used_on: dt.date | None = Field(
        description="The day of its last use in the installation's time zone;"
        " null when never used."
    )


def token_out(token):
    return {
        "id": token.pk,
        "integration_id": token.user_id,
        "title": token.title,
        "access": token.access,
        "created_at": token.created_at,
        "created_by": person_out(token.created_by),
        "last_used_on": token.last_used_on,
    }


class IntegrationProjectOut(Schema):
    id: int
    name: str
    url: str | None = Field(description="Null where you can't open the project.")


class IntegrationOut(PersonOut):
    url: str
    projects: list[IntegrationProjectOut]
    tokens: list[IntegrationTokenOut]


def integration_out(integration, viewer):
    opened = set(Project.objects.accessible_to(viewer).values_list("pk", flat=True))
    projects = Project.objects.filter(
        memberships__user=integration, is_template=False
    ).order_by(Lower("name"), "pk")
    return person_out(integration) | {
        "url": absolute(reverse("integration", args=[integration.pk])),
        "projects": [
            {
                "id": project.pk,
                "name": project.name,
                "url": absolute(project.get_absolute_url())
                if project.pk in opened
                else None,
            }
            for project in projects
        ],
        "tokens": [token_out(token) for token in ops.tokens(integration)],
    }


@router.get("integrations/", response=list[IntegrationOut])
def integration_list(request, *, inactive: bool = False):
    """The active integrations by name; ``inactive``: the deactivated ones"""
    admins_only(request)
    return [
        integration_out(integration, request.user)
        for integration in ops
        .integrations()
        .filter(is_active=not inactive)
        .order_by(Lower("full_name"), "pk")
    ]


class IntegrationIn(Schema):
    name: str = Field(description="What it shows as, e.g. Newsletter outreach.")


@router.post("integrations/", response={201: IntegrationOut})
def integration_create(request, data: IntegrationIn):
    """Adds an integration: an account for a tool, which can't sign in;
    add it to projects with ``POST projects/{id}/members/``"""
    admins_only(request)
    integration = changing(ops.create, name=data.name, actor=request.user)
    return Status(201, integration_out(integration, request.user))


@router.get("integrations/{integration_id}/", response=IntegrationOut)
def integration_detail(request, integration_id: int):
    return integration_out(integration_for(request, integration_id), request.user)


class IntegrationPatch(Schema):
    name: str | None = None


@router.patch("integrations/{integration_id}/", response=IntegrationOut)
def integration_update(request, integration_id: int, data: IntegrationPatch):
    """Renames it"""
    integration = integration_for(request, integration_id)
    if data.name is not None:
        integration = changing(
            ops.rename, integration, name=data.name, actor=request.user
        )
    return integration_out(integration, request.user)


@router.put("integrations/{integration_id}/image/", response=IntegrationOut)
def integration_image(request, integration_id: int, image: File[UploadedFile]):
    """Sets its image (multipart, field ``image``: JPEG, PNG or WebP, at
    most 5 MB and 50 megapixels)"""
    integration = integration_for(request, integration_id)
    integration = changing(
        ops.set_image,
        integration,
        image.read(accounts_ops.IMAGE_MAX_BYTES + 1),
        actor=request.user,
    )
    return integration_out(integration, request.user)


@router.delete("integrations/{integration_id}/image/", response=IntegrationOut)
def integration_image_remove(request, integration_id: int):
    """Removes its image: the plug is shown again"""
    integration = integration_for(request, integration_id)
    integration = ops.remove_image(integration, actor=request.user)
    return integration_out(integration, request.user)


def _activation(function, request, integration):
    try:
        function([integration], actor=request.user)
    except (activation.ActivationError, PermissionError) as exc:
        raise HttpError(400, str(exc)) from exc
    integration.refresh_from_db()
    return integration_out(integration, request.user)


@router.post("integrations/{integration_id}/deactivate/", response=IntegrationOut)
def integration_deactivate(request, integration_id: int):
    """Deactivates it: its tokens are revoked, what it did stays"""
    integration = integration_for(request, integration_id)
    return _activation(activation.deactivate, request, integration)


@router.post("integrations/{integration_id}/activate/", response=IntegrationOut)
def integration_activate(request, integration_id: int):
    """Activates it again; no token comes back"""
    integration = integration_for(request, integration_id)
    return _activation(activation.activate, request, integration)


@router.get("integrations/{integration_id}/tokens/", response=list[IntegrationTokenOut])
def token_list(request, integration_id: int):
    """Its tokens, the newest first; they never expire"""
    integration = integration_for(request, integration_id)
    return [token_out(token) for token in ops.tokens(integration)]


class TokenIn(Schema):
    title: str = Field(description="Where it's used, e.g. Workbench production.")
    access: Literal["read", "write"]


class TokenCreatedOut(IntegrationTokenOut):
    secret: str = Field(description="The token, only in this answer.")


@router.post("integrations/{integration_id}/tokens/", response={201: TokenCreatedOut})
def token_create(request, integration_id: int, data: TokenIn):
    """Makes a token; its secret is in this answer only"""
    integration = integration_for(request, integration_id)
    try:
        token, secret = changing(
            ops.create_token,
            integration,
            title=data.title,
            access=data.access,
            actor=request.user,
        )
    except PermissionDenied as exc:
        # Deactivated meanwhile
        raise HttpError(400, str(exc)) from exc
    return Status(201, token_out(token) | {"secret": secret})


@router.delete(
    "integrations/{integration_id}/tokens/{token_id}/", response=IntegrationTokenOut
)
def token_delete(request, integration_id: int, token_id: int):
    """Revokes a token: whatever uses it is refused from now on"""
    integration = integration_for(request, integration_id)
    token = get_object_or_404(
        APIToken.objects.select_related("created_by", "user"),
        pk=token_id,
        user=integration,
    )
    result = token_out(token)
    ops.revoke_token(token, actor=request.user)
    return result
