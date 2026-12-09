"""Which ``attachment:KEY`` in a Markdown text are references (specs/files.md)

Not those in code spans and code blocks: they show as written, so they're
neither shared, rewritten, linked nor counted as used, as the Markdown
renders them (decided 2026-12-04 by the user, verification round 16:
shared and rewritten while the page showed them as code). Everything
reading references in texts goes through ``keys()``, ``replace()`` and
``sub()``; ``models.REFERENCE`` alone matches code too.
"""

import bisect
import functools
import re

from markdown_it.rules_inline.autolink import autolink
from markdown_it.rules_inline.backticks import backtick
from markdown_it.rules_inline.image import image
from markdown_it.rules_inline.link import link
from markdown_it.rules_inline.linkify import SCHEME_RE, linkify

from biwak.files.models import KEY_CHARS, KEY_LENGTH, REFERENCE


# Where markdown-it starts a new line (its ``normalize`` rule)
_NEWLINE = re.compile(r"\r\n?|\n")
_MARKER = "attachment:"
# Where ``_recording()`` puts the code spans (and links, images) it finds,
# per list of tokens, and ``_inline()`` per inline token
_SPANS = "biwak_code_spans"
_PERSON = re.compile(r"person:\d+")
_RULES = {
    "backticks": backtick,
    "link": link,
    "image": image,
    "autolink": autolink,
    "linkify": linkify,
}


def _recording(name, rule):
    """markdown-it's inline rule ``rule`` (``name``), noting where the code
    spans (and links, images) it makes are in the inline text
    (``state.src``): inline tokens carry no positions"""

    def record(state, silent):
        start = state.pos
        if name == "linkify" and (scheme := SCHEME_RE.search(state.pending)):
            # The scheme was text before the rule took it
            start -= len(scheme[1])
        count = len(state.tokens)
        found = rule(state, silent)
        kind = found and not silent and _kind(name, state.tokens[count:])
        if kind:
            spans = state.env[_SPANS].setdefault(id(state.tokens), [])
            spans.append((start, state.pos, kind))
        return found

    return record


def _kind(name, tokens):
    """What the tokens an inline rule made are: ``code``, ``link`` (also an
    autolink or a linkified URL), ``person`` (a link to ``person:``, a
    mention), ``image``, or ``None``"""
    if not tokens:
        return None
    if name == "backticks":
        return "code" if tokens[-1].type == "code_inline" else None
    if name == "image":
        return "image" if any(t.type == "image" for t in tokens) else None
    link = next((t for t in tokens if t.type == "link_open"), None)
    if link is None:
        return None
    if name == "link" and _PERSON.fullmatch(link.attrGet("href") or ""):
        return "person"
    return "link"


def _inline(state):
    """markdown-it's core ``inline`` rule, keeping the code spans each
    inline token's parse found in its ``meta`` (later rules replace its
    children; an image's description is parsed apart, not counted)"""
    state.env[_SPANS] = {}
    for token in state.tokens:
        if token.type == "inline":
            token.children = []
            state.md.inline.parse(token.content, state.md, state.env, token.children)
            spans = state.env[_SPANS].pop(id(token.children), [])
            # Task lists' rule changes the text after this parse
            token.meta[_SPANS] = (token.content, spans)
            state.env[_SPANS].clear()


@functools.cache
def _parser():
    """The pages' parser (``templatetags.biwak.markdown_parser()``, linkify
    included), noting where code spans, links and images are"""
    from biwak.templatetags.biwak import markdown_parser

    parser = markdown_parser()
    for name, rule in _RULES.items():
        parser.inline.ruler.at(name, _recording(name, rule))
    parser.core.ruler.at("inline", _inline)
    return parser


def _line_starts(text):
    return [0, *(m.end() for m in _NEWLINE.finditer(text))]


def _pattern(line):
    r"""``line`` of an inline token's text as found in its source line: a
    table cell's ``|`` was ``\|`` there"""
    return "".join(r"\\?\|" if char == "|" else re.escape(char) for char in line)


def _align(line, source, start, *, cell):
    """The positions in ``source`` (a line of the text) of the characters of
    ``line`` (the same line of an inline token's text) and of its end, or
    ``None`` where it isn't found. markdown-it strips the block's markers
    and indentation in front (filling a tab partly used with spaces) and
    a paragraph's spaces at its end; a table's cells are in a row, from
    ``start`` on."""
    stripped = line.lstrip(" \t")
    dropped = len(line) - len(stripped)
    pattern = _pattern(stripped)
    match = None
    if not cell:
        match = re.compile(f"{pattern}(?=[ \t]*$)").search(source, start)
    match = match or re.compile(pattern).search(source, start)
    if match is None:
        return None
    positions = [match.start()] * dropped
    position = match.start()
    for char in stripped:
        if char == "|" and source[position] == "\\":
            position += 1
        positions.append(position)
        position += 1
    positions.append(position)
    return positions


def _inline_code(text, starts, first, content, spans, *, cell, cursors):
    """The ``(start, end)`` ranges in ``text`` of the code spans at
    ``spans`` in ``content``, an inline token's text from line ``first``
    on; ``cursors``: per line, where a table's next cell is looked for"""
    lines = content.split("\n")
    aligned = []
    for number, line in enumerate(lines):
        row = first + number
        if row >= len(starts):
            aligned.append(None)
            continue
        end = starts[row + 1] if row + 1 < len(starts) else len(text)
        source = _NEWLINE.sub("", text[starts[row] : end]).replace("\0", "\ufffd")
        positions = _align(line, source, cursors.get(row, 0), cell=cell)
        if positions is not None:
            cursors[row] = positions[-1]
            positions = [starts[row] + p for p in positions]
        aligned.append(positions)

    def where(offset):
        """The line and column of ``offset`` in the token's text"""
        for number, line in enumerate(lines):
            if offset <= len(line):
                return number, offset
            offset -= len(line) + 1
        return None, None

    ranges = []
    for start, end, *kind in spans:
        line, column = where(start)
        last, last_column = where(end - 1)
        if line is None or last is None or not aligned[line] or not aligned[last]:
            # Not found where markdown-it read it: counts (keeps files)
            continue
        ranges.append((
            aligned[line][column],
            aligned[last][last_column] + 1,
            *kind,
        ))
    return ranges


def _code(text):
    """The sorted ``(start, end)`` character ranges of code in ``text``, as
    the pages find it: one parse with their parser (found 2026-12-04,
    verification round 17: a scanner of its own read backticks in a
    link's title or a linkified URL as code, a file shown was deleted)"""
    return spans(text)["code"]


@functools.lru_cache(maxsize=64)
def spans(text):
    """``{kind: sorted (start, end) character ranges}`` in ``text`` as the
    pages' parser reads it: ``code`` (spans and blocks), ``link`` (links
    with their text, autolinks and linkified URLs), ``person`` (mentions'
    links), ``image`` (with its description). Where a span can't be placed
    in the text it's left out."""
    starts = _line_starts(text)

    def offset(line):
        return starts[line] if line < len(starts) else len(text)

    tokens = _parser().parse(text)
    found = {"code": [], "link": [], "person": [], "image": []}
    cell = False
    cursors = {}
    for token in tokens:
        if token.type in {"fence", "code_block"} and token.map is not None:
            found["code"].append((offset(token.map[0]), offset(token.map[1])))
        elif token.type in {"table_open", "table_close"}:
            cursors = {}
        elif token.type in {"td_open", "th_open"}:
            cell = True
        elif token.type in {"td_close", "th_close"}:
            cell = False
        elif token.type == "inline" and token.map is not None:
            content, recorded = token.meta[_SPANS]
            # A table's cells are found one after the other
            if recorded or cell:
                for start, end, kind in _inline_code(
                    text,
                    starts,
                    token.map[0],
                    content,
                    recorded,
                    cell=cell,
                    cursors=cursors,
                ):
                    found[kind].append((start, end))
    return {kind: sorted(ranges) for kind, ranges in found.items()}


def inside(ranges, position):
    """Whether ``position`` is in one of the sorted ``ranges``"""
    index = bisect.bisect_right(ranges, (position, float("inf"))) - 1
    return index >= 0 and ranges[index][0] <= position < ranges[index][1]


def urls(text):
    """linkify-it's matches in ``text``: the URLs (and addresses) the pages'
    parser links outside code and links, with ``index``, ``last_index``
    and ``schema``"""
    return _parser().linkify.match(text or "") or []


# Migration 0033's name for it
_in = inside


def matches(text, pattern=REFERENCE):
    """The matches of ``pattern`` (references by default) outside code"""
    text = text or ""
    if _MARKER not in text:
        return []
    found = list(pattern.finditer(text))
    if not found:
        return []
    ranges = _code(text)
    return [m for m in found if not inside(ranges, m.start())]


def keys(text):
    """The keys ``text`` references, in order (repeated as often)"""
    return [m[1] for m in matches(text)]


def all_keys(text):
    """The keys ``text`` mentions, in code too: what was in a text before
    a save, so a reference leaving code by an edit that doesn't type it
    (closing a fence, deleting a backtick) isn't new in it (decided
    2026-12-04 by the user, verification round 17: credited to the
    editor, it was shared)"""
    return [m[1] for m in REFERENCE.finditer(text or "")]


def sub(pattern, function, text):
    """``pattern.sub(function, text)`` outside code: a match starting or
    ending in code is left as written (a labelled reference whose key is
    in code, verification round 18's risks)"""
    text = text or ""
    if _MARKER not in text:
        return text
    ranges = _code(text)

    def outside(m):
        if inside(ranges, m.start()) or inside(ranges, m.end() - 1):
            return m[0]
        return function(m)

    return pattern.sub(outside, text)


def replace(text, key, new_key):
    """``text`` referencing ``new_key`` where it referenced ``key``"""
    return sub(
        REFERENCE,
        lambda m: f"attachment:{new_key}" if m[1] == key else m[0],
        text,
    )


def closed(text):
    """``text`` with a fence it leaves open closed, so what follows it
    after a blank line isn't code: the files the system adds below a text
    (forwarded mails, replies by mail) show as files (decided 2026-12-04
    by the user, verification round 17). Only a fence keeps what follows a
    blank line in code (an indented block or one in a list or a quote ends
    at the next line without indentation)."""
    text = text or ""
    if _after(text):
        return text
    fences = [t for t in _parser().parse(text) if t.type == "fence"]
    if fences:
        candidate = f"{text}\n{fences[-1].markup}"
        if _after(candidate):
            return candidate
    return text


def _after(text):
    """Whether a reference after ``text`` and a blank line is outside code"""
    return bool(keys(f"{text}\n\n{_PROBE}"))


_PROBE = f"attachment:{KEY_CHARS[0] * KEY_LENGTH}"
