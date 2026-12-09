from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.http import HttpResponseRedirect
from django.utils.translation import gettext as _

from biwak import admin
from biwak.accounts import sso
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Kind, Organization, SignIn


class OrganizationForm(forms.ModelForm):
    def _get_validation_exclusions(self):
        # Marking another one moves the mark (save_model()): not a clash
        return super()._get_validation_exclusions() | {"kind"}

    # Adding checks what the pages check (``create_organization()``),
    # under the fields: the own organization's domains or a free-mail one
    # in another organization defeated "own staff can't invite staff at
    # the own domains" (found 2026-12-04, verification round 16: the add
    # form saved them). A change checks them in ``update_organization()``.
    def clean_name(self):
        name = self.cleaned_data["name"]
        return name if self.instance.pk else org_ops.clean_name(name)

    def clean_domains(self):
        domains = self.cleaned_data["domains"]
        return domains if self.instance.pk else org_ops.clean_domains(domains)

    def clean(self):
        """Admins stay own staff (decided 2026-11-21):
        not unmarking or moving the mark while admins would be left out;
        another kind only while everybody in it fits (decided 2026-11-28)"""
        data = super().clean()
        stored = (
            Organization.objects.filter(pk=self.instance.pk).first()
            if self.instance.pk
            else None
        )
        was_own = stored is not None and stored.is_own
        kind = data.get("kind")
        if was_own and kind != Kind.OWN:
            raise forms.ValidationError(
                _("There is always your own organization: mark another one instead.")
            )
        if kind == Kind.OWN and not was_own:
            for old in Organization.objects.filter(kind=Kind.OWN):
                org_ops.unmarked_kind(old)
        elif stored is not None and kind and kind != stored.kind:
            org_ops.check_kind(stored, kind)
        # The same checks as the organization's page (specs/sso.md)
        if {"signin", "idp", "tenant_id"} & set(self.changed_data):
            org = Organization(pk=self.instance.pk, domains=data.get("domains") or [])
            data["signin"], data["idp"], data["tenant_id"] = org_ops.clean_signin(
                org,
                signin=data.get("signin"),
                idp=data.get("idp"),
                tenant_id=data.get("tenant_id"),
            )
            org.signin, org.idp, org.tenant_id = (
                data["signin"],
                data["idp"],
                data["tenant_id"],
            )
            user = self.request.user
            if (
                org.requires_sso
                and org.pk is not None
                and user.organization_id == org.pk
                and not sso.signed_in_with_idp(self.request, user, org)
            ):
                raise forms.ValidationError(
                    _(
                        "Sign in with %(provider)s first: requiring it signs you"
                        " out of sessions that didn't."
                    )
                    % {"provider": org.get_idp_display()}
                )
        if data.get("signin", SignIn.CODES) != SignIn.CODES and not data.get("domains"):
            raise forms.ValidationError(
                _(
                    "With single sign-on, the organization needs its email"
                    " domains: sign-ins count only for them."
                )
            )
        return data


@admin.register(Organization)
class OrganizationAdmin(admin.ReadWriteModelAdmin):
    """Marking the own organization is here (admins only,
    specs/organizations.md); the rest also on the pages for staff"""

    list_display = ["name", "domains", "kind", "signin", "idp", "people_count"]
    list_filter = ["kind", "signin", "idp"]
    search_fields = ["name", "domains"]
    fields = ["name", "domains", "kind", "signin", "idp", "tenant_id"]
    form = OrganizationForm

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(people_count=Count("people"))

    @admin.display(description="people", ordering="people_count")
    def people_count(self, obj):
        return obj.people_count

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        form.request = request
        return form

    def changeform_view(self, request, *args, **kwargs):
        """What the operations refuse under the locks (changed meanwhile,
        a client joined meanwhile) is a message, nothing saved, as for
        people (``UserAdmin.changeform_view()``)"""
        try:
            return super().changeform_view(request, *args, **kwargs)
        except (ValidationError, PermissionError) as exc:
            message = exc.messages[0] if isinstance(exc, ValidationError) else exc
            self.message_user(request, str(message), messages.ERROR)
            return HttpResponseRedirect(request.get_full_path())

    def save_model(self, request, obj, form, change):
        """A change goes through the operations, which read it again under
        its row's lock and check again (``update_organization()``,
        ``set_signin()``, ``mark_own()``): changed meanwhile in any field
        the form shows, nothing is saved (found 2026-12-04, verification
        round 15: checked before any lock and saved unlocked, a client
        joining meanwhile stayed in an organization made external, a
        conversion or single sign-on set meanwhile was undone by a
        rename)"""
        # Before any other lock: the name and the domains are checked
        # under theirs (``org_ops.lock_names()``)
        org_ops.lock_names(names=[obj.name], domains=obj.domains)
        if not change:
            self._add(request, obj, form)
            return
        values = {name: getattr(obj, name) for name in form.fields}
        unchanged = {name: form.initial.get(name) for name in form.fields}
        for name, value in unchanged.items():
            # As stored when the form was built: what a refusal names
            # (merged meanwhile, found 2026-12-04, the risks of verification
            # round 15: the form's new name); the operations read it again
            setattr(obj, name, value)
        if (
            values["signin"] == SignIn.SSO_REQUIRED
            or Organization.objects.filter(
                pk=obj.pk, signin=SignIn.SSO_REQUIRED
            ).exists()
        ):
            # Then the sign-in of its people, who may have to use single
            # sign-on now (``org_ops.lock_sign_in_of()``); also when it
            # requires it as stored, which ``update_organization()`` reads
            # (found 2026-12-09, verification round 22: allowing it while
            # marking it the own one locked them after the rows)
            org_ops.lock_sign_in_of(org=obj)
        marking = values["kind"] == Kind.OWN and unchanged["kind"] != Kind.OWN
        if marking:
            # The access of both organizations' people changes: the locks
            # (``org_ops.lock_marking_own()``), before the organization's
            # row
            org_ops.lock_marking_own(obj)
        # Single sign-on turned off: the sign-in loosened before the
        # domains change, so they may be cleared in the same save; else
        # tightened after, so it finds the new ones (found 2026-12-04, the
        # risks of verification round 15)
        loosening = values["signin"] == SignIn.CODES
        org_ops.update_organization(
            obj,
            actor=request.user,
            name=values["name"],
            domains=None if loosening else values["domains"],
            kind=None
            if marking or values["kind"] == unchanged["kind"]
            else values["kind"],
            unchanged=unchanged,
        )
        signin = {name: values[name] for name in ["signin", "idp", "tenant_id"]}
        if signin != {name: getattr(obj, name) for name in signin}:
            # Ends what requiring single sign-on ends (specs/sso.md)
            org_ops.set_signin(obj, actor=request.user, **signin)
        if loosening:
            # Under the row's lock taken above: nothing changed meanwhile
            org_ops.update_organization(
                obj, actor=request.user, domains=values["domains"]
            )
        if marking:
            # Only one is the own organization: another one loses the mark
            org_ops.mark_own(obj, actor=request.user)

    def _add(self, request, obj, form):
        # Checked again under their locks: created meanwhile with one of
        # them, the form's message (found 2026-12-04, the risks of
        # verification round 16: a 500, or a domain in two organizations)
        org_ops.clean_name(obj.name)
        org_ops.clean_domains(obj.domains)
        if obj.is_own:
            # Marked through the operation (see above)
            org_ops.lock_marking_own(obj)
            obj.kind = Kind.CLIENT
            super().save_model(request, obj, form, change=False)
            org_ops.mark_own(obj, actor=request.user)
        else:
            super().save_model(request, obj, form, change=False)
