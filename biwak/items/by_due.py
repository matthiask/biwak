"""The list by due date and the iCal feed (specs/todos.md, stage 2)"""

import datetime as dt

from django import forms
from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.db.models import Exists, Max, OuterRef, Subquery
from django.db.models.functions import Coalesce, Greatest
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import translation
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from icalendar import Calendar, Event as CalendarEvent

from biwak import schedules
from biwak.accounts import sso
from biwak.accounts.languages import language_for
from biwak.accounts.models import CalendarToken, User
from biwak.activity import mentions
from biwak.activity.mentions import known_to
from biwak.activity.models import Event
from biwak.api_conventions import absolute
from biwak.forms import Form
from biwak.items import due, glance
from biwak.items.filters import ANYBODY, assignee_choices, without_empty
from biwak.items.models import Assignment, Item, Kind, Status
from biwak.projects.models import Membership, Project
from biwak.projects.views import project_for
from biwak.teams.filtering import find_team, team_choices
from biwak.teams.operations import can_see as can_see_teams


PAGE_SIZE = 50


class FilterForm(Form):
    """The filters, submitted with GET; invalid values show an error and no
    to-dos instead of being ignored"""

    project = forms.ModelChoiceField(
        label=_("project"),
        queryset=Project.objects.none(),
        required=False,
        empty_label=_("All projects"),
    )
    assignee = forms.ChoiceField(label=_("assigned to"), required=False)
    # One of its members assigned (specs/teams.md, "Filtering by a team"):
    # staff only, and only when there are teams
    team = forms.ChoiceField(label=_("team"), required=False)
    assigned_by = forms.ChoiceField(
        label=_("assigned by"),
        required=False,
        choices=[("", _("Anybody")), ("me", _("Me"))],
    )
    state = forms.ChoiceField(
        label=_("state"),
        required=False,
        choices=[("", _("Open")), ("completed", _("Completed"))],
    )
    visible = forms.ChoiceField(
        label=_("visibility"),
        required=False,
        choices=[
            ("", _("Everything")),
            ("yes", _("Visible to clients")),
            ("no", _("Internal")),
        ],
    )

    grouping = forms.ChoiceField(
        label=_("group by"),
        required=False,
        # The default is the empty choice, so it stays out of the URL
        choices=[("", _("Project")), ("due", _("Due date"))],
    )

    def __init__(self, data, *, user, project=None):
        super().__init__(data)
        if project is not None:
            del self.fields["project"]
            # The people assigned to its to-dos, like a list's filter, also
            # in an archived project or a template, which list their
            # to-dos here but have no members (templates) or aren't
            # active (decided 2026-11-28 by the user, verification round 3);
            # not those of its archived lists, which the page leaves out
            # (verification round 39)
            assigned = Assignment.objects.filter(
                user=OuterRef("pk"),
                todo__item__project=project,
                todo__item__parent__status=Status.ACTIVE,
            ).exclude(todo__item__status=Status.TRASHED)
            people = known_to(User.objects.filter(Exists(assigned)), project, user)
        else:
            projects = Project.objects.accessible_to(user).active()
            self.fields["project"].queryset = projects
            # Members of the active projects, and those assigned to open
            # to-dos the person sees elsewhere: people who left, whose own
            # projects are archived, stay in copied lists and templates
            # until they're handed over (verification round 37); those the
            # page lists across projects (``due.across_projects()``: not
            # templates, archived projects or lists, verification round 38)
            assigned = Assignment.objects.filter(
                user=OuterRef("pk"),
                todo__completed_at__isnull=True,
                todo__item__in=due.across_projects(
                    Item.objects.visible_to(user).exclude(status=Status.TRASHED)
                ),
            )
            people = User.objects.filter(
                Exists(
                    Membership.objects.filter(user=OuterRef("pk"), project__in=projects)
                )
                | Exists(assigned)
            )
        self.fields["assignee"].choices = assignee_choices(
            user, people, mine=default_assignee(project, data, user) == "me"
        )
        if choices := team_choices(user, data.get("team")):
            self.fields["team"].choices = choices
        else:
            del self.fields["team"]
        if user.is_client:
            del self.fields["visible"]


def default_assignee(project, query, user):
    """What the empty "assigned to" means: across projects mine (everybody's
    can get huge), in a project anybody's, and anybody's for the to-dos I
    assigned too (else they'd be only those I gave myself; decided
    2026-11-22) and for a team's (else they'd be only mine with one of
    them; staff only, clients have no team filter)"""
    team = query.get("team") and can_see_teams(user)
    if project is None and query.get("assigned_by") != "me" and not team:
        return "me"
    return ANYBODY


FILTERS = ["project", "assignee", "team", "assigned_by", "state", "visible"]


TodoGrouping = type("TodoGrouping", (), {"PROJECT": "project", "DUE": "due"})


def _title(data):
    """What the filters show: mine, the ones I assigned (to others too),
    or to-dos"""
    if data.get("assignee") == "me":
        return _("My to-dos")
    if data.get("assigned_by") == "me":
        return _("To-dos I assigned")
    return _("To-dos")


def todos_by_due(request, project=None):
    """Open to-dos by due date across the projects the person sees, or in
    one project; ``?assignee=me`` is "My to-dos". Rows are completed in
    place (``todo_toggle``)."""
    query = without_empty(request.GET)
    default = default_assignee(project, query, request.user)
    # Links spelling a default out (from before, or written by hand): the
    # default is the empty choice
    if query.get("assignee") == default:
        del query["assignee"]
    # By project spelled out, or a grouping there is none of: the default,
    # ignored like a parameter without a field (decided 2026-12-16 by the
    # user, verification round 33: "Nothing to do." with the error)
    if "grouping" in query and query["grouping"] != TodoGrouping.DUE:
        del query["grouping"]
    form = FilterForm(query, user=request.user, project=project)
    valid = form.is_valid()
    data = dict(form.cleaned_data) if valid else {}
    if valid:
        assignee = data["assignee"] or default
        data["assignee"] = "" if assignee == ANYBODY else assignee
    completed = data.get("state") == "completed"
    todos = due.todos(
        request.user,
        project=project or data.get("project"),
        assignee=data.get("assignee") or None,
        assigned_by=data.get("assigned_by") or None,
        team=find_team(request.user, data.get("team")),
        completed=completed,
        visible_to_clients={"yes": True, "no": False}.get(data.get("visible")),
    )
    if not valid:
        todos = todos.none()
    todos = glance.with_signals(todos)
    # A refused filter keeps the valid grouping, for the reset too
    # (verification round 32)
    grouping = form.cleaned_data.get("grouping") or TodoGrouping.PROJECT
    # "Assigned to me" in the header: the same filters with me as the
    # assignee (specs/todos.md, "The to-dos page")
    mine = query.copy()
    mine.pop("page", None)
    mine.pop("assignee", None)
    if default != "me":
        mine["assignee"] = "me"
    context = {
        "mine_query": mine.urlencode(),
        "is_mine": data.get("assignee") == "me",
        # Reset only when a filter is set; the grouping is a view, not a filter
        "filtered": any(query.get(name) for name in FILTERS if name in form.fields),
        "grouping": grouping,
        # "Reset filters" keeps the grouping (decided 2026-12-14 by the
        # user, verification round 31)
        "reset_url": request.path
        + (f"?grouping={grouping}" if grouping != TodoGrouping.PROJECT else ""),
        "form": form,
        "project": project,
        "completed": completed,
        "title": _title(data),
    }
    if project is not None:
        # At the end, the project page links here (decided 2026-11-28)
        context["archived_lists"] = list(
            Item.objects.visible_to(request.user).filter(
                project=project, kind=Kind.LIST, parent=None, status=Status.ARCHIVED
            )
        )
        context["archived_open"] = bool(request.GET.get("archived"))
    if completed:
        page = Paginator(
            todos.order_by("-todo__completed_at", "-pk"), PAGE_SIZE
        ).get_page(request.GET.get("page"))
        query = query.copy()
        query.pop("page", None)
        context |= {"page": page, "querystring": query.urlencode()}
    else:
        # Not yet started: collapsed at the end (specs/start-dates.md)
        today = schedules.today()
        context["later"] = list(due.starting_later(todos, today))
        todos = todos.filter(due.started(today))
        if grouping == TodoGrouping.PROJECT:
            context["projects"] = due.by_project(todos)
        else:
            context["sections"] = due.sections(due.ordered(todos), today)
    return render(request, "items/todos_by_due.html", context)


def project_todos(request, pk):
    return todos_by_due(request, project=project_for(request, pk))


# The iCal feed ----------------------------------------------------------


def _changed_at():
    """The item's latest change: its latest event, or ``updated_at``"""
    latest = Subquery(
        Event.objects
        .filter(item=OuterRef("pk"))
        .values("item")
        .annotate(latest=Max("created_at"))
        .values("latest")[:1]
    )
    return Greatest("updated_at", Coalesce(latest, "updated_at"))


def calendar_for(user):
    """The person's open to-dos with a due date as all-day events, until the
    due date (from the start date if any); mentions
    as names the person may know, like the mails"""
    calendar = Calendar()
    calendar.add("prodid", "-//Biwak//To-dos//EN")
    calendar.add("version", "2.0")
    calendar.add("x-wr-calname", "Biwak")
    qs = (
        due
        .todos(user, assignee="me")
        .filter(todo__due_on__isnull=False)
        .annotate(changed_at=_changed_at())
    )
    with mentions.reading_as(user):
        for item in qs.order_by("todo__due_on", "pk"):
            event = CalendarEvent()
            event.add("uid", f"todo-{item.pk}@biwak")
            event.add("summary", mentions.title(item.title, item))
            # From the start date when there's one (specs/start-dates.md)
            starts_on = item.todo.starts_on or item.todo.due_on
            event.add("dtstart", starts_on)
            if item.todo.due_on < dt.date.max:
                event.add("dtend", item.todo.due_on + dt.timedelta(days=1))
            else:
                # No day after 9999-12-31 (stored before dates were
                # bounded, verification round 13: a 500): as long instead
                event.add(
                    "duration", item.todo.due_on - starts_on + dt.timedelta(days=1)
                )
            # When it was last revised (RFC 5545): changing its dates is an
            # event, it doesn't touch ``updated_at`` (found 2026-11-28)
            event.add("dtstamp", item.changed_at)
            event.add("transp", "TRANSPARENT")
            event.add("url", absolute(item.get_absolute_url()))
            todolist = mentions.plain(item.parent.title, item.parent, markdown=False)
            event.add("description", f"{item.project} / {todolist}")
            calendar.add_component(event)
    return calendar


@login_not_required
@never_cache
def calendar_feed(request, token):
    """No login: the secret in the URL is the key. It shows what the person
    sees now (nothing once they're inactive); an old link is a 404."""
    link = CalendarToken.objects.filter(token=token).select_related("user").first()
    if link is None or sso.requires_sso(link.user):
        # Not for organizations requiring single sign-on (specs/sso.md): a
        # link nobody signs in for would outlast leaving the company
        raise Http404
    # In its owner's language, not the calendar app's (specs/languages.md)
    with translation.override(language_for(link.user)):
        ical = calendar_for(link.user).to_ical()
    response = HttpResponse(ical, content_type="text/calendar; charset=utf-8")
    response["Cache-Control"] = "private, no-store"
    return response
