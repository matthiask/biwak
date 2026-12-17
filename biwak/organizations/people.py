"""The People page (specs/organizations.md, decided 2026-11-21): everybody
the viewer may know, by organization: the own organization first, then the
other organizations by name, then people without one. Clients and externals
see the people they share a project with (the members rule of
specs/access.md), own staff everybody."""

from dataclasses import dataclass, field

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import conditional_escape, format_html
from django.utils.translation import gettext as _, gettext_lazy, pgettext
from django.views.decorators.http import require_POST

from biwak.accounts import operations as accounts_ops
from biwak.accounts.models import User, own_staff, shows_email
from biwak.activity import feed
from biwak.activity.feed import people_visible_to
from biwak.forms import Form, next_url
from biwak.integrations import operations as integration_ops
from biwak.modals import form_response
from biwak.organizations import activation, operations as org_ops
from biwak.projects import operations as project_ops
from biwak.projects.models import Project, knows_everybody
from biwak.teams import operations as team_ops
from biwak.teams.picking import visible_teams


@dataclass
class Group:
    organization: object  # None: people without one
    kind: str  # "own", "client", "external" or "none"
    label: str
    people: list = field(default_factory=list)
    addable: int = 0  # project_groups(): active people who aren't members


def role(user):
    if user.is_integration:
        return _("integration")
    if user.is_client:
        return _("client")
    if user.is_admin:
        return _("admin")
    if user.is_external:
        return _("external")
    return _("staff")


def known_people(viewer):
    """The people the viewer may know (specs/people.md): everybody for the
    installation's own staff, else those they share a project with, and
    themselves; for externals also the own staff of the all-access projects
    they're in, who are among those projects' people (decided 2026-11-21,
    ``Project.people_q()``). The People page, the person's page, the
    images and the names use it."""
    people = User.objects.select_related("organization")
    if knows_everybody(viewer):
        return people
    shared = people_visible_to(viewer).values("pk")
    known = Q(pk__in=shared) | Q(pk=viewer.pk)
    if (
        viewer.is_authenticated
        # Integrations know people as externals do (specs/integrations.md)
        and (viewer.is_external or viewer.is_integration)
        and Project.objects.accessible_to(viewer).filter(is_all_access=True).exists()
    ):
        known |= own_staff()
    return people.filter(known)


def known_ids(viewer):
    """None if the viewer may know everybody, else the IDs of
    ``known_people()``"""
    if knows_everybody(viewer):
        return None
    return set(known_people(viewer).values_list("pk", flat=True))


def known_ids_of(request):
    """``known_ids()`` of the request's user, looked up once per request
    (``{% avatar %}``, the API's ``person_out()``)"""
    if not hasattr(request, "_known_people"):
        request._known_people = known_ids(request.user)
    return request._known_people


def linked_name(person, label, known):
    """``label`` linked to the person's page (quiet, ``.wb-person-link``)
    when the viewer may open it (``known``: ``known_ids()``), else plain
    text: the one rule for names (specs/people.md)"""
    if known is None or person.pk in known:
        return format_html(
            '<a href="{}" class="wb-person-link">{}</a>',
            reverse("person", args=[person.pk]),
            label,
        )
    return conditional_escape(label)


def decorate(user, viewer):
    """What the People page and the person's page show of a person:
    ``role``, ``show_email`` and ``can_move`` (the existing "Change
    organization" modal)"""
    user.role = role(user)
    user.show_email = shows_email(viewer, user)
    user.can_move = org_ops.can_touch(viewer, user.organization, person=user)
    # Invited, not signed in yet (specs/activation.md, "Invitations"): for the staff who
    # resend and withdraw invitations, with who invited them and when
    user.show_invitation = user.is_invited and project_ops.can_manage_members(viewer)
    # Resend and Withdraw: staff for clients and externals, admins for everybody
    user.manage_invitation = project_ops.can_manage_invitation(viewer, user)
    invitation_actions(user, viewer)
    # "left on 3 Mar 2025" for own staff, not clients (decided 2026-11-22)
    user.show_left = user.left_at is not None and project_ops.can_manage_members(viewer)
    # Activating and deactivating (specs/activation.md)
    user.can_activate = not user.is_active and activation.can_change(viewer, user)
    # Also for people waiting to be activated: marks them left (decided
    # 2026-11-28)
    user.can_deactivate = activation.deactivatable(user) and activation.can_deactivate(
        viewer, user
    )
    # Correcting a name ("NACHNAME VORNAME"), the same split (decided
    # 2026-11-21); one's own in the settings
    user.can_rename = user.pk != viewer.pk and activation.can_change(viewer, user)
    # Away for others: admins, when someone forgot (specs/quiet-hours.md);
    # one's own in the settings
    user.can_set_away = (
        user.pk != viewer.pk
        and user.is_active
        and accounts_ops.can_set_away(viewer, user)
    )
    if user.is_integration:
        # Managed on its own page, by admins (specs/integrations.md): no
        # invitation, name, away time or the people's questions here
        user.show_invitation = user.manage_invitation = False
        user.withdraw_invitation = user.resend_invitation = False
        user.deactivate_invitation = False
        user.can_activate = user.can_deactivate = user.can_rename = False
        user.can_set_away = False
        user.integration_url = (
            reverse("integration", args=[user.pk])
            if integration_ops.can_manage(viewer)
            else None
        )
    return user


def invitation_actions(user, viewer):
    """Withdraw… for accounts inviting created, Deactivate… instead for
    people activated with the mail, Resend only for somebody in a project
    (decided 2026-11-28 by the user, verification round 2):
    ``withdraw_invitation``, ``deactivate_invitation`` and
    ``resend_invitation`` for ``organizations/_invitation.html``, after
    ``show_invitation``"""
    user.withdraw_invitation = project_ops.can_withdraw_invitation(viewer, user)
    # Not for somebody in no project (decided 2026-11-28)
    user.resend_invitation = user.show_invitation and project_ops.can_resend_invitation(
        viewer, user
    )
    user.deactivate_invitation = (
        project_ops.can_manage_invitation(viewer, user)
        and not user.withdraw_invitation
        and activation.can_deactivate(viewer, user)
    )


def groups_for(viewer):
    """The groups in the page's order, the active people only (decided
    2026-11-23 by the user), each with ``role``, ``show_email`` and
    ``can_move`` (the existing "Change organization" modal); inactive
    people and people who left have their own filters
    (specs/activation.md)"""
    people = list(
        known_people(viewer)
        .filter(is_active=True, left_at__isnull=True)
        .select_related("invited_by")
        .order_by(Lower("full_name"), "email")
    )
    return grouped(people, viewer)


def grouped(people, viewer):
    """``people`` by organization in the page's order (specs/organizations.md):
    the own organization, the others by name, then people without one; the
    order within a group is ``people``'s. Every filter of the People page
    groups this way (decided 2026-11-28, GitHub issue #3). Integrations
    under their own heading at the end, for own staff only (decided
    2026-12-17 by the user, issue #15)."""
    own, others, without = None, {}, Group(None, "none", _("Without an organization"))
    tools = Group(None, "integration", _("Integrations"))
    for user in people:
        if user.is_integration:
            if knows_everybody(viewer):
                tools.people.append(decorate(user, viewer))
            continue
        decorate(user, viewer)
        org = user.organization
        if org is None:
            without.people.append(user)
        elif org.is_own:
            if own is None:
                own = Group(org, "own", "")
            own.people.append(user)
        else:
            others.setdefault(org.pk, kind_group(org)).people.append(user)
    ordered = sorted(others.values(), key=lambda g: g.organization.name.lower())
    return [g for g in [own, *ordered, without, tools] if g is not None and g.people]


def kind_group(org):
    """The group of a client or an external organization, by its kind
    (stored, decided 2026-11-28)"""
    if org.is_external:
        return Group(org, "external", pgettext("organization kind", "External"))
    return Group(org, "client", pgettext("organization kind", "Client"))


def project_groups(project, rows, *, can_add, viewer):
    """A project's members by organization (specs/organizations.md, decided
    2026-11-21): the own staff first, then the client organizations, then
    the external organizations (by name), then people without one. ``rows`` are ``(membership, anything)`` pairs in
    the order shown within a group. With ``can_add`` each organization's
    group says how many of its active people aren't members yet
    (``group.addable``, for "Add people from …")."""
    own, clients, externals = None, {}, {}
    without = Group(None, "none", _("Without an organization"))
    # Integrations at the end, for everybody who sees the members (decided
    # 2026-12-17 by the user, issue #15)
    tools = Group(None, "integration", _("Integrations"))
    for row in rows:
        org = row[0].user.organization
        if row[0].user.is_integration:
            tools.people.append(row)
        elif org is None:
            without.people.append(row)
        elif org.is_own:
            if own is None:
                own = Group(org, "own", "")
            own.people.append(row)
        else:
            groups = externals if org.is_external else clients
            groups.setdefault(org.pk, kind_group(org)).people.append(row)

    def by_name(groups):
        return sorted(groups.values(), key=lambda g: g.organization.name.lower())

    groups = [own, *by_name(clients), *by_name(externals)]
    groups = [g for g in groups if g is not None]
    if can_add and groups:
        addable = dict(
            project_ops
            .addable_people(project)
            .filter(organization__in=[g.organization for g in groups])
            .values_list("organization")
            .annotate(count=Count("pk"))
            .order_by()
        )
        for group in groups:
            group.addable = addable.get(group.organization.pk, 0)
    if without.people:
        groups.append(without)
    if tools.people:
        groups.append(tools)
    return groups


def invitations_for(viewer):
    """The "Invited" filter: everybody invited who hasn't signed in yet,
    by organization, the oldest invitation first (own staff, who manage
    members)"""
    people = list(User.objects.invited().select_related("organization", "invited_by"))
    return grouped(people, viewer)


def inactive_for(viewer, *, left=False):
    """The "Inactive" filter: people who can't sign in and haven't left
    (imported, waiting to be activated), by organization and name; with
    ``left`` the "People who left" filter instead (specs/activation.md)"""
    people = list(
        known_people(viewer)
        .filter(left_at__isnull=not left)
        .filter(Q() if left else Q(is_active=False))
        .select_related("organization")
        .order_by(Lower("full_name"), "email")
    )
    return grouped(people, viewer)


def people(request):
    can_invite = project_ops.can_manage_members(request.user)
    invited = can_invite and bool(request.GET.get("invited"))
    inactive = can_invite and not invited and bool(request.GET.get("inactive"))
    left = can_invite and not (invited or inactive) and bool(request.GET.get("left"))
    filtered = invited or inactive or left
    return render(
        request,
        "organizations/people.html",
        {
            "groups": [] if filtered else groups_for(request.user),
            "invited": invitations_for(request.user) if invited else None,
            "inactive": inactive_for(request.user) if inactive else None,
            "left": inactive_for(request.user, left=True) if left else None,
            "can_manage": org_ops.can_manage(request.user),
            "can_invite": can_invite,
            # Teams (specs/teams.md): staff see them, own staff manage them
            "teams": (
                visible_teams(request.user)
                if team_ops.can_see(request.user) and not filtered
                else None
            ),
            "can_manage_teams": team_ops.can_manage(request.user),
            # Admins (specs/integrations.md)
            "can_manage_integrations": integration_ops.can_manage(request.user),
        },
    )


def person(request, pk):
    """The person's page: the mark, name, organization, role, the
    projects both are in and their last activity; for whoever may know the
    person (the rule of the People page), else 404"""
    viewer = request.user
    who = get_object_or_404(known_people(viewer).select_related("invited_by"), pk=pk)
    decorate(who, viewer)
    projects = Project.objects.accessible_to(viewer).filter(memberships__user=who)
    if who.pk != viewer.pk:
        projects = projects.filter(memberships__user=viewer)
    # Reset sign-in… (specs/two-factor.md): only for somebody with an app,
    # passkeys or API tokens
    who.can_reset_sign_in = activation.can_reset_sign_in(viewer, who) and bool(
        activation.sign_in(who)
    )
    return render(
        request,
        "organizations/person.html",
        {
            "person": who,
            "projects": projects.distinct(),
            # Their last entries the viewer sees (specs/people.md)
            "days": feed.preview(viewer, who),
            "can_remove_image": bool(who.image)
            and accounts_ops.can_remove_image(viewer, who),
        },
    )


class ActivateForm(Form):
    mail = forms.BooleanField(
        label=gettext_lazy("Send the invitation mail"),
        required=False,
        help_text=gettext_lazy(
            "Names the projects they are in; they show as invited until they sign in."
        ),
    )


def person_to_change(request, pk):
    """The person whose access the actor may change: 404 for clients (as
    the people pages), 403 for staff who may not change this one and for
    integrations (managed on their page)"""
    if not project_ops.can_manage_members(request.user):
        raise Http404
    who = get_object_or_404(known_people(request.user), pk=pk)
    if who.is_integration:
        # Managed on its own page (decided 2026-12-17 by the user,
        # verification round 34)
        raise PermissionDenied(activation.managed_on_its_page(who))
    if not activation.can_change(request.user, who):
        raise PermissionDenied
    return who


def back(request, who):
    return next_url(request) or reverse("person", args=[who.pk])


def deleted_meanwhile(request, exc):
    """Their account was deleted meanwhile (an invitation withdrawn,
    verification round 14): the people page says so, theirs is gone"""
    messages.error(request, str(exc))
    return redirect("people")


def person_activate(request, pk):
    """Activate…: a modal, also a page, with the choice of the mail"""
    who = person_to_change(request, pk)
    if who.is_active:
        return redirect(back(request, who))
    form = ActivateForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            done = activation.activate(
                [who], actor=request.user, mail=form.cleaned_data["mail"]
            )
        except activation.DeletedMeanwhile as exc:
            form.add_error(None, str(exc))
        except activation.ActivationError as exc:
            form.add_error("mail", str(exc))
        except PermissionError as exc:
            # Made own staff or admin meanwhile (verification round 13)
            form.add_error(None, str(exc))
        else:
            if not done:
                # Activated by somebody else meanwhile (found 2026-11-29,
                # verification round 11: a 500): their page says so
                return redirect(back(request, who))
            [(_user, mailed)] = done
            messages.success(
                request,
                _("%(name)s has been activated.") % {"name": who.display_name}
                + (" " + _("The invitation mail is on its way.") if mailed else ""),
            )
            if form.cleaned_data["mail"] and not mailed:
                messages.warning(
                    request,
                    _("Mail to %(email)s bounced: no invitation mail was sent.")
                    % {"email": who.email},
                )
            return redirect(back(request, who))
    return form_response(
        request,
        form,
        title=_("Activate %(name)s?") % {"name": who.display_name},
        intro=_("They can sign in again."),
        cancel_url=back(request, who),
        submit_label=_("Activate"),
    )


def person_deactivate(request, pk):
    """Deactivate…: the question, then ending their access"""
    who = person_to_change(request, pk)
    if request.method == "POST":
        try:
            activation.deactivate([who], actor=request.user)
        except activation.DeletedMeanwhile as exc:
            return deleted_meanwhile(request, exc)
        except (activation.ActivationError, PermissionError) as exc:
            # PermissionError: made own staff or admin meanwhile
            # (verification round 13)
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                _("%(name)s has been deactivated.") % {"name": who.display_name},
            )
        return redirect(back(request, who))
    return form_response(
        request,
        None,
        title=_("Deactivate %(name)s?") % {"name": who.display_name},
        intro=_(
            "They're signed out everywhere and can't sign in until they're"
            " activated again. What they did stays."
        )
        if who.is_active
        # Waiting to be activated (decided 2026-11-28)
        else _(
            "They move to the people who left and can still be activated from"
            " their page."
        ),
        cancel_url=back(request, who),
        submit_label=_("Deactivate"),
        destructive=True,
        # What's left to hand over (specs/handover.md)
        template="organizations/deactivate.html",
        extra={
            "who": who,
            "left": activation.what_is_left(who, viewer=request.user),
        },
    )


def person_name(request, pk):
    """Edit the name…: staff correct clients' names, admins everybody's
    (activation.can_change(), specs/activation.md); a modal, also a page"""
    from biwak.accounts.views import NameForm

    if pk == request.user.pk and project_ops.can_manage_members(request.user):
        # One's own name is in the settings (not offered here)
        return redirect("settings")
    who = person_to_change(request, pk)
    form = NameForm(
        request.POST or None,
        initial={"full_name": who.full_name, "short_name": who.short_name},
    )
    if form.is_valid():
        try:
            accounts_ops.set_name(who, **form.cleaned_data, actor=request.user)
        except PermissionError as exc:
            # Made own staff meanwhile (verification round 13)
            raise PermissionDenied from exc
        except ValidationError as exc:
            # The account deleted meanwhile (verification round 14)
            form.add_error(None, exc)
        else:
            messages.success(request, _("The name has been saved."))
            return redirect(back(request, who))
    return form_response(
        request,
        form,
        title=_("Edit the name of %(name)s") % {"name": who.display_name},
        cancel_url=back(request, who),
        submit_label=_("Save"),
    )


def _away_person(request, pk):
    """The person whose away time an admin sets, else 404"""
    who = get_object_or_404(known_people(request.user), pk=pk)
    if (
        who.pk == request.user.pk
        or not who.is_active
        or not accounts_ops.can_set_away(request.user, who)
    ):
        raise Http404
    return who


def person_away(request, pk):
    """Set away…: admins for others (specs/quiet-hours.md); a modal, also a
    page. One's own is in the settings."""
    from biwak.accounts.quiet import short_date
    from biwak.accounts.views import AwayForm

    if pk == request.user.pk:
        return redirect(reverse("settings") + "#away")
    who = _away_person(request, pk)
    form = (
        AwayForm(request.POST) if request.method == "POST" else AwayForm.for_user(who)
    )
    if form.is_valid():
        accounts_ops.set_away(
            who,
            until=form.cleaned_data["away_until"],
            note=form.cleaned_data["away_note"],
            actor=request.user,
        )
        messages.success(
            request,
            _("%(name)s is away until %(date)s.")
            % {"name": who.display_name, "date": short_date(who.away_until)},
        )
        return redirect(back(request, who))
    return form_response(
        request,
        form,
        title=_("Set %(name)s away") % {"name": who.display_name},
        cancel_url=back(request, who),
        submit_label=_("Save"),
    )


@require_POST
def person_back(request, pk):
    """Ends somebody's away time early (admins)"""
    who = _away_person(request, pk)
    accounts_ops.end_away(who, actor=request.user)
    messages.success(request, _("%(name)s is back.") % {"name": who.display_name})
    return redirect(back(request, who))


def person_reset_sign_in(request, pk):
    """Reset sign-in…: the question, then deleting their authenticator app,
    passkeys, API tokens and push devices, ending their sessions and mailing them
    (specs/two-factor.md)"""
    who = person_to_change(request, pk)
    removed = activation.sign_in(who)
    if not removed:
        messages.info(
            request,
            _(
                "%(name)s has no authenticator app, passkeys, API tokens or"
                " devices for push notifications."
            )
            % {"name": who.display_name},
        )
        return redirect(back(request, who))
    if request.method == "POST":
        try:
            removed = activation.reset_sign_in(who, actor=request.user)
        except activation.DeletedMeanwhile as exc:
            return deleted_meanwhile(request, exc)
        except (activation.ActivationError, PermissionError) as exc:
            # PermissionError: made own staff or admin meanwhile
            # (verification round 13)
            messages.error(request, str(exc))
        else:
            if activation.gets_reset_mail(who):
                text = _(
                    "Removed from %(name)s: %(removed)s. They have been signed"
                    " out everywhere and got a mail about it."
                )
            else:
                text = _(
                    "Removed from %(name)s: %(removed)s. They have been signed"
                    " out everywhere."
                )
            removed_words = activation.removed_list(removed, theirs=True)
            messages.success(
                request,
                text % {"name": who.display_name, "removed": ", ".join(removed_words)},
            )
        return redirect(back(request, who))
    return form_response(
        request,
        None,
        title=_("Reset the sign-in of %(name)s?") % {"name": who.display_name},
        intro=(
            _(
                "Removes %(removed)s and signs them out everywhere. They sign in"
                " again with a code or their organization's sign-in."
            )
            % {"removed": ", ".join(activation.removed_list(removed, theirs=True))}
            + (
                " " + _("They get a mail about it.")
                if activation.gets_reset_mail(who)
                else ""
            )
        ),
        cancel_url=back(request, who),
        submit_label=_("Reset"),
        destructive=True,
        help_page="sign-in",
    )
