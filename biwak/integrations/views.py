"""The integrations' pages (specs/integrations.md): the list, a page per
integration and their modals (``biwak/modals.py``). Admins only: 404 for
clients and externals, 403 for other staff, as "All projects"."""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch
from django.db.models.functions import Lower
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.cache import never_cache

from biwak.accounts import operations as accounts_ops
from biwak.accounts.models import APIToken
from biwak.forms import Form
from biwak.integrations import operations as ops
from biwak.modals import form_response
from biwak.organizations import activation
from biwak.projects.models import Membership, Project


def admins_only(request):
    user = request.user
    if not ops.can_manage(user):
        if not user.sees_all_access:
            raise Http404
        raise PermissionDenied


def integration_for(request, pk):
    admins_only(request)
    return get_object_or_404(ops.integrations(), pk=pk)


def _decorated(integrations, viewer):
    """With ``projects`` (``[(project, can_open)]`` by name) and ``tokens``"""
    integrations = list(
        integrations.prefetch_related(
            Prefetch(
                "memberships",
                queryset=Membership.objects.select_related("project").order_by(
                    Lower("project__name")
                ),
            ),
            Prefetch(
                "api_tokens",
                queryset=APIToken.objects.select_related("created_by").order_by(
                    "-created_at", "-pk"
                ),
                to_attr="tokens",
            ),
        )
    )
    opened = set(Project.objects.accessible_to(viewer).values_list("pk", flat=True))
    for integration in integrations:
        integration.projects = [
            (m.project, m.project_id in opened)
            for m in integration.memberships.all()
            if not m.project.is_template
        ]
    return integrations


def integration_list(request):
    admins_only(request)
    return render(
        request,
        "integrations/integrations.html",
        {
            "integrations": _decorated(
                ops.integrations().order_by("-is_active", Lower("full_name"), "pk"),
                request.user,
            ),
        },
    )


@never_cache
def integration_detail(request, pk):
    integration = integration_for(request, pk)
    [integration] = _decorated(ops.integrations().filter(pk=pk), request.user)
    return render(
        request,
        "integrations/integration.html",
        {"integration": integration},
    )


class IntegrationForm(Form):
    name = forms.CharField(
        label=gettext_lazy("Name"),
        max_length=ops.NAME_LENGTH,
        help_text=gettext_lazy("What it shows as, e.g. “Newsletter outreach”."),
    )
    image = forms.FileField(
        label=gettext_lazy("Image"),
        required=False,
        help_text=gettext_lazy(
            "JPEG, PNG or WebP, at most 5 MB; without one it shows a plug."
        ),
        widget=forms.ClearableFileInput(attrs={"accept": "image/*"}),
    )

    def clean_name(self):
        return ops.clean_name(self.cleaned_data["name"])

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if not image:
            return None
        data = image.read(accounts_ops.IMAGE_MAX_BYTES + 1)
        try:
            # Checked here, stored by the operation
            accounts_ops.image_data(data)
        except accounts_ops.InvalidImage as exc:
            raise ValidationError(str(exc)) from exc
        return data


def integration_create(request):
    admins_only(request)
    form = IntegrationForm(request.POST or None, request.FILES or None)
    if form.is_valid():
        integration = ops.create(
            name=form.cleaned_data["name"],
            image=form.cleaned_data["image"],
            actor=request.user,
        )
        messages.success(request, _("%(name)s has been added.") % {"name": integration})
        return redirect("integration", pk=integration.pk)
    return form_response(
        request,
        form,
        title=_("New integration"),
        intro=_(
            "An account for a tool working with Biwak unattended: it can't"
            " sign in, its API tokens never expire."
        ),
        cancel_url=reverse("integrations"),
        submit_label=_("Add"),
        multipart=True,
        help_page="cli",
    )


class EditForm(IntegrationForm):
    remove_image = forms.BooleanField(
        label=gettext_lazy("Remove the image"), required=False
    )

    def __init__(self, *args, integration, **kwargs):
        super().__init__(*args, **kwargs)
        if not integration.image:
            del self.fields["remove_image"]


def integration_edit(request, pk):
    integration = integration_for(request, pk)
    form = EditForm(
        request.POST or None,
        request.FILES or None,
        initial={"name": integration.full_name},
        integration=integration,
    )
    if form.is_valid():
        ops.rename(integration, name=form.cleaned_data["name"], actor=request.user)
        if form.cleaned_data["image"] is not None:
            ops.set_image(integration, form.cleaned_data["image"], actor=request.user)
        elif form.cleaned_data.get("remove_image"):
            ops.remove_image(integration, actor=request.user)
        messages.success(request, _("The integration has been saved."))
        return redirect("integration", pk=integration.pk)
    return form_response(
        request,
        form,
        title=_("Edit %(name)s") % {"name": integration},
        cancel_url=reverse("integration", args=[integration.pk]),
        multipart=True,
    )


class TokenForm(Form):
    title = forms.CharField(
        label=gettext_lazy("Title"),
        max_length=ops.TITLE_LENGTH,
        help_text=gettext_lazy("Where it's used, e.g. “Workbench production”."),
    )
    # No default: the admin decides (specs/integrations.md)
    access = forms.ChoiceField(
        label=gettext_lazy("Access"),
        choices=APIToken.Access.choices,
        widget=forms.RadioSelect,
    )

    def clean_title(self):
        return ops.clean_title(self.cleaned_data["title"])


@never_cache
def token_create(request, pk):
    """New token…: the secret is shown once, in the dialog or on the page,
    as the API tokens page does"""
    integration = integration_for(request, pk)
    form = TokenForm(request.POST or None)
    if form.is_valid():
        try:
            token, secret = ops.create_token(
                integration,
                title=form.cleaned_data["title"],
                access=form.cleaned_data["access"],
                actor=request.user,
            )
        except PermissionDenied as exc:
            # Deactivated meanwhile
            form.add_error(None, str(exc))
        else:
            return render(
                request,
                "integrations/token_created.html",
                {"integration": integration, "token": token, "secret": secret},
            )
    return form_response(
        request,
        form,
        title=_("New token for %(name)s") % {"name": integration},
        intro=_(
            "It never expires; the admins get a mail when it wasn't used for 30 days."
        ),
        cancel_url=reverse("integration", args=[integration.pk]),
        submit_label=_("Create token"),
    )


def token_revoke(request, pk, token_pk):
    """Revoke…: the question, then deleting the token"""
    integration = integration_for(request, pk)
    token = get_object_or_404(integration.api_tokens, pk=token_pk)
    if request.method == "POST":
        ops.revoke_token(token, actor=request.user)
        messages.success(
            request, _("The API token %(title)s has been revoked.") % {"title": token}
        )
        return redirect("integration", pk=integration.pk)
    return form_response(
        request,
        None,
        title=_("Revoke the token %(title)s?") % {"title": token},
        intro=_("Whatever uses it is refused from now on."),
        cancel_url=reverse("integration", args=[integration.pk]),
        submit_label=_("Revoke"),
        destructive=True,
    )


def integration_deactivate(request, pk):
    """Deactivate…: its tokens are deleted (``activation.deactivate()``)"""
    integration = integration_for(request, pk)
    if not integration.is_active:
        return redirect("integration", pk=integration.pk)
    if request.method == "POST":
        try:
            activation.deactivate([integration], actor=request.user)
        except (activation.ActivationError, PermissionError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request, _("%(name)s has been deactivated.") % {"name": integration}
            )
        return redirect("integration", pk=integration.pk)
    return form_response(
        request,
        None,
        title=_("Deactivate %(name)s?") % {"name": integration},
        intro=_(
            "Its tokens are revoked and whatever uses them is refused. What it"
            " did stays."
        ),
        cancel_url=reverse("integration", args=[integration.pk]),
        submit_label=_("Deactivate"),
        destructive=True,
    )


def integration_activate(request, pk):
    """Activate…: no token comes back, an admin makes a new one"""
    integration = integration_for(request, pk)
    if integration.is_active:
        return redirect("integration", pk=integration.pk)
    if request.method == "POST":
        try:
            activation.activate([integration], actor=request.user)
        except (activation.ActivationError, PermissionError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request, _("%(name)s has been activated.") % {"name": integration}
            )
        return redirect("integration", pk=integration.pk)
    return form_response(
        request,
        None,
        title=_("Activate %(name)s?") % {"name": integration},
        intro=_("Its revoked tokens don't come back: make a new one."),
        cancel_url=reverse("integration", args=[integration.pk]),
        submit_label=_("Activate"),
    )
