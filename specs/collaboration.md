# Real-time collaborative editing

Several people writing in the same doc at the same time, above all for
meeting notes. No office suite.

**Status:** built (2026-11-20), deployed. The code: `biwak/collab/`
(the websocket, the shared state), `asgi.py`, the doc operations in
`biwak/files/operations.py`, `files/doc_live.html`, `frontend/collab.js`.

## Approach

- **Yjs** in the browser, bound to the rich editor (ProseMirror through
  `y-prosemirror`, `frontend/editor/live.js`; decided 2026-11-22,
  `rich-editor.md`): the shared document is the editor's document, a
  `Y.XmlFragment` named `prosemirror`; docs stay Markdown in
  `Doc.content`, which the server writes from it (`biwak/richtext/`).
  Cursors and names of the others, offline edits
  merged on reconnect. A file taken out of the doc goes a day after no
  version, typing or comment uses it (`files.md`, "Edited out"): an
  editor offline or left open longer than that, which still shows it,
  brings back a reference to a deleted file, shown as "attachment";
  accepted (decided 2026-12-03 by the user, the risks after
  verification round 14).
- **Server side: Channels with `pycrdt` and our own consumer** (decided
  2026-11-20, rather than Hocuspocus or pycrdt-websocket's
  `YjsConsumer`, which keeps a Y document per connection). The reasons:
  the access checks are the app's own (`visible_to()`, `can_change()`)
  in the same process; storing goes through the operations with the
  authors of what was typed (events, versions, mentions, search work as
  for any edit); API edits and closing sessions are a message on the
  channel layer; one codebase and image, no Node service. The consumer
  speaks y-websocket's protocol.
- **No locks** (decided 2026-11-21): docs are never locked, also not if
  the live editor were ever turned off; at most a heads-up that someone
  else is editing (`editor.md`). What remains is the refusal of a
  whole-text save over somebody else's typing since the text was read
  (`base_version`, 409 in the API; the CLI sends it; `files.md`) and the
  read-only option.

## Who

`live.access()`, as for any doc (decided 2026-11-20): staff edit what they see; clients edit docs they
created and watch the others they can see, read-only (text and cursors
update, they can't type); nobody edits a read-only doc. Internal docs,
other projects, trashed docs and no login: the websocket closes with
4404 (like a 404; the editor doesn't reconnect).

Access is checked again: after joining the channel groups, before
answering every sync, when an event may change it (moved, visibility,
trashed, archived, project edited, member removed), when a person or
project is saved, when the read-only option changes, when the person
logs out or out everywhere (that login session's websockets close at
once), every 60 seconds, and before passing on others' updates or
taking the person's own typing when the last check is older than 5
seconds (so losing access or a doc made read-only doesn't depend on one
channel message, which Redis may evict; typing too since 2026-11-28). A
doc moved to another project takes its open editors into that
project's channel group, out of the old one, at the check after the
move (found 2026-11-28, verification of the risks: hidden in its new
project, they weren't told); so does a page's live websocket
(`/ws/live/?item=`, `lantern.md`; found 2026-11-29, verification round
11). A connection runs one check at a time (the periodic one runs beside
the messages: two at once after a move broke the group switch). Not
before every update: a
few queries per keystroke of everybody. Losing access closes the session
("You can't see this doc anymore.", the text removed); losing only the
right to type switches to watching.

Everybody connected to a doc is shown to everybody else there, clients
included, members or not: like the authors of comments, people acting in
a place clients see are shown to them (decided 2026-11-20). Names and
colors come from the server; each editor's awareness goes out under an
ID the server gives the connection, only the cursor, so nobody passes
for or removes somebody else.

## How it works

- **State** (`biwak/collab/models.py`, `live.py`): `LiveState` the Yjs
  document as of the last save, `LiveUpdate` every update since, stored
  as it arrives (nothing typed is lost when a process dies). A state
  without pending updates follows `Doc.content` only when its own text
  differs from it (the content changed some other way), never because
  it holds what Markdown can't, a space at the end or a line just begun
  (verification round 2, 2026-11-28: it was rewritten behind the open
  editors whenever somebody opened the doc, and the next words typed
  arrived glued or were lost). Not
  audited (a row per keystroke); `Doc.content` is. Any number of
  processes serve a doc: the state lives in the database.
- **The websocket** (`/ws/docs/<id>`, `consumers.DocConsumer`): updates
  from editors are stored and passed to the others through the channel
  layer, those from watchers dropped; syncing answers from the stored
  state. Broken messages are logged and ignored. **It never waits**
  (decided 2026-11-29 by the user, verification round 11: storing waited
  without a limit for the doc's row a move held, every waiting typist
  held a thread of the pool until the process' websockets stopped, and
  with an access change to the typist it deadlocked): its database calls
  wait for a row lock at most 0.2 seconds (`locks.briefly()`, the 0.2 and
  the retry's second decided 2026-11-29 by the user,
  `lock_timeout`, below PostgreSQL's deadlock check), and nothing
  takes a project's lock waiting. Typing whose rows are busy is kept in
  the connection, in order, stored a second later (or with the next
  update) and only then passed on; the editor isn't told, it keeps what
  the server doesn't have (`MESSAGE_HAVE`). Left with typing kept, the
  connection stores and saves it like a save after leaving; what it
  can't store in that time the editor sends again when the doc is opened
  again. The editing marker busy is set at the next check.
- **Limits per connection** (to be tuned after real use): awareness 20
  at once then 10 a second, asking for awareness 2 then one per 10
  seconds, syncing 3 then one per 10 seconds; awareness up to 4 KB, the
  cursor's JSON 1 KB, a state vector 16 KB. Typing isn't limited, and
  nothing beyond the websocket frame limit limits a doc's size.
- **Storing** (`files.operations.save_live()`): 3 seconds after the last
  update, at least every 30 seconds while somebody types, when an
  editor leaves, and when the doc's reading view opens with unsaved
  typing ("Done" leads there while the editor's connection is still
  closing); `fairy_tasks` saves what's left, before it deletes unlinked
  attachments (so their files are linked first). None of them waits
  for the project (`access.md`, "Live docs don't wait"): busy, the
  editor tries again 3 seconds later however much is typed meanwhile
  (found 2026-11-29, verification round 11: every keystroke postponed
  it, so steady typing wasn't saved until a pause); after leaving it
  tries for 30 seconds, also a save that was in flight when the editor
  left (it tried every 3 seconds for as long as the process ran). The
  reading view and "Tell people about it?" (page and API) busy show the
  doc with the live text, the typing still pending (found 2026-11-29,
  verification round 11: a 503 while the project was held); a draft
  goes back to its editor with "try again" (its typing may be what makes
  it a doc; decided 2026-11-29 by the user), the API's `tell` answers that 503. `send_mails`, every
  minute, saves the typing of docs nobody edits anymore (no editing
  marker, the newest typing older than the 30 seconds of the retries
  after leaving), skipping a busy project without waiting until the
  next run (`save_left()`; decided 2026-11-29 by the user, verification
  round 11: busy all that time, or a restart in between, the typing
  waited for `fairy_tasks`). It writes
  `Doc.content` through the doc operations: an `edited` event per
  person whose updates it merges (one per editing session of 10
  minutes), mentions and files pasted from other items credited to who
  typed them (a file shared only when they can see it, `files.md`,
  decided 2026-12-04; taken out and typed again in the same save, to
  whoever typed it again, found 2026-12-04; a mention leaving code by
  somebody else's edit to whoever typed it, decided 2026-12-09), a version by the rules
  of `files.md` (one per 10 minutes, whoever types: kept by whoever
  started it, the others co-authors; decided 2026-11-28 by the user,
  verification round 2). What people typed who can't change the doc anymore is
  dropped unless others' updates build on it; then it stays without
  credit (decided 2026-11-20), and the files it shows are linked like
  the authors' (found 2026-11-28: the cleanup deleted them). Dropped
  means merged and deleted again, the deletion sent to the open editors
  (found 2026-11-28, verification of the risks: left out of the state,
  it came back through another editor's reconnect, as that person's
  typing). Not the Basecamp import's changes (`LiveUpdate.imported`,
  written inside `importing()`): they apply whoever the doc's creator,
  in whose name they are, is (decided 2026-11-29 by the user,
  verification round 4: a later run's change to a doc whose creator was
  inactive or couldn't see it any more was dropped as lost typing).
  Typing pending when the import changes the doc is saved first, as its
  typist's, now (`save_live()` outside `importing()`,
  `activity.operations.not_importing()`; decided 2026-11-29 by the user,
  verification round 5: it was saved with the import's change, the
  audit log naming the import, at Basecamp's time, its mentions never
  told).
  **What was typed while they could is saved before an operation
  takes their access away** (decided 2026-11-29 by the user,
  verification round 5: typed just before a move, it was dropped at the
  save a few seconds later): `files.operations.save_typing()` in moves
  to another project and between folders, visibility switches, removing
  a member (their docs) and a project made limited, before the change;
  also, for the docs the people concerned typed in, moving people to
  another organization (`set_organization()`, the Django admin), merging
  organizations, marking another one as the own (`mark_own()`), making
  staff a client (the Django admin, before it saves) and deactivating
  (`activation.deactivate()`), decided 2026-11-29 by the user,
  verification round 5. "Reset sign-in…" doesn't: it ends sessions, not
  what the person may see, so their typing is merged at the save.
  Typing that arrives while such an operation runs isn't in what it
  saves: `save_typing()` merges what's stored when it reads each doc
  (under the doc's row lock), and typing then waits for the rows (busy,
  kept in the editor's connection) until the operation commits; stored
  after it, it's judged at the next save like any later typing, so
  dropped when its typist can't change the doc anymore (found 2026-11-29,
  verification round 11; a fraction of a second of typing from somebody
  losing access: accepted, decided 2026-11-29 by the user).
  `save_live()` saves one doc for other callers (the import's doc
  update). Inside the import too the typing saved before a switch or a
  move is its typist's, now, telling as usual (`save_typing()` leaves
  `importing()`; found 2026-11-29 in verification round 6: it was saved
  as the import's change).
- **Storing writes Markdown** (`collab/ytext.py`): the document
  serialized like the browser's editor would, keeping `Doc.content`
  where the document is what it says and the source of unchanged blocks
  (and its line break at the end), so saving changes only what was
  edited.
- **Edits from elsewhere** (the API, the CLI, a tick): the Markdown parsed and applied as a deep diff to the stored
  state (`biwak/richtext/diff.py`: attributes such as a tick set,
  lists recursed into, text diffed by characters around mentions,
  images and breaks; a merge by Yjs, so unsaved typing stays except in
  a block the edit deletes), sent to the open editors after the commit,
  saved at once. **Restoring a version** restores it exactly: what was
  typed and isn't saved yet is saved first, as its typists' (a version
  by the version rules, so it's kept in the version before), then the
  old text replaces the state's, in the open editors too (decided
  2026-11-29 by the user, verification round 6: applied as a diff, it
  kept others' typing and lost typing in a block it removed), and
  stored as the version has it, its line breaks at the end and the
  source of every block (`_save()`'s `exact`, when the merged document
  means it; decided 2026-11-29, after verification round 6: the
  serializer kept the current text's line break at the end). The
  version's page warns the person restoring when somebody else has
  typing not saved yet ("Bob is editing. Their latest changes stay in
  the previous version.", shortened 2026-12-13 by the user), naming only who may still
  change the doc (`live.may_write()`): the typing of those who can't is
  dropped, not kept (found 2026-11-29, verification round 6: they were
  named). A read-only doc's version page has no restore button (found
  2026-11-29, verification round 6: refused on press). The current version isn't
  restored (`CurrentVersion`): the page has no button for it, a post
  says "That's the doc's current version.", the API answers it with a
  400 (decided 2026-11-29 by the user, verification round 6: it saved
  the typing first and then undid it in the doc). The API's `GET items/{id}/checklist/` lists the boxes of
  the stored text, `Doc.content`, up to 30 seconds behind the typing
  (accepted 2026-11-28); ticking takes either text (`tick_doc()`).
- **Line breaks are LF only** (`biwak/richtext/text.py`).
- **The page:** "Edit" opens the editor (`/docs/<id>/edit/`), "Watch
  live" for who can't edit. A status line (connecting, offline, "Read
  only: you can’t change this doc.", gone; nothing while connected,
  decided 2026-12-13 by the user: "Changes are saved as you type." was
  always there), who else is here, "Save as a
  version", attaching files. Read-only until the first sync: the
  toolbar and "Attach files" show only while one may type (found
  2026-11-29: a file chosen before the first sync was dropped without a
  word; Playwright's `set_input_files` hit that window). The title
  is the text's first line (`files.md`, "Docs"). Without JavaScript the
  page shows the text. Typing `@` lists people as in every field.
- **Read-only** (`Doc.read_only`, staff on the page, `read_only` in
  `PATCH /api/v1/docs/{id}/`, `biwak docs read-only DOC [--off]`): nobody
  edits, staff neither, until staff switch it off; no event; its
  checkboxes can't be ticked, nothing saved as a version or restored
  (`save_version()` too, decided 2026-11-28), comments still can.
- **Frontend:** `frontend/collab.js` is a chunk loaded on the editor
  page only: Yjs, y-websocket (cross-tab broadcasting off), the rich
  editor with y-prosemirror (its undo, per person; the others' cursors
  and names), the toolbar of `editor.md` without the "Markdown" switch.
  Unsent typing is kept in IndexedDB (`connection.md`).

## Running it

- **Development:** `daphne` is in `INSTALLED_APPS` when `DEBUG`, so
  `runserver` serves the websockets; the rspack dev server passes
  `/ws/docs/` and `/ws/live/` on. Without `CACHE_URL` or `REDIS_URL` the
  channel layer is in memory, enough for one process.
- **Tests:** Channels' communicator (`biwak/collab/test_consumers.py`,
  transaction tests), `asgi.py` under uvicorn for the browser tests
  (`CollabTest` in `biwak/test_e2e_collab.py`).
- **Production** (decided 2026-11-20: everything under ASGI, one
  deployment): the `Containerfile` runs granian (`--interface asginl`,
  4 workers). Sync views run at the same time under ASGI, each request
  in a thread of its own (Django's ASGI handler gives every request its
  own `ThreadSensitiveContext`); only the websockets' database calls
  shared one thread per process (Channels' default,
  `thread_sensitive=True` without such a context), so one waiting
  stopped every editor of the process: they run in the pool now
  (`consumers.db()`, decided 2026-11-29 by the user, verification
  round 10; the statement before, that sync views run one at a time per
  worker, was wrong).
  The channel layer uses the Redis of `CACHE_URL` (decided 2026-11-21:
  same host, port and database, scheme `redis://`, no query string,
  `biwak/redis_url.py`; prefix `biwak`), `REDIS_URL` overrides it; one
  is required outside development and tests (an in-memory layer would
  keep editors on different workers apart), also for the cron jobs. The
  layer's Redis reads time out after 10 seconds, above the 5 it blocks
  waiting (redis-py's default of 5 closed every quiet websocket). A
  command on a dead connection is tried again on a new one (three times,
  backing off up to 2 seconds), and connections idle for 30 seconds are
  checked before they're used (decided 2026-12-08, issue #14: after a
  Redis restart each pooled connection failed a websocket once, for
  minutes, since redis-py doesn't retry by default).
  `asgi.py` checks the `Origin` against `ALLOWED_HOSTS`. The ingress
  passes websockets on; stopping a pod makes editors reconnect and
  resync.
