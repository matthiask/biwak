"""A doc's title is its text's first line (specs/doc-titles.md)"""

import re

from biwak.activity.mentions import MENTION
from biwak.items.models import Item
from biwak.templatetags.biwak import markdown_parser


HEADING = re.compile(r"^\s{0,3}#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")

# The pages' parser without the rules which show mentions as names
_parser = markdown_parser()


def doc_title(text):
    """The first line of ``text`` (the first one with anything in it): a
    heading without its ``#``s, else the line as plain text; cut at a word
    boundary within ``Item.title``'s length, with "…". Empty for an empty
    text: shown as "Untitled" in the reader's language (``Item.shown_title``,
    ``mentions.title()``). A mention keeps its syntax, so each reader sees
    their own label as in other titles; the syntax that isn't a mention
    (escaped, in code) is escaped, as "Add from text" does (decided
    2026-12-10 by the user, verification round 24: the line was rendered
    with the saver's names and its tags stripped, so an escaped mention
    became one and told, and a real one was stored as the saver read
    the name)."""
    limit = Item._meta.get_field("title").max_length
    for line in str(text or "").splitlines():
        if line.strip():
            break
    else:
        return ""
    heading = HEADING.match(line)
    # The limit minus the "…" the cut adds
    return _cut(_plain(heading[1] if heading else line), limit - 1)


def _plain(line):
    """The line without its Markdown (``from_text._plain()``): images and
    attachments nothing, links their text, code its text"""
    from biwak.items.from_text import _literal, _plain as inline_plain

    parts = []
    for token in _parser.parse(line):
        if token.type == "inline":
            parts.append(inline_plain(token.children, first_line=False, images=False))
        elif token.type in {"code_block", "fence"}:
            parts.append(_literal(" ".join(token.content.split())))
    return " ".join(" ".join(parts).split())


def _cut(title, chars):
    """At most ``chars`` characters at a word boundary with "…", not
    inside a mention: before it (as ``from_text._todo()``)"""
    if len(title) <= chars:
        return title
    cut = title[:chars]
    if not title[chars].isspace():
        # In the middle of a word: back to the last space, if there is one
        cut = cut.rsplit(" ", 1)[0] if " " in cut else cut
    for match in MENTION.finditer(title):
        if match.start() < len(cut) < match.end():
            cut = title[: match.start()]
            break
    return cut.rstrip() + "…"


def with_heading(title, content=""):
    """The text of a new doc: ``# title``, an empty line, then ``content``"""
    title = " ".join(str(title).split())
    return f"# {title}\n\n{content or ''}"
