"""Inviting several people at once, and invitations visible
(specs/activation.md, "Inviting"): one form with a row per person and the
projects for all of them, from "Invite people" on the People page and from
"Invite by email" on a project's people page; resending and withdrawing an
invitation while the person hasn't signed in."""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models.functions import Lower
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy, ngettext
from django.views.decorators.http import require_POST

from biwak.accounts.models import User, shows_email
from biwak.accounts.operations import lock_addresses
from biwak.forms import Form, next_url
from biwak.modals import form_response
from biwak.organizations import operations as org_ops
from biwak.organizations.forms import (
    NewOrganization,
    OrganizationFieldMixin,
    organization_field,
)
from biwak.organizations.people import known_people
from biwak.projects import operations as project_ops
from biwak.projects.models import Project
from biwak.projects.views import message_field, notify_field, project_for


class InviteRow(OrganizationFieldMixin, Form):
    """A person: address, name, organization and, for admins, staff or
    client"""

    email = forms.EmailField(
        label=gettext_lazy("Email"),
        # ``User.email``'s (found 2026-11-29, verification round 7: a 500)
        max_length=254,
        widget=forms.EmailInput(attrs={"placeholder": gettext_lazy("Email")}),
    )
    # Required (decided 2026-11-29 by the user, verification round 9)
    full_name = forms.CharField(
        label=gettext_lazy("Name"),
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": gettext_lazy("Name")}),
    )
    organization = organization_field()
    is_client = forms.TypedChoiceField(
        label=gettext_lazy("Staff or client"),
        choices=[("1", gettext_lazy("Client")), ("", gettext_lazy("Staff"))],
        coerce=bool,
        empty_value=False,
        initial="1",
        required=False,
    )

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        # Staff for everybody inviting: own staff invite externals, admins
        # own staff too (decided 2026-12-02 by the user, verification round
        # 12; the operation refuses own staff to others than admins)
        self.fields["organization"].widget.attrs["placeholder"] = _("Organization")
        if not actor.is_admin:
            # Their staff are externals: only admins add own staff (decided
            # 2026-12-02 by the user, verification round 12); a known
            # colleague's row says their role (``staff_label()``)
            email = self.is_bound and str(self.data.get(self.add_prefix("email"), ""))
            known = known_person(actor, email.strip()) if email else None
            self.fields["is_client"].choices = [
                ("1", _("Client")),
                ("", staff_label(known) or _("Staff (external)")),
            ]


class BaseInviteRows(forms.BaseFormSet):
    def clean(self):
        """Rows giving one new organization both clients and staff
        disagree: its kind follows the person going into it (decided
        2026-11-29 by the user, verification round 5)"""
        super().clean()
        new = {}
        for row in self.forms:
            if not (row.has_changed() and hasattr(row, "cleaned_data")):
                continue
            org = row.cleaned_data.get("organization")
            if isinstance(org, NewOrganization):
                new.setdefault(str(org).lower(), []).append(row)
        for rows in new.values():
            kinds = {row.cleaned_data.get("is_client", True) for row in rows}
            if len(kinds) > 1:
                message = _("%(organization)s can't have both clients and staff.") % {
                    "organization": rows[0].cleaned_data["organization"]
                }
                for row in rows:
                    row.add_error(None, message)

    def person_rows(self):
        """The rows filled in, each with what ``invite_people()`` takes"""
        return [row for row in self.forms if row.has_changed() and row.is_valid()]


# Without JavaScript three rows; "Add another" adds more (invite.js)
InviteRows = forms.formset_factory(
    InviteRow,
    formset=BaseInviteRows,
    extra=2,
    min_num=1,
    validate_min=True,
    max_num=50,
    validate_max=True,
)


class InvitePeopleForm(Form):
    projects = forms.ModelMultipleChoiceField(
        label=gettext_lazy("Projects"),
        queryset=Project.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Everybody in the rows joins all of them."),
    )
    notify = notify_field()
    message = message_field()

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["projects"].queryset = (
            Project.objects.accessible_to(actor).active().order_by(Lower("name"))
        )
        self.rows = InviteRows(
            self.data or None, prefix="person", form_kwargs={"actor": actor}
        )

    def is_valid(self):
        valid = super().is_valid()
        return self.rows.is_valid() and valid


def refused_name(user):
    """Why a row's name wasn't given (``Invited.name_given`` "refused"):
    only admins name own staff (``activation.can_change()``)"""
    return _("Only admins name your own staff: %(name)s stays without a name.") % {
        "name": user
    }


def _invite_rows(projects, rows, *, actor, notify, message):
    """``invite_people()`` for the form's ``rows``, creating the new
    organizations they name; in the caller's transaction, which rolls the
    organizations back with a refusal"""
    # Before anything else, the addresses' locks, then the new
    # organizations' names' (``locks.lock_values()``'s order), all at
    # once: one by one, two invitations naming two in opposite orders
    # deadlocked (``org_ops.lock_names()``, ``lock_addresses()``)
    lock_addresses(row.cleaned_data["email"] for row in rows)
    org_ops.lock_names(
        names=[
            str(org)
            for row in rows
            if isinstance(org := row.cleaned_data.get("organization"), NewOrganization)
        ]
    )
    # People with an account keep their organization: their rows create
    # none (decided 2026-11-29 by the user, verification). Read under the
    # addresses' locks: invited meanwhile by somebody else, they have one
    # (found 2026-12-04, the risks of verification round 17)
    existing = set(
        User.objects
        .annotate(lower=Lower("email"))
        .filter(lower__in=[row.cleaned_data["email"].lower() for row in rows])
        .values_list("lower", flat=True)
    )
    people, errors, created = [], {}, {}
    for index, row in enumerate(rows):
        is_client = row.cleaned_data.get("is_client", True)
        organization = None
        if row.cleaned_data["email"].lower() not in existing:
            try:
                organization = row.organization(
                    actor, kind=org_ops.kind_for(is_client), created=created
                )
            except ValidationError:
                # Created meanwhile under the name the form saw free
                # (``org_ops.clean_name()``): the row's error, to pick it
                # (decided 2026-12-04 by the user, verification round 17;
                # a 500)
                errors[index] = _(
                    "%(organization)s was created meanwhile: pick it."
                ) % {"organization": row.cleaned_data["organization"]}
        people.append({
            "email": row.cleaned_data["email"],
            "full_name": row.cleaned_data["full_name"],
            "is_client": is_client,
            "organization": organization,
        })
    if errors:
        raise project_ops.InvitationErrors(errors)
    return project_ops.invite_people(
        projects, people, actor=actor, notify=notify, message=message
    )


def invite_people(request, project=None):
    """The form with the projects and a row per person: a modal, also a
    page; ``project`` is chosen already (a project's people page)"""
    if not project_ops.can_manage_members(request.user):
        raise PermissionDenied
    form = InvitePeopleForm(
        request.POST or None,
        actor=request.user,
        initial={"projects": [project]} if project else None,
    )
    if form.is_valid():
        rows = form.rows.person_rows()
        try:
            # New organizations only with the invitations, of the kind
            # the person fits into
            with transaction.atomic():
                invited = _invite_rows(
                    form.cleaned_data["projects"],
                    rows,
                    actor=request.user,
                    notify=form.cleaned_data["notify"],
                    message=form.cleaned_data["message"],
                )
        except project_ops.InvitationErrors as exc:
            for index, message in exc.errors.items():
                rows[index].add_error(None, message)
            form.add_error(
                None, _("Nobody has been invited: correct the rows marked below.")
            )
        else:
            messages.success(
                request,
                ngettext(
                    "%(count)s person invited or added.",
                    "%(count)s people invited or added.",
                    len(invited),
                )
                % {"count": len(invited)},
            )
            # One per row, in their order (all or nothing)
            for row, one in zip(rows, invited, strict=True):
                # As the invitation read them, under the locks: invited by
                # somebody else meanwhile, as they made them (found
                # 2026-12-04, the risks of verification round 17)
                user = one.user
                named = row.cleaned_data.get("organization")
                if one.created or named is None or named == user.organization:
                    continue
                messages.info(
                    request,
                    _(
                        "%(name)s has an account already and stays with"
                        " %(organization)s."
                    )
                    % {"name": user, "organization": user.organization}
                    if user.organization
                    else _(
                        "%(name)s has an account already and stays without"
                        " an organization."
                    )
                    % {"name": user},
                )
            for one in invited:
                if one.name_given == "kept":
                    # Their own name stays (decided 2026-11-29 by the user,
                    # verification round 7)
                    messages.info(
                        request, _("Kept %(name)s's name.") % {"name": one.user}
                    )
                elif one.name_given == "refused":
                    # Without one, saying why (decided 2026-11-29 by the
                    # user, verification round 8)
                    messages.info(request, refused_name(one.user))
            if project is not None:
                return redirect("project_people", pk=project.pk)
            return redirect(reverse("people") + "?invited=1")
    return form_response(
        request,
        form,
        title=_("Invite people"),
        intro=_(
            "New people get a mail naming the projects and log in with a code"
            " sent to their address; people who have an account are added."
            " Adding someone subscribes them to nothing that exists already."
        ),
        project=project,
        cancel_url=reverse("project_people", args=[project.pk])
        if project
        else reverse("people"),
        submit_label=_("Invite"),
        template="projects/invite.html",
    )


def known_person(viewer, email):
    """The person with the address ``email`` (exact, ignoring case) if the
    viewer may know them and sees their address, else None: what a row may
    fill in from a person (decided 2026-11-29 by the user, specs/activation.md,
    "Filled in from a person"). For the inviters, the own staff, that's
    everybody with an account, as on the People page; nobody else is
    answered differently from an unknown address."""
    person = (
        known_people(viewer)
        .annotate(lower=Lower("email"))
        .filter(lower=email.lower())
        .order_by("pk")
        .first()
    )
    if person is None or not shows_email(viewer, person):
        return None
    return person


def staff_label(known):
    """The staff choice's label for a person with an account: "Staff" for
    own staff, whose role it is (decided 2026-12-02 by the user,
    verification round 13: a colleague's row said "Staff (external)"),
    else None, the form's own"""
    if known and not known.is_client and known.sees_all_access:
        return _("Staff")
    return None


def invite_address(request):
    """What a row fills in from its address (specs/activation.md, "Filled
    in from the address", invite.js): the domain's organization if the
    inviter may put people into it, and the role, which follows the
    organization's kind: staff for the own and external organizations (the
    own one's only for admins, who alone invite own staff; decided
    2026-12-02 by the user, verification round 12). An address of somebody
    the inviter may know (``known_person()``) fills in their name,
    organization and role instead (their account keeps them). For those
    who may open the form."""
    if not project_ops.can_manage_members(request.user):
        raise PermissionDenied
    email = request.GET.get("email", "").strip()
    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"organization": None, "role": None, "name": None})
    if (known := known_person(request.user, email)) is not None:
        org = known.organization
        return JsonResponse({
            "organization": {"id": org.pk, "name": org.name} if org else None,
            "role": "client" if known.is_client else "staff",
            "staff_label": staff_label(known),
            "name": known.full_name or None,
        })
    org = org_ops.for_new_person(email)
    staff = org is not None and (org.is_own or org.is_external)
    role = "staff" if staff else "client"
    if org is not None and not org_ops.can_touch(request.user, org):
        # The own organization: admins' (its staff are own staff), nothing
        # suggested to others
        org = role = None
    return JsonResponse({
        "organization": {"id": org.pk, "name": org.name} if org else None,
        "role": role,
        "name": None,
    })


def member_invite(request, pk):
    """ "Invite by email" on a project's people page: the same form, with
    the project chosen"""
    project = project_for(request, pk)
    if project.is_template:
        # Templates have no members (specs/templates.md)
        raise Http404
    return invite_people(request, project)


def invitation_for(request, pk):
    """An invitation the person may manage, else 404 (for people who aren't
    invitations) or 403 (clients, externals, staff for staff's)"""
    if not project_ops.can_manage_members(request.user):
        raise PermissionDenied
    user = get_object_or_404(User.objects.invited(), pk=pk)
    if not project_ops.can_manage_invitation(request.user, user):
        raise PermissionDenied
    return user


def back(request, user):
    return next_url(request) or reverse("person", args=[user.pk])


@require_POST
def invitation_resend(request, pk):
    user = invitation_for(request, pk)
    try:
        project_ops.resend_invitation(user, actor=request.user)
    except project_ops.InvitationError as exc:
        # In no project, or the address bounced (decided 2026-11-28)
        messages.error(request, str(exc))
    else:
        messages.success(request, _("Sent again."))
    return redirect(back(request, user))


def withdrawn_projects(withdrawn, *, actor):
    """The projects of ``withdrawn`` for the question: the names of those the
    actor can open, the others counted, not named"""
    projects, others = withdrawn.for_actor(actor)
    names = [p.name for p in projects]
    if others:
        names.append(
            ngettext(
                "%(count)s project you can't open",
                "%(count)s projects you can't open",
                others,
            )
            % {"count": others}
        )
    return ", ".join(names) or _("no projects")


def invitation_withdraw(request, pk):
    """The question, then withdrawing: a modal, also a page; 404 for an
    account inviting didn't create (deactivated instead, decided
    2026-11-28)"""
    user = invitation_for(request, pk)
    if not user.created_by_invitation:
        raise Http404
    withdrawn = project_ops.withdrawal(user, actor=request.user)
    if request.method == "POST":
        try:
            withdrawn = project_ops.withdraw_invitation(user, actor=request.user)
        except project_ops.InvitationError as exc:
            # Signed in meanwhile (verification round 13)
            messages.error(request, str(exc))
            return redirect(back(request, user))
        messages.success(
            request,
            _("The invitation of %(name)s has been withdrawn.")
            % {"name": user.display_name},
        )
        if withdrawn.deleted:
            return redirect(reverse("people") + "?invited=1")
        return redirect(back(request, user))
    names = withdrawn_projects(withdrawn, actor=request.user)
    if withdrawn.deleted:
        intro = _(
            "%(name)s is removed from %(projects)s and the account is deleted:"
            " nothing else refers to it."
        )
    else:
        intro = _(
            "%(name)s is removed from %(projects)s and the account is"
            " deactivated: it stays, since something else refers to it"
            " (comments, assignments)."
        )
    return form_response(
        request,
        None,
        title=_("Withdraw the invitation?"),
        intro=intro % {"name": user.display_name, "projects": names},
        cancel_url=back(request, user),
        submit_label=_("Withdraw"),
        destructive=True,
    )
