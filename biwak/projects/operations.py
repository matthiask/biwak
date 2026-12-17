"""Members: adding, inviting and removing people (specs/core.md,
specs/access.md). Adding someone subscribes them to nothing that exists
already (specs/notifications.md)."""

import copy
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.db import IntegrityError, connection, models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from biwak.accounts.languages import language_for, supported
from biwak.accounts.models import Color, NotificationLevel, User, own_staff
from biwak.accounts.operations import lock_addresses
from biwak.accounts.readers import reading_as
from biwak.activity.mails import build_mail, sender
from biwak.activity.models import Action, LevelOverride, Subscription
from biwak.activity.notify import effective_level
from biwak.activity.operations import is_importing, record, set_level_override
from biwak.api_conventions import absolute
from biwak.organizations import operations as org_ops
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind
from biwak.projects import locks
from biwak.projects.models import Membership, Project


def can_manage_members(user):
    """Own staff manage members; clients and externals
    don't (adding offers everybody, which externals mustn't learn about)"""
    return user.is_authenticated and user.sees_all_access


def addable_people(project, by=None):
    """Active people who aren't members yet; integrations only for admins
    (``by``, decided 2026-12-17 by the user, issue #15)"""
    people = User.objects.active().exclude(memberships__project=project)
    if by is None or not by.is_admin:
        people = people.exclude(is_integration=True)
    return people


# How people are in a project (specs/notifications.md, "Notified by default
# or only when tagged"): not a setting of its own, the person's level for
# the project. "default" is the older name of "notified of everything new";
# only when tagged is the default (decided 2026-11-22).
NOTIFY_DEFAULT, NOTIFY_TAGGED = "default", "tagged"
NOTIFY_CHOICES = {
    NOTIFY_TAGGED: NotificationLevel.CONCERNS_ME,
    NOTIFY_DEFAULT: NotificationLevel.EVERYTHING,
}


def notify_choice(user, project):
    """``default`` or ``tagged``, from the person's effective level for the
    project: anything but everything is ``tagged`` (a level stored before
    the levels changed never breaks the pages listing members)"""
    if effective_level(user, project=project) == NOTIFY_CHOICES[NOTIFY_DEFAULT]:
        return NOTIFY_DEFAULT
    return NOTIFY_TAGGED


def can_change_notify_choice(actor, user):
    """Own staff change (and see) everybody's; clients and externals only
    their own (decided 2026-11-21 after a review)"""
    return actor.is_authenticated and (can_manage_members(actor) or actor == user)


@transaction.atomic
def set_notify_choice(project, user, notify, *, actor):
    """Stores the choice as the person's override for the project"""
    if notify not in NOTIFY_CHOICES:
        raise ValueError(f"Unknown choice {notify!r}")
    if not can_change_notify_choice(actor, user):
        raise PermissionError("Clients and externals change only their own choice.")
    set_level_override(user, NOTIFY_CHOICES[notify], project=project)


@transaction.atomic
def add_member(
    project,
    user,
    *,
    actor,
    notify=NOTIFY_TAGGED,
    inactive=False,
    tell=True,
    message="",
):
    """Returns whether the person was added (False if already a member).
    ``notify`` is stored as the person's override for the project, unless
    they have one already: adding again never changes it. Inactive people
    only while importing, or with ``inactive`` (merging projects: they're
    members of the merged one, specs/merging-projects.md). Somebody else
    added is told (``tell_added()``, with the personal ``message`` of the
    new project form), unless ``tell`` is off (an invitation mail tells
    them instead)."""
    if not user.is_active and not inactive and not is_importing():
        raise ValueError("Inactive people can't be added.")
    if (
        user.is_integration
        and not inactive
        and not (actor is not None and actor.is_admin)
    ):
        # Adding gives whoever holds its tokens the project's internal
        # items: admins decide it; a merge takes it along (``inactive``,
        # decided 2026-12-17 by the user, issue #15)
        raise PermissionError(_("Only admins add integrations to projects."))
    if project.is_template:
        # The people come with the project, not the template
        # (specs/templates.md)
        raise ValueError(_("Templates have no members."))
    if notify not in NOTIFY_CHOICES:
        raise ValueError(f"Unknown choice {notify!r}")
    locks.lock_projects(project)
    # The person's row: an access change of theirs (``locks.lock_access()``)
    # waits for this membership, or this for it, and sees it either way
    # (Django's foreign keys lock the row only at the commit). Deactivated
    # meanwhile, they're refused like somebody read inactive (decided
    # 2026-11-29 by the user, verification round 11: added and mailed).
    # Deleted meanwhile (an invitation withdrawn), it says so (found
    # 2026-12-03, the risks of verification round 14).
    from biwak.items.operations import Gone

    active = (
        User.objects
        .select_for_update(no_key=True)
        .filter(pk=user.pk)
        .values_list("is_active", flat=True)
        .first()
    )
    if active is None:
        raise Gone(org_ops.deleted_meanwhile(user))
    if not active and not inactive and not is_importing():
        raise Gone(_("This person has been deactivated: activate them first."))
    from biwak.checkins.operations import questions_seen, subscribe_asked

    seen = questions_seen([user], project=project)
    # What they see of the project again comes back into their lantern:
    # pinged (decided 2026-12-11 by the user, verification round 25)
    from biwak.items.models import Item
    from biwak.live import announce

    announce.lantern_found(Item.objects.filter(project=project), people=[user.pk])
    _membership, created = Membership.objects.get_or_create(project=project, user=user)
    LevelOverride.objects.get_or_create(
        user=user, project=project, defaults={"level": NOTIFY_CHOICES[notify]}
    )
    if created:
        # Asked on its check-ins before leaving: subscribed again
        subscribe_asked(user, seen=seen, project=project)
        if actor == user:
            record(actor=actor, action=Action.JOINED, project=project)
        else:
            record(
                actor=actor,
                action=Action.ADDED,
                project=project,
                user=user.pk,
                name=user.display_name,
            )
            if tell:
                tell_added([project], user, actor=actor, message=message)
    return created


def tell_added(projects, user, *, actor, message="", now=None, tried_for=None):
    """The mail "Ada added you" to somebody added to ``projects`` (one
    round of inviting names them all) by somebody else (specs/notifications.md, "Added to a project";
    decided 2026-11-29, verification round 9: nobody was told). A
    notification mail through the outbox, in their language, waiting for
    their working time or return (``quiet.next_release()``); none for
    inactive people, "No mails", an address marked undeliverable, while
    importing. The round's personal ``message`` is quoted above it, like in
    the invitation (decided 2026-11-29 by the user, GitHub issue #5).
    The row keeps the actor and message: held, it's built again naming only
    the projects the person is still in (``outbox.sending._narrow()``,
    decided 2026-12-03 by the user); it replaces the person's held ones
    naming one of its projects (``outbox.replace_added()``, decided
    2026-12-05 by the user). ``now``: when (that retry's time),
    ``tried_for``: how long the mail it continues was tried (the outbox's
    ``tried()``)."""
    from biwak.accounts.models import MailDelivery
    from biwak.accounts.quiet import next_release

    if (
        is_importing()
        or not user.is_active
        # Nothing mails an integration (specs/integrations.md)
        or user.is_integration
        or user.mail_delivery == MailDelivery.NONE
        or user.mail_undeliverable_at
    ):
        return
    given, now = now, now or timezone.now()
    release = next_release(user, now)
    projects = list(projects)
    context = {
        "actor": actor,
        "projects": [
            {"name": project.name, "url": absolute(project.get_absolute_url())}
            for project in projects
        ],
        "settings_url": absolute(reverse("settings")),
        "message": message,
        "message_author": actor,
    }
    with translation.override(language_for(user)), reading_as(user):
        context["message_quoted"] = quoted(message, author=actor)
        mail = build_mail(
            user,
            subject=_("[%(project)s] %(actor)s added you")
            % {
                "project": projects[0].name if len(projects) == 1 else "Biwak",
                "actor": actor or "Biwak",
            },
            template="mails/added",
            context=context,
            from_name=_("%(name)s (Biwak)") % {"name": actor} if actor else "Biwak",
        )
    row = outbox.send(
        mail,
        MailKind.NOTIFICATION,
        person=user,
        projects=[project.pk for project in projects],
        added={"actor": actor.pk if actor else None, "message": message},
        now=given,
        held_until=release if release > now else None,
        tried_for=tried_for,
    )
    # One mail per person and project (decided 2026-12-05 by the user)
    outbox.replace_added(row, now=now)


@transaction.atomic
def remove_member(project, user, *, actor):
    """Takes the person out of the project, off its open to-dos too
    (decided 2026-11-21); records "removed", or "left" for oneself"""
    from biwak.files.operations import save_typing
    from biwak.items import operations as item_ops

    # What they typed while they could (specs/collaboration.md)
    save_typing(project=project, user=user)
    # What they lose of the project leaves their lantern: pinged
    from biwak.items.models import Item
    from biwak.live import announce

    announce.lantern_lost(Item.objects.filter(project=project), people=[user.pk])
    deleted, _rows = Membership.objects.filter(project=project, user=user).delete()
    if not deleted:
        return False
    if actor == user:
        record(actor=actor, action=Action.LEFT, project=project)
    else:
        record(
            actor=actor,
            action=Action.REMOVED,
            project=project,
            user=user.pk,
            name=user.display_name,
        )
    forget_lost_access(user, project=project)
    item_ops.unassign_dropped(user, actor=actor, project=project)
    return True


def forget_lost_access(user, *, project=None):
    """Without access, the person's subscriptions go (in ``project``, or in
    every project): removed from a limited project, or no longer the
    own staff (specs/access.md). An inactive person keeps what they'd
    open once active again: deactivating keeps subscriptions
    (specs/activation.md), and nobody inactive opens anything."""
    subscriptions = Subscription.objects.filter(user=user)
    if project is not None:
        subscriptions = subscriptions.filter(item__project=project)
    if not user.is_active:
        user = copy.copy(user)
        user.is_active = True
    subscriptions.exclude(
        item__project__in=Project.objects.accessible_to(user)
    ).delete()


class InvitationError(ValueError):
    pass


# A personal message's length (decided 2026-11-29 by the user, GitHub issue #5)
MESSAGE_MAX_LENGTH = 2000


def clean_message(message):
    r"""A personal message as stored: plain text, its line breaks ``\\n``,
    without the blank space around it; ``ValueError`` when longer than
    ``MESSAGE_MAX_LENGTH`` (the form's and the API's check come first)"""
    message = (message or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(message) > MESSAGE_MAX_LENGTH:
        raise ValueError(f"A message has at most {MESSAGE_MAX_LENGTH} characters.")
    return message


def quoted(message, *, author):
    """The message for plain-text mails, above their usual text: "Ada
    Example wrote:", then each line after "> " (an empty line a lone ">"),
    then a blank line; "" without a message. In the mail's language and
    with the reader's names (``reading_as()``)."""
    if not message:
        return ""
    lines = "\n".join(
        f"> {line}" if line.strip() else ">" for line in message.split("\n")
    )
    wrote = _("%(author)s wrote:") % {
        "author": author.display_name if author else "Biwak"
    }
    return f"{wrote}\n\n{lines}\n\n"


class InvitationErrors(InvitationError):
    """What ``invite_people()`` refused, ``{row's index: message}``; nothing
    of the round was saved. ``create_project()``'s with the ``members``
    refused too, ``{user id: message}``."""

    def __init__(self, errors, *, members=None):
        self.errors = errors
        self.members = members or {}
        super().__init__(" ".join([*self.members.values(), *errors.values()]))


@dataclass
class Invited:
    user: User
    created: bool  # A new person, mailed the invitation
    added_to: list  # The projects they weren't in yet
    # A name given for a person with an account: "set" (they had none),
    # "kept" (their own stays), "refused" (they have none, and only admins
    # name staff), else "" (verification rounds 7 and 8)
    name_given: str = ""


def _read_again(user, *, actor, waiting):
    """``user``, who has an account, read again under their row's lock
    (as "Edit the name…", ``set_name(actor=)``, found 2026-12-03,
    verification round 14) and checked again as ``_invitee()`` checks
    them: ``InvitationError`` for an account deleted or deactivated
    meanwhile (found 2026-12-04, the risks of verification round 15:
    taken for somebody waiting and activated again)."""
    try:
        org_ops.read_person_again(
            user, list(User.objects.select_for_update().filter(pk=user.pk))
        )
    except ValidationError as exc:
        raise InvitationError(exc.messages[0]) from exc
    _check_invitable(user, actor=actor, waiting=waiting)
    return user


def _name_given(user, full_name, *, actor):
    """A name given for a person with an account: filled in when they have
    none and the actor may change it (``activation.can_change()``, the
    split of "Edit the name…"), else kept (decided 2026-11-29 by the user,
    verification round 7); refused, saying why, for an account without one
    (decided 2026-11-29 by the user, verification round 8: "Kept …'s name"
    for no name). Returns ``Invited.name_given``. Decided on the person
    as ``_read_again()`` read them."""
    from biwak.accounts import operations as account_ops
    from biwak.organizations import activation

    if not full_name.strip():
        return ""
    if user.full_name:
        return "kept"
    if not activation.can_change(actor, user):
        return "refused"
    account_ops.set_name(
        user, full_name=full_name, short_name=user.short_name, actor=actor
    )
    return "set"


def _check_invitable(user, *, actor, waiting):
    """``InvitationError`` for a person with an account who can't be
    invited: deactivated, waiting to be activated but not locked
    (``waiting``), or waiting and the actor may not activate them"""
    from biwak.organizations import activation

    if user.left_at is not None:
        raise InvitationError(
            _("This person has been deactivated: activate them first.")
        )
    if not user.is_active and user.pk not in waiting:
        raise InvitationError(str(locks.Busy()))
    if not user.is_active and not activation.can_change(actor, user):
        # Waiting to be activated: who may activate them (decided
        # 2026-11-28, ``activation.can_change()``)
        raise InvitationError(_("Only admins invite your own staff."))


def _invitee(
    email,
    *,
    actor,
    full_name,
    is_client,
    organization,
    invitation_message="",
    waiting=(),
):
    """The person with ``email``, created if they don't exist yet; raises
    ``InvitationError`` for what the actor may not do. Returns the person
    and whether they were created. ``waiting``: the ids of the people
    waiting to be activated whose locks the invitation took
    (``locks.lock_access()``); somebody else waiting started meanwhile and
    is refused (``locks.Busy``'s text: their projects aren't locked; found
    2026-12-03, the risks of verification round 14)."""

    user = User.objects.filter(email__iexact=email).first()
    if user is not None:
        _check_invitable(user, actor=actor, waiting=waiting)
        return user, False
    if message := org_ops.misfit_message(
        organization, is_client=is_client, name=full_name.strip() or email
    ):
        # Who fits is the organization's kind (decided 2026-11-28)
        raise InvitationError(message)
    if organization is not None and not org_ops.can_touch(actor, organization):
        raise InvitationError(_("Only admins add people to your own organization."))
    at_domain = org_ops.for_new_person(email)
    organization = organization or at_domain
    if (
        not is_client
        and not actor.is_admin
        and any(org is not None and org.is_own for org in [organization, at_domain])
    ):
        # Staff at the own organization's domain would be own staff, whom
        # only admins invite; own staff invite externals (decided
        # 2026-12-02 by the user, verification round 12), not at its
        # domains whatever organization they name (decided 2026-12-02 by
        # the user, verification round 13)
        raise InvitationError(_("Only admins invite your own staff."))
    if organization is not None and (
        not organization.fits(is_client=is_client)
        or not org_ops.can_touch(actor, organization)
    ):
        # Suggested by the domain only: not where they don't fit, nor for
        # others than admins into the own organization
        organization = None
    try:
        # A savepoint: its rollback releases the organization's lock too
        with transaction.atomic():
            if org_ops.lock_joined(organization) is not None and (
                message := org_ops.misfit_message(
                    organization, is_client=is_client, name=full_name.strip() or email
                )
            ):
                # Changed meanwhile (``lock_joined()``)
                raise InvitationError(message)
            user = User.objects.create_user(
                email,
                full_name=full_name.strip(),
                is_client=is_client,
                organization=organization,
                invited_by=actor,
                invited_at=timezone.now(),
                invitation_message=invitation_message,
                created_by_invitation=True,
            )
    except ValidationError as exc:
        # Merged or deleted meanwhile (``lock_joined()``): the row's error,
        # not a 500 (found 2026-12-04, verification round 16)
        raise InvitationError(exc.messages[0]) from exc
    except IntegrityError:
        # Invited at the same time by somebody else, whose transaction made
        # the account first (``accounts_user_email_ci``): added as somebody
        # who has one (decided 2026-12-04 by the user, verification round
        # 16; a 500 before)
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            raise
        _check_invitable(user, actor=actor, waiting=waiting)
        return user, False
    return user, True


def lock_invitation(people, *, projects=(), members=()):
    """The locks of inviting ``people`` (``invite_people()``'s rows) to
    ``projects``, first in the operation; returns the ids of the people
    waiting to be activated it locked. "New project" takes them before
    creating the project, with its template and members
    (``create_project()``), so nothing is locked out of order after it's
    written (found 2026-12-05, verification round 18: a person waiting
    took another project's lock after the new one was written, each row's
    own ``invite()`` locked an existing person after a new one's
    organization, a deadlock with a merge). Taken again, they cost
    nothing."""
    # Its addresses' locks before anything else: two invitations creating
    # the same two people in opposite orders waited at the email index for
    # each other, a deadlock (decided 2026-12-04 by the user, verification
    # round 17); all of them, which are new is known only under them
    lock_addresses(row["email"] for row in people)
    addresses = {
        User.objects.normalize_email(row["email"].strip()).lower() for row in people
    }
    at_addresses = User.objects.annotate(lower_email=Lower("email")).filter(
        lower_email__in=addresses
    )
    # Somebody waiting to be activated is activated: their access changes
    # in their projects too, locked with the invitation's, in id order, at
    # the start (``locks.lock_access()``; found 2026-11-29, verification
    # round 11: locked after the invitation's, a deadlock with a move).
    # With their rows the rows of the people with an account, and of the
    # members added with them, in one id order before any organization's
    # (``_invitee()``'s ``lock_joined()``): merging an organization locks
    # its people's rows, then its own (found 2026-12-04, verification
    # round 16: an existing person's row taken after a new one's
    # organization, a deadlock with a merge); ``_read_again()`` reads them
    # again
    waiting = locks.lock_access(
        lambda: at_addresses.filter(is_active=False, left_at__isnull=True).values_list(
            "pk", flat=True
        ),
        projects=projects,
        rows=lambda: [*at_addresses.values_list("pk", flat=True), *members],
    )
    return {user.pk for user in waiting}


@transaction.atomic
def invite_people(projects, people, *, actor, notify=NOTIFY_TAGGED, message=""):
    """Invites ``people`` (dicts of ``email`` and optionally ``full_name``,
    ``is_client``, default True, and ``organization``) to every one of
    ``projects`` (specs/activation.md, "Inviting"). New people are created and
    mailed one invitation naming the projects, after the commit; people who
    have an account are added (``add_member()``, which records it), no
    invitation. ``notify`` is the choice for every project. All or nothing:
    ``InvitationErrors`` with each refused row's message, and nothing saved.
    Own staff create clients and externals, only admins own staff
    (decided 2026-12-02 by the user, verification round 12, specs/access.md).
    New people belong to their ``organization``, else to the one
    their address's domain belongs to (specs/organizations.md); only admins
    put people into the own. People who exist keep theirs, and their name
    unless they have none (``_name_given()``). People waiting
    to be activated are activated and mailed the invitation like
    activating with the mail; people who left are refused. The personal
    ``message`` (plain text, ``clean_message()``) is stored with the
    invitations of the round (``User.invitation_message``) and quoted in
    their mails, and in the "added you" mails of people with an account
    (decided 2026-11-29 by the user, GitHub issue #5)."""
    if not can_manage_members(actor):
        raise PermissionError("Only staff invite people.")
    if notify not in NOTIFY_CHOICES:
        raise ValueError(f"Unknown choice {notify!r}")
    message = clean_message(message)
    from biwak.items.operations import lock_projects
    from biwak.organizations import activation

    # Read again under their locks, as archiving takes them: archived
    # meanwhile, nobody is invited (found 2026-11-29, verification round 9)
    people = list(people)
    waiting_ids = lock_invitation(people, projects=projects)
    locked = lock_projects(*(project.pk for project in projects))
    projects = [locked[project.pk] for project in projects]
    if archived := [project for project in projects if project.archived_at]:
        message = _("%(project)s was archived meanwhile.") % {
            "project": archived[0].name
        }
        raise InvitationErrors(dict.fromkeys(range(len(people)), message))
    errors, done, seen, waiting = {}, [], set(), []
    for index, row in enumerate(people):
        email = User.objects.normalize_email(row["email"].strip())
        if email.lower() in seen:
            errors[index] = _("This address is in another row too.")
            continue
        seen.add(email.lower())
        try:
            user, created = _invitee(
                email,
                actor=actor,
                full_name=row.get("full_name", ""),
                is_client=row.get("is_client", True),
                organization=row.get("organization"),
                invitation_message=message,
                waiting=waiting_ids,
            )
            name_given = (
                ""
                if created
                else _name_given(
                    _read_again(user, actor=actor, waiting=waiting_ids),
                    row.get("full_name", ""),
                    actor=actor,
                )
            )
        except InvitationError as exc:
            errors[index] = str(exc)
            continue
        if not user.is_active:
            # Waiting to be activated (an import's): activated, and sent the
            # invitation below (decided 2026-11-28)
            activation.activate([user], actor=actor)
            user.refresh_from_db()
            # Their invitation's, sent by ``mail_invitation()`` below
            user.invitation_message = message
            user.save(update_fields=["invitation_message"])
            waiting.append(user)
        elif not created and message and user.is_invited:
            # Still invited from an earlier round: this round's message
            # replaces that one's (decided 2026-11-29 by the user,
            # verification round 10), "Resend" sends it from now on, named
            # as its author's: the invitation is this round's now, as
            # activating with the mail makes it (``mail_invitation()``)
            user.invitation_message = message
            user.invited_by, user.invited_at = actor, timezone.now()
            user.save(update_fields=["invitation_message", "invited_by", "invited_at"])
        added = [
            project
            for project in projects
            # Told below, once for all the projects
            if add_member(project, user, actor=actor, notify=notify, tell=False)
        ]
        done.append(Invited(user, created, added, name_given))
    if errors:
        # Rolls the round back; no mail is queued before this
        raise InvitationErrors(errors)
    for invited in done:
        if invited.created:
            # Through the outbox: sent once this commits, not on a rollback
            send_invitation(projects, invited.user, actor=actor)
    for user in waiting:
        # As activating with the mail: the projects they're in now
        activation.mail_invitation(user, actor=actor)
    for invited in done:
        if invited.added_to and not invited.created and invited.user not in waiting:
            # The others are told by the invitation
            tell_added(invited.added_to, invited.user, actor=actor, message=message)
    return done


def invite(
    project,
    *,
    email,
    actor,
    full_name="",
    is_client=True,
    organization=None,
    notify=NOTIFY_TAGGED,
    message="",
):
    """``invite_people()`` for one person and one project (the API's
    ``members/invite/``, the new project's rows). Returns the person and
    whether they were created or added."""
    try:
        [invited] = invite_people(
            [project],
            [
                {
                    "email": email,
                    "full_name": full_name,
                    "is_client": is_client,
                    "organization": organization,
                }
            ],
            actor=actor,
            notify=notify,
            message=message,
        )
    except InvitationErrors as exc:
        raise InvitationError(exc.errors[0]) from exc
    return invited.user, invited.created or bool(invited.added_to)


def invitation_projects(user):
    """The projects an invitation names when it's sent again: those the
    person is in now, not archived"""
    return Project.objects.filter(
        memberships__user=user, archived_at__isnull=True
    ).order_by(Lower("name"))


def can_manage_invitation(actor, user):
    """Resending and withdrawing invitations, while the person hasn't signed
    in yet: the split of ``activation.can_change()``, staff for clients
    and externals, admins for everybody"""
    from biwak.organizations import activation

    return user.is_invited and activation.can_change(actor, user)


def can_withdraw_invitation(actor, user):
    """``can_manage_invitation()`` for an account inviting created
    (``User.created_by_invitation``); people activated with the mail (the
    import's) are deactivated instead (decided 2026-11-28 by the user,
    verification round 2)"""
    return user.created_by_invitation and can_manage_invitation(actor, user)


def can_resend_invitation(actor, user):
    """``can_manage_invitation()`` for somebody in a project (not archived):
    the mail would name none (decided 2026-11-28 by the user, verification
    round 2)"""
    return can_manage_invitation(actor, user) and invitation_projects(user).exists()


def _invitation_again(user, *, actor, admins=False):
    """Takes the locks of the person's projects and their row
    (``locks.lock_access()``, with ``admins`` the active admins' rows too)
    and reads them again: decided on as they are
    now (found 2026-12-02, verification round 13: an account whose owner
    signed in meanwhile was deleted). ``InvitationError`` when they signed
    in, or the invitation was withdrawn, meanwhile, and when the actor may
    not manage it anymore (made own staff meanwhile)."""
    rows = locks.lock_access([user], admins=admins)
    if rows:
        org_ops.read_person_again(user, rows)
    if not rows or not user.is_invited:
        raise InvitationError(
            _(
                "%(name)s isn't invited anymore: they signed in, or the"
                " invitation was withdrawn, meanwhile."
            )
            % {"name": user.display_name}
        )
    if not can_manage_invitation(actor, user):
        raise InvitationError(_("Only admins manage invitations of your own staff."))


@transaction.atomic
def resend_invitation(user, *, actor):
    """The invitation mail again, naming the projects the person is in now
    (no limit in code, decided 2026-11-21); after the commit.
    ``InvitationError`` for somebody in no project that isn't archived,
    like activating with the mail (decided 2026-11-28), and for an address
    that bounced, which gets no mail (decided 2026-11-28, verification
    round 3)."""
    if not can_manage_invitation(actor, user):
        raise PermissionError(
            "Only staff resend invitations of clients and externals not"
            " signed in, admins everybody's."
        )
    # The projects the mail names: their locks (``locks.lock_access()``)
    _invitation_again(user, actor=actor)
    if user.mail_undeliverable_at is not None:
        raise InvitationError(
            _("Mail to %(email)s bounced: no invitation mail was sent.")
            % {"email": user.email}
        )
    projects = list(invitation_projects(user))
    if not projects:
        raise InvitationError(
            _(
                "%(name)s isn't in any project, so the invitation mail would"
                " name none: add them to a project first."
            )
            % {"name": user.display_name}
        )
    # Through the outbox: sent once this commits
    send_invitation(projects, user, actor=actor)


def _referred_to(user, *, leaving=()):
    """Whether something keeps the person: what can't be deleted with
    them (comments, items, events, files, links: ``PROTECT``), what others
    gave them (assignments, check-ins asking them), mentions and reactions.
    Not the assignments on open to-dos of the projects they're ``leaving``,
    which ``remove_member()`` takes away (decided 2026-11-28). Not their
    teams, which a deleted account simply leaves (specs/teams.md; found
    2026-11-28, verification round 2)."""
    from biwak.activity.models import Mention
    from biwak.items.models import Todo
    from biwak.reactions.models import Reaction
    from biwak.teams.models import Team

    for relation in User._meta.get_fields(include_hidden=True):
        if not (relation.auto_created and relation.is_relation) or relation.concrete:
            continue
        if relation.many_to_many or relation.on_delete is models.PROTECT:
            manager = relation.related_model._base_manager
            rows = manager.filter(**{relation.field.name: user})
            if relation.related_model is Team:
                continue
            if relation.related_model is Todo:
                rows = rows.exclude(
                    completed_at__isnull=True, item__project__in=list(leaving)
                )
            if rows.exists():
                return True
    return (
        Mention.objects.filter(user=user).exists()
        or Reaction.objects.filter(user=user).exists()
    )


class Withdrawn(NamedTuple):
    """What withdrawing an invitation does (or did)"""

    # The projects the person is removed from: all of theirs (decided
    # 2026-11-21: "withdrawing is withdrawing")
    projects: list
    # The account goes: nothing refers to it
    deleted: bool
    # The account stays but is deactivated: something refers to it (decided
    # 2026-11-21)
    deactivated: bool

    def for_actor(self, actor):
        """The projects the actor can open, and how many others there are
        (named to nobody who can't open them)"""
        accessible = set(
            Project.objects
            .accessible_to(actor)
            .filter(pk__in=[p.pk for p in self.projects])
            .values_list("pk", flat=True)
        )
        names = [p for p in self.projects if p.pk in accessible]
        return names, len(self.projects) - len(names)


def withdrawal(user, *, actor):
    """What withdrawing the invitation does (``Withdrawn``): removed from
    all their projects, also those the actor can't open (decided
    2026-11-21); the account deleted when nothing else refers to it
    (``_referred_to()``), deactivated when something does"""
    projects = list(
        Project.objects.filter(memberships__user=user).order_by(Lower("name"))
    )
    referred_to = _referred_to(user, leaving=projects)
    return Withdrawn(projects, deleted=not referred_to, deactivated=referred_to)


@transaction.atomic
def withdraw_invitation(user, *, actor):
    """Removes the invited person from all their projects
    (``withdrawal()``); the account goes too, or is deactivated
    (``activation.deactivate()``, decided 2026-11-21: sessions, tokens and
    calendar links go). Staff for clients, admins
    for everybody, while the person hasn't signed in; only accounts inviting
    created (``InvitationError`` else, decided 2026-11-28). The feed's "added"
    events stay. Returns ``Withdrawn``."""
    from biwak.organizations import activation

    if not can_manage_invitation(actor, user):
        raise PermissionError(
            "Only staff withdraw invitations of clients and externals not"
            " signed in, admins everybody's."
        )
    if not user.created_by_invitation:
        raise InvitationError(
            _(
                "%(name)s's account wasn't created by an invitation, it was"
                " activated with the invitation mail: deactivate them instead."
            )
            % {"name": user.display_name}
        )
    # The address's lock before anything else, as an invitation takes it
    # (``lock_addresses()``): an invitation reading who has an account
    # under it (the invite page) finds them until it's done, or not at all
    # (found 2026-12-05, the risks of verification round 18: deleted in
    # between, they were created anew without the row's organization)
    lock_addresses([user.email])
    # Deactivating them below ends their access: what it deletes before
    # anything else (``locks.lock_sign_in()``)
    locks.lock_sign_in([user])
    # Out of every project they're in: those projects' locks
    # (``locks.lock_access()``), and the active admins' rows with theirs,
    # which deactivating them below takes: after their row alone, a
    # deadlock with a deactivation (found 2026-12-03, the risks of
    # verification round 14). Deactivating then takes nothing new
    _invitation_again(user, actor=actor, admins=True)
    projects = withdrawal(user, actor=actor).projects
    for project in projects:
        # Unassigns them from the open to-dos before deciding (decided
        # 2026-11-28)
        remove_member(project, user, actor=actor)
    referred_to = _referred_to(user)
    if referred_to:
        activation.deactivate([user], actor=actor)
    else:
        # Nobody to check when retrying: what waits for them goes now
        outbox.give_up_to(user.email, "Not sent: the invitation was withdrawn.")
        user.delete()
    return Withdrawn(projects, deleted=not referred_to, deactivated=referred_to)


def send_invitation(projects, user, *, actor):
    """The invitation mail naming ``projects``, with the personal message
    stored with the invitation (``User.invitation_message``) quoted above,
    with the name of who wrote it: who invited them, also when somebody
    else resends it"""
    projects = list(projects)
    context = {
        "projects": [
            {"name": project.name, "url": absolute(project.get_absolute_url())}
            for project in projects
        ],
        "user": user,
        "actor": actor,
        "url": absolute(projects[0].get_absolute_url() if len(projects) == 1 else "/"),
    }
    # In their language if they chose one, else in the inviter's, which
    # later mails use too until they choose (specs/languages.md)
    if not user.language:
        user.invitation_language = supported(translation.get_language())
        user.save(update_fields=["invitation_language"])
    # Names as the invited person may see them, like every mail
    # (verification round 7): a nameless inviter's address only to those
    # who see it
    with translation.override(language_for(user)), reading_as(user):
        if len(projects) == 1:
            subject = _("%(actor)s invited you to %(project)s") % {
                "actor": actor,
                "project": projects[0],
            }
        else:
            subject = _("%(actor)s invited you to Biwak") % {"actor": actor}
        context["message_quoted"] = quoted(
            user.invitation_message, author=user.invited_by or actor
        )
        message = EmailMessage(
            subject,
            render_to_string("projects/invitation.txt", context),
            # From the person inviting, like notification mails
            sender(_("%(name)s (Biwak)") % {"name": actor}),
            [user.email],
        )
    # Their person: a retry checks them and goes to their address then
    # (decided 2026-12-04 by the user, verification round 15)
    outbox.send(message, MailKind.INVITATION, person=user)


def can_manage_project(user):
    """Staff edit projects; clients don't"""
    return user.is_authenticated and not user.is_client


def can_change_settings(user):
    """The settings only own staff change: switching a project between
    all-access and limited, archiving it and bringing it back; not
    externals and integrations (decided 2026-12-17 by the user,
    verification round 34)"""
    return user.is_authenticated and user.sees_all_access


def can_create_project(user):
    """Own staff: the form offers the organizations and
    their people, which externals mustn't learn about"""
    return user.is_authenticated and user.sees_all_access


def new_project_people(actor):
    """Whom "New project" offers to add: the active people of the
    organizations involved, which are any but the own one, and own staff;
    not the actor, a member anyway. The API's ``member_ids`` accepts the
    same (decided 2026-12-07 by the user, verification round 19)."""
    return (
        User.objects
        .active()
        .filter(
            (Q(organization__isnull=False) & ~Q(organization__kind="own")) | own_staff()
        )
        .exclude(pk=actor.pk)
    )


def suggested_color():
    """A color of the palette which no active project has, the one used
    least when all are taken; the first in the palette's order on ties"""
    used = Counter(
        Project.objects.active().exclude(color="").values_list("color", flat=True)
    )
    return min(Color.values, key=lambda name: used[name])


@transaction.atomic
def create_project(
    *,
    name,
    description="",
    is_all_access=True,
    color=None,
    actor,
    template=None,
    members=(),
    invite=(),
    message="",
):
    """The creator becomes a member (``can_create_project()``), and so do
    ``members`` (``add_member()``, told with the personal ``message``) and
    the people of ``invite`` (``invite_people()``'s rows and refusals,
    the ``message`` in their mails); ``InvitationErrors`` with the rows
    and the ``members`` refused (deactivated or deleted meanwhile). Without ``color`` the project gets
    ``suggested_color()``; ``""`` is none. The ``template`` it's filled
    from (``fill_from_template()``, by the caller, after the members)
    locked first (``locks.lock_projects()``), with the locks of the
    invitation and the members' rows (``lock_invitation()``), the new
    one's lock taken once it's saved (``locks.lock_created()``)."""
    from biwak.items.operations import Gone

    if not can_create_project(actor):
        raise PermissionError("Only staff create projects.")
    message = clean_message(message)
    invite, members = list(invite), list(members)
    if invite or members:
        lock_invitation(
            invite, projects=[template] if template else [], members=members
        )
    locks.lock_projects(template)
    project = Project(
        name=name.strip(),
        description=description,
        is_all_access=is_all_access,
        color=suggested_color() if color is None else color,
    )
    project.full_clean()
    project.save()
    locks.lock_created(project)
    Membership.objects.create(project=project, user=actor)
    refused = {}
    for user in members:
        try:
            # The personal message in their "added you" mail too (decided
            # 2026-11-29 by the user, verification round 10)
            add_member(project, user, actor=actor, message=message)
        except Gone as exc:
            refused[user.pk] = _gone_message(user, exc)
    rows = {}
    if invite:
        try:
            invite_people([project], invite, actor=actor, message=message)
        except InvitationErrors as exc:
            rows = exc.errors
    if refused or rows:
        # Rolls it all back (decided 2026-12-07 by the user, verification
        # round 19: somebody deactivated meanwhile was a 410, not an error
        # on them)
        raise InvitationErrors(rows, members=refused)
    return project


def _gone_message(user, exc):
    """Why ``add_member()`` refused ``user`` picked for a new project, naming
    them: deleted (an invitation withdrawn) or deactivated meanwhile"""
    if not User.objects.filter(pk=user.pk).exists():
        return str(exc)
    return _("%(name)s has been deactivated meanwhile.") % {"name": user.display_name}


# Templates (specs/templates.md) ----------------------------------------------


def can_use_templates(user):
    """Own staff see, use and change all templates; clients and externals
    never see them"""
    return user.is_authenticated and user.sees_all_access


@transaction.atomic
def create_template(*, name, description="", color="", actor):
    """A template: all-access, without members, never switched to a
    project"""
    if not can_use_templates(actor):
        raise PermissionError("Only own staff create templates.")
    project = Project(
        name=name.strip(),
        description=description,
        is_all_access=True,
        color=color,
        is_template=True,
    )
    project.full_clean()
    project.save()
    locks.lock_created(project)
    return project


@transaction.atomic
def fill_from_template(project, template, *, actor):
    """Copies the template into the new ``project``
    (``items.operations.copy_template()``) and records the one event
    "created Website from the template Web project". Assignees who
    wouldn't see the copy are added as members, as "Copy…" does."""
    from biwak.items import operations as item_ops

    if not can_use_templates(actor):
        raise PermissionError("Only own staff use templates.")
    item_ops.copy_template(template, project, actor=actor)
    return record(
        actor=actor,
        action=Action.CREATED,
        project=project,
        template=template.name,
        template_id=template.pk,
    )


@transaction.atomic
def create_from_template(template, *, actor, members=(), **fields):
    """A new project (``create_project()`` with ``fields``) with
    ``members`` and everything the template holds"""
    project = create_project(actor=actor, template=template, members=members, **fields)
    fill_from_template(project, template, actor=actor)
    return project


_UNCHANGED = object()


@transaction.atomic
def update_project(
    project,
    *,
    actor,
    name=_UNCHANGED,
    description=_UNCHANGED,
    is_all_access=_UNCHANGED,
    color=_UNCHANGED,
):
    """Changes what's given and differs (staff only); raises
    ``ValidationError`` for what the model refuses. Making the project
    limited takes access from staff who aren't members: their subscriptions
    in the project go and they're unassigned from its open to-dos, as in
    ``remove_member()``. ``actor`` None: nobody,
    only for the importer (a change brought over from Basecamp, which never
    says who made it, specs/import-basecamp.md)."""
    if not (actor is None and is_importing()) and not can_manage_project(actor):
        raise PermissionError("Only staff change projects.")
    if (
        actor is not None
        and is_all_access is not _UNCHANGED
        and is_all_access != project.is_all_access
        and not can_change_settings(actor)
    ):
        raise PermissionError(
            _("Only own staff switch projects between all-access and limited.")
        )
    locks.lock_projects(project)
    given = {
        "name": name if name is _UNCHANGED else name.strip(),
        "description": description,
        "is_all_access": is_all_access,
        "color": color,
    }
    fields = [
        field
        for field, value in given.items()
        if value is not _UNCHANGED and value != getattr(project, field)
    ]
    if not fields:
        return project
    limited = "is_all_access" in fields and not is_all_access
    if limited and project.is_template:
        raise ValueError(_("Templates are for all staff."))
    if limited:
        from biwak.files.operations import save_typing

        # What staff who aren't members typed while they could
        # (specs/collaboration.md)
        save_typing(project=project)
        # What they lose leaves their lantern: pinged
        from biwak.items.models import Item
        from biwak.live import announce

        announce.lantern_lost(Item.objects.filter(project=project))
    if "is_all_access" in fields and is_all_access:
        # Open to all staff again: what they see again comes back into
        # their lantern, pinged
        from biwak.items.models import Item
        from biwak.live import announce

        announce.lantern_found(Item.objects.filter(project=project))
    for field in fields:
        setattr(project, field, given[field])
    project.full_clean()
    from biwak.checkins import operations as checkin_ops

    # All-access again: the own staff asked on its check-ins see them again,
    # subscribed again (decided 2026-11-29 by the user, verification round 4),
    # their rows locked: an access change of theirs doesn't see it opened
    # before the commit (specs/access.md, "People's access")
    opened = "is_all_access" in fields and is_all_access
    seen = checkin_ops.asked_sight(project=project, lock=True) if opened else {}
    project.save(update_fields=fields)
    checkin_ops.subscribe_regaining(seen, project=project)
    record(actor=actor, action=Action.EDITED_PROJECT, project=project)
    if limited:
        Subscription.objects.filter(item__project=project).exclude(
            user__memberships__project=project
        ).delete()
        # And they're unassigned from its open to-dos, as when removed
        # (decided 2026-11-29 by the user, verification round 5)
        from biwak.items import operations as item_ops

        for user in _dropped_assignees(project):
            item_ops.unassign_dropped(user, actor=actor, project=project)
    return project


def _dropped_assignees(project):
    """Who's assigned to the project's open to-dos without being a member:
    taken off them when it's made limited"""
    return (
        User.objects
        .filter(
            assigned_todos__item__project=project,
            assigned_todos__completed_at__isnull=True,
        )
        .exclude(memberships__project=project)
        .distinct()
        .order_by("pk")
    )


def joinable_projects(user):
    """Limited projects an admin isn't in: they see that they exist and can
    join them (specs/access.md); nobody else does. Admins are always the
    own staff (decided 2026-11-21)"""
    if not (user.is_authenticated and user.is_admin):
        return Project.objects.none()
    return Project.objects.active().exclude(pk__in=Project.objects.accessible_to(user))


def projects_to_join(user):
    """What somebody can join: the projects they can open, and for admins
    the limited ones ``joinable_projects()`` lists (not archived ones);
    no templates, which have no members (specs/templates.md)"""
    return Project.objects.filter(
        Q(pk__in=Project.objects.accessible_to(user).values("pk"))
        | Q(pk__in=joinable_projects(user).values("pk")),
        is_template=False,
    )


def offers_joining(user, project):
    """Whether the pages of ``project``, which the person can open, say
    they aren't a member, with "Join" (specs/projects-overview.md): own
    staff not in it, as ``projects_to_join()`` (archived ones too, as the
    join button always offered); clients and externals are members of
    everything they open, templates have no members"""
    return (
        user.is_authenticated
        and user.sees_all_access
        and not project.is_template
        and not project.is_member(user)
    )


def _archived_at(project):
    """The project's ``archived_at`` as stored (under its lock)"""
    return Project.objects.values_list("archived_at", flat=True).get(pk=project.pk)


@transaction.atomic
def archive_project(project, *, actor):
    """Out of the lists and the feed; everything stays readable; archiving
    an archived project changes nothing (False, True when it archived). Its
    public links end for good (specs/public-links.md): its lock taken
    before deciding, as ``create_public_link()`` takes it (found
    2026-11-29, after verification round 6)."""
    from biwak.public_links.operations import end_links

    locks.lock_projects(project)
    # Read again under the lock: archiving an archived project changes
    # nothing (a double submit), as for lists (found 2026-12-14 in
    # verification round 31: ``archived_at`` moved, a second event)
    project.archived_at = _archived_at(project)
    if project.archived_at is not None:
        return False
    end_links(project=project)
    project.archived_at = timezone.now()
    project.save(update_fields=["archived_at"])
    record(actor=actor, action=Action.ARCHIVED, project=project)
    return True


# Merging projects (specs/merging-projects.md) -------------------------------


def can_merge(user):
    """The own staff merge projects: the people who move things to another
    project, not externals, since merging adds all the project's people to
    the other one, like managing members (decided 2026-11-29 by the user)"""
    return user.is_authenticated and user.sees_all_access


def merge_targets(user, project):
    """The projects ``project`` can be merged into by the person: those
    they open, active, no templates, not itself; none for an archived
    project or a template"""
    if not can_merge(user) or project.is_quiet:
        return Project.objects.none()
    return (
        Project.objects
        .accessible_to(user)
        .active()
        .exclude(pk=project.pk)
        .order_by(Lower("name"), "pk")
    )


# What a merge counts, in this order: (kind, what's counted)
MERGED_KINDS = ("list", "message", "folder", "doc", "file", "question")


@dataclass
class MergePlan:
    """What merging ``source`` into ``target`` does (``merge_plan()``):
    ``counts`` by kind (``MERGED_KINDS``, not in the trash, no drafts),
    ``trashed`` (what's in the trash, counted as it shows there),
    ``joining`` (the source's members who aren't the target's),
    ``added`` (staff assigned or asked there who are neither, added as
    for moves), ``seeing`` (the target's clients who'll see the source's
    visible items), ``externals`` (the target's externals who'll see the
    source's items), ``dropped`` (who won't see what they're assigned to
    or subscribed to there, as for moves), ``limited`` (staff who
    aren't members won't see the items anymore), ``opened`` (from a
    limited project into an all-access one: all staff will see them) and
    ``shown`` (the IDs of
    the items clients see, those whose parent they don't: what the
    target's clients will see, for the key). People as lists, by name."""

    source: Project
    target: Project
    counts: dict
    trashed: int
    joining: list
    added: list
    seeing: list
    externals: list
    dropped: list
    limited: bool
    opened: bool
    shown: list

    def key(self):
        """What the person confirmed, for comparing it under the locks"""
        data = [
            self.target.pk,
            sorted(self.counts.items()),
            self.trashed,
            *(
                sorted(user.pk for user in people)
                for people in (
                    self.joining,
                    self.added,
                    self.seeing,
                    self.externals,
                    self.dropped,
                )
            ),
            self.limited,
            self.opened,
            # Which items clients see (found 2026-11-29, verification round
            # 9: one shown after confirming was shown to the target's
            # clients, the counts and people unchanged)
            self.shown,
        ]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]


def merge_plan(source, target):
    """``MergePlan`` of merging ``source`` into ``target``: the moves'
    ``people_plan()`` after the source's members joined"""
    from biwak.items import operations as item_ops
    from biwak.items.models import Item, Status

    order = (Lower("full_name"), "email")
    items = Item.objects.filter(project=source)
    counted = items.exclude(status=Status.TRASHED).filter(is_draft=False)
    counts = dict(
        counted
        .filter(kind__in=MERGED_KINDS)
        .order_by()
        .values_list("kind")
        .annotate(models.Count("pk"))
    )
    trashed = item_ops.trashed_roots(items).count()
    joining = list(
        User.objects
        .filter(memberships__project=source)
        .exclude(memberships__project=target)
        .order_by(*order)
    )
    joined_staff = {user.pk for user in joining if not user.is_client}
    joined_clients = {user.pk for user in joining if user.is_client}
    added, dropped = {}, {}
    for visible in (False, True):
        their_added, their_dropped = item_ops.moving_people(
            items.filter(is_client_visible=visible), target, visible=visible
        )
        added |= {user.pk: user for user in their_added}
        kept = joined_staff | (joined_clients if visible else set())
        dropped |= {user.pk: user for user in their_dropped if user.pk not in kept}
    added = {pk: user for pk, user in added.items() if pk not in joined_staff}
    dropped = {pk: user for pk, user in dropped.items() if pk not in added}
    seeing = []
    if counted.filter(is_client_visible=True).exists():
        seeing = list(
            target
            .client_members()
            .exclude(memberships__project=source)
            .order_by(*order)
        )

    externals = []
    if items.exists():
        externals = list(
            User.objects
            .filter(memberships__project=target, is_client=False, left_at=None)
            .exclude(own_staff())
            .exclude(memberships__project=source)
            .order_by(*order)
        )

    def by_name(people):
        return sorted(
            people.values(), key=lambda u: (u.full_name.lower(), u.email or "")
        )

    return MergePlan(
        source=source,
        target=target,
        counts={kind: counts[kind] for kind in MERGED_KINDS if counts.get(kind)},
        trashed=trashed,
        joining=joining,
        added=by_name(added),
        seeing=seeing,
        externals=externals,
        dropped=by_name(dropped),
        limited=source.is_all_access and not target.is_all_access,
        opened=not source.is_all_access and target.is_all_access,
        shown=sorted(
            items
            .filter(is_client_visible=True)
            .exclude(parent__is_client_visible=True)
            .values_list("pk", flat=True)
        ),
    )


def merge_refused(source, target):
    """Why ``source`` can't be merged into ``target``, or None"""
    if source.pk == target.pk:
        return _("A project can't be merged into itself.")
    if source.is_template or target.is_template:
        return _("Templates aren't merged.")
    if source.archived_at is not None or target.archived_at is not None:
        return _("Nothing moves into or out of an archived project.")
    return None


class MergeChanged(ValueError):
    def __init__(self, source, target):
        super().__init__(
            _("%(source)s or %(target)s changed meanwhile: nothing was merged.")
            % {"source": source, "target": target}
        )


@transaction.atomic
def merge_project(source, *, into, actor, key=None):
    """Merges ``source`` into ``into`` (specs/merging-projects.md): its
    members join, everything in it moves there through
    ``move_to_project()`` (what's in the trash too, staying there), it's
    archived, empty, and marked ``merged_into``; a ``merged`` event in
    both. Both projects' locks first (``lock_projects()``), the projects
    read again under them: archived meanwhile, or ``key``
    (``MergePlan.key()``, what the person confirmed) differing from the
    plan now, nothing is merged. Each move then finds its locks held.
    Returns the target."""
    from biwak.items import operations as item_ops

    if not can_merge(actor):
        raise PermissionError("Only own staff merge projects.")
    projects = item_ops.lock_projects(source.pk, into.pk)
    source, target = projects[source.pk], projects[into.pk]
    if refused := merge_refused(source, target):
        raise ValueError(refused)
    if key is not None and merge_plan(source, target).key() != key:
        raise MergeChanged(source, target)
    for user in (
        User.objects
        .filter(memberships__project=source)
        .exclude(memberships__project=target)
        .order_by("pk")
    ):
        # With their choice for the source: watching its lists goes on
        # (decided 2026-11-29 by the user, verification round 9)
        add_member(
            target,
            user,
            actor=actor,
            notify=notify_choice(user, source),
            inactive=True,
        )
    for item in _merged_roots(source):
        item_ops.move_to_project(
            item, project=target, actor=actor, trace=False, trashed=True
        )
    if target.merged_into_id is not None:
        # Brought back from the archive and merged into: it's the end again
        # (found 2026-11-29 in verification round 9: the two pointed at
        # each other, the importer went to the archived one)
        target.merged_into, target.merged_at = None, None
        target.save(update_fields=["merged_into", "merged_at"])
    archive_project(source, actor=actor)
    source.merged_into, source.merged_at = target, source.archived_at
    source.save(update_fields=["merged_into", "merged_at"])
    names = {
        "from_project": source.name,
        "from_project_id": source.pk,
        "to_project": target.name,
        "to_project_id": target.pk,
    }
    record(actor=actor, action=Action.MERGED, project=source, **names)
    record(actor=actor, action=Action.MERGED, project=target, **names)
    return target


def _merged_roots(source):
    """What's at the top of ``source``, trashed, archived and drafts too, in
    its kinds' order, read under the projects' locks: a "New doc" (which
    doesn't change the plan) created after the items were locked comes
    along, its move locking it (found 2026-11-29, verification round 9:
    it stayed in the archived project)"""
    from biwak.items.models import Item

    return list(
        Item.objects.filter(project=source, parent=None).order_by(
            "kind", "position", "pk"
        )
    )


def merged_end(project):
    """The project ``project`` was merged into, following later merges to
    the last one (the importer, specs/merging-projects.md); the project
    itself when it wasn't. Merging into a project ends its own merge
    (``merge_project()``); in a loop of projects merged before that, the
    first active one (verification round 9)."""
    chain = [project]
    seen = {project.pk}
    while project.merged_into_id is not None and project.merged_into_id not in seen:
        seen.add(project.merged_into_id)
        project = Project.objects.get(pk=project.merged_into_id)
        chain.append(project)
    if project.merged_into_id is None:
        return project
    return next((p for p in chain if p.archived_at is None), project)


@transaction.atomic
def unarchive_project(project, *, actor):
    """Brings an archived project back; one that isn't archived stays as it
    is"""
    from biwak.checkins import operations as checkin_ops
    from biwak.checkins.models import Question

    locks.lock_projects(project)
    archived_at = _archived_at(project)
    if archived_at is None:
        # Not archived (anymore): nothing changes, as for lists (found
        # 2026-12-14 in verification round 31: another event)
        project.archived_at = None
        return
    # What was asked before isn't due, as after resuming (decided
    # 2026-12-13 by the user, verification round 29)
    checkin_ops.came_back(
        Question.objects.select_for_update().filter(item__project=project),
        since=archived_at,
    )
    project.archived_at = None
    project.save(update_fields=["archived_at"])
    record(actor=actor, action=Action.UNARCHIVED, project=project)


# The stored activity times (specs/projects-overview.md). ``record()`` keeps
# them current; this recomputes them from the events: events of trashed
# items don't count, and the client column only counts items visible to
# clients now, and not events recorded as internal on them (a public link,
# "Keep open": found 2026-12-04, verification round 16); reactions and
# changes by nobody (no actor) don't count, as in ``record()``. Used by
# ``fairy_tasks``; the data migration has the statement as it was then.
RECOMPUTE_ACTIVITY_SQL = """
UPDATE projects_project p SET
  last_activity_at = a.last_activity,
  last_client_activity_at = a.last_client_activity
FROM (
  SELECT p2.id,
    (SELECT max(e.created_at) FROM activity_event e
       LEFT JOIN items_item i ON i.id = e.item_id
       WHERE e.project_id = p2.id AND e.action <> 'reacted'
         AND e.actor_id IS NOT NULL
         AND (i.id IS NULL OR i.status <> 'trashed')
    ) AS last_activity,
    (SELECT max(e.created_at) FROM activity_event e
       JOIN items_item i ON i.id = e.item_id
       WHERE e.project_id = p2.id AND e.action <> 'reacted'
         AND e.actor_id IS NOT NULL
         AND i.status <> 'trashed' AND i.is_client_visible
         AND e.is_client_visible
    ) AS last_client_activity
  FROM projects_project p2
) a
WHERE a.id = p.id AND (
  p.last_activity_at IS DISTINCT FROM a.last_activity
  OR p.last_client_activity_at IS DISTINCT FROM a.last_client_activity
)
"""


def recompute_activity(project=None):
    """Returns the number of projects whose times changed: of ``project``,
    or of every project. Each project in a transaction of its own under its
    lock, skipped when somebody holds it (it's being changed, and
    ``record()`` keeps the times current meanwhile; the next run gets it):
    no lock over all projects (decided 2026-11-29 by the user,
    verification round 10)."""
    if project is not None:
        pks = [getattr(project, "pk", project)]
    else:
        pks = Project.objects.order_by("pk").values_list("pk", flat=True)
    changed = 0
    for pk in pks:
        with transaction.atomic(), connection.cursor() as cursor:
            if not locks.try_lock_projects(pk, job="recompute_activity"):
                continue
            cursor.execute(f"{RECOMPUTE_ACTIVITY_SQL} AND p.id = %s", [pk])
            changed += cursor.rowcount
    return changed
