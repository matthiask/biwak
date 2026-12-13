"""The jumps of the command palette (specs/keyboard.md): projects, lists,
messages, docs, files, folders, check-in questions and people whose title or
name has every word, as the start of a word (the search's ``simple``
configuration and its word reading, ``biwak.search.queries``).

Everything goes through the same checks as everything else:
``Project.objects.accessible_to()``, ``Item.objects.visible_to()`` and, for
people, ``people_visible_to()`` (the members rule: clients only learn about
the members of their projects). Titles are shown as the pages show them
(``Item.shown_title``): mentions with the current name for those who may
know the person, else the label (found 2026-12-11, verification round 26);
a query or two per hit with a mention. ``visible_to_clients`` is the
clients' badge, which clients never see (decided 2026-12-13 by the user,
specs/access.md, "Making it obvious")."""

from django.db.models import BooleanField, Case, Q, When
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils.translation import gettext as _

from biwak.activity.feed import people_visible_to
from biwak.bookmarks.models import Bookmark
from biwak.formats import format_date
from biwak.items import due
from biwak.items.models import Item, Kind, Status
from biwak.organizations.names import neutral_words
from biwak.projects.models import Project
from biwak.search.queries import (
    Matches,
    mentioning,
    named,
    prefixes,
    shown_vector,
    tsquery,
    vector,
)


LIMIT = 20

# The order of the groups
KINDS = [
    "project",
    Kind.LIST,
    Kind.MESSAGE,
    Kind.DOC,
    Kind.FILE,
    Kind.FOLDER,
    Kind.QUESTION,
    "person",
]
ORDER = {kind: index for index, kind in enumerate(KINDS)}
ITEM_KINDS = [kind for kind in KINDS if kind not in {"project", "person"}]


def has_words(queryset, column, words):
    """Every word is the start of a word of the column"""
    for word in words:
        queryset = queryset.filter(Matches(vector(column), tsquery(word)))
    return queryset


def jumps(user, terms):
    """At most ``LIMIT`` results as dicts, grouped by kind, those in
    archived projects last"""
    words = prefixes(terms)
    if not words:
        return []
    results = []
    # Never templates, nor what's in them (decided 2026-11-22,
    # specs/templates.md): they're used from the templates page
    projects = has_words(
        Project.objects.accessible_to(user).filter(is_template=False), "name", words
    )
    projects = projects.order_by("archived_at", "name")
    for project in projects[:LIMIT]:
        results.append({
            "kind": "project",
            "label": _("Project"),
            "title": project.name,
            "url": project.get_absolute_url(),
            "context": "",
            **color_of(project),
            "archived": project.archived_at is not None,
            "visible_to_clients": False,
        })
    items = Item.objects.visible_to(user).filter(
        kind__in=ITEM_KINDS, project__is_template=False
    )
    # Titles as the person reads them: mentions by their label, or by the
    # current name where they read it, never by their syntax (decided
    # 2026-12-11 by the user, verification round 26)
    people = named(user, words)
    for word in words:
        items = items.filter(
            Matches(shown_vector("title"), tsquery(word))
            | Q(pk__in=mentioning(user, people[word], titles=True))
        )
    items = items.select_related("project")
    # Archived projects and lists (and what is in them) last, so they don't
    # crowd out the rest
    items = items.select_related("parent").annotate(
        out_of_the_way=Case(
            When(project__archived_at__isnull=False, then=True),
            When(
                Q(kind=Kind.LIST, status=Status.ARCHIVED)
                | Q(parent__kind=Kind.LIST, parent__status=Status.ARCHIVED),
                then=True,
            ),
            default=False,
            output_field=BooleanField(),
        )
    )
    for item in items.order_by("out_of_the_way", Lower("title"))[:LIMIT]:
        results.append({
            "kind": item.kind,
            "label": item.get_kind_display(),
            "title": item.shown_title,
            "url": item.get_absolute_url(),
            "context": item.project.name,
            **color_of(item.project),
            "archived": item.out_of_the_way,
            "visible_to_clients": item.is_client_visible and not user.is_client,
        })
    people = people_visible_to(user).filter(is_active=True)
    for word in words:
        people = people.filter(_person_matches(word, user))
    for person in people.order_by("full_name", "email")[:LIMIT]:
        results.append({
            "kind": "person",
            "label": _("Person"),
            "title": person.display_name,
            "url": person_url(person),
            "context": "",
            "archived": False,
            "visible_to_clients": False,
        })
    results.sort(key=lambda r: (r["archived"], ORDER[r["kind"]], r["title"].lower()))
    return results[:LIMIT]


def _person_matches(word, user):
    """``Q()`` for people with a word starting with ``word`` (a ``tsquery``
    of ``prefixes()``) in their name; people without a name as the ``@``
    list finds them (decided 2026-11-29 by the user, verification round 8):
    by their address for those who see it (``shows_email()``), else by
    what they read, "Someone at <organization>". Named people aren't found
    by their address."""
    q = Matches(vector("full_name"), tsquery(word)) | Matches(
        vector("short_name"), tsquery(word)
    )
    nameless = Q(full_name="")
    seen = Q()
    if user.is_client:
        seen = Q(pk=user.pk)
        if user.organization_id is not None:
            seen |= Q(organization=user.organization_id)
    q |= nameless & seen & Matches(vector("email"), tsquery(word))
    if not user.is_client:
        return q
    # The word as typed, from ``'someone':*``
    typed = word[1:-3].replace("''", "'").replace("\\\\", "\\")
    if any(neutral.startswith(typed) for neutral in neutral_words()):
        return q | (nameless & ~seen)
    return q | (nameless & ~seen & Matches(vector("organization__name"), tsquery(word)))


def color_of(project):
    """The project's color for the dot before its name, with its label"""
    return {"color": project.color, "color_name": project.color_label}


def due_label(item):
    """ "Overdue · 19. Nov" or "Today" for an open to-do that's due, else
    nothing; the state is ``"overdue"`` or ``"today"`` (the badge's tone)"""
    todo = getattr(item, "todo", None) if item.kind == Kind.TODO else None
    state = due.badge_state(todo) if todo else ""
    if state == due.OVERDUE:
        day = format_date(todo.due_on, "MONTH_DAY_FORMAT")
        return {"state": state, "label": _("Overdue · %(day)s") % {"day": day}}
    if state == due.TODAY:
        return {"state": state, "label": _("Today")}
    return None


def person_url(person):
    return reverse("person", args=[person.pk])


def bookmarks(user):
    """The person's bookmarks, newest first, of what they may still open
    (``Bookmark.objects.visible_to()``, like the bookmarks page), at most
    ``LIMIT``"""
    found = Bookmark.objects.visible_to(user).select_related(
        "item", "item__project", "item__answer", "item__todo", "project"
    )
    results = []
    for bookmark in found[:LIMIT]:
        if bookmark.item_id:
            item = bookmark.item
            results.append({
                "kind": item.kind,
                "label": item.get_kind_display(),
                "title": item.shown_title,
                "url": item.get_absolute_url(),
                "context": item.project.name,
                **color_of(item.project),
                "archived": item.project.archived_at is not None,
                "visible_to_clients": item.is_client_visible and not user.is_client,
                "due": due_label(item),
            })
        else:
            project = bookmark.project
            results.append({
                "kind": "project",
                "label": _("Project"),
                "title": project.name,
                "url": project.get_absolute_url(),
                "context": "",
                **color_of(project),
                "archived": project.archived_at is not None,
                "visible_to_clients": False,
            })
    return results
