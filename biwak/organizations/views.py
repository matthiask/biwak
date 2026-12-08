"""The pages of organizations (specs/organizations.md, "Managing"): for the
own staff, the forms as modals and pages (``biwak/modals.py``)"""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Prefetch
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy

from biwak.accounts.models import User
from biwak.forms import Confirming, Form
from biwak.modals import form_response
from biwak.organizations import operations as org_ops
from biwak.organizations.forms import OrganizationFieldMixin, organization_field
from biwak.organizations.models import (
    IdP,
    Kind,
    Organization,
    SignIn,
    normalize_domain,
    normalize_name,
)


def managing(request):
    if not org_ops.can_manage(request.user):
        raise PermissionDenied


def organization_for(request, pk):
    managing(request)
    return get_object_or_404(Organization, pk=pk)


def organization_list(request):
    managing(request)
    organizations = (
        Organization.objects
        .annotate(people_count=Count("people"))
        .order_by(Lower("name"))
        .prefetch_related(
            Prefetch("people", queryset=User.objects.order_by("full_name", "email"))
        )
    )
    return render(
        request,
        "organizations/organization_list.html",
        {"organizations": organizations},
    )


def organization_detail(request, pk):
    org = organization_for(request, pk)
    people = list(org.people.order_by("-is_active", "is_client", "full_name", "email"))
    can_touch = org_ops.can_touch(request.user, org)
    for user in people:
        user.can_move = can_touch and org_ops.can_touch(request.user, org, person=user)
    return render(
        request,
        "organizations/organization_detail.html",
        {
            "organization": org,
            "people": people,
            "can_touch": org_ops.can_touch(request.user, org),
            "can_change_signin": org_ops.can_change_signin(request.user),
            # Nobody moves: staff delete empty external organizations too
            # (decided 2026-11-28)
            "can_delete": not org.is_own and not people,
        },
    )


class OrganizationForm(Confirming):
    """Its name, kind (client or external; the own one's is marked in the
    Django admin) and domains. Domains matching the addresses of people
    without an organization ask before saving whether they move along
    (decided 2026-11-23 for new domains, 2026-11-28 for all of them):
    ``asking`` after ``is_valid()``, ``question()`` is the form asking,
    with them all ticked (``offered``, ``move``). An external organization
    with staff changed into a client one asks before making them clients
    (``confirmed``, the key of ``org_ops.conversion()``; decided
    2026-11-30 by the user)."""

    name = forms.CharField(label=gettext_lazy("Name"), max_length=200)
    kind = forms.TypedChoiceField(
        label=gettext_lazy("Kind"),
        choices=[
            (Kind.CLIENT, gettext_lazy("Client: only clients")),
            (
                Kind.EXTERNAL,
                gettext_lazy(
                    "External: only staff, who see only the projects they're members of"
                ),
            ),
        ],
        coerce=Kind,
        initial=Kind.CLIENT,
        # Not posted: unchanged, a new one a client organization
        required=False,
        empty_value=None,
        widget=forms.RadioSelect,
    )
    domains = forms.CharField(
        label=gettext_lazy("Email domains"),
        required=False,
        help_text=gettext_lazy(
            "Separated by spaces or commas, e.g. example.org. Inviting an"
            " address of these domains suggests the organization; free-mail"
            " domains never do."
        ),
    )
    # The IDs of the people asked about
    offered = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, instance=None, user=None, newcomers=None, **kwargs):
        self.instance = instance
        self.user = user
        self.asking = False
        if instance is not None:
            kwargs.setdefault(
                "initial",
                {
                    "name": instance.name,
                    "kind": instance.kind,
                    "domains": " ".join(instance.domains),
                },
            )
        super().__init__(*args, **kwargs)
        if instance is not None and instance.is_own:
            # Marked in the Django admin (admins only)
            del self.fields["kind"]
        if instance is not None and not org_ops.can_change_domains(user, instance):
            # They decide whose sign-ins count (specs/sso.md), and who is
            # the own team (decided 2026-12-02)
            self.fields["domains"].disabled = True
            self.fields["domains"].help_text = (
                _("Your own organization: only admins change its domains.")
                if instance.is_own
                else _("It signs in with %(provider)s: only admins change its domains.")
                % {"provider": instance.idp_name}
            )
        if newcomers is None and self._offered():
            # Asked before: the question again, from what was typed
            newcomers = org_ops.newcomers(
                self._new_domains(
                    normalize_domain(domain)
                    for domain in str(self.data.get("domains", ""))
                    .replace(",", " ")
                    .split()
                ),
                actor=user,
                org=instance,
                kind=self._kind(),
            )
        if newcomers is not None:
            self._ask(newcomers)

    def _kind(self):
        """The kind posted (or the stored one), for whom the question offers"""
        if "kind" not in self.fields:
            return self.instance.kind
        value = self.data.get("kind") if self.is_bound else self.initial.get("kind")
        if value in {Kind.CLIENT, Kind.EXTERNAL}:
            return value
        return self.instance.kind if self.instance is not None else Kind.CLIENT

    def _offered(self):
        value = (
            self.data.get("offered") if self.is_bound else self.initial.get("offered")
        )
        return {int(pk) for pk in str(value or "").split() if pk.isdigit()}

    def _new_domains(self, domains):
        """All of them: also domains it had (decided 2026-11-28 by the user,
        verification round 2: people imported or left before a domain was
        set stayed without an organization, nothing asked again)"""
        return [domain for domain in dict.fromkeys(domains) if domain]

    def _ask(self, newcomers):
        name = normalize_name(
            self.data.get("name") if self.is_bound else self.initial.get("name")
        )
        field = forms.ModelMultipleChoiceField(
            label=newcomers.question(name),
            queryset=User.objects.filter(pk__in=self._offered()).order_by(
                Lower("full_name"), "email"
            ),
            required=False,
            widget=forms.CheckboxSelectMultiple,
            help_text=newcomers.left_out(),
        )
        field.label_from_instance = lambda user: f"{user} ({user.email})"
        self.fields["move"] = field

    def clean_name(self):
        return org_ops.clean_name(self.cleaned_data["name"], instance=self.instance)

    def clean_domains(self):
        return org_ops.clean_domains(
            self.cleaned_data["domains"], instance=self.instance
        )

    def clean_kind(self):
        kind = self.cleaned_data["kind"]
        if kind is None:
            return self.instance.kind if self.instance is not None else Kind.CLIENT
        if self.instance is not None and kind != self.instance.kind:
            if plan := org_ops.conversion(self.instance, kind):
                # External into client asks (decided 2026-11-30), unless it
                # can't be done whatever the answer
                org_ops.check_conversion(plan)
            else:
                # Only while everybody in it fits (decided 2026-11-28)
                org_ops.check_kind(self.instance, kind)
        return kind

    def clean(self):
        data = super().clean()
        asked = self._offered()
        ticked = {user.pk for user in data.pop("move", None) or []}
        data.pop("offered", None)
        if "name" not in data or "domains" not in data:
            return data
        if "kind" in self.fields and "kind" not in data:
            return data
        self.newcomers = org_ops.newcomers(
            self._new_domains(data["domains"]),
            actor=self.user,
            org=self.instance,
            kind=data.get("kind"),
        )
        offered = {user.pk for user in self.newcomers.movable}
        # Asked again when others than those asked about would move: those
        # unticked stay so, new ones are ticked
        self.asking = bool(offered) and offered != asked
        self.ticked = (ticked & offered) | (offered - asked)
        data["move"] = [user for user in self.newcomers.movable if user.pk in ticked]
        return data

    def question(self):
        """The form asking about ``newcomers``, all ticked but those unticked
        before"""
        data = self.cleaned_data
        return OrganizationForm(
            initial={
                "name": data["name"],
                "kind": data.get("kind"),
                "domains": " ".join(data["domains"]),
                "offered": " ".join(str(user.pk) for user in self.newcomers.movable),
                "move": sorted(self.ticked),
            },
            instance=self.instance,
            user=self.user,
            newcomers=self.newcomers,
        )


def organization_create(request):
    managing(request)
    form = OrganizationForm(request.POST or None, user=request.user)
    if form.is_valid():
        if form.asking:
            form = form.question()
        else:
            data = {**form.cleaned_data}
            data.pop("confirmed", None)
            # Changed after the form's checks (a name taken, a person moving
            # along changed): the form's error, as editing (found
            # 2026-12-04, verification round 15: a 500)
            try:
                org = org_ops.create_organization(actor=request.user, **data)
            except ValidationError as exc:
                form.add_error(None, exc)
            except PermissionError as exc:
                form.add_error(None, str(exc))
            else:
                return redirect(org)
    return form_response(
        request,
        form,
        title=_("New organization"),
        cancel_url=reverse("organizations"),
        submit_label=_("Add organization"),
    )


def organization_edit(request, pk):
    org = organization_for(request, pk)
    form = OrganizationForm(request.POST or None, instance=org, user=request.user)
    plan = None
    if form.is_valid():
        if form.asking:
            form = form.question()
        else:
            data = {**form.cleaned_data}
            confirmed = data.pop("confirmed", "")
            plan = org_ops.conversion(org, data.get("kind"))
            if plan is not None and not form.asked(plan.key()):
                # Asks first, naming who becomes a client (decided
                # 2026-11-30 by the user); a key of other people is stale
                if confirmed:
                    form.add_error(None, org_ops.ConversionChanged(plan))
            else:
                try:
                    org_ops.update_organization(
                        org,
                        actor=request.user,
                        confirm=plan.key() if plan else None,
                        **data,
                    )
                except ValidationError as exc:
                    if getattr(exc, "code", None) == "confirm":
                        # Changed under the locks: the plan as it is now
                        org.refresh_from_db()
                        plan = org_ops.conversion(org, data.get("kind"))
                        if plan is not None:
                            form.asked(plan.key())
                        form.add_error(None, exc)
                    else:
                        # Form-wide: the kind's, the name's or the domains'
                        # (verification round 12: all were under "Domains")
                        form.add_error(None, exc)
                except PermissionError as exc:
                    # Single sign-on set meanwhile: the domains are admins'
                    # (found 2026-12-03, the risks of verification round 14)
                    form.add_error(None, str(exc))
                else:
                    return redirect(org)
    return form_response(
        request,
        form,
        title=_("Edit %(organization)s") % {"organization": org},
        intro=_("A new name is shown everywhere, for everybody."),
        cancel_url=org.get_absolute_url(),
        destructive=plan is not None,
        template="organizations/organization_form.html",
        extra={"conversion": plan},
    )


class MergeForm(Form):
    into = forms.ModelChoiceField(
        label=gettext_lazy("Merge into"), queryset=Organization.objects.none()
    )
    # Merging into a stricter sign-in (admins only, specs/sso.md)
    confirm = forms.BooleanField(
        label=gettext_lazy("Yes, change how they sign in"),
        required=False,
        widget=forms.HiddenInput,
    )

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        others = Organization.objects.exclude(pk=organization.pk)
        if not user.is_admin:
            # The own team is admins' (decided 2026-12-02)
            others = others.exclude(kind=Kind.OWN)
        if not organization.is_own:
            # Only of the same kind; everybody fits into the own one (decided
            # 2026-11-28). The own one is refused with why.
            others = others.filter(kind__in={organization.kind, Kind.OWN})
        self.fields["into"].queryset = others


def organization_merge(request, pk):
    """The typo case: the people and domains go to the other one, this one
    is deleted"""
    org = organization_for(request, pk)
    if not org_ops.can_touch(request.user, org):
        raise PermissionDenied
    form = MergeForm(request.POST or None, organization=org, user=request.user)
    target = None
    if form.is_valid():
        try:
            target = org_ops.merge(
                org,
                form.cleaned_data["into"],
                actor=request.user,
                confirmed=form.cleaned_data["confirm"],
            )
        except ValidationError as exc:
            if getattr(exc, "code", None) == "confirm":
                # The warning, and the box confirming it
                form.fields["confirm"].widget = forms.CheckboxInput()
            form.add_error(None, exc)
        except PermissionError as exc:
            form.add_error(None, str(exc))
    if target is not None:
        messages.success(
            request,
            _("%(source)s has been merged into %(target)s.")
            % {"source": org, "target": target},
        )
        return redirect(target)
    return form_response(
        request,
        form,
        title=_("Merge %(organization)s") % {"organization": org},
        intro=_(
            "Its people and domains move to the organization you pick, and"
            " %(organization)s is deleted."
        )
        % {"organization": org},
        cancel_url=org.get_absolute_url(),
        submit_label=_("Merge"),
        destructive=True,
    )


def organization_delete(request, pk):
    """Only organizations nobody belongs to: a question; staff delete
    external ones too (nobody moves, decided 2026-11-28)"""
    org = organization_for(request, pk)
    if request.method == "POST":
        try:
            org_ops.delete_organization(org, actor=request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            # Merged or deleted meanwhile: its page is gone too
            gone = not Organization.objects.filter(pk=org.pk).exists()
            return redirect("organizations" if gone else org)
        messages.success(
            request, _("%(organization)s has been deleted.") % {"organization": org}
        )
        return redirect("organizations")
    return form_response(
        request,
        None,
        title=_("Delete %(organization)s?") % {"organization": org},
        intro=_("Nobody belongs to it."),
        cancel_url=org.get_absolute_url(),
        submit_label=_("Delete"),
        destructive=True,
    )


class PersonOrganizationForm(OrganizationFieldMixin, Form):
    organization = organization_field(
        help_text=gettext_lazy(
            "Empty: none. Staff without an organization see only the projects"
            " they're added to."
        )
    )


def person_organization(request, pk):
    """Moves somebody to another organization (or none)"""
    managing(request)
    user = get_object_or_404(User, pk=pk)
    form = PersonOrganizationForm(
        request.POST or None,
        initial={"organization": user.organization_name},
    )
    if form.is_valid():
        target = form.cleaned_data["organization"]
        current = user.organization if user.organization_id else None
        misfit = isinstance(target, Organization) and org_ops.misfit_message(
            target, is_client=user.is_client, name=user
        )
        if misfit:
            form.add_error("organization", misfit)
        elif not org_ops.can_touch(
            request.user,
            current,
            target if isinstance(target, Organization) else None,
            person=user,
        ):
            form.add_error("organization", str(org_ops.TOUCH_MESSAGE))
        else:
            try:
                # A new organization only with the move
                with transaction.atomic():
                    org_ops.set_organization(
                        user,
                        form.organization(
                            request.user, kind=org_ops.kind_for(user.is_client)
                        ),
                        actor=request.user,
                    )
            except ValidationError as exc:
                form.add_error("organization", exc)
            except PermissionError as exc:
                form.add_error("organization", str(exc))
            else:
                messages.success(
                    request,
                    _("%(name)s's organization has been saved.") % {"name": user},
                )
                return redirect(user.organization or "organizations")
    return form_response(
        request,
        form,
        title=_("The organization of %(name)s") % {"name": user},
        cancel_url=(
            user.organization.get_absolute_url()
            if user.organization_id
            else reverse("organizations")
        ),
    )


class SignInForm(Form):
    signin = forms.ChoiceField(
        label=gettext_lazy("Sign-in"), choices=SignIn.choices, widget=forms.RadioSelect
    )
    idp = forms.ChoiceField(
        label=gettext_lazy("Identity provider"),
        choices=[("", gettext_lazy("None")), *IdP.choices],
        required=False,
        widget=forms.RadioSelect,
        help_text=gettext_lazy(
            "Google Workspace: sign-ins count for the organization's email"
            " domains (Google's hd). Microsoft Entra ID: for its tenant and"
            " addresses of its domains."
        ),
    )
    tenant_id = forms.CharField(
        label=gettext_lazy("Microsoft tenant ID"),
        required=False,
        max_length=36,
        help_text=gettext_lazy(
            "The Directory (tenant) ID in the Microsoft Entra admin center."
        ),
    )
    two_factor = forms.BooleanField(
        label=gettext_lazy("Require a second factor"),
        required=False,
        help_text=gettext_lazy(
            "A code by mail alone isn't enough: its people sign in with a"
            " passkey, through the identity provider, or with a code and an"
            " authenticator app. People with neither add one first. Not"
            " needed where single sign-on is required."
        ),
    )

    def __init__(self, *args, organization, request, **kwargs):
        self.organization = organization
        self.request = request
        kwargs.setdefault(
            "initial",
            {
                "signin": organization.signin,
                "idp": organization.idp,
                "tenant_id": organization.tenant_id,
                "two_factor": organization.requires_two_factor,
            },
        )
        super().__init__(*args, **kwargs)

    def clean(self):
        from biwak.accounts import sso

        data = super().clean()
        if self.errors:
            return data
        signin, idp, tenant_id = org_ops.clean_signin(
            self.organization,
            signin=data["signin"],
            idp=data.get("idp", ""),
            tenant_id=data.get("tenant_id", ""),
        )
        user = self.request.user
        if (
            signin == SignIn.SSO_REQUIRED
            and user.organization_id == self.organization.pk
            and not sso.signed_in_with_idp(
                self.request,
                user,
                Organization(
                    pk=self.organization.pk,
                    domains=self.organization.domains,
                    signin=signin,
                    idp=idp,
                    tenant_id=tenant_id,
                ),
            )
        ):
            # Not locking oneself out: it works for the one requiring it
            raise ValidationError(
                _(
                    "Sign in with %(provider)s first: requiring it signs you"
                    " out of sessions that didn't."
                )
                % {"provider": IdP(idp).label}
            )
        return {
            "signin": signin,
            "idp": idp,
            "tenant_id": tenant_id,
            "two_factor": data.get("two_factor", False),
        }


def organization_signin(request, pk):
    """How the organization's people sign in (specs/sso.md): admins only"""
    org = organization_for(request, pk)
    if not org_ops.can_change_signin(request.user):
        raise PermissionDenied
    form = SignInForm(request.POST or None, organization=org, request=request)
    if form.is_valid():
        try:
            org_ops.set_signin(org, actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            # Checked again under the lock: its domains cleared meanwhile
            # (found 2026-12-03, the risks of verification round 14)
            form.add_error(None, exc)
        else:
            messages.success(
                request,
                _("How %(organization)s signs in has been saved.")
                % {"organization": org},
            )
            return redirect(org)
    return form_response(
        request,
        form,
        title=_("Sign-in of %(organization)s") % {"organization": org},
        intro=_(
            "Single sign-on required: its people sign in only through the"
            " identity provider, their passkeys are removed, sessions last 24"
            " hours and API tokens three days after the day they were created."
        ),
        help_page="sign-in",
        cancel_url=org.get_absolute_url(),
    )
