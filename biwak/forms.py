import json

from django import forms
from django.forms.renderers import TemplatesSetting
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext, gettext_lazy as _

from biwak.richtext.preserve import keep_source
from biwak.richtext.text import line_breaks


# Django 6.1's label of empty choices (``BLANK_CHOICE_LABEL``) has no German
# translation yet: ours, kept in the catalog because it appears here
BLANK_CHOICE_LABEL = _("- Select an option -")


def next_url(request):
    """Where to go after saving, e.g. back to the meeting amending the
    proposal or to the circle's page (``?next=`` or a ``next`` field)"""
    url = request.POST.get("next") or request.GET.get("next")
    if url and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return url
    return None


class DateInput(forms.DateInput):
    """``<input type="date">``, whose value is always ISO: the browser
    doesn't read the language's format (07.02.2020)"""

    input_type = "date"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%d")


class TimeInput(forms.TimeInput):
    """``<input type="time">`` with an ISO value (hours and minutes)"""

    input_type = "time"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%H:%M")


class Renderer(TemplatesSetting):
    """Fields with Bootstrap's markup, see ``forms/field.html``"""

    field_template_name = "forms/field.html"


class BootstrapMixin:
    """Bootstrap's classes on the widgets, also of fields added later"""

    # The item whose texts these are (or the project of a new one): the
    # editors show the names its readers read (``editor_names()``, found
    # 2026-11-29, verification round 9); ``mentions()`` sets it
    mention_item = None
    mention_project = None

    def mentions(self, item, *names):
        """The ``@`` list of the fields ``names``: the item's people"""
        from django.urls import reverse

        self.mention_item = item
        url = reverse("mentionable", args=[item.pk])
        for name in names:
            self.fields[name].widget.attrs["data-mentions"] = url

    def __getitem__(self, name):
        widget = self.fields[name].widget
        if isinstance(
            widget,
            forms.CheckboxInput | forms.RadioSelect | forms.CheckboxSelectMultiple,
        ):
            css = "form-check-input"
        elif isinstance(widget, forms.Select | forms.SelectMultiple):
            css = "form-select"
        else:
            css = "form-control"
        classes = widget.attrs.get("class", "").split()
        if css not in classes:
            widget.attrs["class"] = " ".join([*classes, css])
        if isinstance(widget, forms.Textarea):
            # Autocompleting @mentions of roles, see mentions.js
            widget.attrs.setdefault("data-mentions", "")
            # Every text is Markdown: the toolbar of toolbar.js
            widget.attrs.setdefault("data-toolbar", "")
            bound = super().__getitem__(name)
            value = bound.value()
            if isinstance(value, str) and "](person:" in value:
                from biwak.activity.mentions import editor_names

                # The reader's names for stale labels (verification round 8)
                widget.attrs["data-mention-names"] = json.dumps(
                    editor_names(value, self.mention_item, project=self.mention_project)
                )
            return bound
        return super().__getitem__(name)

    def _clean_fields(self):
        super()._clean_fields()
        # Texts with \n line breaks only, as the live editor counts them;
        # what the rich editor didn't change keeps its source
        # (specs/rich-editor.md). Titles (one line) as typed.
        for name, field in self.fields.items():
            value = self.cleaned_data.get(name)
            if not isinstance(value, str):
                continue
            initial = self.get_initial_for_field(field, name)
            initial = initial if isinstance(initial, str) else ""
            if isinstance(field.widget, forms.Textarea):
                initial = line_breaks(initial)
                value = line_breaks(value)
                if initial:
                    value = keep_source(value, initial)
            if "](person:" in value:
                from biwak.activity.mentions import safe_labels

                # Never an address as a label, also typed by hand
                # (verification round 8), in titles too (round 22: stored
                # as typed); the mentions the text had stay as they were
                # (verification round 9)
                # A title (one line) as plain text (verification round 23)
                value = safe_labels(
                    value,
                    initial,
                    markdown=isinstance(field.widget, forms.Textarea),
                )
                # Longer now (an address label is the neutral name): the
                # form's error, not a 500 (verification round 23)
                limit = getattr(field, "max_length", None)
                if limit is not None and len(value) > limit:
                    self.add_error(name, too_long(limit))
                    continue
            self.cleaned_data[name] = value


def too_long(limit):
    """A text longer than ``limit`` with its mentions as stored (the pages'
    forms, the API; decided 2026-12-09 by the user, verification round
    23: the length named was the stored one, not what was typed)"""
    return gettext(
        "Too long: at most %(limit)d characters. Mentions count with the full name."
    ) % {"limit": limit}


class ColorSwatches(forms.RadioSelect):
    """A row of radio swatches, one per color, plus "None": the color's name
    is the accessible label and title (``forms/color_swatches.html``)"""

    template_name = "forms/color_swatches.html"
    option_template_name = "forms/color_swatch_option.html"


class Form(BootstrapMixin, forms.Form):
    pass


class ModelForm(BootstrapMixin, forms.ModelForm):
    pass


class Confirming(Form):
    """``confirmed``: what the sentences shown were about (moving and
    copying across projects, moving to-dos into a list clients see)"""

    confirmed = forms.CharField(widget=forms.HiddenInput, required=False)

    def asked(self, key):
        """Whether the person saw the sentences about ``key``; if not,
        the form shown again asks"""
        if self.cleaned_data.get("confirmed") == key:
            return True
        data = self.data.copy()
        data["confirmed"] = key
        self.data = data
        return False


def people_picker_attrs(placeholder=None):
    """What turns a ``<select multiple>`` of people into the picker of
    ``frontend/people-picker.js`` and the texts it shows; without
    JavaScript the select stays as it is"""
    return {
        "data-people-picker": "",
        "data-placeholder": placeholder or _("Assign…"),
        "data-empty": _("Nobody found"),
        "data-remove": _("Remove %(name)s"),
        "data-new": _("not in the project yet"),
    }


class PeopleSelect(forms.SelectMultiple):
    """People to choose from, with search, avatars and pills
    (``frontend/people-picker.js``): assignees, subscribers, whom to
    notify. Each option says whether the person is a member when the
    queryset says (``ops.assignable_people()``: assigning staff who aren't
    makes them one)."""

    placeholder = None
    # With ``data-clients-follow``: whether the checkbox starts ticked
    clients_shown = True

    def __init__(self, attrs=None):
        super().__init__({**people_picker_attrs(self.placeholder), **(attrs or {})})
        # A function returning the teams to offer (``PeopleField.offer_teams()``)
        self.teams = None
        # And the project's people at once (``offer_teams(everybody=True)``)
        self.groups = None

    def team_attrs(self):
        """``data-teams`` and its texts, for staff where teams are offered
        (specs/teams.md); nothing otherwise"""
        teams = self.teams() if self.teams is not None else None
        groups = self.groups() if self.groups is not None else None
        if not (teams or groups):
            return {}
        from biwak.teams.picking import picker_texts

        attrs = picker_texts()
        if teams:
            attrs["data-teams"] = json.dumps(teams)
        if groups:
            attrs["data-project-groups"] = json.dumps(groups)
        return attrs

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["attrs"].update(self.team_attrs())
        return context

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        instance = getattr(value, "instance", None)
        if instance is not None and hasattr(instance, "is_member"):
            option["attrs"]["data-member"] = "true" if instance.is_member else "false"
        if instance is not None and getattr(instance, "is_client", False):
            # Offered only while clients see it (frontend/told.js)
            option["attrs"]["data-client"] = "true"
            if self.attrs.get("data-clients-follow") and not self.clients_shown:
                option["attrs"]["disabled"] = True
        if instance is not None and hasattr(instance, "avatar_json"):
            option["attrs"]["data-avatar"] = instance.avatar_json
        if instance is not None and hasattr(instance, "away_until"):
            # "away until 3 Dec" in the list, the note once in the form when
            # picked (specs/quiet-hours.md)
            from biwak.accounts.quiet import option_attrs

            option["attrs"].update(option_attrs(instance))
        return option


class PeopleField(forms.ModelMultipleChoiceField):
    """People in the picker, by the name the one looking may know"""

    widget = PeopleSelect

    def __init__(self, queryset, **kwargs):
        kwargs.setdefault("required", False)
        super().__init__(queryset, **kwargs)

    def offer_teams(self, *, project, visible, already=(), everybody=False):
        """Offers teams in the picker (specs/teams.md): picking one adds
        the members among the options (not those who aren't members yet:
        a team never adds anyone to a project). ``project`` and ``visible``
        say why the others are left out; ``already`` (IDs, or a function
        returning them when rendering) are in already, like the subscribers.
        ``everybody`` also offers the project's staff and everybody on it,
        first (subscribers and "Also tell…", specs/subscribers.md)."""

        def offered():
            queryset = self.queryset
            if "is_member" in queryset.query.annotations:
                return dict(queryset.values_list("pk", "is_member"))
            return dict.fromkeys(queryset.values_list("pk", flat=True))

        def teams():
            from biwak.activity.mentions import reader
            from biwak.teams.operations import can_see
            from biwak.teams.picking import picker_teams

            viewer = reader()
            if not can_see(viewer):
                return []
            return picker_teams(
                viewer, offered(), project=project, visible=visible, already=already
            )

        def groups():
            from biwak.activity.mentions import reader
            from biwak.teams.picking import project_groups

            return project_groups(
                reader(), offered(), project=project, visible=visible, already=already
            )

        self.widget.teams = teams
        if everybody:
            self.widget.groups = groups

    def label_from_instance(self, obj):
        # Who is looking: the request's user (biwak.activity.mentions)
        from biwak.activity.mentions import reader
        from biwak.organizations.names import display_name

        name = display_name(obj, reader())
        if not obj.is_active:
            # Chosen ones who left (specs/handover.md)
            return _("%(name)s (inactive)") % {"name": name}
        return name


class ComboboxSelect(forms.Select):
    """A select with a search field which finds the typed words anywhere in
    the options (``frontend/combobox.js``, from Workbench's; specs/ui.md,
    "Forms"): for selects with many choices. Without JavaScript it's the plain
    select. ``search`` returns more text to find an option by (an address),
    given the option's model instance."""

    def __init__(self, attrs=None, choices=(), *, search=None):
        super().__init__(
            {
                "data-combobox": "",
                "data-placeholder": _("Search…"),
                "data-empty": _("Nothing found"),
                **(attrs or {}),
            },
            choices,
        )
        self.search = search

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        instance = getattr(value, "instance", None)
        if self.search is not None and instance is not None:
            option["attrs"]["data-search"] = self.search(instance)
        return option


def person_label(person):
    """Who someone is, in a long list of people: "Ada Example · Example
    Client Ltd", the organization's name (staff without one: "staff");
    not again after "Someone at Example Client Ltd" (verification round 8)"""
    from biwak.accounts.readers import reader

    if person.name_has_organization(reader()):
        return str(person)
    if person.is_integration:
        return f"{person} · {_('integration')}"
    if person.organization_id:
        return f"{person} · {person.organization_name}"
    if not person.is_client:
        return f"{person} · {_('staff')}"
    return str(person)


class PersonChoiceField(forms.ModelChoiceField):
    """A person out of many, in a combobox; ``with_address`` also finds them
    by their address (for those who may see addresses)"""

    def __init__(self, queryset, *, with_address=False, **kwargs):
        kwargs.setdefault(
            "widget",
            ComboboxSelect(
                search=(lambda person: person.email or "") if with_address else None
            ),
        )
        super().__init__(queryset, **kwargs)

    def _set_queryset(self, queryset):
        # The organization's name in each label, without a query per person
        if queryset is not None:
            queryset = queryset.select_related("organization")
        super()._set_queryset(queryset)

    queryset = property(forms.ModelChoiceField._get_queryset, _set_queryset)

    def label_from_instance(self, obj):
        return person_label(obj)
