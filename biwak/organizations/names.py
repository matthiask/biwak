"""How a person's short name is shown to a viewer (specs/people.md, "Names"):
"Moritz", but "Moritz F." when somebody else the viewer may know
has the same short name, and the full name when that is still the same.
The rule lives here, nowhere else; everything that prints a short name
(templates, mentions, the ``@`` list, mails) asks ``display_name()``."""

import functools
import re
from collections import defaultdict

from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext


def short_label(person, same):
    """The name of ``person`` among ``same``, the people with their short
    name: the first letter of the last name appended, else the full name"""

    def initial(user):
        words = user.full_name.split()
        return words[-1][0].casefold() if len(words) > 1 else None

    mine = initial(person)
    if mine is not None and sum(initial(user) == mine for user in same) == 1:
        return f"{person.get_short_name()} {person.full_name.split()[-1][0]}."
    return str(person)


def display_names(viewer):
    """``{person's ID: name}`` for everybody the viewer may know
    (``known_people()``), computed once per viewer object (a request's user,
    the recipient of a mail); one query. People the viewer may not know and
    nobody (``None``) get no entry: ``display_name()`` falls back."""
    if viewer is None or not viewer.is_authenticated:
        return {}
    names = getattr(viewer, "_display_names", None)
    if names is None:
        from biwak.organizations.people import known_people

        people = list(
            known_people(viewer)
            # The organization for people without a name ("Someone at …",
            # ``shows_email()``; verification round 8)
            .select_related(None)
            .select_related("organization")
            .only(
                "full_name",
                "short_name",
                "email",
                # ``short_name_for()`` asks it (specs/integrations.md)
                "is_integration",
                "organization_id",
                "organization__name",
            )
            .order_by()
        )
        by_name = defaultdict(list)
        for person in people:
            by_name[person.short_name_for(viewer).casefold()].append(person)
        names = {}
        for same in by_name.values():
            for person in same:
                names[person.pk] = (
                    person.short_name_for(viewer)
                    if len(same) == 1
                    else short_label(person, same)
                )
        viewer._display_names = names
    return names


def display_name(person, viewer):
    return display_names(viewer).get(person.pk) or person.get_short_name()


def mention_label(person, name):
    """What a mention of ``person`` stores as its label, ``name`` as the
    one typing sees it: the neutral name ("Someone at Example Ltd") instead
    of the address or its local part, which only some readers may see
    (``shows_email()``); the label is shown where the reader may not know
    the person (decided 2026-11-29, verification round 7). Also for labels
    stored before, by ``mentions`` when showing them. Only the whole
    address, or the local part of a person without a name, is an address:
    a label that was the person's name when it was written ("Hans" of
    hans@example.org, renamed "Johannes" since) stays (found 2026-11-29,
    verification round 9)."""
    if not person.email:
        return name
    addresses = {person.email.casefold()}
    if not person.full_name and not person.short_name:
        addresses.add(person.email.split("@")[0].casefold())
    if name.casefold() in addresses:
        return person.someone()
    return name


def neutral_words():
    """The words of "Someone at <organization>" and "Someone" as the reader
    reads them (the active language), casefolded: who types them finds
    people without a name whose address they may not see (the ``@`` list,
    the palette)"""
    return {
        *(gettext("Someone at %(organization)s") % {"organization": ""})
        .casefold()
        .split(),
        *gettext("Someone").casefold().split(),
    }


def safe_label(label):
    """Without brackets, which would end the syntax's ``[@…]`` early: an
    organization's name "Example [Zurich]" (found 2026-11-29, verification
    round 8); without backticks, which made code of the text up to the
    next one, and backslashes, which escape what follows them (decided
    2026-12-07 by the user, verification round 19: a short name with a
    backtick hid the paragraph's files, never linked and deleted).
    ``frontend/mentions.js`` and the editor's serializer strip them the
    same way."""
    return re.sub(r"[\[\]`\\]", "", label)


@functools.cache
def _neutral_names():
    """``(before, after)`` around the organization of "Someone at
    %(organization)s" and the plain "Someone", in every language"""
    around, plain = set(), set()
    for language, _name in settings.LANGUAGES:
        with translation.override(language):
            before, _sep, after = gettext("Someone at %(organization)s").partition(
                "%(organization)s"
            )
            around.add((before, after))
            plain.add(gettext("Someone"))
    return around, plain


def neutral_organization(label):
    """The organization a stored neutral label names ("Someone at Old Ltd",
    "Jemand von Old Ltd", in the typist's language): "" for "Someone", None
    for any other label"""
    around, plain = _neutral_names()
    if label in plain:
        return ""
    for before, after in around:
        if (
            len(label) > len(before) + len(after)
            and label.startswith(before)
            and label.endswith(after)
        ):
            return label[len(before) : len(label) - len(after)]
    return None


def shown_label(person, label, *, knows, viewer):
    """A mention's label as shown where the reader doesn't read the person's
    current name (they can't see the item, the reader may not know them,
    public pages): as written, but a neutral label or an address is the
    reader's current name for the person when they may know them, in the
    reader's language (decided 2026-11-29 by the user, verification round
    8: "Someone at Old Ltd" went stale after renames and moves). Readers
    who may not know them read the neutral name with the organization as
    written, in their language: never anything the text doesn't say, so
    guessing IDs tells nothing (specs/access.md)."""
    organization = neutral_organization(label)
    if organization is None and mention_label(person, label) == label:
        return label
    if knows:
        return display_name(person, viewer)
    if organization is None:
        # An address stored before verification round 7
        return person.someone()
    if not organization:
        return gettext("Someone")
    return gettext("Someone at %(organization)s") % {"organization": organization}
