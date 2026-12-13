"""Full-text search (specs/search.md): PostgreSQL's ``simple`` configuration
(no stemming, the same for every language) with prefix matching, over the
titles of items, the text of every kind (in its detail model) and the
comments.

The texts are indexed by expression indexes (``migrations/0001_indexes.py``,
``0002_texts_without_mention_syntax.py``), so nothing has to be kept up to
date. The search finds item IDs, which then go through
``Item.objects.visible_to()`` like every other query for items: comments
are found through their item, and a client never finds what they can't
see.

Mentions are matched as the pages show them, never their syntax (decided
2026-12-11 by the user, verification round 26): the index has their labels
(``shown_vector()``), and the people's current names are found through the
mentions (``mentioning()``), only where the searcher reads that name.
"""

import html

from django.db import connection
from django.db.models import (
    BooleanField,
    CharField,
    Exists,
    F,
    Func,
    OuterRef,
    Q,
    Value,
)
from django.db.models.functions import Cast, Concat
from django.utils.safestring import mark_safe

from biwak.accounts.models import own_staff
from biwak.activity.models import Mention
from biwak.checkins.models import Answer
from biwak.items.glance import with_checklist
from biwak.items.models import (
    Comment,
    Doc,
    Item,
    Kind,
    Message,
    Status,
    Todo,
    TodoList,
    Upload,
)
from biwak.organizations.names import display_names
from biwak.projects.models import Membership


PAGE_SIZE = 50
EXCERPT_CHARS = 200
# Words past this many are ignored
MAX_TERMS = 10
MAX_QUERY_CHARS = 200

# Where each kind keeps its text; the other kinds only have a title
TEXTS = {
    Kind.LIST: (TodoList, "description"),
    Kind.TODO: (Todo, "notes"),
    Kind.MESSAGE: (Message, "content"),
    Kind.DOC: (Doc, "content"),
    Kind.FILE: (Upload, "description"),
    Kind.ANSWER: (Answer, "content"),
}

# Around the matched words in ``ts_headline``; private use characters, which
# are taken out of the texts first so that they can't fake a match
START, STOP = "", ""


# A mention's syntax (``activity.mentions.MENTION`` without its lookbehind:
# escaped ones and those in code count too, never matched by their syntax)
# in PostgreSQL's regular expressions, as the indexes have it
# (``migrations/0002_texts_without_mention_syntax.py``)
MENTION_SQL = r"\[@((?:[^][\n\\]|\\.)*)\]\(person:\d+\)"
# Before a mention which isn't escaped: the start, or something else than a
# backslash, and an even number of them (``mentions.matches()``)
UNESCAPED_SQL = r"(?:^|[^\\])(?:\\\\)*"


def vector(column):
    """A text without mentions (projects' and people's names, addresses)"""
    return Func(Value("simple"), F(column), function="to_tsvector")


def shown_vector(column):
    """The expression of the indexes of the items' texts: mentions as "@"
    and their label, without "person" and the ID"""
    shown = Func(
        F(column),
        Value(MENTION_SQL),
        Value(r"@\1"),
        Value("g"),
        function="regexp_replace",
    )
    return Func(Value("simple"), shown, function="to_tsvector")


def named(user, words):
    """``{word: IDs}`` of the people whose name as ``user`` reads it
    (``display_names()``: those they may know) has a word starting with
    each of ``words`` (``prefixes()``); one query for all"""
    names = display_names(user)
    found = {word: [] for word in words}
    if not names or not words:
        return found
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT w, id FROM unnest(%s::int[], %s::text[]) AS u(id, name),"
            " unnest(%s::text[]) AS w"
            " WHERE to_tsvector('simple', name) @@ to_tsquery('simple', w)",
            [list(names), list(names.values()), list(words)],
        )
        for word, pk in cursor.fetchall():
            found[word].append(pk)
    return found


def mentioning(user, ids, *, titles=False):
    """The mentions (``Mention``: item ID in ``item_id``) of the people
    ``ids`` (``named()``), where ``user`` reads
    that name (``mentions.plain()``): the person sees the item
    (``notify.people_who_see()``) and ``user`` may know them in its project
    (``mentions.known_to()``). That is: a member, clients only in what
    they see; own staff in all-access projects, not for clients, who know
    the members. ``titles``: only those in the items' titles."""
    return _mentions(user, ids, titles=titles).values("item_id")


def _mentions(user, ids, *, titles=False):
    """The ``Mention`` rows of ``mentioning()``"""
    member = Exists(
        Membership.objects.filter(
            project=OuterRef("item__project"), user=OuterRef("user")
        )
    )
    shown = Q(member) & (Q(user__is_client=False) | Q(item__is_client_visible=True))
    if not user.is_client:
        shown |= own_staff("user__") & Q(item__project__is_all_access=True)
    found = Mention.objects.filter(user__in=ids).filter(shown)
    if titles:
        # A mention of theirs, not escaped (an even number of backslashes
        # before it): an escaped one is text (found 2026-12-13,
        # verification round 27: it matched by the description's)
        found = (
            found
            .filter(comment=None)
            .annotate(
                syntax=Concat(
                    Value(UNESCAPED_SQL + MENTION_SQL.removesuffix(r"\d+\)")),
                    Cast("user_id", CharField()),
                    Value(r"\)"),
                    output_field=CharField(),
                )
            )
            .filter(item__title__regex=F("syntax"))
        )
    return found


class Matches(Func):
    template = "(%(expressions)s)"
    arg_joiner = " @@ "
    output_field = BooleanField()


def prefixes(terms):
    """One ``tsquery`` as text per word, each matching as the start of a
    word; empty if there are no words"""
    # Quoted lexemes, so that nothing the person types is syntax
    return [
        "'" + lexeme.replace("\\", "\\\\").replace("'", "''") + "':*"
        for lexeme in _lexemes(terms)
    ]


def tsquery(text):
    return Func(Value("simple"), Value(text), function="to_tsquery")


def _lexemes(text):
    """The words as the database indexes them (so that "1.5" or an email
    address match what is stored)"""
    with connection.cursor() as cursor:
        # In the order typed (a tsvector is sorted, its positions aren't)
        cursor.execute(
            "SELECT lexeme FROM unnest(to_tsvector('simple', %s)) "
            "ORDER BY positions[1] LIMIT %s",
            [text[:MAX_QUERY_CHARS], MAX_TERMS],
        )
        return [row[0] for row in cursor.fetchall()]


def is_archived(item):
    """In an archived project, or an archived list or in one"""
    if item.project.archived_at is not None:
        return True
    lists = [item, item.parent] if item.parent_id else [item]
    return any(i.kind == Kind.LIST and i.status == Status.ARCHIVED for i in lists)


def matching_ids(user, prefix, people):
    """A query for the IDs of the items with the word in their title, in
    their text or in one of their comments, as ``user`` reads them
    (mentions: ``mentioning()`` of ``people``, ``named()``'s for the
    word). Every part uses its index."""
    query = tsquery(prefix)
    parts = [
        Item.objects.filter(Matches(shown_vector("title"), query)).values("pk"),
        Comment.objects.filter(Matches(shown_vector("content"), query)).values(
            "item_id"
        ),
        mentioning(user, people),
    ]
    parts += [
        model.objects.filter(Matches(shown_vector(column), query)).values("pk")
        for model, column in TEXTS.values()
    ]
    return parts[0].union(*parts[1:], all=True)


def search(
    user,
    terms,
    *,
    project=None,
    kind=None,
    mine=False,
    archived=False,
):
    """The items the person can see with all the words, newest first.
    ``project`` and ``kind`` narrow it down, ``mine`` keeps what the person
    created and the to-dos assigned to them, ``archived`` brings in the archived
    projects and lists with their contents, which are left out otherwise.
    Never what's in templates (decided 2026-11-22, specs/templates.md)."""
    words = prefixes(terms)
    if not words:
        return Item.objects.none()
    items = with_checklist(Item.objects.visible_to(user)).select_related(
        "project", "creator", "answer", "parent"
    )
    # Every word anywhere in the item: the title can have one, the text
    # another, a comment a third
    people = named(user, words)
    for word in words:
        items = items.filter(pk__in=matching_ids(user, word, people[word]))
    if project is not None:
        items = items.filter(project=project)
    if kind:
        items = items.filter(kind=kind)
    if mine:
        items = items.filter(Q(creator=user) | Q(todo__assignees=user)).distinct()
    items = items.filter(project__is_template=False)
    if not archived:
        items = items.filter(project__archived_at__isnull=True).exclude(
            Q(kind=Kind.LIST, status=Status.ARCHIVED)
            | Q(parent__kind=Kind.LIST, parent__status=Status.ARCHIVED)
        )
    return items.order_by("-updated_at", "-pk")


# Excerpts ---------------------------------------------------------------------


class Hit:
    """What the person sees of a result: the title and the excerpt with the
    matched words marked (``<mark>``), escaped HTML; ``text`` is the excerpt
    without markup; ``in_comment`` if it's from a comment; ``shown_title``
    the title as plain text, its mentions as the reader reads them"""

    def __init__(
        self, title="", text="", excerpt_html="", *, in_comment=False, shown_title=""
    ):
        self.title = title
        self.text = text
        self.excerpt_html = excerpt_html
        self.in_comment = in_comment
        self.shown_title = shown_title


def clip(marked, chars=EXCERPT_CHARS):
    """The text with markers, whitespace collapsed, at most ``chars``
    characters (markers don't count), cut with an ellipsis; no marker is
    left open"""
    marked = " ".join(marked.split())
    out, count, open_ = [], 0, False
    for character in marked:
        if character == START:
            open_ = True
        elif character == STOP:
            open_ = False
        else:
            if count == chars:
                out.append(STOP * open_ + "…")
                return "".join(out)
            count += 1
        out.append(character)
    return "".join(out)


def to_html(marked):
    """Escaped HTML, the matches in ``<mark>``: the only markup there is"""
    return mark_safe(
        html.escape(marked).replace(START, "<mark>").replace(STOP, "</mark>")
    )


def to_text(marked):
    return marked.replace(START, "").replace(STOP, "")


def headlines(texts, text):
    """``ts_headline`` of every text with the query, in one query. Characters
    in the texts that are markers are taken out first."""
    clean = [text.replace(START, "").replace(STOP, "") for text in texts]
    options = f"StartSel={START}, StopSel={STOP}, MaxWords=35, MinWords=15"
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT ts_headline('simple', t, to_tsquery('simple', %s), %s)"
            " FROM unnest(%s::text[]) WITH ORDINALITY AS u(t, n) ORDER BY n",
            [text, options, clean],
        )
        return [row[0] for row in cursor.fetchall()]


def as_text(text, item=None):
    """Markdown as plain text, the whole of it, mentions as the reader
    reads them in ``item``"""
    from biwak.templatetags.biwak import excerpt

    return excerpt(text, chars=len(text or "") + 1, item=item) if text else ""


def hits(items, terms):
    """``{item ID: Hit}`` for the items of a page of results: the title and
    an excerpt of the text, or of the first comment if only a comment has
    the words as the reader (``reader()``, the searcher) reads it (none if
    only the title has them). Two queries per kind at most, the items are
    the person's, so nothing else is checked here."""
    from biwak.activity.mentions import reader, title as mentions_title

    words = prefixes(terms)
    items = list(items)
    if not words or not items:
        return {}
    user = reader()
    # Each text marks the words it has
    text = " | ".join(words)
    query = tsquery(text)
    texts = {}
    for kind, (model, column) in TEXTS.items():
        ids = [item.pk for item in items if item.kind == kind]
        if ids:
            texts |= dict(model.objects.filter(pk__in=ids).values_list("pk", column))
    ids = [item.pk for item in items]
    # As the reader reads them, as ``matching_ids()`` found them: mentions
    # by their labels or the current names (found 2026-12-13, verification
    # round 27: picked by the syntax)
    matching = Q(Matches(shown_vector("content"), query))
    if user is not None:
        people = {pk for found in named(user, words).values() for pk in found}
        if people:
            matching |= Q(
                pk__in=_mentions(user, people)
                .filter(item__in=ids, comment__isnull=False)
                .values("comment_id")
            )
    comments = {}
    for item_id, content in (
        Comment.objects
        .filter(item__in=ids)
        .filter(matching)
        .order_by("-created_at", "-pk")
        .values_list("item_id", "content")
    ):
        # The first match in time
        comments[item_id] = content
    # Titles first, then the texts, then the comments: one query
    sources = [mentions_title(item.title, item) for item in items]
    # Texts as plain text, like the excerpts elsewhere (specs/glance.md):
    # no Markdown, mentions as the reader reads them, as they're matched (a
    # query or two per text with a mention; decided 2026-12-11 by the user,
    # verification round 26)
    sources += [as_text(texts.get(item.pk, ""), item) for item in items]
    sources += [as_text(comments.get(item.pk, ""), item) for item in items]
    marked = headlines(sources, text)
    count = len(items)
    result = {}
    for index, item in enumerate(items):
        title, text, comment = (marked[index + count * n] for n in range(3))
        if START in text:
            excerpt, in_comment = text, False
        elif START in comment:
            excerpt, in_comment = comment, True
        else:
            excerpt, in_comment = "", False
        excerpt = clip(excerpt)
        result[item.pk] = Hit(
            # Only if it wasn't cut
            title=to_html(title)
            if START in title and to_text(title) == " ".join(sources[index].split())
            else "",
            text=to_text(excerpt),
            excerpt_html=to_html(excerpt),
            in_comment=in_comment,
            shown_title=sources[index],
        )
    return result
