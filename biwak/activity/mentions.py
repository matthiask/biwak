"""Mentions in texts: ``[@Ada](person:12)`` (specs/notifications.md)

The syntax of the Basecamp CLI, so agents know it. The label is only a
fallback: pages and mails show the person's current name, as long as the
person can see the item; a mention of somebody who can't (typed by hand) is
shown as plain text.

Clients learn about the project's members only (specs/access.md): their
``@`` resolves and notifies members only, and they read the label as
written for anybody else, never the current name. Externals learn about the
project's people (members and the staff with access) in the projects
they're in (``known_to()``). Who reads is
``reader()``: the person of the request (the middleware, also for API
tokens) or of the mail (``reading_as()``); nobody set reads like a client.
"""

import re
from collections import Counter
from types import SimpleNamespace
from typing import NamedTuple

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext as _

from biwak.accounts.models import User, shows_email
from biwak.accounts.quiet import away_detail, away_notice
from biwak.accounts.readers import reader, reading_as  # noqa: F401
from biwak.activity.models import Mention
from biwak.activity.notify import people_who_see
from biwak.activity.operations import is_importing, subscribe
from biwak.files import references
from biwak.organizations.names import (
    display_name,
    display_names,
    mention_label,
    neutral_organization,
    neutral_words,
    safe_label,
    shown_label,
)
from biwak.projects.models import known_ids_for, knows_everybody, knows_people_of


# A backslash escapes what follows it in the label, as the pages' parser
# reads it: "[@Bob\](person:1)" is text, not a mention (verification
# round 20's risks), "[@Cleo \[x\]](person:1)" (the editor's escaped
# brackets) a mention. As the pages' parser, an escaped "\[" doesn't start
# one, and an unescaped "[" in the label ends the match there: "\[@all\] …
# [@Bob](person:1)" and "[@Bob\](person:1) … [@Ann](person:2)" mention
# only Bob and Ann (verification round 21: the match ran from the first to
# the last, the backticks between stripped in every save). The syntax
# only: which matches are mentions says ``matches()`` (an odd number of
# backslashes before it, any number, escapes the bracket; verification
# round 22: the lookbehind below, four deep, took 5, 7, 9 for mentions).
_UNESCAPED = ""
for _depth in range(4):
    # Not preceded by a backslash which isn't escaped itself; four deep
    _UNESCAPED = rf"(?<!{_UNESCAPED}\\)"
MENTION = re.compile(_UNESCAPED + r"\[@((?:[^\[\]\n\\]|\\.)*)\]\(person:(\d+)\)")
# What the API (and later mail replies) may write instead of the syntax:
# ``@ada@example.org``, or ``@Ada`` when exactly one person matches
MENTION_EMAIL = re.compile(r"(?<![\w@\[])@([\w.+-]+@[\w-]+(?:\.[\w-]+)+)")
MENTION_NAME = re.compile(r"(?<![\w@\[])@([^\W\d_][\w-]*)(?![\w@-])")
# Either, in one pass (``resolve()``)
_WRITTEN = re.compile(f"{MENTION_EMAIL.pattern}|{MENTION_NAME.pattern}")

# How many people the list offers at most
LIMIT = 10


def known_to(people, project, person):
    """Those of ``people`` (a queryset) the person may learn about:
    ``Project.people_known_to()`` for querysets"""
    if knows_everybody(person):
        return people
    if knows_people_of(person, project):
        return people.filter(project.people_q())
    return people.filter(pk__in=project.memberships.values("user"))


def syntax(user, viewer=None):
    """The mention with the name the viewer (the one typing) sees, safe for
    every reader (``mention_label()``: never an address)"""
    label = safe_label(mention_label(user, display_name(user, viewer)))
    return f"[@{label}](person:{user.pk})"


def unknown(ids, people):
    """``{ID: person}`` of those mentioned (``ids``) not in ``people``,
    whose labels are shown: ``mention_label()`` replaces an address stored
    as the label (before verification round 7)"""
    ids = set(ids) - set(people)
    if not ids:
        return {}
    return {
        user.pk: user
        for user in User.objects.filter(pk__in=ids).select_related("organization")
    }


def others(ids, people, item=None, *, public=False, project=None):
    """``{ID: function(label) -> shown label}`` of those mentioned (``ids``)
    not in ``people``, whose labels are shown (``names.shown_label()``):
    their current name for readers who may know them (``known_to()`` in
    the item's project, or ``project`` for a new item; everybody's for own
    staff), not on public pages"""
    users = unknown(ids, people)
    viewer = reader()
    if users and item is not None:
        project = item.project
    if public or not users:
        knowing = set()
    elif project is not None:
        knowing = set(
            known_to(User.objects.filter(pk__in=users), project, viewer).values_list(
                "pk", flat=True
            )
        )
    else:
        knowing = set(users) if knows_everybody(viewer) else set()
    return _labels(users, knowing, viewer)


def _labels(users, knowing, viewer):
    """``others()`` once it's looked up whom the viewer knows"""

    def label(user):
        return lambda written: shown_label(
            user, written, knows=user.pk in knowing, viewer=viewer
        )

    return {pk: label(user) for pk, user in users.items()}


def _escaped(text, position):
    """Whether an odd number of backslashes is before ``position``"""
    start = position
    while start and text[start - 1] == "\\":
        start -= 1
    return (position - start) % 2 == 1


class Titled(NamedTuple):
    """An item's title and its Markdown text, read separately: the title
    as plain text (``markdown=False``), so it can't make the text code
    (decided 2026-12-09 by the user, verification round 23: a title
    starting with a fence made the notes code, nobody was told).
    ``update()`` and ``mentioned_ids()`` take it where they take a text."""

    title: str
    text: str


def titled(title, text):
    return Titled(str(title or ""), str(text or ""))


def matches(text, *, markdown=True):
    """The matches of ``MENTION`` in ``text`` which are mentions, as the
    pages and the editors read them: not escaped, not in code spans and
    blocks, URLs, links' texts and images' descriptions (decided
    2026-12-09 by the user, verification round 22: they were counted,
    told and rewritten while the pages showed them as written), as
    references to files in code (``files.references``). The code their
    labels' backticks make doesn't count: saving leaves them out
    (``safe_labels()``). Without ``markdown`` (a title, which isn't
    Markdown, decided 2026-12-09 by the user, verification round 23)
    only escaping counts: no code, links or URLs."""
    text = str(text or "")
    if "](person:" not in text:
        return []
    found = [m for m in MENTION.finditer(text) if not _escaped(text, m.start())]
    if not found or not markdown:
        return found
    return [m for m in found if not _in_markup(_unticked(text, found), m.start())]


def _unticked(text, found):
    """``text`` with the backticks of the labels of the mentions ``found``
    replaced, positions kept"""
    parts, end = [], 0
    for match in found:
        parts += [text[end : match.start(1)], match[1].replace("`", "x")]
        end = match.end(1)
    return "".join([*parts, text[end:]])


def _in_markup(text, position):
    """Whether ``position`` is in code, a link (its text, an autolink, a
    linkified URL) or an image, as the pages' parser reads ``text``"""
    spans = references.spans(text)
    return any(
        references.inside(spans[kind], position) for kind in ("code", "link", "image")
    )


def sub(function, text, *, markdown=True):
    """``MENTION.sub(function, text)`` for the mentions (``matches()``),
    everything else as written"""
    text = str(text or "")
    starts = {m.start() for m in matches(text, markdown=markdown)}
    if not starts:
        return text
    return MENTION.sub(lambda m: function(m) if m.start() in starts else m[0], text)


def mentioned_ids(text, *, markdown=True):
    """The IDs of the people ``text`` mentions; of a ``Titled`` its
    title's (plain text) and its text's"""
    if isinstance(text, Titled):
        return mentioned_ids(text.title, markdown=False) | mentioned_ids(text.text)
    return {int(match[2]) for match in matches(text, markdown=markdown)}


# The syntax's end, wherever it is (``all_counts()``)
_ANYWHERE = re.compile(r"\]\(person:(\d+)\)")


def all_counts(text):
    """How often ``text`` (or a ``Titled``) has each person's syntax,
    mentions or not (in code, escaped): compared with the text before a
    save, so a mention leaving code by an edit that doesn't type it (a
    backtick or backslash deleted, a fence closed) isn't new in it, as
    references to files (``references.all_keys()``; decided 2026-12-09 by
    the user, verification round 23: told, credited to the editor), while
    one typed next to a copy in code is (decided the same day: the copy
    in code kept the typed one from telling)"""
    if isinstance(text, Titled):
        return all_counts(text.title) + all_counts(text.text)
    return Counter(int(pk) for pk in _ANYWHERE.findall(str(text or "")))


def mentionable_people(item):
    """Active people who can see the item (``notify.people_who_see()``):
    members of the project, all staff in all-access projects, clients only
    if they're members and the item is visible to clients; never
    integrations, which nobody mentions or subscribes (decided 2026-12-17
    by the user, issue #15)"""
    return people_who_see(item.project, item.is_client_visible).exclude(
        is_integration=True
    )


def visible_people(item, ids):
    """Those people who can see the item and whom the reader may know, by
    ID; also those deactivated since, who are shown as such (decided
    2026-11-28, specs/people.md), but can't be mentioned anew"""
    if not ids:
        return {}
    people = known_to(
        people_who_see(item.project, item.is_client_visible, active=False).filter(
            pk__in=ids
        ),
        item.project,
        reader(),
    )
    return {user.pk: user for user in people}


def _kept_people(item, ids, viewer):
    """``(visible_people(), others())`` of ``ids``, kept on the viewer's
    object for the rest of the request like ``known_ids_for()``: a list's
    titles ask once per project (and once per person outside it), not each
    (verification round 39)"""
    kept = getattr(viewer, "_mentioned_people", None)
    if kept is None:
        kept = viewer._mentioned_people = {"others": {}}
    key = (item.project_id, item.is_client_visible)
    if key not in kept:
        seeing = people_who_see(item.project, item.is_client_visible, active=False)
        kept[key] = {user.pk: user for user in known_to(seeing, item.project, viewer)}
    people = {pk: kept[key][pk] for pk in ids if pk in kept[key]}
    outside = set(ids) - set(people)
    if missing := outside - set(kept["others"]):
        found = unknown(missing, {})
        kept["others"] |= {pk: found.get(pk) for pk in missing}
    users = {pk: kept["others"][pk] for pk in outside if kept["others"][pk]}
    known = known_ids_for(viewer, item)
    knowing = set(users) if known is None else set(users) & known
    return people, _labels(users, knowing, viewer)


def plain(text, item=None, *, markdown=True, keep=False):
    """The mentions as ``@`` and the current short name ("@Ada"), for
    mails, titles and plain text; without an item (or for people who can't
    see it) the label. Titles without ``markdown`` (``title()``): they
    aren't Markdown. ``keep``: for lists of many items, read after any
    changes (``_kept_people()``)."""
    text = str(text or "")
    ids = mentioned_ids(text, markdown=markdown)
    if keep and ids and item is not None and reader() is not None:
        people, labels = _kept_people(item, ids, reader())
    else:
        people = visible_people(item, ids) if item is not None else {}
        labels = others(ids, people, item)

    def show(match):
        if user := people.get(int(match[2])):
            return f"@{display_name(user, reader())}"
        if label := labels.get(int(match[2])):
            return f"@{label(match[1])}"
        return f"@{match[1]}"

    return sub(show, text, markdown=markdown)


def editor_names(text, item=None, *, project=None):
    """``{ID: name}`` for the editors (``frontend/editor/schema.js``),
    which show the labels: the reader's name for people whose stored label
    is a neutral one or an address (``names.shown_label()``, decided
    2026-11-29 by the user, verification round 8), as pages show them; the
    stored text keeps its labels. ``item`` is the item whose page it is (or
    ``project`` a new item's): without it only own staff read names
    (verification round 9)."""
    text = str(text or "")
    if "](person:" not in text:
        return {}
    labels = {}
    for match in matches(text):
        labels.setdefault(int(match[2]), match[1])
    stale_ids = {
        pk
        for pk, user in unknown(set(labels), {}).items()
        if neutral_organization(labels[pk]) is not None
        or mention_label(user, labels[pk]) != labels[pk]
    }
    if not stale_ids:
        return {}
    people = visible_people(item, stale_ids) if item is not None else {}
    shown = others(stale_ids, people, item, project=project)
    names = {}
    for pk in stale_ids:
        if user := people.get(pk):
            names[str(pk)] = display_name(user, reader())
        elif label := shown.get(pk):
            names[str(pk)] = label(labels[pk])
    return {pk: name for pk, name in names.items() if name != labels[int(pk)]}


def title(text, item=None, *, keep=False):
    """A title as ``plain()`` shows it; "Untitled" for a doc without one
    (stored empty, specs/files.md)"""
    return plain(text, item, markdown=False, keep=keep) or _("Untitled")


def candidates(item, query, *, for_user):
    """The ``@`` list: people matching ``query``, those who can see the item
    first; the others greyed out with the reason. Clients only find the
    project's members and not by email, and see only their own
    organization's addresses (``shows_email()``)."""
    return candidates_for(
        item.project, item.is_client_visible, query, for_user=for_user
    )


def _matching(word, for_user):
    """``Q()`` for people matching ``word`` in the ``@`` list: names and
    addresses as the one typing reads them (decided 2026-11-29 by the
    user, verification round 7): clients find people without a name by
    "Someone at <organization>" and only the addresses they see
    (``shows_email()``: their own organization's, their own)"""
    q = models.Q(full_name__icontains=word) | models.Q(short_name__icontains=word)
    if not for_user.is_client:
        return q | models.Q(email__icontains=word)
    seen = models.Q(pk=for_user.pk)
    if for_user.organization_id is not None:
        seen |= models.Q(organization=for_user.organization_id)
    q |= seen & models.Q(email__icontains=word)
    nameless = models.Q(full_name="", short_name="") & ~seen
    if word.casefold() in neutral_words():
        return q | nameless
    return q | (nameless & models.Q(organization__name__icontains=word))


def candidates_for(project, visible, query, *, for_user):
    """The same for a new item of ``project``, visible to clients or not"""
    people = User.objects.active().filter(memberships__project=project)
    if knows_everybody(for_user):
        people = User.objects.active().filter(
            models.Q(memberships__project=project) | models.Q(is_client=False)
        )
    elif knows_people_of(for_user, project):
        # Externals: the project's people, nobody from outside it
        people = User.objects.active().filter(project.people_q())
    # Integrations aren't mentioned (decided 2026-12-17 by the user, issue #15)
    people = people.exclude(is_integration=True)
    for word in query.split():
        people = people.filter(_matching(word, for_user))
    people = list(
        people
        .distinct()
        .select_related("organization")
        .order_by("full_name", "email")[:200]
    )
    available = set(
        people_who_see(project, visible)
        .filter(pk__in=[p.pk for p in people])
        .values_list("pk", flat=True)
    )
    members = set(
        project.memberships.filter(user__in=people).values_list("user", flat=True)
    )

    names = display_names(for_user)

    def reason(user):
        if user.pk in available:
            return ""
        if user.pk not in members:
            return _("not a member of this project")
        return _("can't see internal items")

    people.sort(key=lambda user: user.pk not in available)
    return [
        {
            "id": user.pk,
            "name": user.name_for(for_user),
            # Not again after "Someone at Example Ltd" (verification
            # round 8)
            "organization": ""
            if user.name_has_organization(for_user)
            else user.organization_name,
            "short_name": names.get(user.pk) or user.short_name_for(for_user),
            # What the mention stores (``syntax()``), never an address
            "label": mention_label(
                user, names.get(user.pk) or user.short_name_for(for_user)
            ),
            "avatar": user.avatar_data,
            # As everywhere (``shows_email()``): clients their own
            # organization's (verification round 6)
            "email": user.email if shows_email(for_user, user) else "",
            "available": user.pk in available,
            "reason": reason(user),
            # Still mentionable, the note shown once (specs/quiet-hours.md)
            "away": away_detail(user),
            "away_until": user.away_until if user.is_away else None,
            "away_note": away_notice(user, names.get(user.pk) or user.get_short_name()),
        }
        for user in people[:LIMIT]
    ]


def new_item(project, visible):
    """What ``resolve()`` reads of an item which doesn't exist yet"""
    return SimpleNamespace(project=project, is_client_visible=bool(visible))


def resolve_for_new(project, visible, text, *, author, markdown=True):
    """Resolves ``@ada@example.org`` and ``@Ada`` in the text of an item
    which doesn't exist yet, for those who will see it"""
    return resolve(new_item(project, visible), text, author=author, markdown=markdown)


def resolve(item, text, *, author, previous="", markdown=True):
    """Turns ``@ada@example.org`` (an address the author sees) and an
    unambiguous ``@Ada`` into the syntax, for people who can see the item
    and whom the author may know;
    anything else stays as it is (the API, mail replies). ``previous``:
    the text before, whose mentions stay (``safe_labels()``). A title
    without ``markdown``: plain text, no code, links or URLs to skip."""
    if "@" not in (text or ""):
        return text
    people = list(known_to(mentionable_people(item), item.project, author))
    # Only addresses the author may see: a client's ``@address`` of
    # somebody else's stays text, telling nothing (decided 2026-11-29 by
    # the user, verification round 7)
    by_email = {
        user.email.lower(): user
        for user in people
        if user.email and shows_email(author, user)
    }

    def email(match):
        user = by_email.get(match[1].lower())
        return syntax(user, author) if user else match[0]

    def name(match):
        word = match[2].lower()
        found = [
            user
            for user in people
            if word
            in {
                user.get_short_name().lower(),
                (user.full_name.split(" ")[0] if user.full_name else "").lower(),
            }
        ]
        return syntax(found[0], author) if len(found) == 1 else match[0]

    # The syntax's labels made safe for every reader (``safe_labels()``),
    # e.g. the API's ``short_name``
    text = safe_labels(text, previous, markdown=markdown)
    # Not inside the syntax, nor in code, URLs and links' texts (decided
    # 2026-12-09 by the user, verification round 22: a URL was broken, a
    # mention nested in a link's text), as the pages read the text
    skip = [(m.start(), m.end()) for m in MENTION.finditer(text)]
    if markdown:
        spans = references.spans(text)
        skip += spans["code"] + spans["link"] + spans["person"] + spans["image"]
        skip += [
            (link.index, link.last_index)
            for link in references.urls(text)
            if link.schema != "mailto:"
        ]

    def replace(match):
        if any(start <= match.start() < end for start, end in skip):
            return match[0]
        # After a backslash the syntax would be text, shown raw, after "!"
        # an image (verification round 23): as written; in a title only
        # the backslash, which escapes there too (``matches()``)
        if _escaped(text, match.start()) or (
            markdown and text[match.start() - 1 : match.start()] == "!"
        ):
            return match[0]
        return email(match) if match[1] else name(match)

    return _WRITTEN.sub(replace, text)


def clean_label(label):
    """A label as written in the syntax without backticks and backslashes
    (decided 2026-12-08 by the user, verification round 20: a backtick
    made code of the rest of the paragraph); escaped brackets stay
    escaped, as the editors' serializers write them"""
    return re.sub(r"\\([\[\]])|[`\\]", lambda m: m[0] if m[1] else "", label)


def written_label(user, label):
    """``label`` (without "@") as a mention of ``user`` stores it: the
    neutral name instead of an address (``mention_label()``), without
    brackets, backticks and backslashes"""
    safe = mention_label(user, label)
    return safe_label(safe) if safe != label else label


def safe_labels(text, previous="", *, markdown=True):
    """The syntax's labels safe for every reader (``mention_label()``): an
    address or its local part written as the label is the neutral name
    (the API, mail replies, and forms of pages, where it's typed by hand:
    verification round 8), without backticks and backslashes
    (``clean_label()``, verification round 20). Mentions already in
    ``previous`` (the text before) stay as they are: saving a text
    unchanged changes nothing (found 2026-11-29, verification round 9).
    A title without ``markdown`` (``matches()``)."""
    if "](person:" not in (text or ""):
        return text
    kept = {match[0] for match in matches(previous, markdown=markdown)}
    written = unknown(mentioned_ids(text, markdown=markdown), {})

    def label(match):
        if match[0] in kept:
            return match[0]
        clean = clean_label(match[1])
        if user := written.get(int(match[2])):
            clean = written_label(user, clean)
        if clean == match[1]:
            return match[0]
        return f"[@{clean}](person:{match[2]})"

    return sub(label, text, markdown=markdown)


def update(item, text, *, comment=None, actor, event=None, previous="", credit=None):
    """Stores who ``text`` (an item's title and text, ``titled()``, or
    ``comment``'s) mentions, from
    the operations saving texts. Only people who can see the item and
    whom the one who typed the mention may know count (clients: the
    members), and only those this save adds: mentions already in
    ``previous`` (the text before) were looked at when they were written,
    also the rejected ones, and so were those in code there
    (``all_counts()``: unless the syntax is there more often now), but
    not those only copied (``copied()``: told when typed, then told
    rows); those newly mentioned are subscribed (even
    after unsubscribing) and added to ``event.data["mentioned"]``, so
    ``notify()`` tells them. People no longer mentioned are forgotten:
    mentioning them again counts as new; what told them of the mention
    stays (decided 2026-12-17 by the user, review of the notification
    code).
    ``credit`` gives others than ``actor`` and ``event`` the mentions they
    typed: ``{mentioned person's ID: (actor, event)}`` (docs edited live by
    several people). Returns
    those newly mentioned. Nothing in a template (specs/templates.md):
    mentions there tell nobody and subscribe nobody."""
    if item.project.is_template:
        return []
    ids = mentioned_ids(text)
    credit = credit or {}
    events = [event, *(e for _by, e in credit.values())]
    mentions = Mention.objects.filter(item=item, comment=comment)
    stored = {}
    copied_ids = set()
    for user, at, was_copied in mentions.values_list("user", "created_at", "copied"):
        stored[user] = at
        if was_copied:
            copied_ids.add(user)
    removed = {user: at for user, at in stored.items() if user not in ids}
    if removed:
        mentions.filter(user__in=removed).delete()
    # In code too: one leaving it without being typed isn't new; one typed
    # next to a copy in code is (the syntax more often than before).
    # Copied mentions (``copied()``) aren't known: only that count says
    # whether one was typed (decided 2026-12-13 by the user, verification
    # round 28)
    before, now = all_counts(previous), all_counts(text)
    known = (((set(stored) - set(removed)) | mentioned_ids(previous)) - copied_ids) | {
        pk for pk, count in before.items() if now[pk] <= count
    }
    known_ids = {}

    def known_by(by, user):
        """Whether ``by`` may know ``user`` (``known_to()``), once per ``by``"""
        key = by.pk if by is not None else None
        if key not in known_ids:
            known_ids[key] = set(
                known_to(User.objects.filter(pk__in=ids), item.project, by).values_list(
                    "pk", flat=True
                )
            )
        return user.pk in known_ids[key]

    people = []
    for user in mentionable_people(item).filter(pk__in=ids):
        if user.pk in known:
            continue
        by, by_event = credit.get(user.pk, (actor, event))
        if not is_importing() and not known_by(by, user):
            continue
        people.append((user, by, by_event))
    Mention.objects.bulk_create([
        Mention(item=item, comment=comment, user=user)
        for user, _by, _e in people
        if user.pk not in copied_ids
    ])
    # A copied one typed: told from now on, as if just written
    if told_now := [user.pk for user, _by, _e in people if user.pk in copied_ids]:
        mentions.filter(user__in=told_now).update(
            copied=False, created_at=timezone.now()
        )
    newly = []
    # Event ID: (event, IDs of those it newly mentions); every event of
    # this save, also those mentioning nobody new
    told = {e.pk: (e, set()) for e in events if e is not None}
    # Being mentioned subscribes (specs/notifications.md, "Subscriptions")
    for user, by, by_event in people:
        if user == by:
            continue
        newly.append(user)
        subscribe(user, item, added_by=by)
        if by_event is not None:
            told.setdefault(by_event.pk, (by_event, set()))[1].add(user.pk)
    for told_event, told_ids in told.values():
        _follow_text(told_event, told_ids)
    return newly


def copied(item, text, *, actor):
    """Stores who a copy's ``text`` (``titled()``) mentions, as
    ``update()`` would for the one copying (``actor``): those who see the
    copy and whom ``actor`` may know. Silently: nobody subscribed or told
    (decided 2026-12-11 by the user, verification round 25: copied
    mentions aren't told), only so that search finds the copy by the
    current names its page shows (decided 2026-12-13 by the user,
    verification round 27). Those stored already (``update()`` of what
    the copy adds) stay as they are. Stored as ``copied``: they don't
    count as known, so a mention of them typed into the copy tells them
    (``update()``, decided 2026-12-13 by the user, verification round
    28). Nothing in a template."""
    if item.project.is_template:
        return
    ids = mentioned_ids(text)
    if not ids:
        return
    people = mentionable_people(item).filter(pk__in=ids)
    if not is_importing():
        people = known_to(people, item.project, actor)
    Mention.objects.bulk_create(
        [Mention(item=item, user=user, copied=True) for user in people],
        ignore_conflicts=True,
    )


def carried(source, items):
    """Items carrying ``source``'s title as theirs (check-in answers,
    their question's; ``items``: ``(item, its text)``): the mentions of
    the title stored for them silently, as ``copied()`` (decided
    2026-12-13 by the user, verification round 28: search found them by
    the labels only), those ``source`` has rows of (the title's typist
    may know them) who see the item. Copied rows of people neither the
    title nor the item's text mentions go (a renamed question): nobody
    was told of them. A few queries for any number of items."""
    if not items or source.project.is_template:
        return
    ids = set(
        Mention.objects.filter(
            item=source,
            comment=None,
            user__in=mentioned_ids(source.title, markdown=False),
        ).values_list("user", flat=True)
    )
    texts = {item.pk: text for item, text in items}
    gone = [
        pk
        for pk, item_id, user_id in Mention.objects
        .filter(item__in=texts, comment=None, copied=True)
        .exclude(user__in=ids)
        .values_list("pk", "item", "user")
        if user_id not in mentioned_ids(texts[item_id])
    ]
    if gone:
        Mention.objects.filter(pk__in=gone).delete()
    if not ids:
        return
    seeing = {}
    rows = []
    for item, _text in items:
        key = (item.project_id, item.is_client_visible)
        if key not in seeing:
            seeing[key] = list(mentionable_people(item).filter(pk__in=ids))
        rows += [Mention(item=item, user=user, copied=True) for user in seeing[key]]
    Mention.objects.bulk_create(rows, ignore_conflicts=True)


def uncarried(item, text):
    """After ``update()`` of an item carrying a title (a check-in
    answer, ``carried()``): the typed rows of people its own ``text`` no
    longer mentions but the title does go back to ``copied``, forgotten
    as ``update()`` drops those removed, so that renaming the question
    takes them (decided 2026-12-13 by the user, verification round 29:
    ``update()`` kept them, the title still mentioning them)"""
    rows = Mention.objects.filter(item=item, comment=None, copied=False).filter(
        user__in=mentioned_ids(item.title, markdown=False) - mentioned_ids(text)
    )
    rows.update(copied=True)


def _follow_text(told_event, told_ids):
    """The event's ``mentioned`` after a save of a text mentioning
    ``told_ids`` newly (``update()``): those it told stay
    mentioned, also when an edit merged into it removed them again (decided
    2026-12-17 by the user, review of the notification code)"""
    before = told_event.data.get("mentioned", [])
    mentioned = sorted(set(before) | told_ids)
    if mentioned == before:
        return
    told_event.data["mentioned"] = mentioned
    told_event.save(update_fields=["data"])
