"""Organizations (biwak orgs, specs/organizations.md): for the installation's
own staff, like the pages; the same operations"""

from typing import Annotated, Literal

from django.core.exceptions import ValidationError
from django.db.models import Count
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from ninja import Field, Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from biwak.accounts.models import User
from biwak.api_conventions import Date, PersonOut, Refused, absolute, ask, person_out
from biwak.organizations import activation, operations as org_ops
from biwak.organizations.models import Organization, normalize_name
from biwak.projects import operations as project_ops


router = Router(tags=["organizations"])


class OrganizationOut(Schema):
    id: int
    name: str
    domains: list[str]
    # "own", "client" (only clients) or "external" (only staff, externals),
    # stored (decided 2026-11-28): who fits into it
    kind: str
    # The own organization: its staff see all-access projects, staff of
    # the others (externals) only the projects they're members of; kept
    # for older CLIs, the same as kind "own"
    is_own: bool
    # How its people sign in (specs/sso.md): "codes", "sso_allowed" or
    # "sso_required", and the identity provider ("google", "microsoft" or
    # empty); changed by admins on the organization's page only
    signin: str
    idp: str
    # A code alone isn't enough for its people (specs/two-factor.md)
    requires_two_factor: bool
    people_count: int
    url: str


class OrganizationDetailOut(OrganizationOut):
    people: list[PersonOut]


def organization_out(org, *, people=False):
    count = getattr(org, "people_count", None)
    if count is None:
        count = org.people.count()
    out = {
        "id": org.pk,
        "name": org.name,
        "domains": org.domains,
        "kind": org.kind,
        "is_own": org.is_own,
        "signin": org.signin,
        "idp": org.sso,
        "requires_two_factor": org.two_factor_required,
        "people_count": count,
        "url": absolute(org.get_absolute_url()),
    }
    if people:
        out["people"] = [
            person_out(user)
            for user in org.people.select_related("organization").order_by(
                "full_name", "email"
            )
        ]
    return out


def managing(request):
    if not org_ops.can_manage(request.user):
        raise HttpError(403, _("Only staff manage organizations."))


def organization_for(request, pk):
    managing(request)
    return get_object_or_404(Organization, pk=pk)


def allowed(function, *args, **kwargs):
    """The operation, its ``PermissionError`` a 403"""
    try:
        return function(*args, **kwargs)
    except PermissionError as exc:
        raise HttpError(403, str(exc)) from exc


@router.get("organizations/", response=list[OrganizationOut])
def organization_list(request):
    """All organizations by name (own staff)"""
    managing(request)
    return [
        organization_out(org)
        for org in Organization.objects.annotate(people_count=Count("people")).order_by(
            Lower("name")
        )
    ]


def people_to_move(request, move_ids, domains, *, name, org=None, kind=None):
    """The people moving along into an organization getting new domains
    (decided 2026-11-23, ``org_ops.newcomers()``): those of ``move_ids``;
    without it a 400 asks about the people without an organization at the
    new domains, as the form does, if there are any the actor may move"""
    if move_ids is not None:
        move_ids = list(dict.fromkeys(move_ids))
        users = list(User.objects.filter(pk__in=move_ids))
        if len(users) != len(move_ids):
            raise HttpError(404, _("Not found."))
        return users
    if domains is None:
        return []
    found = org_ops.newcomers(
        org_ops.clean_domains(domains, instance=org),
        actor=request.user,
        org=org,
        kind=kind,
    )
    if found.movable:
        people = ", ".join(f"{user} ({user.pk})" for user in found.movable)
        raise HttpError(
            400,
            " ".join(
                part
                for part in [
                    found.question(normalize_name(name)),
                    _(
                        "%(people)s. Send the IDs of those who move along in"
                        " move_ids ([] for nobody)."
                    )
                    % {"people": people},
                    found.left_out(),
                ]
                if part
            ),
        )
    return []


# The own organization is marked in the Django admin
Kind = Literal["client", "external"]


class OrganizationIn(Schema):
    name: str
    # Who fits into it: only clients, or only staff (externals); without it
    # a client organization, as older CLIs created
    kind: Kind = "client"
    # e.g. ["example.org"]; free-mail domains are refused
    domains: list[str] = []
    # People without an organization with an address at one of the domains
    # who move into it; without it, a 400 asks when there are any
    # ([] for nobody)
    move_ids: list[int] | None = None


@router.post("organizations/", response={201: OrganizationDetailOut})
def organization_create(request, data: OrganizationIn):
    """A new organization; people without an organization at its domains
    move along with ``move_ids``"""
    managing(request)
    move = people_to_move(
        request, data.move_ids, data.domains, name=data.name, kind=data.kind
    )
    org = allowed(
        org_ops.create_organization,
        name=data.name,
        domains=data.domains,
        kind=data.kind,
        actor=request.user,
        move=move,
    )
    return Status(201, organization_out(org, people=True))


@router.get("organizations/{organization_id}/", response=OrganizationDetailOut)
def organization_detail(request, organization_id: int):
    return organization_out(organization_for(request, organization_id), people=True)


class OrganizationPatch(Schema):
    name: str | None = None
    # Only while everybody in it fits (400 naming who doesn't); an external
    # organization with staff becomes a client one with ``confirm``
    kind: Kind | None = None
    # Replaces the domains
    domains: list[str] | None = None
    # As when creating: people without an organization at a new domain
    move_ids: list[int] | None = None
    # Making the staff of an external organization clients: the key from
    # the 400 naming them (its ``send``), like merging lists (decided
    # 2026-11-30 by the user)
    confirm: str = ""


def _conversion_key(org, kind, confirm, *, changed=False):
    """The key of ``org_ops.conversion()`` (None without one), ``Refused``
    asking to send it as ``confirm`` unless it was, saying it changed
    when another was sent (or ``changed``)"""
    plan = org_ops.conversion(org, kind)
    if plan is None:
        return None
    # Refused before asking when it can't be done (verification round 12)
    org_ops.check_conversion(plan)
    key = plan.key()
    if changed or confirm != key:
        reason = plan.question()
        if changed or confirm:
            reason = f"{org_ops.ConversionChanged(plan).message} {reason}"
        raise Refused(
            ask(
                "confirm",
                reason,
                _("Send “confirm”: “%(key)s” to change it.") % {"key": key},
                value=key,
            )
        )
    return key


@router.patch("organizations/{organization_id}/", response=OrganizationDetailOut)
def organization_update(request, organization_id: int, data: OrganizationPatch):
    """Renames (once, for everybody), changes the kind and replaces the
    domains; people without an organization at a new domain move along with
    ``move_ids``. An external organization with staff in it becomes a
    client one making them all clients: without ``confirm`` a 400 naming
    them and saying what they lose, with the key to send as ``confirm``;
    with another key than the one now, the same 400 saying it changed."""
    org = organization_for(request, organization_id)
    key = None
    if data.kind is not None and data.kind != org.kind and not org.is_own:
        # Before asking about anybody moving into it as of the new kind
        key = _conversion_key(org, data.kind, data.confirm)
        if key is None:
            org_ops.check_kind(org, data.kind)
    move = people_to_move(
        request,
        data.move_ids,
        data.domains,
        name=data.name if data.name is not None else org.name,
        org=org,
        kind=data.kind if data.kind is not None and not org.is_own else None,
    )
    try:
        allowed(
            org_ops.update_organization,
            org,
            name=data.name,
            domains=data.domains,
            kind=data.kind,
            actor=request.user,
            move=move,
            confirm=key,
        )
    except ValidationError as exc:
        if getattr(exc, "code", None) != "confirm":
            raise
        # Changed after the question above, under the locks: asked again
        # with the new key
        org.refresh_from_db()
        _conversion_key(org, data.kind, data.confirm, changed=True)
        raise
    return organization_out(org, people=True)


class MergeIn(Schema):
    into_id: int
    # Merging into a stricter sign-in (admins only): confirms what happens
    # to the people (specs/sso.md)
    confirm: bool = False


@router.post("organizations/{organization_id}/merge/", response=OrganizationDetailOut)
def organization_merge(request, organization_id: int, data: MergeIn):
    """Moves the people and domains into ``into_id`` and deletes this one;
    returns the one merged into. The own organization: admins only."""
    org = organization_for(request, organization_id)
    target = organization_for(request, data.into_id)
    try:
        allowed(org_ops.merge, org, target, actor=request.user, confirmed=data.confirm)
    except ValidationError as exc:
        if getattr(exc, "code", None) != "confirm":
            raise
        # Says what to send, so the CLI names --confirm (found 2026-11-28,
        # verification)
        raise Refused(
            ask(
                "confirm",
                exc.message,
                _("Send “confirm”: true to merge them anyway."),
            )
        ) from exc
    return organization_out(target, people=True)


@router.delete("organizations/{organization_id}/", response=OrganizationOut)
def organization_delete(request, organization_id: int):
    """Only organizations nobody belongs to (400 otherwise); returns it"""
    org = organization_for(request, organization_id)
    out = organization_out(org)
    allowed(org_ops.delete_organization, org, actor=request.user)
    return out


class PersonOrganizationIn(Schema):
    # null: none
    organization_id: int | None


@router.put("people/{person_id}/organization/", response=PersonOut)
def person_organization(request, person_id: int, data: PersonOrganizationIn):
    """Moves the person to another organization (or none); in or out of the
    own: admins only; into one of a kind they don't fit: 400"""
    managing(request)
    user = get_object_or_404(User, pk=person_id)
    org = None
    if data.organization_id is not None:
        org = organization_for(request, data.organization_id)
    allowed(org_ops.set_organization, user, org, actor=request.user)
    return person_out(user)


# Renaming (decided 2026-11-28 by the user, verification round 2: the
# pages' "Edit the name…")


class NameIn(Schema):
    full_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    short_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)] | None
    ) = Field(
        None,
        description="How they're listed; empty: the first name; left out: kept.",
    )


@router.put("people/{person_id}/name/", response=PersonOut)
def person_name(request, person_id: int, data: NameIn):
    """Sets the person's name as "Edit the name…" does: staff correct
    clients' and externals' names, admins everybody's; everybody their own, as in the
    settings"""
    from biwak.accounts import operations as accounts_ops
    from biwak.organizations.people import known_people

    if person_id == request.user.pk:
        user = request.user
    else:
        if not project_ops.can_manage_members(request.user):
            raise HttpError(404, _("Not found."))
        user = get_object_or_404(known_people(request.user), pk=person_id)
        if not activation.can_change(request.user, user):
            raise HttpError(403, _("Only admins change the names of your own staff."))
    short_name = user.short_name if data.short_name is None else data.short_name
    allowed(
        accounts_ops.set_name,
        user,
        full_name=data.full_name,
        short_name=short_name,
        actor=request.user,
    )
    return person_out(user)


# Activating and deactivating (specs/activation.md): own staff change
# clients and externals, admins everybody; several at once are all or nothing


class AccessOut(PersonOut):
    # Null for integrations (specs/integrations.md)
    email: str | None
    is_active: bool
    # The day they left (deactivated, or gone from Basecamp when imported);
    # null for everybody else (specs/activation.md, "People who left")
    left_at: Date | None = None
    # Activated with the invitation mail, and it was sent: not to an
    # address that bounced
    mailed: bool = False


def access_out(user, *, mailed=False):
    return person_out(user) | {
        "email": user.email,
        "is_active": user.is_active,
        "left_at": user.left_at,
        "mailed": mailed,
    }


class ActivateIn(Schema):
    # Send the invitation mail (not to addresses that bounced)
    mail: bool = False


class ActivateManyIn(ActivateIn):
    ids: list[int]


class DeactivateManyIn(Schema):
    ids: list[int]


def people_for(request, ids):
    """The people with these IDs for changing their access: 404 if one
    doesn't exist, 403 for clients and for integrations (managed on their
    page, decided 2026-12-17 by the user, verification round 34); the
    operation checks who may"""
    if not project_ops.can_manage_members(request.user):
        raise HttpError(403, _("Only staff activate and deactivate people."))
    if not ids:
        raise HttpError(400, _("Nobody given."))
    ids = list(dict.fromkeys(ids))
    users = list(User.objects.filter(pk__in=ids).select_related("organization"))
    if len(users) != len(ids):
        raise HttpError(404, _("Not found."))
    if tools := [user for user in users if user.is_integration]:
        raise HttpError(403, activation.managed_on_its_page(tools[0]))
    return users


def changing(function, *args, **kwargs):
    """The operation: ``PermissionError`` a 403, a refusal a 400"""
    try:
        return function(*args, **kwargs)
    except PermissionError as exc:
        raise HttpError(403, str(exc)) from exc
    except activation.ActivationError as exc:
        # Also an account deleted meanwhile (``DeletedMeanwhile``)
        raise HttpError(400, str(exc)) from exc


def activated(request, users, mail):
    done = {
        user.pk: mailed
        for user, mailed in changing(
            activation.activate, users, actor=request.user, mail=mail
        )
    }
    for user in users:
        user.refresh_from_db()
    return [access_out(user, mailed=done.get(user.pk, False)) for user in users]


@router.get("people/", response=list[AccessOut])
def people_list(request, *, inactive: bool = False, left: bool = False):
    """The active people, with ``inactive`` those who can't sign in and
    haven't left (waiting to be activated), with ``left`` those who left;
    by name (own staff)"""
    if not project_ops.can_manage_members(request.user):
        raise HttpError(403, _("Only staff list people."))
    if left:
        people = User.objects.filter(left_at__isnull=False)
    else:
        people = User.objects.filter(is_active=not inactive, left_at__isnull=True)
    return [
        access_out(user)
        for user in people.select_related("organization").order_by(
            Lower("full_name"), "email"
        )
    ]


@router.post("people/activate/", response=list[AccessOut])
def people_activate(request, data: ActivateManyIn):
    """Activates several people, optionally mailing the invitation; all or
    nothing: staff change clients, admins everybody"""
    return activated(request, people_for(request, data.ids), data.mail)


@router.post("people/deactivate/", response=list[AccessOut])
def people_deactivate(request, data: DeactivateManyIn):
    """Deactivates several people and ends their access (sessions, API
    tokens, calendar links); all or nothing, not oneself, not the last
    active admin"""
    users = people_for(request, data.ids)
    changing(activation.deactivate, users, actor=request.user)
    for user in users:
        user.refresh_from_db()
    return [access_out(user) for user in users]


@router.post("people/{person_id}/activate/", response=AccessOut)
def person_activate(request, person_id: int, data: ActivateIn | None = None):
    """Activates the person (see ``people/activate/``)"""
    users = people_for(request, [person_id])
    return activated(request, users, bool(data and data.mail))[0]


class SignInOut(Schema):
    # The authenticator app
    app: bool
    passkeys: int
    api_tokens: int
    push_devices: int
    calendar_link: bool


class SignInResetOut(AccessOut):
    # Whether there was anything to remove (and the person was signed out
    # and mailed)
    reset: bool
    # What was removed
    removed: SignInOut


@router.post("people/{person_id}/reset-sign-in/", response=SignInResetOut)
@router.post(
    "people/{person_id}/reset-two-factor/",
    response=SignInResetOut,
    url_name="person_reset_two_factor",
    include_in_schema=False,
)
def person_reset_sign_in(request, person_id: int):
    """Removes the person's authenticator app, passkeys, API tokens, push
    devices and calendar link, ends their sessions and mails them what was removed (specs/two-factor.md);
    staff reset clients, admins everybody, not oneself. With none of them
    nothing happens (``reset`` false). ``reset-two-factor/`` is the old
    URL, kept as an alias."""
    [user] = people_for(request, [person_id])
    removed = changing(activation.reset_sign_in, user, actor=request.user)
    return access_out(user) | {"reset": bool(removed), "removed": removed._asdict()}


@router.post("people/{person_id}/deactivate/", response=AccessOut)
def person_deactivate(request, person_id: int):
    """Deactivates the person (see ``people/deactivate/``)"""
    [user] = people_for(request, [person_id])
    changing(activation.deactivate, [user], actor=request.user)
    user.refresh_from_db()
    return access_out(user)
