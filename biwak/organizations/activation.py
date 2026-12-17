"""Activating and deactivating people (specs/activation.md): the importer
creates people without an account inactive on purpose; deactivating ends
the access of somebody who left. Admins manage staff, staff manages
externals, and staff manages clients (decided 2026-12-02 by the user,
verification round 12; admins alone changed externals from 2026-11-21);
clients and externals never. Both are all or nothing for several people."""

from typing import NamedTuple

from allauth.mfa.models import Authenticator
from allauth.usersessions.models import UserSession
from django.db import transaction
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from biwak.accounts.languages import language_for
from biwak.accounts.models import APIToken, CalendarToken, PushSubscription, User
from biwak.projects import locks, operations as project_ops


class ActivationError(ValueError):
    """Refused for a reason of the case (oneself, the last admin)"""


class DeletedMeanwhile(ActivationError):
    """The account was deleted after the request read the person (their
    invitation withdrawn meanwhile; found 2026-12-03, verification round
    14: a 500)"""


def _read_again(users, rows):
    """``rows``, the people ``locks.lock_access()`` read for ``users``;
    ``DeletedMeanwhile`` for one that's gone"""
    from biwak.organizations import operations as org_ops

    found = {row.pk for row in rows}
    if gone := [user for user in users if user.pk not in found]:
        raise DeletedMeanwhile(org_ops.deleted_meanwhile(gone[0]))
    return rows


def managed_on_its_page(user):
    """The refusal of the person paths (activating, deactivating, the
    name, away; pages, API, CLI) for an integration: it's managed only on
    ``/integrations/<id>/`` (decided 2026-12-17 by the user, verification
    round 34)"""
    return _("%(name)s is an integration: manage it on its page.") % {"name": user}


def can_change(actor, user):
    """Whether the actor may activate, deactivate, rename or reset this
    person: own staff clients and externals, admins everybody, own staff
    and admins too (decided 2026-12-02 by the user, verification round 12:
    "Admins manage staff, staff manages externals, and staff manages
    clients"); the same split as inviting. Integrations admins only
    (decided 2026-12-16 by the user, issue #15)."""
    if not actor.is_authenticated or not project_ops.can_manage_members(actor):
        return False
    if user.is_integration:
        return actor.is_admin
    return actor.is_admin or not (user.is_admin or user.sees_all_access)


def deactivatable(user):
    """Whether deactivating would change anything: active people, and people
    waiting to be activated (inactive, no ``left_at``), who are marked left
    without ever being activated (decided 2026-11-28 by the user,
    verification round 2)"""
    return user.is_active or user.left_at is None


def can_deactivate(actor, user):
    """``can_change()``, and not oneself"""
    return can_change(actor, user) and actor.pk != user.pk


def _check(actor, users):
    refused = [user for user in users if not can_change(actor, user)]
    if refused and all(user.is_integration for user in refused):
        raise PermissionError(_("Only admins manage integrations."))
    if refused:
        raise PermissionError(
            _("You may not change %(names)s: only admins change your own staff.")
            % {"names": ", ".join(sorted(str(user) for user in refused))}
        )


@transaction.atomic
def activate(users, *, actor, mail=False):
    """Sets ``is_active`` and clears ``left_at``, subscribes them to the
    open to-dos assigned to them (``subscribe_assigned()``). With ``mail`` the
    invitation mail (naming the projects the person is in) goes out through
    the outbox and the person counts as invited until they sign in, except
    to addresses that bounced (without it an earlier invitation is
    forgotten); refused (``ActivationError``) for people in
    no project that isn't archived (who would be mailed). People who are active already stay as they
    are. All or nothing (``PermissionError``; ``DeletedMeanwhile`` for an
    account deleted meanwhile). Returns ``[(user, mailed)]`` of the people
    activated."""
    # Their access comes back in every project they see: those projects'
    # locks, then their rows (``locks.lock_access()``), so that what
    # they're subscribed to is decided on who sees what then
    users = _read_again(users, locks.lock_access([u.pk for u in users]))
    _check(actor, users)
    if mail and (tools := [user for user in users if user.is_integration]):
        # No address to mail, never invited (found 2026-12-17 in
        # verification round 34: invited without recipients)
        raise PermissionError(managed_on_its_page(tools[0]))
    if mail:
        # The mail would name nothing (decided 2026-11-28); bounced
        # addresses get none anyway. Inactive people can't be added to a
        # project, inviting them activates them (decided 2026-11-28,
        # verification round 3)
        nowhere = [
            user
            for user in users
            if not user.is_active
            and user.mail_undeliverable_at is None
            and not project_ops.invitation_projects(user).exists()
        ]
        if nowhere:
            raise ActivationError(
                ngettext(
                    "%(names)s isn't in any project, so the invitation mail"
                    " would name none: invite them to a project instead, or"
                    " activate them without the mail.",
                    "%(names)s aren't in any project, so the invitation mail"
                    " would name none: invite them to a project instead, or"
                    " activate them without the mail.",
                    len(nowhere),
                )
                % {"names": ", ".join(sorted(str(user) for user in nowhere))}
            )
    done = []
    for user in users:
        if user.is_active:
            continue
        user.is_active, user.left_at, user.left_in_basecamp = True, None, False
        # Invited again only by the mail (``mail_invitation()``): an old,
        # withdrawn invitation doesn't come back under "Invited" (decided
        # 2026-11-29 by the user, verification round 6)
        user.invited_by, user.invited_at = None, None
        # Its personal message too (GitHub issue #5)
        user.invitation_message = ""
        user.save(
            update_fields=[
                "is_active",
                "left_at",
                "left_in_basecamp",
                "invited_by",
                "invited_at",
                "invitation_message",
            ]
        )
        # Activating gives sight of nothing they didn't have before
        # deactivating: the questions they're asked stay as they were
        # (``checkins.operations.subscribe_asked()``, decided 2026-11-28)
        subscribe_assigned(user)
        mailed = mail and mail_invitation(user, actor=actor)
        done.append((user, mailed))
    return done


def subscribe_assigned(user):
    """Subscribes the person to the open to-dos assigned to them that they
    see: "if they are assigned they have to receive updates" (decided
    2026-11-29 by the user, verification round 4; the import brings
    Basecamp's subscribers, often not the assignees). Assigned means
    subscribed, so it overrides an earlier unsubscribing, like
    assigning. Trashed ones too, so restoring one finds them subscribed
    (decided 2026-11-29 by the user, verification)."""
    from biwak.activity.operations import subscribe
    from biwak.items.models import Item, Kind

    todos = (
        Item.objects
        .visible_to(user, with_trashed=True)
        .filter(
            kind=Kind.TODO,
            todo__assignees=user,
            todo__completed_at__isnull=True,
        )
        .exclude(subscriptions__user=user)
        .order_by("pk")
    )
    for item in todos:
        subscribe(user, item)


def mail_invitation(user, *, actor):
    """The invitation mail to somebody just activated, naming the projects
    they're in, through the outbox; they count as invited until they sign
    in. Not to addresses that bounced: returns whether it was sent."""
    if user.mail_undeliverable_at is not None:
        return False
    user.invited_by, user.invited_at = actor, timezone.now()
    user.save(update_fields=["invited_by", "invited_at"])
    project_ops.send_invitation(
        list(project_ops.invitation_projects(user)), user, actor=actor
    )
    return True


def check_admins_left(leaving):
    """``ActivationError`` when no active admin would be left without the
    people ``leaving`` (IDs); after ``locks.lock_access(admins=True)``,
    which locks every active admin's row: two requests can't each take
    away an admin the other counted on"""
    if (
        not User.objects
        .filter(is_active=True, is_admin=True)
        .exclude(pk__in=leaving)
        .exists()
    ):
        raise ActivationError(_("The last active admin can't be deactivated."))


@transaction.atomic
def deactivate(users, *, actor):
    """Clears ``is_active``, sets ``left_at`` (today) and ends the access at once: sessions, API
    tokens and calendar links go, open websockets close at their next check.
    Everything else stays, assignments too (decided 2026-11-22,
    specs/handover.md). People waiting to be activated are marked left
    (decided 2026-11-28); people who left already are skipped. Refused (``ActivationError``) for oneself and
    when no active admin would be left, ``DeletedMeanwhile`` for an account
    deleted meanwhile; all or nothing. Returns the people deactivated."""
    from biwak.files.operations import save_typing

    # What ending their access deletes, first: their own requests lock
    # their API tokens first and finish (decided 2026-12-08 by the user,
    # verification round 20: a deadlock, ``locks.lock_sign_in()``)
    locks.lock_sign_in(users)
    # Their access ends in every project they see: those projects' locks,
    # then their rows and the active admins' (``locks.lock_access()``)
    users = _read_again(users, locks.lock_access([u.pk for u in users], admins=True))
    _check(actor, users)
    if any(user.pk == actor.pk for user in users):
        raise ActivationError(_("You can't deactivate yourself."))
    leaving = {user.pk for user in users if deactivatable(user)}
    if any(user.is_admin and user.is_active for user in users if user.pk in leaving):
        check_admins_left(leaving)
    # What they typed while they could (specs/collaboration.md)
    save_typing(people=leaving)
    done = []
    for user in users:
        if user.pk not in leaving:
            continue
        user.is_active, user.left_at = False, timezone.localdate()
        user.left_in_basecamp = False
        # An invitation's personal message ends with it (withdrawn, GitHub
        # issue #5)
        user.invitation_message = ""
        user.save(
            update_fields=[
                "is_active",
                "left_at",
                "left_in_basecamp",
                "invitation_message",
            ]
        )
        # Their assignments stay (decided 2026-11-22, specs/handover.md)
        done.append(user)
    end_access_now_and_after_commit([user.pk for user in done])
    return done


@transaction.atomic
def mark_left(users, *, on):
    """Sets ``left_at`` to the day ``on`` for those of these people who are
    inactive and haven't left yet: the importer, for people Basecamp no
    longer has (specs/activation.md, "People who left"). Active people and
    those who left already stay as they are. Returns the people marked."""
    marked = list(
        User.objects
        .select_for_update()
        .filter(pk__in=[u.pk for u in users], is_active=False, left_at__isnull=True)
        .order_by("pk")
    )
    for user in marked:
        user.left_at, user.left_in_basecamp = on, True
        user.save(update_fields=["left_at", "left_in_basecamp"])
    return marked


@transaction.atomic
def clear_left(users):
    """Clears ``left_at`` of those of these people who are inactive and
    left Basecamp (``left_in_basecamp``, set by ``mark_left()``): the
    importer, for people back among Basecamp's account people (decided
    2026-11-22). A date set by deactivating in Biwak stays. They wait to be
    activated then. Returns the people cleared."""
    cleared = list(
        User.objects
        .select_for_update()
        .filter(
            pk__in=[u.pk for u in users],
            is_active=False,
            left_at__isnull=False,
            left_in_basecamp=True,
        )
        .order_by("pk")
    )
    for user in cleared:
        user.left_at, user.left_in_basecamp = None, False
        user.save(update_fields=["left_at", "left_in_basecamp"])
    return cleared


class Left(NamedTuple):
    """What somebody leaving leaves behind, as far as the viewer may know
    (specs/handover.md)"""

    open_todos: int
    # Projects they're the only active staff member of
    only_staff_in: list


def what_is_left(user, *, viewer):
    """``Left``: the person's open to-dos and the projects (not archived)
    they're the only active staff member of, counting only projects the
    viewer can open (decided 2026-11-22: nothing about the others, not even
    their titles or counts). Two queries."""
    from django.db.models import Exists, OuterRef

    from biwak.items import due
    from biwak.projects.models import Membership, Project

    open_todos = due.todos(viewer, assignee=user.pk).count()
    only = []
    # Integrations don't count as staff looking after a project
    # (decided 2026-12-17 by the user, issue #15)
    if not user.is_client and not user.is_integration:
        others = Membership.objects.filter(
            project=OuterRef("pk"),
            user__is_active=True,
            user__is_client=False,
            user__is_integration=False,
        ).exclude(user=user)
        only = list(
            Project.objects
            .accessible_to(viewer)
            .active()
            .filter(memberships__user=user)
            .filter(~Exists(others))
            .order_by(Lower("name"))
        )
    return Left(open_todos, only)


def end_access(users):
    """Ends the access of these (inactive) people: sessions, API tokens,
    calendar links and push devices (decided 2026-11-28) go, open
    websockets check again (``sso.session_alive()``)"""
    from biwak.collab import live

    for user in users:
        for session in UserSession.objects.filter(user=user):
            session.end()
        APIToken.objects.filter(user=user).delete()
        CalendarToken.objects.filter(user=user).delete()
        PushSubscription.objects.filter(user=user).delete()
        live.check_access(user=user.pk)


def end_access_now_and_after_commit(user_ids):
    """``end_access()`` now, and again once the transaction committed for
    those still inactive then: what other requests made meanwhile (they
    didn't see the change yet) goes too, like
    ``sso.enforce_required_now_and_after_commit()``"""
    user_ids = list(user_ids)
    if not user_ids:
        return

    def run():
        end_access(User.objects.filter(pk__in=user_ids, is_active=False))

    run()
    transaction.on_commit(run)


# Resetting someone's sign-in (specs/two-factor.md): the same split


class SignIn(NamedTuple):
    """What a person set up for signing in that a reset removes"""

    app: bool  # An authenticator app
    passkeys: int
    api_tokens: int
    # Devices getting push notifications (counted since 2026-11-28)
    push_devices: int = 0
    # The calendar link (since 2026-12-08: it works without signing in)
    calendar_link: bool = False

    def __bool__(self):
        return (
            self.app
            or bool(self.passkeys)
            or bool(self.api_tokens)
            or bool(self.push_devices)
            or self.calendar_link
        )


def sign_in(user):
    """``SignIn``: what the person has that a reset would remove"""
    types = list(Authenticator.objects.filter(user=user).values_list("type", flat=True))
    return SignIn(
        app=Authenticator.Type.TOTP in types,
        passkeys=types.count(Authenticator.Type.WEBAUTHN),
        api_tokens=APIToken.objects.filter(user=user).count(),
        push_devices=PushSubscription.objects.filter(user=user).count(),
        calendar_link=CalendarToken.objects.filter(user=user).exists(),
    )


def can_reset_sign_in(actor, user):
    """``can_change()``, and not oneself: people change their own in the
    settings. Not integrations: they don't sign in, their tokens are
    revoked on their page (specs/integrations.md)."""
    return can_change(actor, user) and actor.pk != user.pk and not user.is_integration


@transaction.atomic
def reset_sign_in(user, *, actor):
    """One recovery and incident action (decided 2026-11-21: "lost my phone
    or laptop", "someone else may have had access"): deletes the person's
    authenticator app, passkeys, API tokens, push devices and calendar link
    (decided 2026-12-08 by the user, verification round 21), ends their
    sessions and
    mails them what was removed and by whom (through the outbox, after the
    commit); the audit log has the deleted rows. They sign in by code or
    through their organization's identity provider then. ``PermissionError``
    for people the actor may not change, ``ActivationError`` for oneself
    (``DeletedMeanwhile`` for an account deleted meanwhile).
    Returns the ``SignIn`` removed, false when there was none of them; then
    nothing happens."""
    from biwak.collab import live

    # What it deletes, first, as deactivating does
    # (``locks.lock_sign_in()``)
    locks.lock_sign_in([user])
    [user] = _read_again(
        [user], list(User.objects.select_for_update().filter(pk=user.pk))
    )
    _check(actor, [user])
    if actor.pk == user.pk:
        raise ActivationError(_("Change your own sign-in in your settings."))
    if user.is_integration:
        raise ActivationError(
            _("An integration doesn't sign in: revoke its tokens on its page.")
        )
    removed = sign_in(user)
    if not removed:
        return removed
    Authenticator.objects.filter(user=user).delete()
    APIToken.objects.filter(user=user).delete()
    # Pushes go to devices somebody else may have (decided 2026-11-28),
    # counted like the rest
    PushSubscription.objects.filter(user=user).delete()
    # The link works without signing in, like a token
    CalendarToken.objects.filter(user=user).delete()
    # Codes asked for before it end with it (decided 2026-12-10 by the
    # user): allauth keeps them in the asking browser's session, which the
    # reset can't reach (``signin.ConfirmLoginCodeView``)
    user.sign_in_reset_at = timezone.now()
    User.objects.filter(pk=user.pk).update(sign_in_reset_at=user.sign_in_reset_at)

    def end_sessions():
        for session in UserSession.objects.filter(user=user):
            session.end()
        live.check_access(user=user.pk)

    # Now, and again after the commit: what other requests made meanwhile
    # (they didn't see the reset yet) goes too, like deactivating's
    # ``end_access_now_and_after_commit()`` (decided 2026-11-28,
    # verification round 3)
    end_sessions()
    transaction.on_commit(end_sessions)
    if gets_reset_mail(user):
        send_sign_in_reset(user, removed, actor=actor)
    return removed


def gets_reset_mail(user):
    """Whether ``reset_sign_in()`` mails the person: not inactive people or
    bounced addresses"""
    return user.is_active and user.mail_undeliverable_at is None


def removed_list(removed, *, theirs=False):
    """What ``reset_sign_in()`` removed, as words: ["your authenticator app",
    "2 passkeys", …]; ``theirs`` for telling somebody else ("their
    authenticator app")"""
    words = []
    if removed.app:
        words.append(
            _("their authenticator app") if theirs else _("your authenticator app")
        )
    if removed.passkeys:
        words.append(
            ngettext("%(count)s passkey", "%(count)s passkeys", removed.passkeys)
            % {"count": removed.passkeys}
        )
    if removed.api_tokens:
        words.append(
            ngettext("%(count)s API token", "%(count)s API tokens", removed.api_tokens)
            % {"count": removed.api_tokens}
        )
    if removed.push_devices:
        words.append(
            ngettext(
                "%(count)s device for push notifications",
                "%(count)s devices for push notifications",
                removed.push_devices,
            )
            % {"count": removed.push_devices}
        )
    if removed.calendar_link:
        words.append(_("their calendar link") if theirs else _("your calendar link"))
    return words


def send_sign_in_reset(user, removed, *, actor):
    """ "Ada reset your sign-in to Biwak", from the person who did, naming
    what was removed"""
    from django.core.mail import EmailMessage
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils import translation

    from biwak.accounts.readers import reading_as
    from biwak.activity.mails import sender
    from biwak.api_conventions import absolute
    from biwak.outbox import sending as outbox
    from biwak.outbox.models import Kind

    # For the recipient, like every mail (verification round 7)
    with translation.override(language_for(user)), reading_as(user):
        message = EmailMessage(
            _("%(actor)s reset your sign-in to Biwak") % {"actor": actor},
            render_to_string(
                "accounts/sign_in_reset.txt",
                {
                    "user": user,
                    "actor": actor,
                    "removed": removed_list(removed),
                    "url": absolute(reverse("settings")) + "#sign-in",
                },
            ),
            sender(_("%(name)s (Biwak)") % {"name": actor}),
            [user.email],
        )
    outbox.send(message, Kind.ACCOUNT, person=user)
