# Seeing more without opening everything

Pages show a bit more content where it saves a click, without turning
lists into walls of text.

**Status:** built (2026-11-20).

## Rule of thumb

Decided 2026-11-20, when asked to show more but not crowd the screen:

- **Small, always-visible signals** (an icon, a count) where many rows
  are shown: to-do rows, lists on the project page.
- **Short excerpts** (one or two lines, plain text, clamped with CSS)
  where few rows are shown and the text is the point: feed entries of
  comments and messages, the message board, project descriptions.
- **Full content on demand**, in place: the peek on to-dos.
- No settings to switch any of this on or off.

## The excerpt filter

`{{ text|excerpt:200 }}` (`biwak/templatetags/biwak.py`), also
`excerpt(text, chars, item)` from Python: renders the Markdown like
`|markdown`, strips the tags, collapses whitespace, cuts at a word
boundary and adds "…". Images and attachments become nothing, links
their text; escaped plain text, never `mark_safe`. Mentions show the
current name when Python passes the item, the label as written in
templates (to-do rows): current names there would need a batch lookup
per page, not a query per row (good enough, 2026-11-20).

## To-do rows

After the title, muted and small (`items/_signals.html`,
`biwak/items/glance.py`): a repeat icon for a repeating to-do ("Repeats:
every Monday" as `title` and for screen readers; asked for by the user
2026-11-23), a notes icon (the notes' excerpt as `title`), a comments icon with the count, an attachment icon with the
count in its `title` (attachments of the notes and comments). Counted by
annotating the page's query (list, board, to-dos page), never a query
per row.

**The peek** (`items/_peek.html`, `frontend/peek.js`): clicking the
notes or comments icon loads `/todos/<pk>/peek/` below the row: the notes in full, the latest three
comments newest first, "Open". Through `item_for()`, so a client gets
404 for an internal to-do. No forms in the peek, and its checklists
can't be ticked.

## Elsewhere

- **Lists on the project page:** "12 open · 2 overdue" (danger color),
  only to-dos the person sees, one query for all lists; nothing when
  nothing is open, no "0 open" (decided 2026-12-13 by the user, UI
  review).
- **Feed entries** of comments and messages show the text as it is now,
  200 characters, two lines (`feed.add_excerpts()`, one query per kind
  for a page; `excerpt` on the API's feed events). A message's current
  text goes with every event of it (decided 2026-11-20: the simplest
  rule) except reactions, which repeated it under each one, three times
  on a page (decided 2026-12-13 by the user, UI review; the lantern too);
  deleted comments and trashed messages show none.
- **The message board's rows** (and the project page's messages): the
  author and when it was posted, the comment count, the checklist
  signal, the excerpt. In "Latest update" order a row whose latest
  comment is newer than its posting shows that instead of the posting:
  "Cleo commented 2 hours ago", her avatar (decided 2026-12-13 by the
  user, UI review: both lines crowded the row; `files.md`).
