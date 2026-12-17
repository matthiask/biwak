# Adding to-dos from text

Dropping a Markdown or text file (or pasting its text) onto a to-do
list adds its items as to-dos. Asked by the user 2026-11-22, after
Basecamp's version, which makes a new list per heading: here the text
goes into **one existing list**, and **headings become groups**.

**Status:** built 2026-11-22 (branch `todos-from-text`). The parser
`biwak/items/from_text.py`, the operation `add_from_text()` in
`biwak/items/operations.py`, the modal and preview
`biwak/items/from_text_views.py` (`items/from_text_form.html`,
`items/_from_text_preview.html`), dropping `frontend/from-text.js`
(`items/_drop_text.html`), the event `added_todos`, the API and
`biwak lists add-from-text`. Telling the watchers and the mentioned
once each: 2026-12-07 (branch `fix32-files`). Headings with mentions,
files on a first line, titles cut before a mention: 2026-12-08 (branch
`fix33-files`). Address labels made neutral before titles are cut and
in group titles, headings with files refused: 2026-12-08 (branch
`fix34-files`).

## Where

- **Dropping a file** (`.md`, `.markdown`, `.txt`, or any `text/*`)
  onto a list's page, in the list or the board view, or onto a list on
  the project's lists: the browser reads it (no upload) and opens the
  modal with its text and that list. Several files at once are joined in
  order, a blank line between. Other files dropped there are refused
  with a message ("Only text files can be added as to-dos."), as drops
  of files are elsewhere.
- **"Add from text…"** in a list's "More" menu and the palette: the
  same modal, empty, with a file input next to the text field. Works
  without JavaScript and on phones (pasting).
- **The modal** (`form_response`): the list (the combobox of lists in
  the project the person may add to-dos to, the one dropped on
  preselected, so another one can be picked), the text (a plain
  textarea, not the editor: it's source), and below it the preview of
  what will be added, updated as the text or the list changes. "Add 12
  to-dos" is the button; nothing is added before.

## Reading the text

One parser (`biwak/items/from_text.py`, markdown-it like the rest), the
same for the modal, the API and the CLI:

- **Headings** (any level, `#` or underlined) become **groups** of the
  list, in their order. A heading matching an existing group of the list
  (ignoring case and surrounding spaces) adds to that group; others
  create a group at the end. Items before the first heading are added
  ungrouped. Levels aren't kept: groups are one level.
- **List items** (`-`, `*`, `+`, `1.`, with or without `[ ]`) become
  **to-dos**, appended at the end of their group in the text's order.
  The first line is the title, as plain text (inline Markdown removed;
  the title of a to-do isn't Markdown); a title over 500 characters is
  cut and the whole line kept at the top of the notes, as written in
  the text (with its Markdown, files and mentions; decided 2026-12-09 by
  the user, verification round 22: the title was kept there, and a code
  span of backticks at its start, without its own backticks, opened a
  fence, so the reference to a file below was code and the file deleted
  the next day; a line of a code block in a text without list items is
  kept as code, indented). A first line that's a quote
  (`- > Ask [@Bob](person:12)`, also nested) is read like the others:
  "Ask [@Bob](person:12)", its mention a mention (decided 2026-12-09 by
  the user, verification round 23: the line as written kept it escaped,
  "> Ask \[@Bob](person:12)"); code right after the marker stays the
  line as written. Files referenced on the
  first line (`![sketch.png](attachment:…)`, also as links) go into the
  notes, at the top, each a paragraph; the title keeps their names where
  they stood ("sketch.png" alone, "See sketch.png now"). The same for a
  line of a text without list items (decided 2026-12-08 by the user,
  verification round 20: the reference was lost, the file never linked
  and deleted the next day; the title by the agent: the name, as the
  title had it).
- **Ticked items** (`[x]`) are added as completed (decided 2026-11-22:
  a list moved over from elsewhere keeps its state).
- **What's indented under an item** becomes its notes: nested items as
  a checklist (`- [ ]`, ticked ones stay ticked, deeper levels as they
  are), paragraphs and code as written. The same as Basecamp's card
  steps become a checklist (`import-basecamp.md`).
- **Text without any list items** (a plain `.txt`): every non-empty line
  that isn't a heading is a to-do. With list items, other top-level
  paragraphs are left out, and the preview says so ("2 paragraphs
  aren't list items and are left out.").
- No guessing beyond that: no due dates, assignees or repeats from the
  text; "@Ada" stays text. People are assigned afterwards ("Assign…",
  `handover.md`). Mentions in the syntax (`[@Ada](person:12)`, as the
  CLI and agents write them) are mentions, also in titles: the title
  keeps them when the rest of its Markdown goes (decided 2026-12-07,
  with telling the mentioned below). Not in headings: a group's title
  isn't Markdown, a heading "Ask [@Bob](person:12)" gives the group
  "Ask @Bob" and matches an existing "Ask @Bob" (decided 2026-12-08 by
  the user, verification round 20: since 2026-12-07 groups were titled
  with the syntax, shown to clients with the person's ID; those groups
  were renamed in a migration, `items/0034_group_titles_without_mentions`).
  An address (or the local part of a person without a name) written as
  a mention's label is the neutral name ("Someone at Example Ltd",
  `names.mention_label()`), as saving makes it, in titles and in group
  titles alike ("Ask @Someone at Example Ltd"): the parser does it
  (`from_text._plain()`, `mentions.written_label()`) before a long
  title is cut (found 2026-12-08, verification round 21: the operation
  did it after the cut, a title within 500 characters got longer, a 500
  on the page for a file and a 400 in the API; group titles kept the
  address, which clients read). The people are those the parser reads
  links to, also written `(<person:12>)` or with a link title, which the
  title turns into the syntax (found 2026-12-09, verification round 22:
  looked up by the syntax alone, the address stayed in the title).
  Groups 0034 renamed from such a mention
  get the neutral name in a migration
  (`items/0037_group_titles_neutral_labels`: the person's ID from the
  audit log's title before 0034, only titles still as 0034 left them,
  in the installation's language). Groups made from headings after 0034
  kept only the label ("Ask @zed"), without the ID: they aren't guessed
  from addresses' local parts (any word after an "@" could be one), so
  they stay (decided 2026-12-08 while building). **The syntax that
  isn't a mention** in the text (escaped, `\[@Bob\](person:12)`, or in
  code, `` `[@Bob](person:12)` ``, also a line of a code block in a text
  without list items, or an item's line taken as written) stays text in
  the title: escaped there (`\[@Bob](person:12)`), so it neither counts
  nor tells (decided 2026-12-09 by the user, verification round 22:
  markdown-it's text has its escapes undone and code its backticks
  dropped, so it became a mention and told). Only the syntax gets a
  backslash (`from_text._literal()`); other escapes go as before (a
  title isn't Markdown), and a mention after a backslash gets another
  one, so it stays a mention (decided 2026-12-09 while building). The
  title is read as plain text (`notifications.md`, "Titles are plain
  text"): escaped backticks around a mention (`` \`x [@Bob](person:12)
  y\` ``) or a URL right before it don't make it code or a link there
  (found 2026-12-09, verification round 23: shown raw, nobody told).
- **A heading with a file** (`## Plan ![sketch](attachment:…)`, also as
  a link) is refused like the text's other problems, naming the
  headings: "A heading can’t have files: a group’s title can’t keep
  them. Move the files under a list item: Plan sketch" (the form's
  error, a 400 in the API, the CLI shows it; decided 2026-12-08 by the
  user, verification round 21: the reference was lost, the file never
  linked and deleted the next day; the wording by the agent). The
  page's field has no toolbar, so such references come only typed or
  pasted, through the API or the CLI. A heading named by its title, or
  its line when it has none.

## The preview

The list as it will look: groups in order, each marked "new" or
"existing", the to-dos under them with their checklist counts, and a
line on what's left out. Empty text or nothing to add: the button is
disabled and the preview says why.

## Adding

- An operation `add_from_text(todolist, text, *, actor)`,
  `@transaction.atomic`: groups through `create_group()`, to-dos created
  without an event each, **one event** "added 12 to-dos to Launch"
  (`added_todos` on the list), the adder subscribed to the to-dos as
  their creator, and the list's watchers subscribed to them too
  (decided 2026-11-28, `notifications.md`, "Watching a list"). Live
  updates reload the list once.
- **Who's told** (decided 2026-12-07 by the user, replacing "created
  silently" of 2026-11-22: "To do items added from text should be
  batched but I don't think it makes sense to not tell anyone about
  them. I was worried about a notification avalanche."): the one event
  tells, **one notification per person and adding**, never one per
  to-do: the list's watchers (its subscribers on "only what concerns me"
  aren't told, like new to-dos one by one, decided 2026-11-28) and the
  people the to-dos' titles and notes mention. The mentions are stored
  as `create_todo()` stores them (`mentions.update()`: those who see the
  to-dos and whom the adder may know, `access.md`; the mentioned
  subscribed to their to-dos), so a later edit doesn't mention them
  again; the event lists them (`mentioned`) and the to-dos mentioning
  them (`mentioning`, `notify.event_mentions()`). A mention removed
  before the mail goes like any other (`forget_mentions()`), unless
  another to-do of the adding still mentions the person; the event is
  found by its `mentioning`, wherever the to-do is now (found
  2026-12-08, verification round 20: looked for on the to-do's list
  now, one moved since wasn't forgotten). A mail given up or built
  again forgets only its own event's mention
  (`notify.forget_after_mail()`, found 2026-12-08: for the list's
  event it also dropped a still valid mention of the list's
  description). **A to-do trashed** before the mail drops its mentions
  as if they had been removed (decided 2026-12-08 by the user,
  verification round 20: a client mentioned was still told, mail,
  lantern and push, after the to-do moved into an internal list):
  `notify.forget_left()`, called by `trash()`, and `event_mentions()`
  counts only the adding's to-dos not trashed. Staff too; a watcher of
  the list is still told of the adding, not as mentioned. **A to-do
  moved away** (to another list or project) keeps its mentions, as a
  form's to-do does (decided 2026-12-08 by the user, verification round
  21, replacing round 20's "moved away drops its mentions"): those it
  mentions who see it in its new place are still told, and it counts
  for them ("Ada added 1 to-do." for the only one, moved;
  `mails.added_count()`); those who don't see it there are forgotten
  (`forget_left(moved=True)`, called by `move_todos()`, `move_todos_to()`
  too), unless another to-do of the adding they see mentions them
  (`notify.still_mentioned()`, which a mail given up or built again
  asks too). A mention removed from the list's description (or, the
  adding carried by a merge, the target's) isn't one of the adding's:
  its mentions stay (`notify._telling()`; found 2026-12-11, verification
  round 25: the adding forgot them, a to-do still mentioning them).
  Restored or moved back, nobody is told again. Clients hear
  only of to-dos they see: the event is the list's, internal for an
  internal list, and clients can't be mentioned there. The mail and the
  lantern say "Bob added 12 to-dos." about the list ("You were
  mentioned." in the lantern and the push), **counting what the reader
  sees now** (decided 2026-12-08 by the user, verification round 20):
  the event keeps the to-dos it added (`added`), the mails, digests,
  lantern and pushes count those still in the list, not trashed, that
  the reader sees, and those mentioning the reader they see wherever
  they are (`mails.added_count()`), by the adding's own mentions only
  (those it told, `data["mentioned"]`, not a later edit's: decided
  2026-12-09 by the user, verification round 22); none left, nothing is told
  (`mails._deliverable()`, as for a to-do trashed before its mail; the
  lantern's badge leaves it out too, found 2026-12-08, verification
  round 21), also after a restore or a move back (decided 2026-12-08 by
  the user, verification round 21): a to-do of the adding trashed or
  moved away deletes the adding's notifications of those it leaves with
  nothing, unless they told already (mailed, pushed, read or marked
  unread; `notify.forget_emptied()`), for everyone, not only when a mail
  claims them (found 2026-12-09, verification round 23: people without
  mails, and digest people before their digest, got it back unread in
  the lantern after a restore). Emptied once (nothing of it left in its
  list), the event notes it (`emptied`): restored and then merged, it
  tells nobody, the target's watchers neither (decided 2026-12-11 by
  the user, verification round 25; `merging-lists.md`), also when the
  trashing comes while the merge tells (under the event's lock; found
  2026-12-11, verification round 26). A merge's watchers of the target
  who watched the source only since the adding aren't told of it
  (decided 2026-12-11 by the user, verification round 26). To-dos
  trashed or moved together lock all their addings' events at once,
  in ID order (`notifications.md`). The whole list leaving the reader's
  sight (trashed, made internal, the reader removed from the project)
  is an item hidden for now instead: its adding is kept (marked sent
  without a mail once due) and comes back unread with the list, as the
  list's other notifications and its to-dos' (`notifications.md`). A
  to-do of it trashed or moved away while the list is hidden for now
  leaves it with what's left, judged by the to-dos still in the list,
  not by what the reader sees now (decided 2026-12-10 by the user,
  verification round 24: it was deleted for good; `mails.adding_left()`):
  back with the list, "Ada added 1 to-do."; nothing left in it, it goes.
  A to-do mentioning them moved out of their sight still forgets it for
  those told only as mentioned (`forget_left()`). The list merged
  meanwhile, the adding is carried for them too and comes back unread
  with the to-dos in the target (decided 2026-12-11 by the user,
  verification round 25; `merging-lists.md`). Whether the adding mentions the
  reader is judged when it's delivered too (mail, digest, lantern,
  push, a mail's retry: `mails.adding_mentions()`): by a to-do of the
  adding they see now. A to-do moved to another list which then leaves
  their sight (made internal, trashed, merged into an internal list,
  moved to another project, the reader removed from its project) no
  longer mentions them: not "You were mentioned", not pushed, and not
  told at all unless they watch the list (`mails._adding_wanted()`; a
  retry goes as built, building it again was reversed 2026-12-17 by the user, review of the notification code; found 2026-12-09, verification round 22: a
  client was still mailed, shown mentioned and pushed, since
  `forget_left()` runs only on the to-do's own move or trash).
  The feed keeps the adding's count (`todos`): it's what happened. The
  API shows `added` and `mentioning` only with the to-dos the reader
  sees now (a risk of verification round 20). Nobody is assigned, so
  nobody is told as an assignee. The existing batching was reused: the
  list's one event, not a batch of `created` events (the upload
  batches, `lantern.Batch`), which would have needed new wording.
- **Files** in the notes are linked as the to-do form links them
  (`attachments.link()`, `specs/files.md`): the adder's own uploads
  join the to-do, references to other items' files the adder sees get
  rows of the to-do's own, credited to the adder (decided 2026-12-07 by
  the user, verification round 19: other items' files stayed
  "attachment" for good, an own upload was deleted the next day).
- **Visibility** is the list's: the to-dos inherit it.
- **Who:** whoever may add to-dos to the list. Headings that need a new
  group follow the rule for creating groups (`access.md`: clients only
  in lists they created): otherwise the preview says which headings
  can't become groups and the button stays disabled until they're
  removed or match existing groups.
- **Limits** (decided 2026-11-22): 500 to-dos per text, files up to
  200 KB; more is refused with the count ("This text has 640 to-dos; up
  to 500 can be added at once.").

## API and CLI

- `POST /api/v1/lists/{id}/todos/from-text/` with `text` and `preview`
  (true answers the plan without adding: groups new or existing, to-dos,
  what's left out); the same parser and operation.
- `biwak lists add-from-text LIST [FILE]` (stdin without a file; next to
  `biwak lists copy`: it acts on a list, decided 2026-11-22),
  `--preview`, `--json`. `[clients]`. Agents get a simple way to turn a
  plan into to-dos.

## Decided while building (confirmed by the user 2026-11-22)

- **The event** is a new action `added_todos` on the list ("Bob added 12
  to-dos to Launch", mails "Bob added 12 to-dos."), not `added`, which
  is the project's "added a person" and would merge with it in the feed.
- **Only active lists** in projects that aren't archived: archived ones
  aren't offered (menu, palette, drops, the combobox) and the operation
  refuses them ("No to-dos can be added to this list.").
- **Groups:** a heading's title is cut at 200 characters (the field);
  an empty heading is ignored (the items stay where they were); a heading
  without items still makes its group; the same heading twice is one
  group. Two existing groups of the same name: the first.
- **Plain text mode:** lines of code blocks count as lines too; a
  horizontal rule is neither a to-do nor "left out". With list items,
  code blocks, quotes and tables at the top level count as "paragraphs
  left out".
- **Titles:** a title over 500 characters is cut with "…", never
  inside a mention: before it (found 2026-12-08, verification round
  20's risks: the syntax counts, half a mention was the title), and
  counted with the labels as they're stored (round 21). An item whose
  first line isn't a paragraph (`- ```…`) takes the line as written.
  The rest of the first paragraph (lines after the first) goes into the
  notes.
- **Wording:** "Paste a text or choose a file." (empty), "This text has
  no to-dos.", "This text is larger than 200 KB; up to 200 KB can be
  added at once." (and "This file …"), "This file can’t be read as text
  (UTF-8).", for clients "Only the list’s creator can add groups. Remove
  these headings or use the names of existing groups: …", the badges
  "new" and "existing", the button "Add to-dos" while there's nothing.
  German: "Aus Text hinzufügen…", "Listenpunkte", "bestehend".
- **Without JavaScript** the button is always enabled; posting shows the
  problem and the preview. The file input posts the file, its text added
  after the typed text; with JavaScript the chosen file is read into the
  text field (after what's there) and not uploaded. Files can also be
  dropped onto the modal's form.
- **The API** answers `200` for a preview (with `problem`), `201` when
  added, `400` with the problem otherwise; groups carry `id` (existing,
  or created), `new`, and the to-dos their IDs once added.

## Done when

- Parser tests with the examples above (headings to existing and new
  groups, nesting into notes, ticked items, plain lines, paragraphs
  left out, long titles); the operation (one event telling the
  watchers and the mentioned once each,
  visibility, a client's group rule); the modal as staff and client,
  the API with `preview`, the CLI.
- Browser tests for dropping a file onto a list and onto a list on the
  project's lists, and the preview updating (`test_e2e_from_text.py`).
- The help's to-dos chapter says how.
