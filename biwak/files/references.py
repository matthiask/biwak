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

from markdown_it import MarkdownIt

from biwak.files.models import REFERENCE


# The block structure the pages render (``templatetags.biwak._markdown``)
_parser = MarkdownIt("commonmark", {"html": False}).enable(["strikethrough", "table"])
# Where markdown-it starts a new line (its ``normalize`` rule)
_NEWLINE = re.compile(r"\r\n?|\n")
_MARKER = "attachment:"


def _line_starts(text):
    return [0, *(m.end() for m in _NEWLINE.finditer(text))]


def _spans(text, start, end):
    """The code spans between ``start`` and ``end`` (one block's inline
    text): a run of backticks up to the next run of as many (CommonMark),
    outside of them backslashes escaping the next character"""
    found = []
    i = start
    while i < end:
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if char != "`":
            i += 1
            continue
        opening = i
        while i < end and text[i] == "`":
            i += 1
        length = i - opening
        j = i
        while j < end:
            if text[j] != "`":
                j += 1
                continue
            run = j
            while j < end and text[j] == "`":
                j += 1
            if j - run == length:
                found.append((opening, j))
                i = j
                break
        # Without a closing run the backticks are text
    return found


@functools.lru_cache(maxsize=64)
def _code(text):
    """The sorted ``(start, end)`` character ranges of code in ``text``"""
    starts = _line_starts(text)

    def offset(line):
        return starts[line] if line < len(starts) else len(text)

    ranges = []
    seen = set()
    for token in _parser.parse(text):
        if token.map is None:
            continue
        if token.type in {"fence", "code_block"}:
            ranges.append((offset(token.map[0]), offset(token.map[1])))
        elif (
            token.type == "inline"
            and any(child.type == "code_inline" for child in token.children or ())
            and tuple(token.map) not in seen
        ):
            # A table's cells share their row's lines: read once
            seen.add(tuple(token.map))
            ranges += _spans(text, offset(token.map[0]), offset(token.map[1]))
    return sorted(ranges)


def _in(ranges, position):
    index = bisect.bisect_right(ranges, (position, float("inf"))) - 1
    return index >= 0 and ranges[index][0] <= position < ranges[index][1]


def matches(text, pattern=REFERENCE):
    """The matches of ``pattern`` (references by default) outside code"""
    text = text or ""
    if _MARKER not in text:
        return []
    found = list(pattern.finditer(text))
    if not found:
        return []
    ranges = _code(text)
    return [m for m in found if not _in(ranges, m.start())]


def keys(text):
    """The keys ``text`` references, in order (repeated as often)"""
    return [m[1] for m in matches(text)]


def sub(pattern, function, text):
    """``pattern.sub(function, text)`` outside code"""
    text = text or ""
    if _MARKER not in text:
        return text
    ranges = _code(text)
    return pattern.sub(lambda m: m[0] if _in(ranges, m.start()) else function(m), text)


def replace(text, key, new_key):
    """``text`` referencing ``new_key`` where it referenced ``key``"""
    return sub(
        REFERENCE,
        lambda m: f"attachment:{new_key}" if m[1] == key else m[0],
        text,
    )
