"""Filtering by a team (specs/teams.md, "Filtering by a team"): the activity
by what the team's members did, to-dos by whether one of them is assigned.
Only staff: clients never get the filter, and a team in their query is
ignored like a field they don't have (pages) or not found (API).
Externals filter by the members they may know (``known_people()``), as
everywhere else teams show."""

from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from biwak.accounts.models import User
from biwak.teams.models import Team
from biwak.teams.operations import can_see


def filter_teams(viewer):
    """The teams the viewer may filter by, by name: all of them for staff,
    none for clients"""
    if not can_see(viewer):
        return Team.objects.none()
    return Team.objects.order_by(Lower("name"))


def team_choices(viewer, chosen=None):
    """The choices of a filter form's team field, the empty one the
    default; empty without teams to choose (the field goes), unless staff
    chose one (``chosen``, the query's value): a team remembered after the
    last one was deleted shows the field's error instead of being ignored
    (verification round 12), so the remembered filter is dropped"""
    if not can_see(viewer):
        return []
    teams = list(filter_teams(viewer))
    if not teams and not chosen:
        return []
    return [("", _("All teams")), *((str(team.pk), team.name) for team in teams)]


def team_members(viewer, team):
    """The members of ``team`` (a team or its ID) the viewer may know, active
    or not: everybody for own staff, ``known_people()`` for externals,
    nobody for clients"""
    if not can_see(viewer):
        return User.objects.none()
    members = User.objects.filter(team_memberships__team=team)
    if not viewer.sees_all_access:
        from biwak.organizations.people import known_people

        members = members.filter(pk__in=known_people(viewer).values("pk"))
    return members


def find_team(viewer, pk):
    """The team with the ID ``pk`` (an int or a string) the viewer may filter
    by, or None"""
    if pk is None or not str(pk).isdecimal():
        return None
    return filter_teams(viewer).filter(pk=int(pk)).first()
