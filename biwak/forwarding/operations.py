"""Forwarding mails into Biwak (specs/forwarding.md): receiving them at
``inbox@REPLY_DOMAIN``, filing them as a message or a to-do, deleting
them. Views, the API and the CLI call these."""

import datetime as dt
import logging
import re

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from biwak.accounts.languages import language_for
from biwak.accounts.middleware import set_user_name
from biwak.accounts.models import User
from biwak.activity import mentions
from biwak.activity.mails import sender
from biwak.files import attachments, references
from biwak.files.models import new_key
from biwak.forwarding.models import KEEP_DAYS, ForwardedFile, ForwardedMail
from biwak.forwarding.parse import forward
from biwak.inbound import tokens
from biwak.inbound.models import InboundMessage, InboundStatus
from biwak.items import operations as ops
from biwak.items.models import Item, Kind, Status
from biwak.outbox import sending as outbox
from biwak.outbox.models import Kind as MailKind
from biwak.projects.locks import lock_projects, lock_projects_of
from biwak.projects.models import Project


logger = logging.getLogger(__name__)

# The local part of the one address (decided 2026-11-22)
LOCAL_PART = "inbox"
# Each file, like the attachments of replies (decided 2026-11-21)
MAX_FILE_SIZE = 25 * 2**20
# Refused forwards answered per sender and hour, like the replies per
# token; the rest are dropped without an answer
RATE_LIMIT = 20
RATE_WINDOW = dt.timedelta(hours=1)
REFUSED = {InboundStatus.WRONG_SENDER, InboundStatus.UNAUTHENTICATED}


def enabled():
    """On with replying by mail (``REPLY_DOMAIN`` and Resend's settings)"""
    return tokens.enabled()


def address():
    return f"{LOCAL_PART}@{settings.REPLY_DOMAIN}"


def is_inbox(recipients):
    """Whether the mail was sent to the inbox"""
    if not enabled():
        return False
    return address().lower() in {recipient.lower() for recipient in recipients}


def can_forward(user):
    """Staff, own and externals (decided 2026-11-22); not clients"""
    return user.is_authenticated and user.is_active and not user.is_client


def forwarder(address):
    """The active staff member with this address, or None"""
    if not address:
        return None
    return (
        User.objects
        .filter(email__iexact=address, is_active=True, is_client=False)
        .order_by("pk")
        .first()
    )


def forwarded_for(user):
    """The person's forwarded mails, newest first; nobody else's"""
    if not can_forward(user):
        return ForwardedMail.objects.none()
    return ForwardedMail.objects.filter(user=user)


def waiting(user):
    """How many forwarded mails wait for the person (the menu's count)"""
    if not enabled() or not can_forward(user):
        return 0
    return forwarded_for(user).count()


# Receiving --------------------------------------------------------------------


def receive(message, mail, now):
    """A mail to the inbox (``biwak.inbound.receive``, in its transaction):
    kept for the forwarder when it comes from an active staff member's
    address and the receiving server confirmed that; otherwise refused
    with a short answer. Returns the ``InboundStatus``."""
    from biwak.inbound.receive import is_authenticated

    user = forwarder(mail.sender)
    authenticated = is_authenticated(mail)
    if user is not None and authenticated:
        set_user_name(user)
        store(user, mail, now=now)
        return InboundStatus.FORWARDED
    status = (
        InboundStatus.WRONG_SENDER if user is None else InboundStatus.UNAUTHENTICATED
    )
    refused = (
        InboundMessage.objects
        .filter(
            sender=mail.sender[:300],
            token=None,
            status__in=REFUSED,
            received_at__gt=now - RATE_WINDOW,
        )
        .exclude(pk=message.pk)
        .count()
    )
    if refused >= RATE_LIMIT:
        return InboundStatus.RATE_LIMITED
    _refuse(mail, status, user=user)
    return status


def _markdown_name(name):
    return re.sub(r"([\\\[\]`])", r"\\\1", " ".join(name.split()))


@attachments.cleans_up_files
@transaction.atomic
def store(user, mail, *, now=None):
    """The forwarded mail in the person's list: the original's subject,
    sender, date and recipients, its text with the files where they were
    (inline images) or below, files over 25 MB left out with a line
    saying which"""
    parsed = forward(mail)
    forwarded = ForwardedMail.objects.create(
        user=user,
        received_at=now or timezone.now(),
        subject=parsed.subject,
        sender_name=parsed.sender_name[:300],
        sender_email=parsed.sender_email[:300],
        sent_on=parsed.sent_on,
        to=parsed.to,
        cc=parsed.cc,
    )
    text = parsed.text
    below = []
    too_large = []
    for file in parsed.files:
        if len(file.content) > MAX_FILE_SIZE:
            too_large.append(file.name)
            text = text.replace(file.placeholder, "")
            continue
        stored = ForwardedFile(
            mail=forwarded,
            key=new_key(),
            name=attachments.clean_name(file.name),
            size=len(file.content),
            content_type=file.content_type,
        )
        attachments.store(
            stored.file, stored.name, ContentFile(file.content, name=stored.name)
        )
        stored.save()
        if file.placeholder in text:
            text = text.replace(file.placeholder, stored.markdown)
        else:
            below.append(stored.markdown)
    with translation.override(language_for(user)):
        lines = [
            _("An attachment was too large and is not included: %(name)s")
            % {"name": _markdown_name(name)}
            for name in too_large
        ]
    # Below a fence the text leaves open they'd be code (decided 2026-12-04
    # by the user, verification round 17)
    text = references.closed(text.strip())
    forwarded.text = "\n\n".join(
        part for part in [text, "\n".join(below), "\n".join(lines)] if part
    )
    forwarded.save(update_fields=["text"])
    if too_large:
        logger.info("Forwarded mail %s: left out %s", forwarded.pk, too_large)
    return forwarded


def _refuse(mail, status, *, user):
    """A short answer saying why, only to the staff member whose address it
    comes from (the server couldn't confirm it); clients and outsiders get
    nothing (decided 2026-11-22: no mails to outsiders, failing quietly is
    fine)"""
    if user is None:
        return
    recipient = user.email
    with translation.override(language_for(user)):
        reasons = {
            # Others aren't answered: only the staff member's own address
            InboundStatus.UNAUTHENTICATED: _(
                "The receiving mail server couldn't confirm that the mail came"
                " from your address (SPF, DKIM and DMARC)."
            ),
        }
        headers = {"Auto-Submitted": "auto-replied"}
        if mail.message_id:
            headers |= {"In-Reply-To": mail.message_id, "References": mail.message_id}
        message = EmailMessage(
            _("Your forwarded mail couldn't be kept"),
            render_to_string(
                "forwarding/refused.txt",
                {"reason": reasons[status], "subject": mail.subject},
            ),
            sender("Biwak"),
            [recipient],
            headers=headers,
        )
    outbox.send(message, MailKind.REPLY_REFUSED, person=user)


# Filing -----------------------------------------------------------------------


def message_projects(user):
    """Where the person can post a message: the projects they can open,
    not archived"""
    if not ops.can_create(user, Kind.MESSAGE):
        return Project.objects.none()
    return Project.objects.accessible_to(user).active().order_by("name", "pk")


def todo_lists(user):
    """The lists the person can add a forwarded mail's to-do to: active,
    in projects not archived, with their groups; also those clients see
    (decided 2026-11-22: the to-do follows its list)"""
    if not ops.can_create(user, Kind.TODO):
        return Item.objects.none()
    return (
        Item.objects
        .visible_to(user)
        .filter(
            kind=Kind.LIST,
            parent=None,
            status=Status.ACTIVE,
            project__archived_at__isnull=True,
            project__is_template=False,
        )
        .select_related("project")
        .prefetch_related("todolist__groups")
        .order_by("project__name", "project_id", "position", "pk")
    )


def _escaped(text):
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", text)


# Links to people (mentions, ``[@Ada](person:12)``), their reference
# definitions and autolinks in what came from outside
_PERSON_LINK = re.compile(r"\]\((?=\s*<?person:)")
_PERSON_AUTOLINK = re.compile(r"<(?=person:)")
_PERSON_DEFINITION = re.compile(r"^( {0,3})\[(?=[^\]\n]*\]:\s*<?person:)", re.MULTILINE)


def defused(text):
    """A forwarded mail's text with its links to people (mention syntax)
    escaped: they show as written, nobody is mentioned when staff file it
    (consistent, 2026-11-28). Its references to files share nothing
    either: filing passes ``from_outside`` (found 2026-12-04, round 16)."""
    text = _PERSON_LINK.sub(r"]\\(", text)
    text = _PERSON_AUTOLINK.sub(r"\\<", text)
    return _PERSON_DEFINITION.sub(r"\1\\[", text)


def defused_title(title):
    """A title (plain text) with mention syntax as ``@`` and the label"""
    return mentions.MENTION.sub(lambda m: f"@{m[1]}", title)


def forwarded_line(mail):
    """ "Forwarded from Ada Example <ada@example.org>, 3 Dec 2026", and the
    recipients below, in the language of the moment"""
    who = _escaped(mail.sender_name)
    if mail.sender_email:
        who = f"{who} <{mail.sender_email}>" if who else f"<{mail.sender_email}>"
    if mail.sent_on and who:
        line = _("Forwarded from %(sender)s, %(date)s") % {
            "sender": who,
            "date": date_format(mail.sent_on, "SHORT_DATE_FORMAT"),
        }
    elif who:
        line = _("Forwarded from %(sender)s") % {"sender": who}
    else:
        line = _("Forwarded")
    lines = [line]
    if mail.to:
        lines.append(_("To: %(people)s") % {"people": _escaped(mail.to)})
    if mail.cc:
        lines.append(_("Cc: %(people)s") % {"people": _escaped(mail.cc)})
    return "\n".join(lines)


def _stored_files(mail, *, project, actor):
    """The mail's files stored as attachments in ``project`` by ``actor``,
    not saved, by their forwarded key: outside the project's lock
    (``attachments.stored()``, decided 2026-11-29 by the user)"""
    found = {}
    for file in mail.files.all():
        with file.file.open("rb") as handle:
            content = handle.read()
        found[file.key] = attachments.stored(
            project=project,
            file=ContentFile(content, name=file.name),
            uploaded_by=actor,
        )
    return found


def _content(mail, files):
    """The text for the item: the line about the original, the text, the
    files (``_stored_files()``) saved as attachments (linked when the item
    is saved, in code too: ``attachments.attach()``); under the project's
    lock"""
    text = defused(mail.text)
    for key, attachment in files.items():
        attachment.save()
        text = text.replace(f"(forwarded:{key})", f"(attachment:{attachment.key})")
    with translation.override(language_for(mail.user)):
        line = forwarded_line(mail)
    return "\n\n".join(part for part in [line, text] if part)


def _check(mail, actor):
    """Only the forwarder; and the mail still there, read again under a
    lock: filed twice at once (a double click, two CLI runs), the second
    waits for the first and is refused (found 2026-11-29, verification
    round 7: it made a second item). ``ValueError`` (the pages and the
    API answer with it), or False for deleting what's gone."""
    if mail.user_id != actor.pk or not can_forward(actor):
        raise PermissionDenied("Only the forwarder files a forwarded mail.")
    return ForwardedMail.objects.select_for_update().filter(pk=mail.pk).exists()


def _check_filing(mail, actor):
    if not _check(mail, actor):
        raise ValueError(_("This mail has been filed or deleted already."))


@attachments.cleans_up_files
def file_as_message(mail, *, project, title, actor, category=None):
    """An internal message by the forwarder with the text and files;
    posting it tells people as posting a message does. The forwarded mail
    is gone afterwards. Its files are stored first, outside the project's
    lock, and deleted again when filing is refused."""
    files = _stored_files(mail, project=project, actor=actor)
    return _file_as_message(
        mail, files, project=project, title=title, actor=actor, category=category
    )


@transaction.atomic
def _file_as_message(mail, files, *, project, title, actor, category):
    # The project's lock before the mail's row (specs/access.md)
    lock_projects(project)
    _check_filing(mail, actor)
    item = ops.create_message(
        project=project,
        title=defused_title(title),
        content=_content(mail, files),
        category=category,
        creator=actor,
        visible=False,
        from_outside=True,
    )
    attachments.attach(item, files.values())
    mail.delete()
    return item


@attachments.cleans_up_files
def file_as_todo(mail, *, todolist, title, actor, group=None):
    """A to-do in the list (optionally a group) with the text as its notes
    and the files attached, visible to clients when the list is (the
    line about the original with its recipients included); the forwarded
    mail is gone afterwards. Its files are stored first, outside the
    project's lock, and deleted again when filing is refused."""
    files = _stored_files(mail, project=todolist.project, actor=actor)
    return _file_as_todo(
        mail, files, todolist=todolist, title=title, actor=actor, group=group
    )


@transaction.atomic
def _file_as_todo(mail, files, *, todolist, title, actor, group):
    # The project's lock before the mail's row (specs/access.md)
    lock_projects_of(todolist)
    _check_filing(mail, actor)
    item = ops.create_todo(
        todolist=todolist,
        title=defused_title(title),
        creator=actor,
        group=group,
        notes=_content(mail, files),
        from_outside=True,
    )
    attachments.attach(item, files.values())
    mail.delete()
    return item


@transaction.atomic
def delete(mail, *, actor):
    """Gone already: nothing more to do"""
    if _check(mail, actor):
        mail.delete()


@transaction.atomic
def delete_old(*, now=None):
    """Deletes forwarded mails nobody filed after KEEP_DAYS (fairy_tasks);
    their files go when the transaction commits. Returns how many."""
    cutoff = (now or timezone.now()) - dt.timedelta(days=KEEP_DAYS)
    old = ForwardedMail.objects.filter(received_at__lt=cutoff)
    count = old.count()
    old.delete()
    return count
