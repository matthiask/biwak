from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models.functions import Lower
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from biwak import schedules
from biwak.accounts.models import Color, NotificationLevel, User, own_staff
from biwak.activity import feed
from biwak.activity.models import Action, Event
from biwak.files import queries as file_queries
from biwak.forms import (
    ColorSwatches,
    Form,
    ModelForm,
    PersonChoiceField,
    next_url,
)
from biwak.items import glance, operations as ops, visibility
from biwak.items.models import Item, Kind, Status, TodoList
from biwak.modals import form_response
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Kind as OrgKind, Organization
from biwak.organizations.people import (
    invitation_actions,
    project_groups,
    shows_email,
)
from biwak.projects import operations as project_ops, template_views
from biwak.projects.models import Project
from biwak.projects.overview import (
    ProjectOrder,
    archived as archived_projects,
    discover as discover_projects,
    overview,
)
from biwak.projects.template_views import clients_note, templates_for


def project_for(request, pk):
    """The project if the person may open it, else 404 (limited projects
    don't reveal that they exist)"""
    return get_object_or_404(Project.objects.accessible_to(request.user), pk=pk)


def merged_names(projects, user):
    """The projects, each with ``merged_into_name``: the name of the
    project it was merged into if the person may open that one, else ""
    (specs/merging-projects.md)"""
    projects = list(projects)
    names = dict(
        Project.objects
        .accessible_to(user)
        .filter(pk__in={p.merged_into_id for p in projects} - {None})
        .values_list("pk", "name")
    )
    for project in projects:
        project.merged_into_name = names.get(project.merged_into_id, "")
    return projects


def _list_context(request, *, archived=False, discover=False):
    order = request.GET.get("order")
    if order not in ProjectOrder.values:
        order = ProjectOrder.ACTIVITY
    can_discover = request.user.sees_all_access
    discover = discover and can_discover and not archived
    archived_to_discover = None
    if archived:
        # A plain alphabetical list, without cards; the others are to
        # discover (decided 2026-11-29 by the user)
        projects = merged_names(archived_projects(request.user), request.user)
    elif discover:
        # A plain alphabetical list too, with "Join" (decided 2026-11-29),
        # the archived ones below
        projects = discover_projects(request.user)
        archived_to_discover = discover_projects(request.user, archived=True)
    else:
        projects = overview(request.user, order)
    return {
        "projects": projects,
        "archived_to_discover": archived_to_discover,
        # Admins find every project there, limited ones to join too
        # (specs/handover.md)
        "all_projects": not archived and not discover and request.user.is_admin,
        "archived": archived,
        "discover": discover,
        "can_discover": can_discover,
        "can_create": project_ops.can_create_project(request.user),
        "can_use_templates": project_ops.can_use_templates(request.user),
        "order": order,
        "orders": ProjectOrder.choices,
    }


def project_list(request):
    context = _list_context(
        request,
        archived=bool(request.GET.get("archived")),
        discover=bool(request.GET.get("discover")),
    )
    # Archiving from a project's menu comes here, with the message and Undo
    pk = request.session.pop("archived_project", None)
    if pk:
        context["archived_project"] = (
            Project.objects
            .accessible_to(request.user)
            .filter(pk=pk, archived_at__isnull=False)
            .first()
        )
    return render(request, "projects/project_list.html", context)


class ProjectForm(ModelForm):
    class Meta:
        model = Project
        fields = ["name", "description", "is_all_access", "color"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "color": ColorSwatches,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["color"].choices = [("", _("None")), *Color.choices]
        if not self.instance.pk:
            self.fields["color"].initial = project_ops.suggested_color()
        elif self.instance.is_template:
            # Templates are for all staff (specs/templates.md)
            del self.fields["is_all_access"]


ORGANIZATIONS, PEOPLE = "organizations", "people"


class NewProjectForm(ProjectForm):
    """The new project with the organizations involved (specs/organizations.md):
    first the project and its organizations; with organizations, then their
    people to pick from (all at first), own staff, and
    people without an account to invite (``invites``)."""

    organizations = forms.ModelMultipleChoiceField(
        label=_("Organizations involved"),
        queryset=Organization.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=_("Next, you pick their people."),
    )
    step = forms.CharField(
        widget=forms.HiddenInput, initial=ORGANIZATIONS, required=False
    )
    template = forms.ModelChoiceField(
        label=_("From a template"),
        queryset=Project.objects.none(),
        required=False,
        empty_label=_("None"),
        help_text=_(
            "Its lists, messages, folders, docs and files are copied into"
            " the new project."
        ),
    )

    def __init__(self, *args, actor, step=None, organizations=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        self.stage = step or self.data.get("step") or ORGANIZATIONS
        self.fields["organizations"].queryset = Organization.objects.exclude(
            kind=OrgKind.OWN
        )
        templates = templates_for(actor).filter(archived_at__isnull=True)
        if templates.exists():
            self.fields["template"].queryset = templates
            self.order_fields(["template"])
        else:
            del self.fields["template"]
        if self.stage != PEOPLE:
            return
        if "template" in self.fields:
            self.fields["template"].widget = forms.HiddenInput()
        if organizations is None:
            organizations = self.fields["organizations"].queryset.filter(
                pk__in=[pk for pk in self.data.getlist("organizations") if pk.isdigit()]
            )
        self.chosen = list(organizations)
        self.fields["organizations"].widget = forms.MultipleHiddenInput()
        offered = project_ops.new_project_people(actor)
        people = (
            offered
            .filter(organization__in=self.chosen)
            .select_related("organization")
            .order_by(Lower("organization__name"), Lower("full_name"), "email")
        )
        self.fields["people"] = forms.ModelMultipleChoiceField(
            label=_("People of %(organizations)s")
            % {"organizations": ", ".join(str(org) for org in self.chosen)},
            queryset=people,
            required=False,
            widget=forms.CheckboxSelectMultiple,
            initial=list(people),
        )
        self.fields["people"].label_from_instance = lambda user: user.display_name
        self.fields["staff"] = forms.ModelMultipleChoiceField(
            label=_("Staff"),
            queryset=offered.filter(own_staff()).order_by(Lower("full_name"), "email"),
            required=False,
            widget=forms.CheckboxSelectMultiple,
            help_text=_("You're a member anyway."),
        )
        self.invites = InviteRows(
            self.data or None,
            prefix="invite",
            form_kwargs={"organizations": self.chosen},
        )
        # One for all the rows (GitHub issue #5), and the people ticked
        # (decided 2026-11-29 by the user, verification round 10)
        self.fields["message"] = message_field()
        self.fields["message"].help_text = _("Included in the mail they get.")

    def is_valid(self):
        valid = super().is_valid()
        if self.stage == PEOPLE:
            return self.invites.is_valid() and valid
        return valid


class InviteRow(Form):
    """Somebody without an account, invited as a client"""

    email = forms.EmailField(
        label=_("Email"),
        # ``User.email``'s (verification round 7)
        max_length=254,
        required=False,
        widget=forms.EmailInput(attrs={"placeholder": _("Email")}),
    )
    full_name = forms.CharField(
        label=_("Name"),
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": _("Name")}),
    )
    organization = forms.ModelChoiceField(
        label=_("Organization"),
        queryset=Organization.objects.none(),
        required=False,
        empty_label=_("By the address's domain"),
    )

    def __init__(self, *args, organizations, **kwargs):
        super().__init__(*args, **kwargs)
        # Invited as clients: into the client organizations involved only
        # (decided 2026-11-28)
        self.chosen = [org for org in organizations if org.kind == OrgKind.CLIENT]
        self.fields["organization"].queryset = Organization.objects.filter(
            pk__in=[org.pk for org in self.chosen]
        )

    def clean(self):
        data = super().clean()
        if (
            data.get("email")
            and not data.get("organization")
            and org_ops.for_new_person(data["email"]) is None
            and len(self.chosen) == 1
        ):
            # No domain matching: the only one involved. The domain's is
            # ``invite()``'s, which drops it where the actor may not put
            # people (the own or an external organization, for staff), as on
            # the invite page and in the API
            data["organization"] = self.chosen[0]
        if data.get("email") and not data.get("full_name", "").strip():
            # Names are required when inviting (decided 2026-11-29 by the
            # user, verification round 9)
            self.add_error("full_name", _("Enter a name."))
        return data


InviteRows = forms.formset_factory(InviteRow, extra=3)


@transaction.atomic
def _create_project(data, rows, *, actor):
    """The new project with its people, invitations and, chosen, the copy of
    a template; ``InvitationErrors`` rolls it all back. All the rows in one
    invitation, as the invite page's (``create_project(invite=)``): its
    locks before the project is written (found 2026-12-05, verification
    round 18: a row each, locked out of order)."""
    invites = [
        {
            field: row.cleaned_data[field]
            for field in ["email", "full_name", "organization"]
        }
        for row in rows
    ]
    project = project_ops.create_project(
        actor=actor,
        template=data.get("template"),
        members=[*data.get("people", []), *data.get("staff", [])],
        invite=invites,
        message=data.get("message", ""),
        **{
            field: data[field]
            for field in ["name", "description", "is_all_access", "color"]
        },
    )
    if data.get("template"):
        # After the members: assignees who wouldn't see the copy are added
        project_ops.fill_from_template(project, data["template"], actor=actor)
    return project


def _template_of(request, form):
    """The template chosen (posted, or ``?template=ID`` of "New project
    from this…"), or None"""
    if "template" not in form.fields:
        return None
    value = form["template"].value()
    if isinstance(value, Project):
        return value
    if not str(value or "").isdigit():
        return None
    return form.fields["template"].queryset.filter(pk=value).first()


def project_create(request):
    """A modal in two steps (specs/organizations.md), also a page: without
    organizations involved, the project is added at once. With a template
    (``?template=ID``, "New project from this…", or chosen in the form):
    prefilled from it, saying what clients will see, and filled with a
    copy of it (specs/templates.md)."""
    if not project_ops.can_create_project(request.user):
        raise PermissionDenied
    initial = {}
    if request.method == "GET" and (pk := request.GET.get("template", "")):
        template = (
            templates_for(request.user).filter(pk=pk if pk.isdigit() else None).first()
        )
        if template is None:
            raise Http404
        initial = {
            "template": template,
            "description": template.description,
            "color": template.color,
        }
    form = NewProjectForm(request.POST or None, actor=request.user, initial=initial)
    if form.is_valid():
        data = form.cleaned_data
        if form.stage == ORGANIZATIONS and data["organizations"]:
            form = NewProjectForm(
                initial={**dict(data.items()), "step": PEOPLE},
                actor=request.user,
                step=PEOPLE,
                organizations=data["organizations"],
            )
        else:
            # The rows with an address, in the invitation's order
            rows = [
                row
                for row in (form.invites.forms if form.stage == PEOPLE else [])
                if row.cleaned_data.get("email")
            ]
            try:
                project = _create_project(data, rows, actor=request.user)
            except project_ops.InvitationErrors as exc:
                # Each on its row, as on the invite page
                for index, message in exc.errors.items():
                    rows[index].add_error(None, message)
                if exc.errors:
                    form.add_error(
                        None,
                        _("Nobody has been invited: correct the rows marked below."),
                    )
                # The people picked on their field (decided 2026-12-07 by
                # the user, verification round 19)
                staff = {user.pk for user in data.get("staff", [])}
                for pk, message in exc.members.items():
                    form.add_error("staff" if pk in staff else "people", message)
            else:
                return redirect(project)
    template = _template_of(request, form)
    return form_response(
        request,
        form,
        title=_("New project from %(template)s") % {"template": template}
        if template
        else _("New project"),
        cancel_url=reverse("templates") if template else reverse("projects"),
        submit_label=_("Continue") if form.stage == ORGANIZATIONS else _("Add project"),
        template="projects/project_new.html",
        wide=True,
        extra={"clients_note": clients_note(template) if template else ""},
    )


@require_POST
def project_join(request, pk):
    """Staff join all-access projects, admins also limited ones (recorded:
    specs/access.md); joining subscribes to nothing that exists already.
    Back to ``next`` (the page the marker was on), else to the project.
    Not integrations, which admins add (verification round 34)."""
    if request.user.is_client or request.user.is_integration:
        raise PermissionDenied
    project = get_object_or_404(project_ops.projects_to_join(request.user), pk=pk)
    # Said, not only the marker gone (decided 2026-11-29 by the user); a
    # second tab joins nothing (verification round 7)
    if project_ops.add_member(project, request.user, actor=request.user):
        messages.success(request, _("You joined %(name)s.") % {"name": project.name})
    else:
        messages.info(
            request,
            _("You're already a member of %(name)s.") % {"name": project.name},
        )
    return redirect(next_url(request) or project)


# The same names as the levels in the settings (decided 2026-12-13 by the
# user: one name per thing)
NOTIFY_LABELS = {
    project_ops.NOTIFY_TAGGED: NotificationLevel.CONCERNS_ME.label,
    project_ops.NOTIFY_DEFAULT: NotificationLevel.EVERYTHING.label,
}


def message_field():
    """The optional personal message of an invite round (decided 2026-11-29
    by the user, GitHub issue #5): plain text, so neither the Markdown
    toolbar nor mentions"""
    return forms.CharField(
        label=_("Personal message"),
        max_length=project_ops.MESSAGE_MAX_LENGTH,
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 3, "data-toolbar": False, "data-mentions": False}
        ),
        help_text=_("Included in their invitation mail."),
    )


def notify_field():
    """How the person is in the project (specs/notifications.md)"""
    return forms.ChoiceField(
        label=_("Notifications"),
        choices=list(NOTIFY_LABELS.items()),
        initial=project_ops.NOTIFY_TAGGED,
        widget=forms.RadioSelect,
        help_text=_("Everything: they hear about every new message, doc and file."),
    )


class AddMemberForm(Form):
    user = PersonChoiceField(
        label=_("Person"), queryset=User.objects.none(), with_address=True
    )
    notify = notify_field()


def notify_row(actor, project, user):
    """How the person is in the project, for staff and the person
    themselves; nothing for integrations, which are never told"""
    if user.is_integration or not project_ops.can_change_notify_choice(actor, user):
        return None
    choice = project_ops.notify_choice(user, project)
    return {"value": choice, "label": NOTIFY_LABELS[choice]}


class NotifyForm(Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["notify"] = notify_field()


def member_notify(request, pk, user_pk):
    """Notified by default or only when tagged: a modal from the row's "…"
    menu (decided 2026-11-22). Staff change anybody's choice, a client only
    their own"""
    project = project_for(request, pk)
    user = get_object_or_404(User, pk=user_pk, memberships__project=project)
    if not project_ops.can_change_notify_choice(request.user, user):
        raise PermissionDenied
    choice = project_ops.notify_choice(user, project)
    form = NotifyForm(request.POST or None, initial={"notify": choice})
    if form.is_valid():
        project_ops.set_notify_choice(
            project, user, form.cleaned_data["notify"], actor=request.user
        )
        messages.success(request, _("The choice has been saved."))
        return redirect("project_people", pk=project.pk)
    if user == request.user:
        title = _("Your notifications")
    else:
        title = _("Notifications of %(name)s") % {"name": user.display_name}
    return form_response(
        request,
        form,
        title=title,
        project=project,
        cancel_url=reverse("project_people", args=[project.pk]),
        submit_label=_("Save"),
        help_page="notifications",
    )


def project_people(request, pk):
    """Members by organization (``project_groups()``); staff add (also from
    an organization), invite (modals) and remove people, and see who
    hasn't signed in yet (specs/activation.md, "Invitations")"""
    project = project_for(request, pk)
    # Templates have no members (specs/templates.md)
    can_manage = (
        project_ops.can_manage_members(request.user) and not project.is_template
    )
    memberships = list(
        project.memberships.select_related(
            "user__organization", "user__invited_by"
        ).order_by(Lower("user__full_name"), "user__email")
    )
    for m in memberships:
        m.user.show_email = shows_email(request.user, m.user)
        m.user.show_invitation = can_manage and m.user.is_invited
        m.user.manage_invitation = project_ops.can_manage_invitation(
            request.user, m.user
        )
        invitation_actions(m.user, request.user)
    rows = [(m, notify_row(request.user, project, m.user)) for m in memberships]
    # Inactive people (waiting to be activated, or who left) are hidden;
    # those managing members find them behind "N inactive people" (decided
    # 2026-11-29 by the user, GitHub issue #6)
    inactive = [row for row in rows if not row[0].user.is_active]
    return render(
        request,
        "projects/people.html",
        {
            "project": project,
            "groups": project_groups(
                project,
                [row for row in rows if row[0].user.is_active],
                can_add=can_manage,
                viewer=request.user,
            ),
            "inactive_groups": project_groups(
                project, inactive, can_add=False, viewer=request.user
            )
            if can_manage
            else [],
            "inactive_count": len(inactive) if can_manage else 0,
            "notify_choices": [
                (value, NOTIFY_LABELS[value]) for value in project_ops.NOTIFY_CHOICES
            ],
            "can_manage": can_manage,
            "can_add": can_manage
            and project_ops.addable_people(project, request.user).exists(),
        },
    )


def member_add(request, pk):
    """Adds somebody who has an account: a modal, also a page; with
    ``?organization=ID`` somebody of that organization ("Add people from
    …" on the people page), preselected when they're the only one"""
    project = project_for(request, pk)
    if not project_ops.can_manage_members(request.user):
        raise PermissionDenied
    if project.is_template:
        # Templates have no members (specs/templates.md)
        raise Http404
    people = project_ops.addable_people(project, request.user)
    title = _("Add someone")
    if organization := request.GET.get("organization"):
        if not organization.isdigit():
            raise Http404
        organization = get_object_or_404(Organization, pk=organization)
        people = people.filter(organization=organization)
        title = _("Add people from %(organization)s") % {"organization": organization}
    initial = {}
    if organization and len(found := list(people[:2])) == 1:
        initial["user"] = found[0]
    form = AddMemberForm(request.POST or None, initial=initial)
    form.fields["user"].queryset = people
    if form.is_valid():
        user = form.cleaned_data["user"]
        project_ops.add_member(
            project, user, actor=request.user, notify=form.cleaned_data["notify"]
        )
        messages.success(
            request, _("%(name)s has been added.") % {"name": user.display_name}
        )
        return redirect("project_people", pk=project.pk)
    return form_response(
        request,
        form,
        title=title,
        project=project,
        cancel_url=reverse("project_people", args=[project.pk]),
        submit_label=_("Add"),
    )


def member_remove(request, pk, user_pk):
    """Own staff remove anybody, themselves included; clients and externals
    nobody, not even themselves (decided 2026-11-22: notifications cover
    not hearing about a project, and the organization decides who works
    on it). GET asks, POST removes. Non-members are 404 like IDs nobody
    has (as in the API): nothing said about who exists"""
    project = project_for(request, pk)
    user = get_object_or_404(User, pk=user_pk, memberships__project=project)
    if not project_ops.can_manage_members(request.user):
        raise PermissionDenied
    if request.method == "POST":
        project_ops.remove_member(project, user, actor=request.user)
        if user == request.user:
            return redirect("projects")
        return redirect("project_people", pk=project.pk)
    # Own staff see all-access projects without being members
    keeps_access = project.is_all_access and user.sees_all_access
    if user == request.user:
        title = _("Remove yourself from %(project)s?") % {"project": project.name}
        intro = (
            _("You still see it, as all staff see all-access projects.")
            if keeps_access
            else _("You won't see it any more.")
        )
        intro += " " + _("You're unassigned from its open to-dos.")
    else:
        name = str(user)
        title = _("Remove %(name)s from %(project)s?") % {
            "name": name,
            "project": project.name,
        }
        intro = (
            _("%(name)s still sees the project, as all staff see all-access projects.")
            if keeps_access
            else _("%(name)s won't see the project or hear about it any more.")
        ) % {"name": name}
        intro += " " + _("%(name)s is unassigned from its open to-dos.") % {
            "name": name
        }
    return form_response(
        request,
        None,
        title=title,
        intro=intro,
        project=project,
        cancel_url=reverse("project_people", args=[project.pk]),
        submit_label=_("Remove"),
        destructive=True,
    )


class ListForm(Form):
    """A new list: the fields of editing one (``ListEditForm``) and the
    switch for clients (decided 2026-11-29 by the user: it showed the
    title only)"""

    title = forms.CharField(label=_("title"), max_length=500)
    description = forms.CharField(
        label=_("description"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("Markdown"),
    )
    view = forms.ChoiceField(
        label=_("Shown as"),
        choices=TodoList.View.choices,
        initial=TodoList.View.LIST,
        # Posts without it (older forms, the palette) make a list
        required=False,
        widget=forms.RadioSelect,
    )
    visible = forms.BooleanField(label=_("Visible to clients"), required=False)


def project_edit(request, pk):
    project = project_for(request, pk)
    if not project_ops.can_manage_project(request.user):
        raise PermissionDenied
    # The form validates a copy: update_project() compares with the project
    form = ProjectForm(request.POST or None, instance=Project.objects.get(pk=pk))
    if not project_ops.can_change_settings(request.user):
        # Own staff's (decided 2026-12-17 by the user, verification round 34)
        form.fields.pop("is_all_access", None)
    if form.is_valid():
        project_ops.update_project(project, actor=request.user, **form.cleaned_data)
        return redirect(project)
    return form_response(
        request,
        form,
        title=_("Edit template") if project.is_template else _("Edit project"),
        wide=True,
        project=project,
        cancel_url=project.get_absolute_url(),
        # Its name and description are what the project's clients see too
        extra={"clients_see": project.client_members().exists()},
    )


@require_POST
def project_archive(request, pk):
    """Archives or (``unarchive``) brings the project back, from the
    project's "More" menu. Archiving goes to the projects page, which says
    "Archived Website." with an Undo (``undo`` marks the Undo itself, which
    says nothing); bringing back goes to the project."""
    project = project_for(request, pk)
    if not project_ops.can_change_settings(request.user):
        # Own staff's (decided 2026-12-17 by the user, verification round 34)
        raise PermissionDenied
    if request.POST.get("unarchive"):
        project_ops.unarchive_project(project, actor=request.user)
        if request.POST.get("undo"):
            return redirect("projects")
        return redirect(project)
    # Archived already (a stale page): nothing to say, no Undo bringing back
    # the earlier archiving (decided 2026-12-14 by the user, verification
    # round 32)
    if project_ops.archive_project(project, actor=request.user):
        request.session["archived_project"] = project.pk
    return redirect("projects")


@require_POST
def list_order(request, pk):
    """The lists in the dragged order (frontend/todos.js); ``lists`` are
    the IDs of all active lists the person sees"""
    project = project_for(request, pk)
    if request.user.is_client:
        raise PermissionDenied
    lists = {
        item.pk: item
        for item in Item.objects.visible_to(request.user).filter(
            project=project, kind=Kind.LIST, parent=None, status=Status.ACTIVE
        )
    }
    try:
        ids = [int(pk) for pk in request.POST.getlist("lists")]
    except ValueError:
        ids = []
    if sorted(ids) != sorted(lists):
        return HttpResponse(status=400)
    ops.reorder([lists[pk] for pk in ids])
    return HttpResponse(status=204)


def project_trash(request, pk):
    """What was trashed in the project, restorable for TRASH_DAYS days;
    staff only"""
    project = project_for(request, pk)
    if request.user.is_client:
        raise PermissionDenied
    items = list(
        ops.trashed_roots(
            Item.objects.visible_to(request.user, with_trashed=True).filter(
                project=project
            )
        ).select_related("parent")
    )
    # Restoring into a place clients see asks first (decided 2026-11-28)
    for item in items:
        item.restoring_shows = visibility.shown_by_restoring(item) is not None
    return render(
        request,
        "projects/trash.html",
        {"project": project, "items": items, "days": ops.TRASH_DAYS},
    )


def list_new(request, pk):
    """A new list: a modal on the project's page, also a page of its own"""
    project = project_for(request, pk)
    if not ops.can_create(request.user, Kind.LIST):
        raise PermissionDenied
    form = ListForm(request.POST or None)
    if not project.offers_client_switch():
        # No clients, no switch (decided 2026-11-23, specs/access.md)
        del form.fields["visible"]
    # The @ list: whoever will see the new list, in its title too (decided
    # 2026-12-11 by the user, verification round 25)
    form.mention_project = project
    for name in ["title", "description"]:
        attrs = form.fields[name].widget.attrs
        attrs["data-mentions"] = reverse("mentionable_new", args=[project.pk])
        if "visible" in form.fields:
            attrs["data-mentions-visible"] = "#id_visible"
    if form.is_valid():
        try:
            item = ops.create_list(
                project=project,
                title=form.cleaned_data["title"],
                description=form.cleaned_data["description"],
                view=form.cleaned_data["view"] or TodoList.View.LIST,
                creator=request.user,
                visible=form.cleaned_data.get("visible", False),
            )
        except ops.ArchivedProject as exc:
            form.add_error(None, str(exc))
        else:
            return redirect(item)
    return form_response(
        request,
        form,
        title=_("New list"),
        project=project,
        wide=True,
        cancel_url=project.get_absolute_url(),
        submit_label=_("Add list"),
        template="projects/list_new.html",
        extra={
            "from_template_url": reverse("list_from_template", args=[project.pk])
            if template_views.offers_template_lists(request.user, project)
            else ""
        },
    )


# The project page's latest activity: a few, so that it doesn't outweigh the
# lists beside it; "All activity" for more (decided 2026-12-13 by the user,
# UI review: twenty ran about 1500 pixels)
FRONT_EVENTS = 8


def project_detail(request, pk):
    project = project_for(request, pk)
    items = Item.objects.visible_to(request.user).filter(project=project)
    all_lists = items.filter(kind=Kind.LIST, parent=None)
    lists = all_lists.filter(status=Status.ACTIVE).select_related("project")
    lists = list(lists)
    # Listed at the end of the project's to-dos page (decided 2026-11-28)
    archived_count = all_lists.filter(status=Status.ARCHIVED).count()
    counts = glance.list_counts(request.user, lists, schedules.today())
    for todolist in lists:
        todolist.open_count, todolist.overdue_count = counts.get(todolist.pk, (0, 0))
    # Cut after joining: an assignment with its creation (decided 2026-12-13
    # by the user, verification round 29)
    events = feed.latest(
        Event.objects
        .visible_to(request.user)
        .filter(project=project)
        .exclude(action=Action.REACTED)
        .select_related("actor", "project", "item__answer"),
        FRONT_EVENTS,
    )
    feed.attach(events, request.user)
    front_messages = file_queries.front_messages(project, request.user)
    front_files = file_queries.front_files(project, request.user)
    root_counts = file_queries.root_counts(project, request.user)
    # A to-do created and assigned is one line, as in the activity (decided
    # 2026-12-13 by the user, UI review: "Ada assigned Ada to …" below
    # "Ada created …"); completing and reopening, moves back and forth net
    # out as in the activity (found 2026-12-14 in verification round 31);
    # round trips leave no line in the project they left, a move on there
    # says "from Website" (``final_state()``, found 2026-12-14 in
    # verification round 32)
    events = [
        feed.final_state([event])
        for event in feed.with_assignments(feed.netted(events, user=request.user))[
            :FRONT_EVENTS
        ]
    ]
    return render(
        request,
        "projects/project_detail.html",
        {
            "project": project,
            "lists": lists,
            "archived_count": archived_count,
            "can_manage": project_ops.can_manage_project(request.user),
            "can_archive": project_ops.can_change_settings(request.user),
            # Only where there's a project to merge into
            # (specs/merging-projects.md)
            "can_merge": project_ops.merge_targets(request.user, project).exists(),
            # Named only for those who may open it
            "merged_into": project.merged_into
            if project.merged_into_id
            and project.merged_into.is_accessible_to(request.user)
            else None,
            "can_create_lists": ops.can_create(request.user, Kind.LIST)
            and ops.takes_new(project),
            # Avatars by organization, as on the people page (decided
            # 2026-11-28, GitHub issue #4), the active people only (decided
            # 2026-11-29, GitHub issue #6)
            "member_groups": project_groups(
                project,
                [
                    (m,)
                    for m in project.memberships
                    .filter(user__is_active=True)
                    .select_related("user__organization")
                    .order_by(Lower("user__full_name"), "user__email")
                ],
                can_add=False,
                viewer=request.user,
            ),
            "front_messages": front_messages,
            "front_files": front_files,
            "root_counts": root_counts,
            # One empty state instead of the sections' (decided 2026-12-13
            # by the user, UI review)
            "is_empty": not (
                lists
                or archived_count
                or front_messages
                or front_files
                or any(root_counts.values())
                # Nor with check-ins (decided 2026-12-13 by the user,
                # verification round 27)
                or items.filter(kind=Kind.QUESTION).exists()
            ),
            "events": events,
        },
    )
