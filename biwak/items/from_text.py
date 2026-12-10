"""Adding to-dos from text (specs/todos-from-text.md)

One parser for the modal, the API and the CLI: headings become groups,
list items to-dos (the first line the title, what's indented under it the
notes, nested items as a checklist), ticked items completed to-dos. A text
without any list items makes a to-do of every line that isn't a heading.

``parse()`` reads the text alone; ``plan()`` matches its headings with the
groups of a list and says what's in the way (``Plan.problem``).
``operations.add_from_text()`` adds what ``plan()`` planned.
"""

import dataclasses
import re

from django.utils.translation import gettext, ngettext
from markdown_it import MarkdownIt

from biwak.activity.mentions import MENTION, unknown, written_label
from biwak.files.models import REFERENCE, markdown_name
from biwak.organizations.names import safe_label
from biwak.richtext import checklists
from biwak.richtext.text import line_breaks


# Decided 2026-11-22
MAX_TODOS = 500
MAX_BYTES = 200 * 1024
# The fields' lengths (``Item.title``, ``Group.title``)
TITLE_LENGTH = 500
GROUP_LENGTH = 200

# Plain CommonMark, no HTML: the text is source, nothing is rendered
_parser = MarkdownIt("commonmark", {"html": False})
_parser.enable("strikethrough")

# A list item's line up to its text: indentation, the marker, the box
_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])(?:[ \t]+|$)(?:\[([ xX])\](?:[ \t]+|$))?")
_BOX = re.compile(r"^\[([ xX])\](?:[ \t]+|$)")
# A mention's link (``mentions.MENTION``)
PERSON = re.compile(r"person:(\d+)")
# What isn't an item or a heading and isn't left out either
_IGNORED = {"hr"}


@dataclasses.dataclass
class Todo:
    title: str
    notes: str = ""
    completed: bool = False
    # The to-do's ID once added
    id: int | None = None

    def __post_init__(self):
        # The notes' checklist, as the to-do will store it (``Checklist``)
        self.done, self.total = checklists.count(self.notes)


@dataclasses.dataclass
class Section:
    """The to-dos under a heading (``title``), or before the first one
    (``None``); with ``plan()`` the group they go to (``None``: a new one,
    or ungrouped)"""

    title: str | None
    todos: list = dataclasses.field(default_factory=list)
    group: object = None
    # Its group was created by adding the text
    created: bool = False

    @property
    def is_new(self):
        return self.created or (self.title is not None and self.group is None)


@dataclasses.dataclass
class Parsed:
    sections: list
    # Top-level paragraphs (and code, quotes, tables) of a text with list
    # items: not to-dos
    left_out: int = 0
    # Headings with files, which a group's title can't keep: refused
    # (``plan()``)
    file_headings: list = dataclasses.field(default_factory=list)

    @property
    def todos(self):
        return [todo for section in self.sections for todo in section.todos]

    @property
    def count(self):
        return sum(len(section.todos) for section in self.sections)


def _plain(children, *, first_line=True, mentions=True, people=None, images=True):
    """The text of inline tokens without Markdown: the first line only, or
    every line joined. Mentions stay (``[@Ada](person:12)``): a to-do's
    title may have them, and they tell (decided 2026-12-07 by the user);
    their labels without brackets, backticks and backslashes
    (``names.safe_label()``). Without ``mentions`` (a group's title, which
    isn't Markdown) a mention is its label ("@Ada"; decided 2026-12-08 by
    the user, verification round 20). An address (or its local part)
    written as the label of one of ``people`` (``{ID: person}``) is the
    neutral name, as saving makes it (``mentions.written_label()``), in
    titles and group titles alike: before a long title is cut, which it
    makes longer (found 2026-12-08, verification round 21). What wasn't a
    mention (escaped, in code) stays text, escaped (``_literal()``).
    Without ``images`` their descriptions are left out (a doc's title,
    ``files.titles.doc_title()``)."""
    # Runs of text, and mentions between them
    runs = [[]]
    mention = None
    for token in children or ():
        if token.type in {"softbreak", "hardbreak"}:
            if first_line:
                break
            runs[-1].append(" ")
        elif token.type == "link_open" and (
            person := PERSON.fullmatch(token.attrGet("href") or "")
        ):
            mention = (len(runs[-1]), token.attrGet("href"), int(person[1]))
        elif token.type == "link_close" and mention is not None:
            start, href, pk = mention
            label = safe_label("".join(runs[-1][start:]))
            del runs[-1][start:]
            if label.startswith("@") and (user := (people or {}).get(pk)):
                label = "@" + written_label(user, label[1:])
            if mentions:
                runs += [f"[{label}]({href})", []]
            else:
                runs[-1].append(label)
            mention = None
        elif token.type in {"text", "code_inline"} or (
            token.type == "image" and images
        ):
            runs[-1].append(token.content)
    parts = []
    for index, run in enumerate(runs):
        if isinstance(run, str):
            parts.append(run)
            continue
        text = _literal("".join(run))
        if index + 1 < len(runs) and _odd_backslashes(text):
            # Not escaping the mention after it
            text += "\\"
        parts.append(text)
    return " ".join("".join(parts).split())


# The syntax, wherever it starts (``mentions.MENTION`` without its check)
_SYNTAX = re.compile(r"\[@(?:[^\[\]\n\\]|\\.)*\]\(person:\d+\)")


def _odd_backslashes(text, end=None):
    """Whether an odd number of backslashes ends ``text[:end]``"""
    end = len(text) if end is None else end
    start = end
    while start and text[start - 1] == "\\":
        start -= 1
    return (end - start) % 2 == 1


def _literal(text):
    """``text`` (what the Markdown showed as text: titles aren't Markdown)
    with the mention syntax in it escaped, so it stays text in the title as
    it was in the text (decided 2026-12-09 by the user, verification round
    22: an escaped mention or one in code became a mention and told)"""
    parts, end = [], 0
    for match in _SYNTAX.finditer(text):
        if not _odd_backslashes(text, match.start()):
            parts += [text[end : match.start()], "\\"]
            end = match.start()
    return "".join([*parts, text[end:]])


def _files(children, *, first_line=True):
    """The references to files (``attachment:KEY``) among inline tokens,
    as Markdown: a title has only their names (``_plain()``), so they go
    into the notes (decided 2026-12-08 by the user, verification round 20:
    they were lost, the files deleted the next day)"""
    found = []
    link = None
    for token in children or ():
        if token.type in {"softbreak", "hardbreak"}:
            if first_line:
                break
        elif token.type == "image" and _is_file(token.attrGet("src")):
            name = "".join(child.content for child in token.children or ())
            found.append(f"![{markdown_name(name)}]({token.attrGet('src')})")
        elif token.type == "link_open" and _is_file(token.attrGet("href")):
            link = (token.attrGet("href"), [])
        elif token.type == "link_close" and link is not None:
            href, name = link
            found.append(f"[{markdown_name(''.join(name))}]({href})")
            link = None
        elif link is not None and token.type in {"text", "code_inline"}:
            link[1].append(token.content)
    return found


def _is_file(url):
    return bool(url) and REFERENCE.fullmatch(url) is not None


def _with_files(notes, files):
    """``notes`` below the references to ``files``"""
    return "\n\n".join([*files, notes] if notes else files)


def _dedent(lines, width):
    """The lines without up to ``width`` leading spaces (tabs count four)"""
    result = []
    for line in lines:
        expanded = line.expandtabs(4)
        spaces = len(expanded) - len(expanded.lstrip(" "))
        result.append(expanded[min(spaces, width) :])
    return result


def _trim(lines):
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return lines


def as_checklist(notes):
    """The notes' top-level list items as a checklist (``- [ ]``, ticked
    ones stay ticked); deeper levels and everything else as written"""
    if not notes:
        return notes
    lines = notes.split("\n")
    for token in _parser.parse(notes):
        if token.type != "list_item_open" or token.level != 1:
            continue
        number = token.map[0]
        match = _ITEM.match(lines[number])
        if match is None or not lines[number][match.end() :].strip():
            continue
        mark = "x" if (match[3] or " ").lower() == "x" else " "
        lines[number] = f"{match[1]}- [{mark}] {lines[number][match.end() :].lstrip()}"
    return "\n".join(lines)


def _todo(title, notes, *, completed, source, files=()):
    """A to-do, the references to ``files`` above its notes; a title too
    long for the field is cut, the line as written (``source``) kept at
    the top of the notes instead, with its files (decided 2026-12-09 by
    the user, verification round 22: the title, a code span's backticks
    without it, opened a fence there, the reference below was code and
    the file deleted the next day). Not inside a mention: before it
    (verification round 20's risks: half a mention was the title)."""
    if len(title) <= TITLE_LENGTH:
        return Todo(title=title, notes=_with_files(notes, files), completed=completed)
    notes = f"{source}\n\n{notes}" if notes else source
    end = TITLE_LENGTH - len("…")
    for match in MENTION.finditer(title):
        if match.start() < end < match.end():
            end = match.start()
            break
    title = f"{title[:end].rstrip()}…"
    return Todo(title=title, notes=notes, completed=completed)


def _items(tokens, start, lines, people):
    """The to-dos of the top-level list opening at ``tokens[start]``, and
    the index after it"""
    todos = []
    index = start + 1
    while tokens[index].type not in {"bullet_list_close", "ordered_list_close"}:
        token = tokens[index]
        if token.type != "list_item_open" or token.level != 1:
            index += 1
            continue
        begin, end = token.map
        match = _ITEM.match(lines[begin])
        width = len(match[0].expandtabs(4)) if match else 2
        # The first line: the inline tokens of its paragraph (or heading),
        # also in a quote, read like the others (decided 2026-12-09 by the
        # user, verification round 23: the line as written kept its
        # mention escaped)
        block = index + 1
        while tokens[block].type == "blockquote_open" and tokens[block].map[0] == begin:
            block += 1
        inline = tokens[block + 1] if block + 1 < len(tokens) else None
        if not (
            inline is not None
            and inline.type == "inline"
            and tokens[block].type in {"paragraph_open", "heading_open"}
            and tokens[block].map[0] == begin
        ):
            inline = None
        children = list(inline.children) if inline is not None else []
        completed = False
        if children and children[0].type == "text":
            box = _BOX.match(children[0].content)
            if box:
                completed = box[1].lower() == "x"
                first = children[0].copy()
                first.content = first.content[box.end() :]
                children[0] = first
        title = _plain(children, people=people)
        files = _files(children)
        if inline is None:
            # Nothing, or code right after the marker: the line as written
            title = _literal(
                " ".join(lines[begin][len(match[0]) if match else 0 :].split())
            )
            completed = bool(match and (match[3] or "").lower() == "x")
        rest = _trim(_dedent(lines[begin + 1 : end], width))
        if title:
            todos.append(
                _todo(
                    title,
                    as_checklist("\n".join(rest)),
                    completed=completed,
                    source=lines[begin][len(match[0]) if match else 0 :].strip(),
                    files=files,
                )
            )
        # On to the next item of this list
        level = token.level
        index += 1
        while not (
            tokens[index].type == "list_item_close" and tokens[index].level == level
        ):
            index += 1
        index += 1
    return todos, index + 1


def _line_todos(token, lines, people):
    """Every non-empty line of a block as a to-do (a text without list
    items)"""
    if token.type in {"fence", "code_block"}:
        # The line as written, as code
        texts = [
            (_literal(text), [], f"    {text}") for text in token.content.split("\n")
        ]
    else:
        begin, end = token.map
        texts = [
            (
                _plain(child.children, first_line=False, people=people),
                _files(child.children, first_line=False),
                line.strip(),
            )
            for line, child in (
                (line, _parser.parseInline(line)[0]) for line in lines[begin:end]
            )
        ]
    return [
        _todo(" ".join(text.split()), "", completed=False, source=source, files=files)
        for text, files, source in texts
        if text.strip()
    ]


def _person_ids(tokens):
    """The IDs of the people the inline tokens' links point to"""
    return {
        int(person[1])
        for token in tokens
        if token.type == "inline"
        for child in token.children or ()
        if child.type == "link_open"
        and (person := PERSON.fullmatch(child.attrGet("href") or ""))
    }


def parse(text):
    """The text's sections and what's left out (``Parsed``)"""
    text = line_breaks(text or "")
    lines = text.split("\n")
    tokens = _parser.parse(text)
    # Those mentioned, for their labels (``_plain()``): the links to
    # people as the parser reads them, also written ``(<person:12>)`` or
    # with a title (verification round 22: the syntax alone missed them,
    # the address stayed in the title)
    people = unknown(_person_ids(tokens), {})
    with_items = any(token.type == "list_item_open" for token in tokens)
    sections = [Section(None)]
    left_out = 0
    file_headings = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.level != 0 or token.type.endswith("_close"):
            index += 1
            continue
        if token.type == "heading_open":
            title = _plain(
                tokens[index + 1].children,
                first_line=False,
                mentions=False,
                people=people,
            )
            if _files(tokens[index + 1].children, first_line=False):
                file_headings.append(
                    title or lines[token.map[0]].strip().lstrip("#").strip()
                )
            if title:
                sections.append(Section(title[:GROUP_LENGTH].strip()))
            index += 3
        elif token.type in {"bullet_list_open", "ordered_list_open"}:
            todos, index = _items(tokens, index, lines, people)
            sections[-1].todos.extend(todos)
        elif token.type in _IGNORED or token.map is None:
            index += 1
        else:
            if with_items:
                left_out += 1
            else:
                sections[-1].todos.extend(_line_todos(token, lines, people))
            # Past the block's closing token
            level_close = token.type.removesuffix("_open") + "_close"
            if token.nesting == 1:
                while tokens[index].type != level_close or tokens[index].level != 0:
                    index += 1
            index += 1
    return Parsed(
        sections=_merged(sections), left_out=left_out, file_headings=file_headings
    )


def _key(title):
    return " ".join(title.split()).casefold()


def _merged(sections):
    """Sections of the same heading as one, in the order they first
    appear; the to-dos before the first heading first"""
    merged = {}
    for section in sections:
        key = None if section.title is None else _key(section.title)
        if key in merged:
            merged[key].todos.extend(section.todos)
        else:
            merged[key] = section
    return list(merged.values())


@dataclasses.dataclass
class Plan(Parsed):
    """What adding the text to a list does: the sections with their
    groups, and ``problem``, why nothing can be added (else empty)"""

    problem: str = ""
    # Headings needing a group the person may not create
    refused: list = dataclasses.field(default_factory=list)

    @property
    def new_groups(self):
        return [section for section in self.sections if section.is_new]

    @property
    def left_out_note(self):
        if not self.left_out:
            return ""
        return ngettext(
            "%(count)d paragraph isn’t a list item and is left out.",
            "%(count)d paragraphs aren’t list items and are left out.",
            self.left_out,
        ) % {"count": self.left_out}

    @property
    def submit_label(self):
        if not self.count or self.problem:
            return gettext("Add to-dos")
        return ngettext("Add %(count)d to-do", "Add %(count)d to-dos", self.count) % {
            "count": self.count
        }


def plan(todolist, text, *, may_add_groups=True):
    """``parse()`` of the text for ``todolist`` (a ``TodoList``): headings
    matching a group of the list (ignoring case and surrounding spaces) go
    there, the others are new groups at the end. ``may_add_groups``:
    whether the person may create groups (clients only in lists they
    created, specs/access.md)."""
    text = text or ""
    if len(text.encode()) > MAX_BYTES:
        return Plan(
            sections=[],
            problem=gettext(
                "This text is larger than 200 KB; up to 200 KB can be added at once."
            ),
        )
    parsed = parse(text)
    groups = {}
    for group in todolist.groups.all():
        groups.setdefault(_key(group.title), group)
    for section in parsed.sections:
        if section.title is not None:
            section.group = groups.get(_key(section.title))
    result = Plan(
        sections=parsed.sections,
        left_out=parsed.left_out,
        file_headings=parsed.file_headings,
    )
    if not may_add_groups:
        result.refused = [section.title for section in result.new_groups]
    if not text.strip():
        result.problem = gettext("Paste a text or choose a file.")
    elif not result.count:
        result.problem = gettext("This text has no to-dos.")
    elif result.count > MAX_TODOS:
        result.problem = gettext(
            "This text has %(count)d to-dos; up to %(max)d can be added at once."
        ) % {"count": result.count, "max": MAX_TODOS}
    elif result.file_headings:
        # Decided 2026-12-08 by the user, verification round 21: the file
        # was lost
        result.problem = ngettext(
            "A heading can’t have files: a group’s title can’t keep them. "
            "Move the files under a list item: %(headings)s",
            "Headings can’t have files: a group’s title can’t keep them. "
            "Move the files under a list item: %(headings)s",
            len(result.file_headings),
        ) % {"headings": ", ".join(result.file_headings)}
    elif result.refused:
        result.problem = ngettext(
            "Only the list’s creator can add groups. Remove this heading or "
            "use the name of an existing group: %(headings)s",
            "Only the list’s creator can add groups. Remove these headings "
            "or use the names of existing groups: %(headings)s",
            len(result.refused),
        ) % {"headings": ", ".join(result.refused)}
    return result
