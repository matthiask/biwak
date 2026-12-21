from allauth.account.admin import EmailAddressAdmin
from allauth.account.models import EmailAddress
from allauth.mfa.admin import AuthenticatorAdmin
from allauth.mfa.models import Authenticator
from allauth.socialaccount.admin import (
    SocialAccountAdmin,
    SocialAppAdmin,
    SocialTokenAdmin,
)
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialToken
from allauth.usersessions.admin import UserSessionAdmin as BaseUserSessionAdmin
from allauth.usersessions.models import UserSession
from django import forms
from django.contrib import messages
from django.contrib.auth.admin import GroupAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.forms.models import model_to_dict
from django.http import HttpResponseRedirect
from django.utils.translation import gettext_lazy as _

from biwak import admin
from biwak.accounts.models import EMAIL_TAKEN, User
from biwak.accounts.operations import lock_addresses
from biwak.organizations.operations import misfit_message


class UndeliverableFilter(admin.SimpleListFilter):
    title = _("mail undeliverable")
    parameter_name = "undeliverable"

    def lookups(self, request, model_admin):
        return [("1", _("yes"))]

    def queryset(self, request, queryset):
        if self.value() == "1":
            return queryset.filter(mail_undeliverable_at__isnull=False)
        return queryset


class UserAdminForm(forms.ModelForm):
    """The rules of deactivating (specs/activation.md): not oneself, and an
    active admin stays (``is_active`` and ``is_admin``); people fit into
    their organization's kind: a client organization has only clients, an
    external one only staff (decided 2026-11-28, specs/organizations.md),
    checked when the organization or "is client" changes: somebody left in
    one they don't fit (from before the kinds) can still be changed
    otherwise, deactivated too (verification round 4, 2026-11-29)"""

    class Meta:
        model = User
        # The admin's fieldsets decide
        fields = ["is_active", "is_admin"]

    def clean(self):
        data = super().clean()
        user = self.instance
        org = data.get("organization", user.organization if user.pk else None)
        is_client = data.get("is_client", user.is_client)
        moved = {"organization", "is_client"} & set(self.changed_data)
        message = (moved or user.pk is None) and misfit_message(
            org,
            is_client=is_client,
            name=user if user.pk else data.get("full_name") or data.get("email"),
        )
        if message:
            changed = "organization" in self.changed_data
            self.add_error(
                "organization" if changed or "is_client" not in data else "is_client",
                message,
            )
        if user.pk is None:
            return data
        unticked = user.is_active and not data.get("is_active")
        if unticked and user.pk == self.actor.pk:
            self.add_error("is_active", _("You can't deactivate yourself."))
        leaving = user.is_active and user.is_admin
        if (
            leaving
            and not (data.get("is_active") and data.get("is_admin"))
            and not User.objects
            .filter(is_active=True, is_admin=True)
            .exclude(pk=user.pk)
            .exists()
        ):
            raise forms.ValidationError(
                _("The last active admin can't be deactivated or stop being one.")
            )
        return data


def _ends_sign_in(obj, form):
    """Whether the change ends some of the person's sign-in: deactivating
    them, moving them into an organization requiring single sign-on"""
    return not obj.is_active or (
        "organization" in form.changed_data
        and obj.organization is not None
        and obj.organization.requires_sso
    )


@admin.register(User)
class UserAdmin(admin.ReadWriteModelAdmin):
    """Added and changed here; deactivated, never deleted (specs/activation.md).
    People only: integrations are shown read only, made and changed on the
    integrations page (specs/integrations.md), whose operations keep their
    rules; the add form makes people (``is_integration`` isn't in it)."""

    form = UserAdminForm
    list_display = [
        "email",
        "full_name",
        "is_client",
        "organization",
        "is_active",
        "mail_undeliverable_at",
    ]
    list_filter = [
        "is_client",
        "is_integration",
        "is_active",
        "is_admin",
        UndeliverableFilter,
    ]
    search_fields = ["email", "full_name", "short_name", "organization__name"]
    autocomplete_fields = ["organization"]
    fieldsets = [
        (None, {"fields": ["email", "full_name", "short_name", "language"]}),
        (None, {"fields": ["is_client", "organization"]}),
        (None, {"fields": ["is_active", "is_admin"]}),
        # Set by Resend's webhooks (specs/mail-sending.md), cleared by the
        # action only (decided 2026-12-21, verification round 38)
        (None, {"fields": ["mail_undeliverable_at"]}),
    ]
    readonly_fields = ["mail_undeliverable_at"]
    actions = ["clear_undeliverable"]

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_integration:
            return False
        return super().has_change_permission(request, obj)

    def get_fieldsets(self, request, obj=None):
        if obj is not None and obj.is_integration:
            return [(None, {"fields": ["full_name", "is_integration", "is_active"]})]
        return super().get_fieldsets(request, obj)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        obj = self.get_object(request, object_id)
        if obj is not None and obj.is_integration:
            self.message_user(
                request,
                _("Integrations are managed on the integrations page."),
                messages.INFO,
            )
        return super().change_view(request, object_id, form_url, extra_context)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        form.actor = request.user
        return form

    def changeform_view(self, request, *args, **kwargs):
        """What changed meanwhile and is checked again under the locks
        (deleted, the last active admin, an organization merged) is a
        message, the change rolled back (found 2026-12-03, the risks of
        verification round 14: a 500)"""
        from biwak.organizations.activation import ActivationError

        try:
            return super().changeform_view(request, *args, **kwargs)
        except (ActivationError, ValidationError) as exc:
            message = exc.messages[0] if isinstance(exc, ValidationError) else exc
            self.message_user(request, str(message), messages.ERROR)
            return HttpResponseRedirect(request.get_full_path())

    def save_model(self, request, obj, form, change):
        """Unticking ``is_active`` deactivates through the operation
        (sessions, API tokens and calendar links end, also after the
        commit), ticking it activates (``left_at`` goes); taking
        ``is_admin`` away locks the active admins first, so the last one
        stays (``locks.lock_access(admins=True)``). Another organization or
        becoming a client drops subscriptions in projects they can't open
        anymore and unassigns them from the open to-dos there, like moving
        them on the pages (``organizations.operations.access_changed()``); becoming a client
        also unassigns them from what they can't see and takes them out of
        their teams (``made_client()``); leaving the own staff, as an
        external or a client, takes them off the templates' to-dos and
        people asked (``left_own_staff()``)."""
        from biwak.files.operations import save_typing
        from biwak.organizations import activation
        from biwak.organizations.models import forget_own
        from biwak.organizations.operations import (
            changed_meanwhile,
            check_fits,
            check_sign_in_locked,
            deleted_meanwhile,
            lock_joined,
            read_again,
            role_changed,
            sight,
        )
        from biwak.projects import locks

        if not change or "email" in form.changed_data:
            # The address's lock first, as an invitation takes it, and
            # checked again under it: the form found it free, one created
            # meanwhile failed at the index (found 2026-12-04,
            # verification round 17: a 500). The old one's too: the invite
            # page reads who has an account under its lock, as withdrawing
            # takes it (found 2026-12-07, the risks of verification round
            # 19: an invitation created somebody new at the old address)
            lock_addresses([
                obj.email,
                *([form.initial.get("email")] if change else []),
            ])
            if User.objects.filter(email__iexact=obj.email).exclude(pk=obj.pk):
                raise ValidationError(EMAIL_TAKEN)
        if change and _ends_sign_in(obj, form):
            # What that deletes before anything else
            # (``locks.lock_sign_in()``)
            locks.lock_sign_in([obj])
        if not change:
            # Joining its organization at the same moment as it's merged,
            # marked the own one or changes its kind, like a move (found
            # 2026-11-29, verification round 11)
            if lock_joined(obj.organization) is not None:
                check_fits(obj.organization, is_client=obj.is_client, name=obj)
            super().save_model(request, obj, form, change)
            return
        # Their access may change in every project they see (all-access
        # ones too as own staff now or after): those projects' locks, then
        # their row and the active admins' (``locks.lock_access()``)
        rows = locks.lock_access([obj.pk], staff=obj.sees_all_access, admins=True)
        if not rows:
            raise activation.DeletedMeanwhile(deleted_meanwhile(obj))
        before = rows[0]
        # The form decided on the person as it was built from them: changed
        # since (converted to a client, deactivated) it's refused, nothing
        # saved, as the other forms do (found 2026-12-04, verification
        # round 15: a rename made them staff or active again)
        shown = [name for name in form.fields if name in form.initial]
        if model_to_dict(before, fields=shown) != {
            name: form.initial[name] for name in shown
        }:
            raise ValidationError(changed_meanwhile(before))
        # Moving in at the same moment as it's merged, marked the own one
        # or changes its kind (``org_ops.lock_joined()``)
        if (
            obj.organization_id != before.organization_id
            and lock_joined(obj.organization) is not None
        ):
            check_fits(obj.organization, is_client=obj.is_client, name=obj)
            check_sign_in_locked(obj.organization, [obj])
        elif obj.organization_id is not None:
            read_again(obj.organization)
        # Admins are always own staff, checked again on which is the own
        # organization now (found 2026-12-04, verification round 16: the
        # own mark moved meanwhile, an external admin was saved). Marking
        # the own one locks its people's rows first: after theirs, it's
        # as it is now.
        forget_own()
        obj.clean()
        # What they typed while they could (specs/collaboration.md)
        save_typing(people=[obj.pk])
        seen = sight([obj.pk])
        deactivating = before.is_active and not obj.is_active
        activating = not before.is_active and obj.is_active
        if before.is_active and before.is_admin and not obj.is_admin:
            activation.check_admins_left({obj.pk})
        if deactivating or activating:
            # The operations change it
            obj.is_active = before.is_active
        # Only what the form shows: the rest was read before the locks
        # (found 2026-12-04, the risks of verification round 15: a first
        # sign-in meanwhile was undone, ``last_login`` written back)
        obj.save(
            update_fields=[
                field.name
                for field in obj._meta.concrete_fields
                if field.name in form.fields
            ]
        )
        if deactivating:
            activation.deactivate([obj], actor=request.user)
        if activating:
            activation.activate([obj], actor=request.user)
        if deactivating or activating:
            obj.refresh_from_db(fields=["is_active", "left_at", "left_in_basecamp"])
        role_changed(obj, before, seen=seen, actor=request.user)

    @admin.action(description=_("Mail to the selected people works again"))
    def clear_undeliverable(self, request, queryset):
        for user in queryset.filter(mail_undeliverable_at__isnull=False):
            user.mail_undeliverable_at = None
            user.save(update_fields=["mail_undeliverable_at"])


# The admins of Django and allauth, read only too: groups aren't used,
# addresses, passkeys and sign-ins change through the app (the settings, the
# resetting of a sign-in, deactivating), social apps are in the settings
for model, model_admin in [
    (Group, GroupAdmin),
    (EmailAddress, EmailAddressAdmin),
    (Authenticator, AuthenticatorAdmin),
    (SocialApp, SocialAppAdmin),
    (SocialToken, SocialTokenAdmin),
    (SocialAccount, SocialAccountAdmin),
]:
    admin.site.unregister(model)
    admin.site.register(
        model, type(model_admin.__name__, (admin.ReadOnlyMixin, model_admin), {})
    )


admin.site.unregister(UserSession)


@admin.register(UserSession)
class UserSessionAdmin(admin.ReadOnlyMixin, BaseUserSessionAdmin):
    # People have no username
    search_fields = ["user__email", "ip"]
