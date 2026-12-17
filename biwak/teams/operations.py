"""Managing teams (specs/teams.md): any own staff creates, renames, changes
and deletes them; externals and clients don't. The audit log records it
(the trigger on the tables). Teams aren't items: no events, nobody is
told."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from biwak.accounts.models import User
from biwak.items.operations import Gone
from biwak.organizations.models import normalize_name
from biwak.organizations.operations import deleted_meanwhile
from biwak.projects import locks
from biwak.teams.models import Team, TeamMember


NAME_LENGTH = Team._meta.get_field("name").max_length
# "bwkt": the advisory locks' first key for teams' names
NAMES_NAMESPACE = int.from_bytes(b"bwkt")


def lock_name(name):
    """The lock of the name a team is about to get
    (``locks.lock_values()``), first in the operation: two creates or
    renames with one name at the same moment check one after the other,
    the second gets the error ``clean_name()`` gives (found 2026-12-04,
    the risks of verification round 16: a 500)"""
    locks.lock_values(NAMES_NAMESPACE, [normalize_name(name)])


def can_manage(user):
    """Own staff (``User.sees_all_access``)"""
    return user.is_authenticated and user.is_active and user.sees_all_access


def can_see(user):
    """Staff, own staff and externals; clients never see a team's name"""
    return user is not None and user.is_authenticated and not user.is_client


def _check_manage(actor):
    if not can_manage(actor):
        raise PermissionError(_("Only your own staff manage teams."))


def clean_name(name, *, instance=None):
    """The normalized name, ``ValidationError`` when empty, too long or
    taken (ignoring case and spaces); under ``lock_name()`` in the
    operations"""
    name = normalize_name(name)
    if not name:
        raise ValidationError(_("Enter a name."))
    if len(name) > NAME_LENGTH:
        raise ValidationError(
            _("At most %(count)s characters.") % {"count": NAME_LENGTH}
        )
    taken = Team.objects.filter(name__iexact=name)
    if instance is not None:
        taken = taken.exclude(pk=instance.pk)
    if taken.exists():
        raise ValidationError(
            _("There is a team called “%(name)s” already.") % {"name": name}
        )
    return name


def _people(members):
    """Users from users or IDs, their rows locked (``FOR NO KEY UPDATE``,
    in id order, as ``locks.lock_access()``): an account deleted meanwhile
    (an invitation withdrawn) is found missing instead of failing at the
    commit (found 2026-12-04, the risks of verification round 15).
    ``ValidationError`` on ``members`` for unknown IDs and accounts
    deleted meanwhile"""
    ids = {getattr(member, "pk", member) for member in members}
    rows = list(
        User.objects
        .select_for_update(no_key=True)
        .filter(pk__in=ids)
        .order_by("pk")
        .values_list("pk", "is_integration", "full_name")
    )
    if integrations := [name for _pk, is_integration, name in rows if is_integration]:
        # Not in teams (decided 2026-12-17 by the user, issue #15)
        raise ValidationError({
            "members": [
                _("%(name)s is an integration: it can't be in a team.") % {"name": name}
                for name in integrations
            ]
        })
    found = {pk for pk, _is_integration, _name in rows}
    if missing := ids - found:
        users = {m.pk: m for m in members if isinstance(m, User)}
        errors = [deleted_meanwhile(users[pk]) for pk in sorted(missing & set(users))]
        if unknown := sorted(missing - set(users)):
            errors.append(
                _("Nobody with the ID %(ids)s.")
                % {"ids": ", ".join(str(pk) for pk in unknown)}
            )
        raise ValidationError({"members": errors})
    return found


def _lock(team):
    """Locks the team's row (``FOR NO KEY UPDATE``): deleted meanwhile,
    ``Gone`` (found 2026-12-04, verification round 17: a rename saved
    nothing, ``NotUpdated``, new members failed at the commit, both 500s);
    nor deleted or changed by others until done (found 2026-12-05,
    verification round 18: a delete while the members were saved was a
    500 at the commit, two deletes at once both "succeeded")"""
    if not Team.objects.select_for_update(no_key=True).filter(pk=team.pk):
        raise Gone(_("%(team)s was deleted meanwhile.") % {"team": team})


@transaction.atomic
def create_team(*, name, members=(), actor):
    _check_manage(actor)
    lock_name(name)
    team = Team.objects.create(name=clean_name(name))
    TeamMember.objects.bulk_create([
        TeamMember(team=team, user_id=pk) for pk in _people(members)
    ])
    return team


@transaction.atomic
def update_team(team, *, name=None, members=None, actor):
    """Renames and replaces the members (``None`` leaves either alone)"""
    _check_manage(actor)
    if name is not None:
        lock_name(name)
    _lock(team)
    if name is not None:
        team.name = clean_name(name, instance=team)
        team.save(update_fields=["name"])
    if members is not None:
        wanted = _people(members)
        team.memberships.exclude(user__in=wanted).delete()
        have = set(team.memberships.values_list("user", flat=True))
        TeamMember.objects.bulk_create([
            TeamMember(team=team, user_id=pk) for pk in wanted - have
        ])
    return team


@transaction.atomic
def delete_team(team, *, actor):
    """What was picked with it stays: only people were stored"""
    _check_manage(actor)
    _lock(team)
    team.delete()
