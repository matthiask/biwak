"""Managing organizations (specs/organizations.md, "Managing"): the
own staff create client and external organizations, rename and merge them,
change their kind and domains; the audit log records it (the trigger on the
tables). Deleting only organizations without people. Who fits into an
organization is its kind's (``Kind``, decided 2026-11-28 by the user): a
client organization has only clients, an external one only staff. Moving
staff and externals and anything about who belongs to the own organization
(marking it too) are for admins only: admins manage the own team, own
staff externals, clients and their organizations (decided 2026-12-02 by
the user, verification round 12; admins managed externals too since
2026-11-21); it decides who sees all-access projects."""

import copy
import hashlib
import json
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.text import get_text_list
from django.utils.translation import (
    gettext as _,
    gettext_lazy,
    ngettext,
)

from biwak.organizations.models import (
    DOMAIN,
    FREE_MAIL_DOMAINS,
    MICROSOFT_CONSUMER_TENANT,
    IdP,
    Kind,
    Organization,
    SignIn,
    normalize_domain,
    normalize_name,
)
from biwak.projects import locks


def sight(people):
    """What ``access_changed()`` compares with: call it before the change"""
    from biwak.checkins.operations import questions_seen

    return questions_seen(set(people) - {None})


def access_changed(people, *, seen, actor):
    """These people (IDs) may have stopped seeing all-access projects: their
    subscriptions in projects they can't open anymore go and they're
    unassigned from the open to-dos there (like ``remove_member()``;
    decided 2026-11-29 by the user, verification round 5:
    ``items.operations.unassign_unseen()``), and their open editors and
    pages check their access again after the commit. Or started seeing
    them: the check-ins they're asked and didn't see before (``seen``,
    ``sight()`` before the change) are subscribed (``subscribe_asked()``).
    Call it after the change."""
    from biwak.accounts.models import User
    from biwak.checkins.operations import subscribe_asked
    from biwak.collab import live
    from biwak.items.operations import unassign_unseen
    from biwak.live import announce
    from biwak.projects.operations import forget_lost_access

    for user in User.objects.filter(pk__in=set(people) - {None}):
        forget_lost_access(user)
        unassign_unseen(user, actor=actor)
        subscribe_asked(user, seen=seen)
        live.check_access(user=user.pk)
        # Their lantern may have lost unread items: their own tabs fetch
        # the count (decided 2026-12-10 by the user, verification round 24)
        announce.lantern_changed([user.pk])


def made_client(user, *, actor):
    """Staff made a client (the Django admin, decided 2026-11-28): open
    to-dos they can't see as a client any more lose them as assignee
    (``unassign()``, like ``remove_member()``), their subscriptions there
    go and they leave their teams (staff's, specs/teams.md). What a client
    sees (``Item.objects.visible_to()``) by its columns, so it's the same
    for an inactive person."""
    from biwak.activity.models import Subscription
    from biwak.items import operations as item_ops
    from biwak.items.models import Item, Kind
    from biwak.teams.models import TeamMember

    # What they created as staff stays out of what they change
    # (``items.operations.can_change()``, decided 2026-11-28): the period
    # they were staff ends now
    now = timezone.now().isoformat()
    periods = list(user.staff_periods)
    if periods and periods[-1][1] is None:
        periods[-1] = [periods[-1][0], now]
    else:
        periods.append([None, now])
    user.staff_periods = periods
    user.save(update_fields=["staff_periods"])
    seen = Item.objects.filter(
        is_client_visible=True,
        project__memberships__user=user,
        project__is_template=False,
    ).values("pk")
    Subscription.objects.filter(user=user).exclude(item__in=seen).delete()
    todos = (
        Item.objects
        .filter(kind=Kind.TODO, todo__assignees=user, todo__completed_at__isnull=True)
        .exclude(pk__in=seen)
        .order_by("pk")
    )
    for item in todos.select_related("todo", "project"):
        item_ops.unassign(item, [user], actor=actor, incidental=True)
    TeamMember.objects.filter(user=user).delete()


def role_changed(user, before, *, seen, actor):
    """After a person's organization or "is client" changed (``before``,
    the person as they were; ``seen``, ``sight()`` before the change):
    what they can't open any more goes (``access_changed()``), staff made
    a client lose what a client can't see (``made_client()``), a client
    made staff starts a period as staff (``made_staff()``), and who stops
    being own staff leaves the templates (``left_own_staff()``). The
    Django admin's save does it, and so does ``update_organization()``
    making an external organization's people clients (decided 2026-11-30
    by the user)."""
    if (before.organization_id, before.is_client) != (
        user.organization_id,
        user.is_client,
    ):
        access_changed([user.pk], seen=seen, actor=actor)
    if before.is_client and not user.is_client:
        made_staff(user)
    if user.is_client and not before.is_client:
        made_client(user, actor=actor)
    if before.sees_all_access and not user.sees_all_access:
        # Own staff moved to an external organization (decided 2026-11-28)
        # or made a client (decided 2026-11-29 by the user, verification
        # round 4: they stayed among the templates' people asked)
        left_own_staff(user, actor=actor)


def made_staff(user):
    """A client made staff (the Django admin): a period as staff starts,
    so made a client again they keep what they created as a client
    (decided 2026-11-29, verification round 4, specs/access.md)"""
    user.staff_periods = [*user.staff_periods, [timezone.now().isoformat(), None]]
    user.save(update_fields=["staff_periods"])


def left_own_staff(user, *, actor):
    """Own staff moved to an external organization (or none: an individual
    external) are unassigned from the open to-dos of templates
    (``unassign()``), which externals don't see, so projects made from them
    don't add them as members (decided 2026-11-28 by the user, verification
    round 2; ``made_client()`` does it for staff made clients), and leave
    the people asked of the templates' check-ins (``set_people()``, decided
    2026-11-28 by the user, verification). Also for everybody who stops
    being own staff when another organization is marked as the own
    (``mark_own()``)."""
    from biwak.checkins import operations as checkin_ops
    from biwak.checkins.models import Question
    from biwak.items import operations as item_ops
    from biwak.items.models import Item, Kind

    questions = (
        Question.objects
        .filter(item__project__is_template=True, people=user)
        .select_related("item__project")
        .order_by("pk")
    )
    for question in questions:
        people = [p for p in question.people.all() if p != user]
        checkin_ops.set_people(question.item, people, actor=actor)

    todos = Item.objects.filter(
        kind=Kind.TODO,
        project__is_template=True,
        todo__assignees=user,
        todo__completed_at__isnull=True,
    ).order_by("pk")
    for item in todos.select_related("todo", "project"):
        item_ops.unassign(item, [user], actor=actor, incidental=True)


def can_manage(user):
    """Own staff; externals and clients don't learn which
    organizations and people there are"""
    return user.is_authenticated and user.is_active and user.sees_all_access


def fit_reason(kind, *, is_client):
    """Why a client (or staff) doesn't fit into an organization of this
    kind, or None (decided 2026-11-28 by the user): a client organization
    has only clients, an external one only staff, the own one both"""
    if kind == Kind.CLIENT and not is_client:
        return _("A client organization has only clients.")
    if kind == Kind.EXTERNAL and is_client:
        return _("An external organization has only staff.")
    return None


def kind_for(is_client):
    """The kind of a new organization created for a client (or staff): the
    one they fit into"""
    return Kind.CLIENT if is_client else Kind.EXTERNAL


def misfit_message(org, *, is_client, name):
    """What refuses putting ``name`` (a client or staff) into ``org``, or
    None where they fit"""
    if org is None or org.fits(is_client=is_client):
        return None
    if is_client:
        return _(
            "%(name)s is a client and %(organization)s an external"
            " organization, which has only staff."
        ) % {"name": name, "organization": org}
    return _(
        "%(name)s is staff and %(organization)s a client organization, which"
        " has only clients."
    ) % {"name": name, "organization": org}


def check_fits(org, *, is_client, name):
    """``ValidationError`` unless a client (or staff) fits into ``org``"""
    if message := misfit_message(org, is_client=is_client, name=name):
        raise ValidationError(message)


def lock_joined(org):
    """Who moves into ``org`` (a person moved, the admin's save, an
    invitation creating one) locks its row ``FOR KEY SHARE``, after their
    project locks and their own row, and reads it again: merging it,
    marking the own organization, changing its kind and deleting it lock
    it ``FOR UPDATE`` before reading its people
    (``locks.lock_access(organizations=)``), so they either see who joined
    or are waited for (found 2026-11-29 after verification round 10: the
    foreign key is checked at the commit only, so a merge read the people
    without somebody moving in at the same moment). Returns ``org`` as it
    is now; ``ValidationError`` when it was merged or deleted meanwhile or
    the person doesn't fit its kind anymore (checked by the caller),
    ``locks.Busy`` when it became or stopped being the own organization
    (which decided the projects locked)."""
    if org is None:
        return None
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT kind, signin FROM {Organization._meta.db_table}"
            " WHERE id = %s FOR KEY SHARE",
            [org.pk],
        )
        row = cursor.fetchone()
    if row is None:
        raise gone_meanwhile(org)
    if (row[0] == Kind.OWN) != org.is_own:
        raise locks.Busy
    org.kind, org.signin = row
    return org


def lock_sign_in_of(*, people=(), org=None):
    """Locks the sign-in of ``people`` (users or ids) and of everybody in
    ``org`` (``locks.lock_sign_in()``), first in an operation that may
    require single sign-on of them (``sso.enforce_required()``: decided
    2026-12-08 by the user, verification round 21, as deactivating does)"""
    pks = {getattr(user, "pk", user) for user in people}
    if org is not None:
        pks.update(org.people.values_list("pk", flat=True))
    locks.lock_sign_in(pks)


def check_sign_in_locked(org, people):
    """``locks.Busy`` when ``org`` (read again under its row's lock)
    requires single sign-on of ``people`` (users or ids) whose sign-in the
    operation didn't lock first: read before the locks, it didn't require
    it or they weren't in it yet; trying again locks them"""
    pks = {getattr(user, "pk", user) for user in people}
    if org is not None and org.requires_sso and pks - locks.sign_in_locked():
        raise locks.Busy


def gone_meanwhile(org):
    """The ``ValidationError`` for ``org`` merged or deleted after the
    request read it"""
    return ValidationError(
        _("%(organization)s was merged into another one or deleted meanwhile.")
        % {"organization": org}
    )


def org_changed_meanwhile(org):
    """The refusal for a form saving ``org`` (as stored now) changed after
    the form was built from it (the Django admin's)"""
    return _("%(organization)s was changed meanwhile: nothing was saved.") % {
        "organization": org
    }


def read_again(*organizations, lock=False):
    """Reads ``organizations`` again (the instances take the stored
    values), after their rows' locks, or with ``lock`` locking them
    (``FOR UPDATE``, in id order): decided on as they are now (found
    2026-11-29, verification round 11: merged, deleted or marked the own
    one meanwhile); ``gone_meanwhile()`` for one that's gone"""
    rows = Organization.objects.order_by("pk")
    if lock:
        rows = rows.select_for_update()
    found = rows.in_bulk([org.pk for org in organizations])
    for org in organizations:
        if org.pk not in found:
            raise gone_meanwhile(org)
        for column in Organization._meta.concrete_fields:
            setattr(org, column.attname, getattr(found[org.pk], column.attname))


def can_touch(user, *organizations, person=None):
    """Whether the person may change who belongs to these organizations
    (and move ``person``): admins any; other own staff clients and
    externals, not in or out of the own organization, nor own staff or
    admins (decided 2026-12-02 by the user, verification round 12: "staff
    members should be able to manage people and organizations"; the own
    team stays with admins)"""
    if not can_manage(user):
        return False
    if person is not None and person.is_integration:
        # Integrations belong to no organization (decided 2026-12-17 by
        # the user, issue #15)
        return False
    if user.is_admin:
        return True
    if person is not None and (person.is_admin or person.sees_all_access):
        return False
    return not any(org is not None and org.is_own for org in organizations)


def _no_admin_externals(admins, *, own_after):
    """Admins are always own staff (decided 2026-11-21):
    ``ValidationError`` if any of these admins would be in another
    organization than the own one (``own_after``) afterwards"""
    if admins and not own_after:
        names = ", ".join(sorted(str(user) for user in admins))
        raise ValidationError(
            _(
                "Admins are always in your own organization: make %(names)s"
                " no admin first."
            )
            % {"names": names}
        )


def _admins_in(org):
    """The admins of the organization"""
    from biwak.accounts.models import User

    return list(User.objects.filter(is_admin=True, organization=org))


def _check_manage(actor):
    if not can_manage(actor):
        raise PermissionError("Only staff manage organizations.")


TOUCH_MESSAGE = gettext_lazy("Only admins change who belongs to your own organization.")


def _check_touch(actor, *organizations, person=None):
    _check_manage(actor)
    if not can_touch(actor, *organizations, person=person):
        raise PermissionError(str(TOUCH_MESSAGE))


# "bwko": the advisory locks' first key for organizations' names and domains
NAMES_NAMESPACE = int.from_bytes(b"bwko")


def lock_names(*, names=(), domains=None):
    """The locks of the names and the domains organizations are about to
    get (``locks.lock_values()``, ``None`` skipped), first in the
    operation, all at once: two creates or renames with one name or
    domain at the same moment check one after the other, the second gets
    the error ``clean_name()`` or ``clean_domains()`` gives (found
    2026-12-04, the risks of verification round 16: one name was a 500,
    one domain went to both)"""
    if isinstance(domains, str):
        domains = domains.replace(",", " ").split()
    locks.lock_values(
        NAMES_NAMESPACE,
        [
            *(f"name:{normalize_name(name)}" for name in names if name is not None),
            *(f"domain:{normalize_domain(domain)}" for domain in domains or ()),
        ],
    )


def clean_name(name, *, instance=None):
    """The normalized name, ``ValidationError`` when empty or taken
    (ignoring case and spaces); under ``lock_names()`` in the operations"""
    name = normalize_name(name)
    if not name:
        raise ValidationError(_("Enter a name."))
    taken = Organization.objects.filter(name__iexact=name)
    if instance is not None:
        taken = taken.exclude(pk=instance.pk)
    if taken.exists():
        raise ValidationError(
            _("There is an organization called “%(name)s” already.") % {"name": name}
        )
    return name


def clean_domains(domains, *, instance=None):
    """The normalized domains without duplicates, ``ValidationError`` for
    anything not a domain, free-mail domains and domains of another
    organization"""
    if isinstance(domains, str):
        domains = domains.replace(",", " ").split()
    result = []
    for raw in domains:
        domain = normalize_domain(raw)
        if not domain or domain in result:
            continue
        if not DOMAIN.match(domain):
            raise ValidationError(_("“%(domain)s” isn't a domain.") % {"domain": raw})
        if domain in FREE_MAIL_DOMAINS:
            raise ValidationError(
                _(
                    "%(domain)s is a free-mail domain: anybody can have an address"
                    " there."
                )
                % {"domain": domain}
            )
        other = Organization.objects.filter(domains__contains=[domain])
        if instance is not None:
            other = other.exclude(pk=instance.pk)
        if other := other.first():
            raise ValidationError(
                _("%(domain)s belongs to %(organization)s already.")
                % {"domain": domain, "organization": other}
            )
        result.append(domain)
    return result


@dataclass
class Newcomers:
    """The people without an organization whose addresses are at
    ``domains``, the domains an organization gets (decided 2026-11-23):
    ``movable`` those the actor may move into it, ``refused`` the others,
    ``(person, reason)``"""

    domains: list
    movable: list = field(default_factory=list)
    refused: list = field(default_factory=list)

    def question(self, organization):
        """What the form asks"""
        count = len(self.movable)
        return ngettext(
            "One person with an address at %(domains)s has no organization."
            " Move them to %(organization)s too?",
            "%(count)s people with addresses at %(domains)s have no"
            " organization. Move them to %(organization)s too?",
            count,
        ) % {
            "count": count,
            "domains": get_text_list(self.domains),
            "organization": organization,
        }

    def left_out(self):
        """Who isn't offered and why, a sentence per reason"""
        reasons = {}
        for user, reason in self.refused:
            reasons.setdefault(reason, []).append(str(user))
        return " ".join(
            _("Left out: %(names)s. %(reason)s")
            % {"names": ", ".join(names), "reason": reason}
            for reason, names in reasons.items()
        )


def _why_not_move(actor, user, org, kind):
    """Why ``actor`` can't move ``user`` (without an organization) into
    ``org`` (None: a new one) of ``kind``, or None: what
    ``set_organization()`` checks"""
    if reason := fit_reason(kind, is_client=user.is_client):
        # People who left too (decided 2026-11-28)
        return reason
    if not can_touch(actor, Organization(kind=kind), person=user):
        return str(TOUCH_MESSAGE)
    if user.is_admin and kind != Kind.OWN:
        return _("Admins are always in your own organization.")
    return None


def newcomers(domains, *, actor, org=None, kind=None):
    """The people without an organization (inactive people and people who
    left too) with an address at one of ``domains``, the domains ``org``
    (None: a new organization) gets, of ``kind`` (``org``'s if not given);
    by name"""
    from biwak.accounts.models import User

    kind = kind or (org.kind if org is not None else Kind.CLIENT)
    result = Newcomers(list(domains))
    if not result.domains:
        return result
    at = Q()
    for domain in result.domains:
        at |= Q(email__iendswith=f"@{domain}")
    for user in User.objects.filter(at, organization__isnull=True).order_by(
        Lower("full_name"), "email"
    ):
        if reason := _why_not_move(actor, user, org, kind):
            result.refused.append((user, reason))
        else:
            result.movable.append(user)
    return result


def _move_newcomers(org, domains, move, *, actor):
    """Moves ``move``, people without an organization at the new
    ``domains``, into ``org``; others are refused"""
    move = list(move)
    if not move:
        return
    found = newcomers(domains, actor=actor, org=org)
    movable = {user.pk for user in found.movable}
    refused = {user.pk: reason for user, reason in found.refused}
    for user in move:
        if user.pk in refused:
            if fit_reason(org.kind, is_client=user.is_client):
                raise ValidationError(refused[user.pk])
            raise PermissionError(refused[user.pk])
        if user.pk not in movable:
            raise ValidationError(
                _(
                    "%(name)s can't move along: only people without an"
                    " organization with an address at one of its domains do."
                )
                % {"name": user}
            )
    for user in move:
        set_organization(user, org, actor=actor)


def clean_kind(kind):
    """A client or an external organization; the own one is marked
    (``mark_own()``)"""
    if kind not in {Kind.CLIENT, Kind.EXTERNAL}:
        raise ValidationError(_("Choose a client or an external organization."))
    return Kind(kind)


def misfits(org, kind):
    """The people of ``org`` who wouldn't fit into it as of ``kind``"""
    if kind == Kind.CLIENT:
        return list(org.people.filter(is_client=False).order_by(Lower("full_name")))
    if kind == Kind.EXTERNAL:
        return list(org.people.filter(is_client=True).order_by(Lower("full_name")))
    return []


def check_kind(org, kind):
    """``ValidationError`` naming the people of ``org`` who don't fit
    ``kind`` (decided 2026-11-28 by the user)"""
    if people := misfits(org, kind):
        names = get_text_list([str(user) for user in people], _("and"))
        if kind == Kind.CLIENT:
            message = ngettext(
                "%(names)s is staff, and a client organization has only"
                " clients: move them first.",
                "%(names)s are staff, and a client organization has only"
                " clients: move them first.",
                len(people),
            )
        else:
            message = ngettext(
                "%(names)s is a client, and an external organization has only"
                " staff: move them first.",
                "%(names)s are clients, and an external organization has only"
                " staff: move them first.",
                len(people),
            )
        raise ValidationError(message % {"names": names})


@dataclass
class Conversion:
    """Changing the external organization ``org`` into a client one while
    staff (externals) belong to it (decided 2026-11-30 by the user): asked
    first, then ``people`` become clients, active and inactive alike
    (``conversion()``)"""

    org: Organization
    people: list

    def key(self):
        """What the person confirmed, for comparing it under the locks
        (like ``items.operations.ListMergePlan.key()``)"""
        data = [self.org.pk, sorted(user.pk for user in self.people)]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]

    def question(self):
        """What the confirmation says"""
        names = get_text_list([str(user) for user in self.people], _("and"))
        return ngettext(
            "%(names)s is staff, and a client organization has only clients."
            " Changing the kind makes them a client: they no longer see the"
            " internal items of their projects, lose their assignments and"
            " subscriptions there and leave their teams.",
            "%(names)s are staff, and a client organization has only clients."
            " Changing the kind makes them clients: they no longer see the"
            " internal items of their projects, lose their assignments and"
            " subscriptions there and leave their teams.",
            len(self.people),
        ) % {"names": names}


def conversion(org, kind):
    """The ``Conversion`` of changing ``org`` into ``kind``, or None when
    nobody becomes a client: only an external organization changed into a
    client one with staff in it (client into external stays refused:
    making clients staff is the Django admin's, decided 2026-11-30 by the
    user)"""
    if kind != Kind.CLIENT or org.kind != Kind.EXTERNAL:
        return None
    if people := misfits(org, kind):
        return Conversion(org=org, people=people)
    return None


class ConversionChanged(ValidationError):
    """The people of the organization changed after the confirmation"""

    def __init__(self, plan):
        super().__init__(
            _(
                "The people of %(organization)s changed meanwhile: its kind"
                " wasn't changed."
            )
            % {"organization": plan.org},
            code="confirm",
        )


def check_conversion(plan):
    """``ValidationError`` when the ``Conversion`` can't be done whatever
    the answer: an admin in it (left from before; a client can't be an
    admin, ``User.clean()``). Checked before asking, as ``check_kind()``
    refuses before anything is asked (found 2026-12-02, verification round
    12: refused only after the destructive confirmation)."""
    if admins := [user for user in plan.people if user.is_admin]:
        raise ValidationError(
            _("A client can't be an admin: make %(names)s no admin first.")
            % {"names": get_text_list([str(user) for user in admins], _("and"))}
        )


def _make_clients(people, *, actor):
    """Makes ``people`` (read under their locks, ``check_conversion()``
    passed) clients, as the Django admin does (``role_changed()``)"""
    from biwak.files.operations import save_typing

    pks = [user.pk for user in people]
    # What they typed while they could (specs/collaboration.md)
    save_typing(people=pks)
    seen = sight(pks)
    for user in people:
        before = copy.copy(user)
        user.is_client = True
        user.save(update_fields=["is_client"])
        role_changed(user, before, seen=seen, actor=actor)


@transaction.atomic
def create_organization(*, name, domains=(), kind=Kind.CLIENT, actor, move=()):
    """A new client or external organization (staff and admins, decided
    2026-11-28); ``move`` are people without an organization at its domains
    who move into it (``newcomers()``)"""
    _check_manage(actor)
    lock_names(names=[name], domains=domains)
    if move:
        # Their access changes: the locks of the projects they see
        # (``locks.lock_access()``)
        locks.lock_access(move)
    org = Organization(
        name=clean_name(name), domains=clean_domains(domains), kind=clean_kind(kind)
    )
    org.save()
    _move_newcomers(org, org.domains, move, actor=actor)
    return org


def can_change_domains(user, org):
    """The domains of an organization with single sign-on decide whose
    sign-ins count (Google's Workspace domains, the addresses Microsoft's
    tenant speaks for, specs/sso.md), so only admins change them; the own
    organization's too, with or without single sign-on (decided 2026-12-02
    by the user, verification round 13: the own team is admins'). Those
    of an external organization no longer make anybody an external (only
    staff fit into it, decided 2026-11-28), so they're staff's too."""
    return can_manage(user) and (user.is_admin or not (org.sso or org.is_own))


def domains_refusal(org):
    """Why others than admins don't change the domains of ``org``"""
    if org.is_own:
        return _("Only admins change the domains of your own organization.")
    return _(
        "Only admins change the domains of an organization signing in"
        " with %(provider)s."
    ) % {"provider": org.idp_name}


def _check_domains(actor, org, domains):
    """Admins only for the own organization and organizations with single
    sign-on, and never none with single sign-on"""
    if not can_change_domains(actor, org):
        raise PermissionError(domains_refusal(org))
    if org.sso and not domains:
        raise ValidationError(
            _(
                "%(organization)s signs in with %(provider)s: it needs its email"
                " domains."
            )
            % {"organization": org, "provider": org.idp_name}
        )


def _lock_requiring(org, *, move, domains):
    """The sign-in of who'll have to use the single sign-on ``org``
    requires: the people moving in, and with new domains everybody in it
    (``lock_sign_in_of()``)"""
    if (move or domains is not None) and Organization.objects.filter(
        pk=org.pk, signin=SignIn.SSO_REQUIRED
    ).exists():
        lock_sign_in_of(people=move, org=org if domains is not None else None)


@transaction.atomic
def update_organization(
    org,
    *,
    actor,
    name=None,
    domains=None,
    kind=None,
    move=(),
    confirm=None,
    unchanged=None,
):
    """Renames (once, for everybody), changes the kind (client or external,
    only while everybody in it fits) and replaces the domains, what's given;
    ``move`` are people without an organization at its domains who move
    into it (``newcomers()``; at any of them, also those it had: decided
    2026-11-28 by the user). An external organization with staff in it
    becomes a client one only with ``confirm``, the key of its
    ``conversion()``, making them all clients (decided 2026-11-30 by the
    user); without it a ``ValidationError`` with the code "confirm"
    asking, with another key ``ConversionChanged``. ``unchanged`` are
    fields with the values a form was built from: ``changed_meanwhile()``
    when any differs under the lock (the Django admin's)."""
    if not (actor.is_authenticated and actor.is_active and actor.is_admin):
        # Admins always: moving the own mark in the Django admin, they're
        # in the organization marked, not yet own staff
        _check_manage(actor)
    # Before any other lock (``lock_names()``)
    lock_names(names=[name], domains=domains)
    _lock_requiring(org, move=move, domains=domains)
    converting = (
        kind == Kind.CLIENT
        and Organization.objects.filter(pk=org.pk, kind=Kind.EXTERNAL).exists()
    )
    if move or converting:
        # Their access changes: the locks of the projects they see, and
        # every all-access one when they become own staff
        # (``locks.lock_access()``; found 2026-11-29, verification round
        # 11: ``set_organization()`` took those after their rows). Its
        # people may become clients: theirs too, then the organization's
        # row, and they're read again (nobody joins unseen)
        moving = [getattr(user, "pk", user) for user in move]
        locks.lock_access(
            (lambda: [*moving, *org.people.values_list("pk", flat=True)])
            if converting
            else moving,
            staff=org.is_own,
            organizations=[org] if converting else (),
        )
    # Decided on as it is now, under its row's lock (after the people's
    # rows): who may change its domains depends on its single sign-on and
    # kind (found 2026-12-03, the risks of verification round 14: staff
    # cleared the domains of one signing in with single sign-on since);
    # who moves in at the same moment waits (``lock_joined()``)
    read_again(org, lock=True)
    check_sign_in_locked(org, move)
    if unchanged and any(getattr(org, f) != v for f, v in unchanged.items()):
        raise ValidationError(org_changed_meanwhile(org))
    fields = []
    becoming = []
    if name is not None and normalize_name(name) != org.name:
        org.name = clean_name(name, instance=org)
        fields.append("name")
    if kind is not None and kind != org.kind:
        kind = clean_kind(kind)
        # Its kind read again under the lock above (found 2026-11-29,
        # verification round 11: marked the own one meanwhile)
        if org.is_own:
            raise ValidationError(
                _("There is always your own organization: mark another one instead.")
            )
        if plan := conversion(org, kind):
            check_conversion(plan)
            if confirm is None:
                raise ValidationError(plan.question(), code="confirm")
            if confirm != plan.key():
                raise ConversionChanged(plan)
            becoming = plan.people
        else:
            check_kind(org, kind)
        org.kind = kind
        fields.append("kind")
    if domains is not None:
        cleaned = clean_domains(domains, instance=org)
        if cleaned != org.domains:
            _check_domains(actor, org, cleaned)
            org.domains = cleaned
            fields.append("domains")
    if fields:
        org.save(update_fields=fields)
    if becoming:
        _make_clients(becoming, actor=actor)
    if "domains" in fields and org.requires_sso:
        # Sign-ins through domains it doesn't have anymore end
        from biwak.accounts import sso

        people = list(org.people.values_list("pk", flat=True))
        check_sign_in_locked(org, people)
        sso.enforce_required_now_and_after_commit(people)
    _move_newcomers(org, org.domains, move, actor=actor)
    return org


# How strict a sign-in setting is (specs/sso.md)
_LEVELS = {SignIn.CODES: 0, SignIn.SSO_ALLOWED: 1, SignIn.SSO_REQUIRED: 2}


def _signin_key(org):
    """What decides how an organization's people sign in: the level, the
    provider and Microsoft's tenant"""
    return (org.signin, org.sso, org.tenant_id if org.sso == IdP.MICROSOFT else "")


def merge_direction(source, target):
    """How merging ``source`` into ``target`` changes the sign-in of
    ``source``'s people (decided 2026-11-21): ``"same"``, ``"stricter"``
    (a stricter level, or the same level with another provider or tenant)
    or ``"looser"``"""
    if _signin_key(source) == _signin_key(target):
        return "same"
    if _LEVELS[SignIn(target.signin)] < _LEVELS[SignIn(source.signin)]:
        return "looser"
    return "stricter"


def merge_warning(source, target):
    """What happens to ``source``'s people when merged into a stricter
    ``target``, for the confirmation"""
    if target.requires_sso:
        return _(
            "The people of %(source)s will sign in only with %(provider)s, as"
            " %(target)s requires: their passkeys are removed, sign-in codes"
            " are refused, their API tokens are cut to three days after the"
            " day they were created, their sessions not signed in through"
            " %(provider)s end and their calendar links are deleted."
        ) % {"source": source, "target": target, "provider": target.idp_name}
    return _(
        "The people of %(source)s will sign in as %(target)s allows: by code,"
        " passkey or %(provider)s."
    ) % {"source": source, "target": target, "provider": target.idp_name}


def _relink_imported(source, target):
    """The Basecamp companies imported as ``source`` are ``target`` from now
    on, so the next import doesn't create ``source`` again (decided
    2026-11-22, specs/import-basecamp.md)"""
    from django.contrib.contenttypes.models import ContentType

    from biwak.importer.models import ImportedObject

    ImportedObject.objects.filter(
        content_type=ContentType.objects.get_for_model(Organization),
        object_id=source.pk,
    ).update(object_id=target.pk)


@transaction.atomic
def merge(source, target, *, actor, confirmed=False):
    """Moves the people and domains of ``source`` to ``target`` and deletes
    ``source`` (the typo case); returns ``target``. Only between the same
    sign-in settings, or towards a stricter one by admins who confirmed
    ``merge_warning()``; never towards a looser one (decided 2026-11-21)."""
    if source.pk == target.pk:
        raise ValidationError(_("An organization can't be merged into itself."))
    # Its people's access changes: the locks of the projects they see (and
    # every all-access one when they become own staff), read again under
    # them (``locks.lock_access()``)
    staff = target.is_own
    if target.requires_sso:
        # Their sign-in first (``lock_sign_in_of()``)
        lock_sign_in_of(org=source)
    locks.lock_access(
        lambda: source.people.values_list("pk", flat=True),
        staff=staff,
        organizations=[source, target],
    )
    # Decided on as they are now (found 2026-11-29, verification round 11:
    # a target merged meanwhile was an ``IntegrityError`` at the commit)
    read_again(source, target)
    if target.is_own and not staff:
        # Its people become own staff: the all-access projects weren't
        # locked
        raise locks.Busy
    _check_touch(actor, source, target)
    if source.is_own:
        raise ValidationError(
            _(
                "Your own organization always exists: merge"
                " %(organization)s into it instead."
            )
            % {"organization": target}
        )
    if source.kind != target.kind and not target.is_own:
        # Who fits into either (decided 2026-11-28 by the user); everybody
        # fits into the own one
        raise ValidationError(
            _(
                "%(source)s is a client organization and %(target)s an external"
                " one: only organizations of the same kind are merged."
            )
            % {"source": source, "target": target}
            if source.kind == Kind.CLIENT
            else _(
                "%(source)s is an external organization and %(target)s a client"
                " one: only organizations of the same kind are merged."
            )
            % {"source": source, "target": target}
        )
    _no_admin_externals(_admins_in(source), own_after=target.is_own)
    # The domains move with the people: between the same sign-in settings
    # they counted the same way already, stricter merges are admins' anyway
    direction = merge_direction(source, target)
    if direction == "looser":
        raise ValidationError(
            _(
                "%(target)s signs in less strictly than %(source)s: change its"
                " sign-in first."
            )
            % {"source": source, "target": target}
        )
    if direction == "stricter":
        if not actor.is_admin:
            raise PermissionError(
                _(
                    "%(target)s signs in differently than %(source)s: only"
                    " admins merge them."
                )
                % {"source": source, "target": target}
            )
        if not confirmed:
            raise ValidationError(merge_warning(source, target), code="confirm")
    from biwak.files.operations import save_typing

    moved = list(source.people.values_list("pk", flat=True))
    # What they typed while they could (specs/collaboration.md)
    save_typing(people=moved)
    seen = sight(moved)
    source.people.update(organization=target)
    domains = [d for d in source.domains if d not in target.domains]
    if domains:
        target.domains = [*target.domains, *domains]
        target.save(update_fields=["domains"])
    _relink_imported(source, target)
    source.delete()
    access_changed(moved, seen=seen, actor=actor)
    if target.requires_sso:
        from biwak.accounts import sso

        check_sign_in_locked(target, moved)
        sso.enforce_required_now_and_after_commit(moved)
    return target


@transaction.atomic
def delete_organization(org, *, actor):
    """Only organizations nobody belongs to, never the own organization; an
    external one by staff too (nobody moves, decided 2026-11-28)"""
    _check_manage(actor)
    # Who moves in at the same moment is waited for (``lock_joined()``);
    # decided on as it is now: merged or deleted meanwhile, refused (found
    # 2026-12-04, the risks of verification round 16: "deleted", nothing
    # was), marked the own one meanwhile too
    read_again(org, lock=True)
    if org.is_own:
        raise ValidationError(
            _("Your own organization always exists: rename it instead.")
        )
    if org.people.exists():
        raise ValidationError(
            _("People belong to %(organization)s: merge it instead.")
            % {"organization": org}
        )
    org.delete()


def deleted_meanwhile(user):
    """The refusal for acting on ``user`` whose account was deleted after
    the request read them (an invitation withdrawn meanwhile)"""
    return _("The account of %(name)s was deleted meanwhile.") % {
        "name": user.display_name
    }


def changed_meanwhile(user):
    """The refusal for a form saving ``user`` (as stored now) changed after
    the form was built from them (the Django admin's)"""
    return _("The account of %(name)s was changed meanwhile: nothing was saved.") % {
        "name": user.display_name
    }


def read_person_again(user, rows):
    """Reads ``user`` again from ``rows``, the people ``locks.lock_access()``
    returned (the instance takes the stored values, its organization read
    again too): decided on as they are now, not as the request read them
    (found 2026-12-02, verification round 13); ``ValidationError`` when
    the account was deleted meanwhile"""
    fresh = next((row for row in rows if row.pk == user.pk), None)
    if fresh is None:
        raise ValidationError(deleted_meanwhile(user))
    for column in type(user)._meta.concrete_fields:
        setattr(user, column.attname, getattr(fresh, column.attname))
    user.organization = (
        Organization.objects.filter(pk=user.organization_id).first()
        if user.organization_id
        else None
    )
    return user


def _check_move(user, org, *, actor):
    """Whether ``actor`` may move ``user`` into ``org`` (or none) and the
    person fits there: ``ValidationError`` or ``PermissionError``"""
    current = user.organization if user.organization_id else None
    check_fits(org, is_client=user.is_client, name=user)
    _check_touch(actor, current, org, person=user)
    if current is not None and current.requires_sso and not actor.is_admin:
        # It would loosen how they sign in (decided 2026-11-21)
        raise PermissionError(
            _(
                "%(organization)s requires single sign-on: only admins move"
                " people out of it."
            )
            % {"organization": current}
        )
    if user.is_admin:
        # Without an organization, staff are the own organization
        _no_admin_externals([user], own_after=org is not None and org.is_own)


@transaction.atomic
def set_organization(user, org, *, actor):
    """Moves the person into ``org`` (or none)"""
    from biwak.files.operations import save_typing

    if user.organization_id == (org.pk if org else None):
        return user
    _check_move(user, org, actor=actor)
    if org is not None and org.requires_sso:
        # Their sign-in first (``lock_sign_in_of()``)
        lock_sign_in_of(people=[user])
    # Their access changes: the locks of the projects they see, and every
    # all-access one when they become own staff (``locks.lock_access()``)
    rows = locks.lock_access([user], staff=org is not None and org.is_own)
    # Decided on as they are now (found 2026-12-02, verification round 13:
    # made own staff or a client meanwhile, the request's reading decided)
    read_person_again(user, rows)
    if user.organization_id == (org.pk if org else None):
        return user
    _check_move(user, org, actor=actor)
    if lock_joined(org) is not None:
        check_fits(org, is_client=user.is_client, name=user)
        check_sign_in_locked(org, [user])
    was_own_staff = user.sees_all_access
    # What they typed while they could (specs/collaboration.md)
    save_typing(people=[user])
    seen = sight([user.pk])
    user.organization = org
    user.save(update_fields=["organization"])
    access_changed([user.pk], seen=seen, actor=actor)
    if was_own_staff and not user.sees_all_access:
        left_own_staff(user, actor=actor)
    return user


@transaction.atomic
def mark_own(org, *, actor):
    """Marks the own organization (admins only); exactly one
    is marked (decided 2026-11-21), so another one loses it"""
    from biwak.accounts.models import User, own_staff
    from biwak.files.operations import save_typing

    if not (actor.is_authenticated and actor.is_admin):
        raise PermissionError(_("Only admins mark your own organization."))
    if org is None:
        raise ValidationError(
            _("There is always your own organization: mark another one instead.")
        )
    if org.is_own:
        return org
    lock_marking_own(org)
    unmarked = list(
        Organization.objects.filter(kind=Kind.OWN).values_list("people", flat=True)
    )
    # Its people may see again what they saw as own staff before: the
    # questions they're asked subscribe them again (decided 2026-11-29 by
    # the user, verification round 5)
    affected = [*unmarked, *org.people.values_list("pk", flat=True)]
    # What they typed while they could (specs/collaboration.md)
    save_typing(people=affected)
    seen = sight(affected)
    own_before = set(User.objects.filter(own_staff()).values_list("pk", flat=True))
    for old in Organization.objects.filter(kind=Kind.OWN):
        old.kind = unmarked_kind(old)
        old.save(update_fields=["kind"])
    org.kind = Kind.OWN
    org.save(update_fields=["kind"])
    # As the actor is now: their organization in memory has the old kind
    actor = User.objects.select_related("organization").get(pk=actor.pk)
    access_changed(affected, seen=seen, actor=actor)
    # Who stops being own staff leaves the templates as when moved to an
    # external organization (decided 2026-11-28 by the user, verification)
    for user in (
        User.objects.filter(pk__in=own_before).exclude(own_staff()).order_by("pk")
    ):
        left_own_staff(user, actor=actor)
    return org


def lock_marking_own(org):
    """The locks marking ``org`` the own organization takes: the people of
    both organizations change sight, all-access projects included
    (``locks.lock_access()``)"""
    locks.lock_access(
        lambda: (
            Organization.objects
            .filter(Q(kind=Kind.OWN) | Q(pk=org.pk))
            .exclude(people=None)
            .values_list("people", flat=True)
        ),
        staff=True,
        # Read again after their locks (found 2026-11-29, verification
        # round 11: another one marked the own meanwhile wasn't locked)
        organizations=lambda: [
            org,
            *Organization.objects.filter(kind=Kind.OWN).values_list("pk", flat=True),
        ],
    )


def unmarked_kind(old):
    """The kind the own organization ``old`` gets when another one is
    marked: external with staff (they become externals), else client;
    ``ValidationError`` with admins (always own staff) or with staff and
    clients, which would fit into neither"""
    _no_admin_externals(_admins_in(old), own_after=False)
    if not old.people.filter(is_client=False).exists():
        return Kind.CLIENT
    check_kind(old, Kind.EXTERNAL)
    return Kind.EXTERNAL


def can_change_signin(user):
    """How an organization's people sign in is for admins (specs/sso.md)"""
    return user.is_authenticated and user.is_active and user.is_admin


def clean_signin(org, *, signin, idp="", tenant_id=""):
    """``(signin, idp, tenant_id)`` checked, ``ValidationError`` otherwise:
    single sign-on needs a provider the installation has set up, Google the
    organization's Workspace domains, Microsoft its tenant ID (not the one of
    personal accounts)"""
    from biwak.accounts import sso

    try:
        signin = SignIn(signin)
        idp = IdP(idp) if idp else ""
    except ValueError as exc:
        raise ValidationError(_("Choose one of the options.")) from exc
    tenant_id = str(tenant_id or "").strip()
    if tenant_id:
        try:
            tenant_id = sso.normalize_tenant(tenant_id)
        except ValueError as exc:
            raise ValidationError(
                _("The tenant ID looks like 00000000-0000-0000-0000-000000000000.")
            ) from exc
        if tenant_id == MICROSOFT_CONSUMER_TENANT:
            raise ValidationError(
                _(
                    "That's the tenant of personal Microsoft accounts, not of an organization."
                )
            )
    if idp != IdP.MICROSOFT:
        tenant_id = ""
    if signin == SignIn.CODES:
        return signin, idp if idp != IdP.MICROSOFT or tenant_id else "", tenant_id
    if not idp:
        raise ValidationError(_("Choose the identity provider."))
    if not sso.provider_configured(idp):
        raise ValidationError(
            _(
                "Signing in with %(provider)s isn't set up on this installation"
                " yet (see the help)."
            )
            % {"provider": IdP(idp).label}
        )
    if not org.domains:
        raise ValidationError(
            _(
                "Add the organization's email domains first: sign-ins count only"
                " for them (Google Workspace's domains, the addresses of the"
                " Microsoft tenant)."
            )
        )
    if idp == IdP.MICROSOFT and not tenant_id:
        raise ValidationError(_("Enter the organization's Microsoft tenant ID."))
    return signin, idp, tenant_id


@transaction.atomic
def set_signin(org, *, signin, idp="", tenant_id="", two_factor=None, actor):
    """How the organization's people sign in (admins only, specs/sso.md).
    Requiring single sign-on removes their passkeys, cuts their API tokens
    and ends their other sessions (``sso.enforce_required()``).
    ``two_factor`` (unchanged if None) requires a second factor
    (specs/two-factor.md): people without a passkey or an app set one up at
    their next request (``two_factor.setup_middleware``)."""
    if not can_change_signin(actor):
        raise PermissionError(_("Only admins change how an organization signs in."))
    if signin == SignIn.SSO_REQUIRED:
        # Its people's sign-in first, before its row (``lock_sign_in_of()``)
        lock_sign_in_of(org=org)
    # Decided on as it is now, under its row's lock: single sign-on needs
    # its domains (found 2026-12-03, the risks of verification round 14)
    read_again(org, lock=True)
    signin, idp, tenant_id = clean_signin(
        org, signin=signin, idp=idp, tenant_id=tenant_id
    )
    before = (org.signin, org.idp, org.tenant_id)
    org.signin, org.idp, org.tenant_id = signin, idp, tenant_id
    if two_factor is not None:
        org.requires_two_factor = bool(two_factor)
    org.save(update_fields=["signin", "idp", "tenant_id", "requires_two_factor"])
    if org.requires_sso and before != (signin, idp, tenant_id):
        from biwak.accounts import sso

        people = list(org.people.values_list("pk", flat=True))
        check_sign_in_locked(org, people)
        sso.enforce_required_now_and_after_commit(people)
    return org


def for_new_person(email, org=None):
    """The organization of a person invited with ``email``: the one given,
    else the one whose domains include the address's (free-mail domains
    never match)"""
    return org or Organization.objects.for_email(email)
