# Access: client visibility and sign-in

**Status:** built (2026-11-20). The rules marked "after the visibility
review" came from the reviews for visibility (2026-11-20) and for
externals (2026-11-21).

The most delicate part of the app: a bug here shows internal content to a
client. One function decides visibility, everything uses it, and tests go
through every entry point (`AGENTS.md`).

## Who sees what

- **Projects are all-access or limited** (decided 2026-11-20, like
  Basecamp):
  - **All-access**: every own staff member can open the project, see
    everything in it and join it with one click: every page of the
    project says when one isn't a member, with "Join", and the projects
    page lists only one's own (and bookmarked) projects, the others under
    "Discover projects" (decided 2026-11-29 by the user,
    `projects-overview.md`).
  - **Limited**: only members see it; staff join by invitation. For
    what not everybody should see (finances, some client projects). Not
    for HR data (decided 2026-12-30 by the user; it said HR here): it
    stays out of Biwak, as limiting hides a project from colleagues, not
    from who runs the servers, the database and the backups. The help
    says so.
  - Admins see the list of all projects, limited ones included, and can
    add themselves, recorded as an event in the project; they don't see a
    limited project's content without joining in the app. The Django
    admin is the exception: "Logged actions"' row data, "Outgoing mails"
    and "Reply tokens" show limited projects' content to admins who
    aren't members (decided 2026-12-21 by the user, verification round
    38, accepted as round 1 decided: admins get what they need to protect
    the data; `auditing.md`). Memberships are read-only
    in the Django admin, so joining always goes through the app and its
    event (after the visibility review). Joining, on the page and through
    the API, takes the projects one can open plus the limited ones the list
    offers (`projects_to_join()`), not archived limited ones.
  - Losing access (removed from a limited project, an all-access project
    made limited, leaving the own organization) drops the person's
    subscriptions in the project and unassigns them from its open to-dos
    (unassigning beyond removing decided 2026-11-29 by the user,
    verification round 5; so does a list hidden from clients, below);
    all through operations
    (`remove_member()`, `update_project()`, `forget_lost_access()` in
    `biwak/projects/operations.py`, `unassign_unseen()` in
    `biwak/items/operations.py`). Open pages and editors check their
    access again.
  - Only own staff remove members, anybody including themselves;
    clients and externals can't leave (decided 2026-11-22: notifications
    cover not hearing about a project, and leaving let them get around
    the organization's decisions about who works on it,
    `organizations.md`).
- **Staff** with access to a project see everything in it.
- **Externals see only their projects** (decided 2026-11-21,
  `organizations.md`): staff whose organization isn't the own one
  (freelancers, other agencies: external organizations, a stored kind
  since 2026-11-28) and staff without an organization
  (individuals) see only the projects they're members of; all-access
  projects open only to the own organization's staff. The own
  organization always exists and admins are always in it
  (`User.is_external`, `User.sees_all_access`, `own_staff()`).
  `Project.objects.accessible_to()` and `notify.people_who_see()` decide
  it, so pages, the feed, search, the palette, the lantern, mails, mail
  replies, the API, the CLI and both websockets follow. Externals are
  assigned and mentioned in all-access projects only as members.
  Integrations (accounts of tools, `integrations.md`, built 2026-12-17)
  reach as externals do (`sees_all_access` is false for them) but
  aren't externals: never assigned, mentioned, in teams, asked or told,
  and admins alone add them to projects.
  - **Externals know all the people of their projects** (decided
    2026-11-21), like staff of a
    limited project: the members and the own staff of an all-access
    project (`knows_people_of()`, `Project.people_q()`), in the `@` list,
    mentions written and read, assignees, subscribers, check-in askees,
    names in histories, mails and the feed (`Project.people_known_to()`,
    `mentions.known_to()`). Nobody outside their projects: the People
    page, person pages and images go by `known_people()`; the activity's
    person filter (and a person's entries on their page) and the
    palette's people by the projects shared as members, as for
    own staff (`people_visible_to()`). Inactive own staff count as the
    project's people (names in histories). **Who acted is always
    named** (decided 2026-11-28 by the user, verification round 3): the
    history, like the feed and the timeline, names who made a change
    also to externals who may not otherwise know them (acting counts,
    like clients seeing who completed a to-do); only the people a change
    is about (assignees, people asked) read "someone" when unknown, and
    who assigned somebody (the API's `assigned_by`: "Someone", decided
    2026-11-29 by the user, verification round 4; the pages don't show
    it), who uploaded an attachment (the API's `uploaded_by`, decided
    2026-12-07 by the user, verification round 19; a row shared into
    another item names who shared it, `specs/files.md`), and who was added to or removed from a project (its "added" and
    "removed" events: the current name by `data["user"]`, "Someone"
    otherwise, the API without the ID; `feed.add_member_names()`,
    decided 2026-11-29 by the user, verification round 5: externals saw
    the names of people removed). The
    old title of a list moved
    out of sight shows in the feed only to own staff. Errors naming
    people by ID say nothing about who exists.
  - Externals don't create projects, add or invite people or manage
    organizations: those forms offer everybody (decided 2026-11-21).
  - **The all-access switch and archiving are own staff's** (decided
    2026-12-17 by the user, verification round 34): switching a project
    between all-access and limited, archiving it and bringing it back
    (`project_ops.can_change_settings()`: the edit form without the
    switch, no "Archive project" in the menu, `PATCH projects/<id>/`'s
    `is_all_access` and `archived` a 403, so `biwak projects update
    --limited`, `archive` and `unarchive`); externals and integrations
    still change a project's name, description and color
    (`can_manage_project()`). The palette offers none of them.
  - **Who manages people** (decided 2026-12-02 by the user,
    verification round 12): "Admins manage staff, staff manages
    externals, and staff manages clients." Admins manage the own team
    (own staff, admins, who is admin); own staff, not only admins, manage
    externals and clients: inviting them (externals into an external
    organization or none), activating, deactivating, renaming, resetting
    their sign-in, resending and withdrawing their invitations
    (`activation.can_change()`, `activation.md`), and their
    organizations: converting, merging, moving people
    (`org_ops.can_touch()`, `organizations.md`). Externals and clients
    manage nobody. From 2026-11-21 admins alone managed externals.
- **Clients** are never covered by all-access: they see a project only
  if they're members, and in it only what is visible to clients.
- **Visible to clients** is a switch on containers (lists, folders), on
  messages, docs and files in the root folder, and on check-in
  questions. Children of a container inherit it and have no switch of
  their own. Off by default: better to show too little once.
- **Comments** on a visible item are visible. No internal comments on
  visible items (decided 2026-11-20: too easy to get wrong).
- **What clients create:** to-dos, comments and messages where they can
  see, and answers to check-ins they're asked; visible by definition.
  Lists, groups (in lists they didn't create), folders, docs and files
  are staff only, through the pages and the API (403; 404 first where the
  place itself is hidden), and clients don't get the forms
  (`ops.can_create()`, after the visibility review). Anything else
  clients change only if they created it (`can_change()`), also what they
  created before that rule. **A former staff member made a client**
  changes of what they created as staff only what clients create
  (to-dos, comments, messages; decided 2026-11-28 by the user,
  verification round 2): `User.staff_periods`, the periods they were
  staff (decided 2026-11-29, verification round 4: `client_since`, the
  last time they were made a client, took what a client made staff and
  client again had created as a client; the user's intent is that they
  lose only what they created as staff), ended by
  `org_ops.made_client()` and started by `made_staff()` (the Django
  admin), backfilled from the audit log's changes of `is_client` (or
  the earlier `client_since`); what they created as a client counts as a
  client's, and their files from their time as staff aren't their
  organization's clients' uploads either (`User.was_staff_at()`).
- **To-dos are shared work:** clients change every field of a visible
  to-do (title, notes, assignees, due date, repeat rule), also of to-dos
  staff created (decided 2026-11-20; `can_change()` covers renaming,
  archiving and trashing, not to-dos' fields). Moving is part of it:
  clients move visible to-dos by dragging, with "Move to…" and through the
  API, only into lists they can see, so a move never hides a to-do from
  them (confirmed 2026-11-21).
- **Assigning:** a client can be assigned only to a visible to-do. Staff
  can be assigned wherever they can see the to-do; assigning someone who
  isn't a member adds them to the project (recorded as added, decided
  2026-11-21, `ops.assignable_people()`). Clients assign members only.
- **Clients learn about the project's members only** (not externals,
  above), not about staff who see the project because it's all-access
  (after the visibility review): subscribers on item pages, the people a
  check-in asks and who hasn't answered (`Project.people_known_to()`).
  People removed from the project who stay assigned to to-dos aren't
  named to clients and externals either: the rows, the to-do's page, the
  API's `assignees` and mails show only the people they may know
  (2026-11-21, after a review: `{% known_in %}`, `known_ids_for()`), and
  filtering by such a person's ID (`todos/?assignee=`, a list's
  `todos/?assignee=`) finds nothing in projects where they may not know
  them (`due.known_assignee()`, 2026-11-28; the pages' filters offer
  clients nobody by name, an ID there is refused). The
  feed API's event data (`mentioned`, `assigned`, `people`, `assignees`,
  by ID) lists only those too (`event_out()`). `unmentioned`, the
  bookkeeping of removed mentions until 2026-12-17, was left out for
  everybody (found 2026-12-02, verification round 13: clients read it
  in the feed and the lantern); a migration removed it from the events
  with the rule (`activity` 0041, 2026-12-17).
  **Pickers** neither offer nor drop them (found 2026-11-28,
  verification round 2: they were named with avatar): the to-do's edit
  form and `PATCH todos/{id}/` (`assignable_or_assigned()`), "Assign…"
  and `todos/assign/` (`assignable_to_all_or_assigned()`: their ID is a
  400 like any unknown one) and a check-in's "People asked" leave out
  those already picked whom the reader may not know (`ops.unknown_to()`),
  and `update_todo()`, `assign_todos(replace=True)` and the check-ins'
  `set_people()` keep them, as the subscribers' modal does.
  Both halves of the rule (after the second visibility review):
  - **People who act in a visible place are shown by name**, members or
    not: comment authors, reactions, presence in the live editor. That
    only happens in all-access projects; limited projects only have
    members.
  - **Clients can't look up people who haven't acted:** the `@` list
    offers members only. When a client writes (pages, API texts, check-in
    answers, mail replies), `mentions.resolve()` and `mentions.update()`
    resolve, subscribe and notify members only; `@Bob`,
    `@bob@example.org` or a guessed `[@x](person:N)` of anybody else stays
    plain text and notifies nobody. When a client reads (pages, titles,
    search, `*_html`, mails), names of non-members show as the label
    written, never the current name, so guessing IDs lists nobody. The
    reader is the request's person (the middleware, also for API tokens)
    or the mail's recipient (`mentions.reading_as()`); without one, texts
    render as for a client.
- **Turning visibility off** hides the content again, including comments
  clients wrote; the question says so.
- **Clients losing sight of to-dos assigned to them are unassigned**
  (decided 2026-11-29 by the user, verification round 5: "people losing
  sight are unassigned from open to-dos they can't open any more"; built
  for hiding 2026-11-29): hiding a list, and moving to-dos into an
  internal list ("Move to…", the selection's "Move…", dragging, the API,
  the CLI), take whoever can't open them any more off the open ones,
  trashed ones too, through `unassign()` (an "unassigned" event each by
  whoever hid or moved them, nobody told; `ops.unassign_hidden()` in
  `set_visibility()` and `move_todos()`). Completed to-dos keep them, as
  everywhere, until they're reopened (`reopen()` unassigns the same way,
  decided 2026-12-02 by the user, `todos.md`). Showing the list again doesn't bring the assignments back.
  Inactive clients are judged as if active. No data migration for
  clients assigned in internal lists before (decided 2026-11-29 by the
  user). Assigning takes the list's lock first (`assign()` through
  `_locked_todo()`, `update_todo()` and "Assign…" before it), as hiding
  takes it before it unassigns: a client assigned at the same moment
  waits and is refused, or is seen and unassigned (verification round 7,
  2026-11-29: they stayed assigned to the internal to-do). Refused, the
  API says "Ada can't be assigned to this to-do." with a 400 (it was a
  500, on creating an untranslated 400). Subscribing others ("Manage…",
  `POST items/{id}/subscribers/`) decides on the item read again under
  its root's lock (`share()`; verification round 7: a client was
  subscribed to an item made internal meanwhile): "Cleo can't be
  subscribed to this.", the form's error, a 400 in the API.
- **Reactions follow the item like comments** (decided 2026-11-29 by
  the user, verification round 5): reactions made while it was internal
  show when it's shown, like the comments written meanwhile; the
  question doesn't count them ("12 to-dos and 34 comments", not
  reactions), and they aren't asked about separately.
- **Moving internal to-dos into a visible list** asks first, like the
  switch (decided by the user 2026-11-28, verification round 1; before,
  they and every comment written while internal were shown without a
  word): `visibility.shown_by_moving_into()` counts the internal to-dos
  going into a list clients see, their comments and the clients of the
  list's project (`clients_of()`), and `shown_note()` (`biwak/items/views.py`)
  says "Makes 2 to-dos and 5 comments visible to 3 clients.", also
  with no clients yet (like the switch: staff prepare). The entry
  points:
  - "Move to…" of one to-do and the selection's "Move…" show it in the
    dialog (`items/across_form.html`'s client banner, a destructive
    button) and ask again (`Confirming`, `confirmed` set to the
    target), like "Move to…" of lists to another project.
  - Dragging stays within a list (a list's groups, the board's
    columns), so it never asks; the posts behind it
    (`/todos/<id>/move/`, `/lists/<id>/todos/move/`) answer 400 with the
    sentence unless they send `show_to_clients=1`.
  - The API (`todos/<id>/move/`, `lists/<id>/todos/move/`,
    `todos/move/`): 400 with the sentence and "Send “show_to_clients”:
    true to move them anyway." unless `show_to_clients: true`; the CLI's
    `biwak todos move --show-to-clients` (0.77.0). Older CLIs get the
    400 for such moves and can't say so: they update (`MINIMUM` stays,
    every other move works).
  - Moving a top-level item to another project keeps its switch, so it
    shows nothing internal; who would newly see something visible is
    asked about already (`new_clients()`).
  - **Arriving internal in another project takes the past out of
    clients' sight** (decided 2026-11-28 by the user, verification
    round 2): `move_to_project()` of an internal item and
    `move_todos_to()` into an internal list of another project set the
    earlier events of what arrives internal to `is_client_visible`
    False (`ops.hide_past()`), so showing it there later doesn't give
    the new project's clients what the old one's saw. Arriving visible
    keeps the past (it asks first, above).
  - **Visible to-dos into another project's visible list** (the
    selection's "Move…", a new list made visible too, and the API's
    `todos/move/`) ask the same way when clients there didn't see them,
    as `new_clients()` (decided 2026-11-28): they count as shown, and
    the sentence's clients are everybody who sees something new.
  - **Internal folders, docs and files into a folder clients see** ask
    the same way (decided 2026-11-28):
    `visibility.shown_by_moving_items()` counts what's shown (the items
    and what's in them, not drafts or the trash) and its comments,
    `shown_items_note()` says it, for one item the switch's own sentence
    ("Makes it, 2 items below it and 1 comment visible to 3 clients."),
    for several "Makes 3 items and 1 comment visible to 3 clients.".
    "Move to…" (`files.library.item_move`) and the selection's "Move
    to…" (`files_move`) ask in the dialog (`Confirming`, `confirmed` set
    to the folder). Dragging tiles posts to `files_move` with `dragged`:
    instead of moving, the answer has the sentence and `X-Asks` (not an
    error status, which the console would log), and `frontend/files.js`
    opens the selection's "Move to…" with `?folder=`, which asks right
    away. The API's `items/<id>/move/` answers 400 with the sentence
    unless `show_to_clients: true`; the CLI's `biwak folders move
    --show-to-clients` (0.79.0).
  - **Restoring from the trash into a place clients see** asks the
    same way (decided 2026-11-28 by the user, verification round 2: a
    to-do trashed from an internal list shown since came back with its
    comments without a word): `visibility.shown_by_restoring()` counts
    the item and what comes back with it (not drafts) and their comments
    when it comes back visible to clients who didn't see it when it was
    trashed (decided 2026-11-28 by the user, verification round 3: a
    to-do trashed while visible came back without a word after its list
    moved to another project): none did when its `trashed` event was
    internal (none counts as internal), else the clients of the project
    it was in then (`visibility.clients_then()`: the first `moved` event
    after trashing, of it or what it's in, names that project; its
    members now, as `new_clients()`). The question counts the new
    clients. `restored_note()` says it in the moves' sentence. The
    trash page's "Restore…" opens the question (a modal, also a page;
    a post without `show_to_clients` asks too, `RestoreForm`); the
    API's `items/<id>/restore/` answers 400 with the sentence and its
    `send` (`Refused`, like the other questions, decided 2026-11-28)
    unless `{"show_to_clients": true}`. The CLI has no restore command.
    Answering a check-in occurrence whose answer is in the trash
    restores it and asks the same way (decided 2026-11-28 by the user,
    verification round 3, `checkins.md`): the form, the API's
    `show_to_clients`, the CLI's `--show-to-clients`; a reply by mail
    is refused. That's staff's answering: a client's answer stays in the
    trash and they answer anew, told nothing about the old one (decided
    2026-11-29 by the user, verification round 4: restoring is staff
    only everywhere).
  Visible to-dos into an internal list ask nothing and say nothing,
  like the switch: hiding is one click (decided 2026-11-29 by the user,
  verification round 4; they said what they hid and asked again from
  2026-11-28 on, the selection's "Move…" and "Move to…" of one to-do).

## One check

`Item.objects.visible_to(person)` and one object-level check
(`item_for()` for views and the API), used by every view, the feed,
search, notifications, mail replies, the API and exports. No view
filters on its own. Tests go through every entry point as a client and
as staff, including items moved between visible and internal containers.

**Stored, not computed on read** (decided 2026-11-20): each item stores
its effective visibility (`biwak/items/visibility.py`), so the check is
a plain filter on a column plus project access, with no recursive query
on the hot path.

- Recomputed for the subtree whenever a switch changes, an item moves or
  is created, in the same transaction. Creating and moving lock the
  top-level item's row (`locked_root()`, decided 2026-11-28,
  verification): one racing a switch reads its result, or the switch
  waits and recomputes what it added. Adding to-dos from a text too
  (`add_from_text()`, verification round 4, 2026-11-29: it stored the
  list's switch from the instance in memory). A move locks the root it
  leaves too, both in pk order (`lock_roots()`, `ops.lock_lists()` for
  to-dos; verification, 2026-11-29: a switch of the list a to-do, or the
  folder a doc, just left stored it visible inside an internal one).
  All of it under the project's lock ("One lock per project" below).
- **Decided under the locks** (verification round 7, 2026-11-29): what
  a request decided on is read again once the operation holds its
  locks. The switch reads its item again under its root's lock: moved
  into a folder meanwhile it's refused ("It was moved into a folder
  meanwhile: the folder decides who sees it.", a 400 in the API; a doc
  shown on the old instance was stored visible inside an internal
  folder), moved to another project it's refused (`ops.MovedAway`;
  switched there until verification round 10, 2026-11-29). Moving to
  another project takes the switch from the locked row (a list hidden
  while it moved stayed visible in the new project). Whether a move
  shows clients something is asked before the locks, on what the
  request read; under them the operation compares that with the locked
  rows (`ops.refuse_shown()`, the request's instance against the row):
  turned visible meanwhile, the move would show what nobody was asked
  about, so it's refused ("It was shown to clients or hidden from them
  meanwhile: nothing was moved.", the form's error, a 400 in the API;
  sending it again asks the question; the API's explicit
  `show_to_clients: true` goes ahead, it says to show it whatever it
  shows: `ops.shown_anyway()`, decided 2026-11-29, verification round
  8). Turned internal meanwhile, a
  staff member's move goes ahead (hiding asks nothing); a client's move
  into a list hidden meanwhile is refused the same way, since it would
  hide their to-do from them. Compared: the target list of to-dos
  (`todos.md`), the folder and the moved item of folders, docs and
  files (`files.md`), the item moved to another project, the trashed
  item a restore brings back (its list or folder shown meanwhile:
  "…nothing was restored."; moved meanwhile to a project with other
  clients, who'd see it new, it was compared the same way, verification
  round 8, 2026-11-29; since round 10 anything moved to another project
  meanwhile is refused, `ops.MovedAway` below).
  Creating and moving into something moved meanwhile to a project the
  person can't open is refused (`ops.refuse_moved_away()`, "This isn't
  here anymore…"), and so is a client's to-do created (or added from
  text) in a list hidden from them meanwhile: created internal, it was
  hidden from them; and a doc, file or folder moved (into a folder or
  to the top) or switched after it moved meanwhile with what it's in to
  such a project (decided 2026-11-29, verification round 8).
  A client's edit, completion, reopening or drag of a to-do (also
  within its list) is refused when they don't see it under its list's
  lock (`_locked_todo()`, `move_todos()`: `refuse_unseen()`, `ops.Gone`;
  found 2026-11-29, verification round 9: a list hidden at the same
  moment, the change went through on the old instance). An edit of a
  message or a file is refused the same way when the editor doesn't see
  it under the lock, trashed or hidden meanwhile (`update_message()`,
  `update_upload()`: `refuse_unseen()`, `ops.Gone`, the refused page, a
  410 in the API; found 2026-12-21, verification round 38: the page's
  edit committed). A check-in answer's too, edited or a box of it ticked,
  when it or its question was trashed or hidden (`update_answer()`; found
  2026-12-22, verification round 39: the tick went through, with an
  `edited` event). Refused before any conflict: who has the form open
  and who changed the text when are for those who still see it (`tick()`
  for every kind, `answer()`; found 2026-12-22, verification round 39: a
  client heard "Changed by Ada a moment ago." of an internal edit).
  Staff's edits of a to-do (its form, the API, "Due date…" and
  "Assign…"), a folder or a check-in question are refused the same way
  (`update_todo()`, `assign_todos()`, `update_folder()`,
  `update_question()`; found 2026-12-22, verification round 39: saved in
  the trash, with an `edited` event); completing one trashed meanwhile
  stays as decided (`todos.md`, "Ending"). So are pinning and unpinning
  a message (`pin_message()`, `unpin_message()`; found 2026-12-22,
  verification round 39: an event on the trashed message), reopening a
  to-do, marking it obsolete and "Keep open" (`reopen()`,
  `mark_obsolete()`, `stale.keep()`), pausing and resuming a check-in
  question and a folder's order (decided 2026-12-22 by the user,
  verification round 39). A client
  trashing what they created is refused when it was hidden from them
  meanwhile (`trash()`, `ops.Gone`; decided 2026-12-22 by the user,
  verification round 39); in the trash already, nothing happens. A
  comment locks
  its item's root and reads the item again: trashed meanwhile, or out
  of the author's sight, it's refused (`ops.Gone`, nobody subscribed;
  pages keep the text, mail replies are answered "no access", the API
  410), and the API answers from the item read again (it said "visible
  to clients" for a to-do hidden meanwhile). A move to another project
  refuses something trashed meanwhile (`ops.Gone`; the merge moves
  what's in the trash on purpose, `trashed=True`); trashing or
  restoring an item deleted for good meanwhile is `ops.Gone` too (an
  `IndexError` before).
  **One lock per project** (decided 2026-11-29 by the user, replacing
  the one order of row locks of verification rounds 6 to 9). Requests
  run at the same time, and many operations read, decide, then write
  (who sees what, archived or not, where a folder is): interleaved
  without locks, they stored wrong results, worst of all leaks. Row
  locks guarded that, but they need one global order, every new
  operation was a new chance to get it wrong, and every round found
  another deadlock. So every operation that writes in a project takes
  that project's lock first, before any row lock or write
  (`biwak/projects/locks.py`: `pg_advisory_xact_lock(NAMESPACE,
  project_id)`, two ints, a constant namespace). It's PostgreSQL's
  transaction-level advisory lock: held until the commit or rollback (a
  rollback to a savepoint releases what was taken after it), released
  by PostgreSQL itself, and it works behind PgBouncer in transaction
  mode: nothing session-scoped, no `SET`, nothing beyond the
  `application_name` the audit log keeps (`auditing.md`). Our own small
  helper, no dependency (django-pgware's advisory locks are
  session-scoped). A lock held already costs no query.
  - **Where:** in the operations, which every entry point calls (pages,
    API, CLI, mail replies, the importer, jobs), not in a middleware:
    the helpers locking what an operation changes take it first
    (`lock_projects_of()` in `lock_lists()`, `_locked_todo()`,
    `visibility.lock_roots()`, `locked_root()`, `_lock_docs()`,
    `_lock_parent()`, a doc's `_locked()`, `save_live()`), creating
    takes it in `create_item()`, and operations without such a helper
    take it as their first line. `record()` takes it too, for an
    operation that didn't (an error in tests if it wrote before).
  - **Where an item is now** (`lock_projects_of()`): the project of the
    request's instance locked, the item read again under it. Found in
    another project (moved meanwhile), it's refused (`ops.MovedAway`, a
    `Gone`: "It was moved to another project meanwhile: nothing was
    changed.", 410 in the API and on pages): what the request decided on
    was the old project, and locking the new one out of id order
    deadlocked, with copies too (decided 2026-11-29 by the user,
    verification round 10, replacing the one exception to the order).
    Passed an id (the request read no project: a live save, an upload
    into a doc, a list a to-do is created in, a reply by mail, which
    follows its item, decided 2026-11-29 by the user after verification
    round 10, `notifications.md`), its project is read,
    locked and read again; moved meanwhile, the new one is locked too:
    waiting when it's higher than all the operation holds, else only
    without waiting (`Busy` if somebody holds it). The order check covers
    these like any other lock.
  - **Across projects:** moving to another project, moving to-dos into
    another project's list, copying a list, a template's copy, merging,
    the selection's "Move…" (with a new list) take all their projects'
    locks at the start, in id order. A new project's lock is taken once
    it's saved (`lock_created()`: nobody else knows it yet), the
    template's before it (`create_project(template=…)`).
  - **People's access** (another organization, merging organizations,
    marking the own one, deactivating, activating, the admin's saves of a
    person or of the own organization, withdrawing an invitation, an
    organization created or changed with people moving into it, saving
    their typing before, inviting somebody waiting to be activated)
    changes it in every project they see: these
    lock those projects in id order (`lock_access()`): their
    memberships' projects, the docs they typed in and didn't save, the
    projects of the open to-dos assigned to them (unassigning takes them
    off those they can't open any more, members or not: found 2026-12-02,
    the risks of verification rounds 12 and 13, a `LockOrderError` after
    the rows' locks), and
    every all-access project when own staff are involved (now, or
    becoming it); with the operation's own projects in the same order at
    the start (`lock_access(projects=)`: inviting takes the invitation's
    projects with the projects of the people it activates, found
    2026-11-29, verification round 11: locked after them, a deadlock with
    a move). No global lock (decided 2026-11-29 by the user,
    verification round 10: every project lock took it shared, so one
    `lock_everything()` queued behind a long-held project lock stopped
    the writes of every project). The set is read before the locks and
    may grow until they're held, so: the projects locked, then the
    people's rows (`FOR UPDATE`: adding a member locks its person's row
    after the project's lock), then the set read again;
    grown, everything is rolled back to a savepoint taken before and
    taken again with both sets (taking the missing ones on top would wait
    for a project lock while holding the people's rows, which a
    membership being added there waits for). Taken again for the same
    people later in the operation (activating somebody an invitation or
    "New project" activates, saving their typing), nothing more is locked
    but their rows: every membership, typing and assignment of theirs
    waits for those rows, so what their set gained since holds nothing of
    theirs (an all-access project created meanwhile), and its lock would
    come after rows and writes (decided 2026-12-07, verification round
    19: inviting own staff waiting to be activated locked an all-access
    project created meanwhile out of order). A project made all-access
    isn't in that set until it commits (not even read under the rows), so
    making one all-access locks the rows of the people it decides on,
    those asked on its check-ins (`checkins.asked_sight(lock=True)`, after
    its lock): an access change of theirs waits for it and then finds the
    project in its set, or it waits for the access change and reads them
    as they are after it (found 2026-11-29 after verification round 10:
    somebody moving to an external organization meanwhile was subscribed
    again, somebody becoming own staff wasn't). Making one limited needs
    nothing more: it's in the set of everybody seeing it, they meet at its
    lock. An organization's people as a whole (merging it, marking the
    own one, changing its kind, deleting it) are read after locking its
    row (`FOR UPDATE`; `lock_access(organizations=)` after the people's
    rows, then the people read again; marking the own one reads which is
    the own one again after the locks, and takes them again with one
    marked meanwhile, found 2026-11-29, verification round 11), and who
    moves into one (moved, the admin's save or adding, an invitation
    creating them) locks its row
    `FOR KEY SHARE` after their own and reads it again (an invitation
    locks the rows of every person of the round who has an account
    before, in the same statement as those of the people waiting to be
    activated, `lock_access(rows=)`, and "New project" those of the
    people picked too, all before writing the project: found
    2026-12-04, verification round 16, and 2026-12-05, round 18,
    deadlocks with a merge)
    (`org_ops.lock_joined()`): merged or deleted meanwhile, "…was merged
    into another one or deleted meanwhile."; made the own one or no
    longer, `Busy` (the projects locked were chosen by it); another kind,
    the fit is checked again (found 2026-11-29 after verification round
    10: the foreign key is checked only at the commit, so a merge read
    the people without somebody moving in at the same moment, and a
    client moved into an organization made external, or by a staff
    member into one marked the own). Merging, changing an organization
    (its kind, its domains), its sign-in and deleting it (found
    2026-12-04, the risks of verification round 16: deleting one merged
    meanwhile "succeeded", deleting nothing) decide
    on the organizations read again under their rows' locks
    (`org_ops.read_again()`; changing it after the locks of the people
    it changes, if any; the domains and the sign-in found 2026-12-03, the
    risks of verification round 14): merged or deleted meanwhile, the same
    refusal; the target made the own one meanwhile, `Busy`; the own one
    (now) isn't merged away or given another kind (found 2026-11-29,
    verification round 11: a target merged meanwhile was an
    `IntegrityError` at the commit). Deactivating locks every
    active admin's row in the same statement (the last admin); so do the
    operations that may deactivate on the way, withdrawing an invitation
    and the admin's save of a person, in their first `lock_access()`
    (found 2026-12-03, the risks of verification round 14: withdrawing
    took the admins' rows after the invitee's, a deadlock with a
    deactivation of the invitee). The admins' rows are locked `FOR NO KEY
    UPDATE` (with the people's, one statement in id order; then the
    people's `FOR UPDATE`): enough for the last admin, as every change of
    an admin's row waits for it, while a foreign key's check (`FOR KEY
    SHARE`) doesn't. The rule: a row the operation only needs kept as it
    is gets `FOR NO KEY UPDATE`, never `FOR UPDATE`, because rows pointing
    at it are written under other locks, their keys checked only at the
    commit (decided 2026-12-07, verification round 19: an admin adding or
    inviting a person locks their row, then names itself in the
    membership and the event, `FOR KEY SHARE` on its row at the commit; a
    deactivation of that person by another admin held the admins' rows
    `FOR UPDATE` and waited for the person's, a deadlock with "New
    project", the invite page and invitations). Ending somebody's access
    (deactivating them, also through the Django admin's save or a
    withdrawn invitation, and resetting their sign-in) locks the rows it
    deletes before anything else, after the values' locks only
    (`locks.lock_sign_in()`, `FOR UPDATE` per table in id order): their
    API tokens (decided 2026-12-08 by the user, verification round 20:
    every request of a token updates its row first and then waits for
    project locks and rows, the person's own too; deleting the tokens
    after the deactivation's locks was a deadlock, a 500), and the rest
    of their sign-in: authenticators, calendar links, push devices and
    sessions (found 2026-12-08, the risks of verification round 20: a
    new calendar link, a device changing hands and a sign-in recording
    its authenticator's use each held a row it deleted and then waited
    for the person's). Their own
    request finishes first; one waiting for the deactivation finds its
    token gone and is refused (401). A transaction holding sign-in rows
    already (its request's API token written, the day's first use,
    `locks.token_written()`; or another person's locked before) locks
    more of them without waiting (`NOWAIT`): somebody holding one, it's
    "busy, try again" (found 2026-12-09, verification round 22: two
    admins' first requests of the day resetting each other each held
    their own token's row and waited for the other's, a deadlock; the
    token is written before the request knows what it changes, so no
    order can include it, and locking all of the person's sign-in there
    would lock five tables on every day's first request). Requiring single sign-on of people
    (`sso.enforce_required()`: switching an organization to it, changing
    its domains, moving somebody into it on the pages, the API or the
    Django admin, merging into it) deletes and cuts the same rows, so it
    locks them first the same way (decided 2026-12-08 by the user,
    verification round 21: their own request, or a sign-in recording its
    authenticator's use, deadlocked with it): the people moving in, or
    all the organization's people before its row
    (`org_ops.lock_sign_in_of()`; the Django admin's save when the form
    requires it or the organization does as stored, which the operations
    read: found 2026-12-09, verification round 22, allowing it while
    marking the organization the own one locked them after the rows). Read before the locks, somebody who
    joined meanwhile, or an organization that came to require it
    meanwhile, is "busy, try again" (`org_ops.check_sign_in_locked()`);
    under `CHECK_LOCK_ORDER` `enforce_required()` without their sign-in
    locked in the operation is a `LockOrderError`. Making an API token, a
    calendar link, a push device, an authenticator app or a passkey
    (`signin.lock_own_sign_in()` before allauth adds them; decided
    2026-12-09 by the user, verification round 23: allauth inserts them
    locking nothing, their key waited for a sign-in reset only at the
    commit, and they survived it) locks the person's sign-in rows (a
    device's former owner's too), then their row `FOR NO KEY UPDATE`, and
    refuses inactive people (`accounts.models.lock_active()`; decided
    2026-12-08 by the user, verification round 21: rows made by a request
    that waited for the deactivation were left over); a calendar link is
    refused too where single sign-on is required by then. Signing in
    locks the person's sign-in rows the same way before their row: by
    code when the code is entered (`signin.ConfirmLoginCodeView`), with
    the app or a passkey at the authenticator, through Google or
    Microsoft once allauth knows whom (`pre_social_login`), and
    `AccountAdapter.pre_login` for every way (found 2026-12-10,
    verification round 24: signing in wrote `last_login` and then
    deleted the person's expired sessions, which a reset or deactivation
    had locked first, waiting for their row; a deadlock, the reset or
    deactivation a 500). Then it reads the person again under their row
    (`adapters.read_again()`, in `pre_social_login` and `pre_login`): one
    deactivated meanwhile is refused as an inactive account is (allauth's
    "account inactive" page, Google's and Microsoft's "no active
    account"), an account deleted meanwhile too (found 2026-12-11,
    verification round 25: the sign-in went on with the person read
    before, signed in after the deactivation's after-commit run and again
    in the same browser once activated; a first Google sign-in by address
    even saved them active again). A code entered while the invitee's
    invitation is withdrawn, the account deleted, is answered as an
    address without an account: back to asking for a code (found
    2026-12-11, verification round 25: a 500 writing `last_login`). A web request
    whose session or API token a sign-in reset ended is refused there
    too, once it has the person's lock (`locks.check_actor()` at the
    person's row, below, `SignedOut`; decided 2026-12-09 by the user,
    verification round 22: what the person's own request made while
    waiting for the reset survived it). Since a request
    writes its API token at most once a day (decided 2026-12-08 by the
    user, verification round 21, `api-cli.md`), most requests don't wait
    for a deactivation at the token's row; the operations judge their
    actor before the locks, so a web request is judged again at its
    operation's first project lock (`locks.check_actor()`, one query),
    and again at its first lock of a person's or an organization's row
    (`FOR UPDATE`, `FOR SHARE` or an `UPDATE`; resetting, deactivating or
    moving somebody, the sign-in setting and the person's own settings
    take no project lock; `locks._judge_at_peoples_rows()`, an execute
    wrapper on every connection; decided 2026-12-09 by the user,
    verification round 22: such a request answered 200 with its token
    gone): the person inactive by then, its API token gone (a
    deactivation, a sign-in reset) or its session ended (a sign-in reset;
    decided 2026-12-09 by the user, verification round 22), it's refused,
    nothing written (`locks.SignedOut`: the API's 401, a page's 403, also
    in htmx and modal requests: "Pia has been deactivated.", or "You have
    been signed out meanwhile. Please sign in again." when a sign-in reset
    ended the session). A session ended while its request ran (a
    deactivation, a sign-in reset, signing out elsewhere) isn't saved again
    (`accounts.sessions.SessionStore`): the request's answer stands, the
    next one is signed out (decided 2026-12-09 by the user, verification
    round 23: `SESSION_SAVE_EVERY_REQUEST` failed to save it, Django's 400
    `SessionInterrupted`, for refused requests instead of the 403 page and
    for committed ones with their change kept); only then: a session still
    there failing to save (a lock timeout, a lost connection) raises as in
    Django (found 2026-12-10, the risks of verification round 24: every
    failure was swallowed). Such a request is answered without setting the
    session's cookie (`accounts.sessions.SessionMiddleware`; found
    2026-12-11, verification round 25: Django set the ended key's cookie
    again, over the new session a sign-in in another tab had made by
    cycling the key, signed out right after signing in). Creating a project takes no lock a
    deactivation holds: such a request waits only for the person's row
    (its membership's key) and finishes after it, a new project with its
    creator inactive, as a session's request always could. The order check makes it the first
    lock of the operation (`LockOrderError` after a project lock, a row
    lock or a write; taken once per transaction). The jobs
    writing in many projects work per project, each in a transaction of
    its own: the stale to-dos' warnings (chosen under the lock),
    clearing them, the projects' activity times (`recompute_activity()`,
    skipping a project somebody holds; for one project too, as the
    import needs). Removing a member and making a project limited concern
    one project: its lock.
  - **Values that stay unique** (decided 2026-12-04, the risks of
    verification round 16: organizations' and teams' names and domains
    were checked unlocked, one name twice was a 500, one domain went to
    two organizations): creating or changing an organization or a team
    locks the name and domains it's about to get
    (`locks.lock_values()`: advisory locks of their own namespaces on
    `hashtext(lower(value))`, in key order, `org_ops.lock_names()`,
    `team_ops.lock_name()`), first in the operation, before any project
    lock, row lock or write, and checks under them. Nobody waits for them
    holding anything else, so they close no cycle; an invitation or a
    move creating an organization takes them before its project locks,
    an invitation those of all its new organizations at once (one by
    one, two naming them in opposite orders deadlocked). People's
    addresses too (decided 2026-12-04 by the user, verification round
    17: two invitations of the same two new addresses deadlocked at the
    email index): an invitation, "New project" with invitations,
    withdrawing an invitation (found 2026-12-05, the risks of
    verification round 18) and the Django admin adding a person or
    changing an address (the old one and the new one: found 2026-12-07,
    the risks of verification round 19, an invitation read the old one
    taken and created somebody new there without the row's organization)
    take them
    (`lock_addresses()`) first, before the organizations' names. Several
    namespaces in one operation go in their order (namespace, then key),
    as one call would take them; a request waits for them at most
    `LOCK_TIMEOUT` like for any lock, then "busy" (decided 2026-12-04,
    verification round 17: they're the first lock, so no `lock_timeout`
    was set and a request waited as long as the holder ran). Under
    `CHECK_LOCK_ORDER` (tests) taking them after a project lock, a row
    lock, a write or a higher value's lock is a `LockOrderError`.
  - **Waiting at most 10 seconds** (decided 2026-11-29 by the user,
    verification round 10): a web request waits for a lock at most
    `LOCK_TIMEOUT` (10 seconds; `lock_timeout` set for the transaction
    only, in the statement taking the lock, so behind PgBouncer too),
    then it's answered "Somebody else is changing this right now. Please
    try again in a moment." (`locks.Busy`, 503, a page or the API's
    `detail`; `locks.RefusedMiddleware`). Jobs and the import wait or
    skip (`try_lock_projects()`); websockets never wait. What waited
    long, timed out, deadlocked or skipped a project for 10 minutes goes
    to Sentry with who held the lock (`auditing.md`, "Errors and log
    lines").
  - **Live docs don't wait** (decided 2026-11-29 by the user,
    verification round 10): the editors' saves take the lock without
    waiting (`save_live(wait=False)`); held, nothing is saved and it's
    tried again after the next pause, still due since the first typing
    (also after a failed save; an editor leaving retries for a while).
    `live.prepare()` (connecting, opening the editor) reads only when
    the state is there and needs no change; else it tries the lock: held,
    the state is used as it is, a missing one is `Busy` (the editor
    connects again, close code 1013; the page answers 503). The
    websockets' database calls run in the thread pool
    (`thread_sensitive=False`), not in one thread for all of them: a
    call waiting stopped every editor of the process
    (`specs/collaboration.md`). Nor do they wait for a row lock
    (verification round 11, 2026-11-29: typing's foreign keys waited for
    the doc's row a move held, and the typist's row an access change
    held, a deadlock with its `save_typing()`): their transactions wait
    at most 0.2 seconds (`locks.briefly()`: `lock_timeout`, below
    PostgreSQL's deadlock check), then it's `Busy`, kept and tried again
    (`collaboration.md`, "The websocket"). The reading view and "Tell
    people about it?" save the typing without waiting too, showing the
    live text when busy; `send_mails` saves what nobody's editor saved
    (`save_left()`, skipping busy projects).
  - **Files are stored outside the lock** (decided 2026-11-29 by the
    user): uploading a file, a new version, filing a forwarded mail's
    files, the editor's attachments and a reply by mail's attachments
    (decided 2026-11-29 by the user) store the file first and take the
    lock to create the rows (`files.md`, "Uploading files"). A reply
    locks only its reply token's row before storing (two deliveries of
    one reply wait for each other), the project's lock after.
  - **Jobs** take them where they write, per transaction (asking
    check-ins without waiting, `try_lock_projects()`: a question whose
    project another run or a change holds is skipped and asked by the
    next run, a minute later, as `skip_locked` did before): asking
    check-ins, summarizing them, marking stale to-dos obsolete, telling
    about docs nobody told, deleting drafts and purging the trash, the
    importer through the operations. `send_mails`' jobs skip a held
    project the same way (decided 2026-11-29 by the user, verification
    round 10: they waited, every minute's run queuing behind a long
    import or merge): telling about docs nobody told, summarizing
    check-ins and sending the summaries that waited
    (`ops.try_lock_project_of(job=…)`, also asking check-ins: the
    item's project without waiting, `locks.try_lock_projects_of()`, a
    move meanwhile followed without waiting; skipped when held, and an
    error in Sentry after ten minutes of skipping the same project). The
    outbox's retries take no project locks any more (they forgot
    removed mentions, decided 2026-12-04; reversed 2026-12-17 by the
    user, review of the notification code: a retry goes as built). The stale to-dos' warnings
    (daily) take each project's lock in turn, waiting, and choose its
    to-dos under it (round 10: chosen before `lock_everything()`, which
    held every project while it computed the recipients). An item moved
    to another project meanwhile doesn't stop a daily job (decided
    2026-11-29 by the user, verification round 11, as `ask_due` skips):
    purging the trash and deleting drafts go by id, following the move
    (one moved into a project somebody holds waits for the next run),
    marking stale to-dos obsolete skips it quietly.
  - **What's read again stays:** the refusals above (`Gone`,
    `MovedMeanwhile`, `ShownMeanwhile`, `SwitchMoved`, …) decide on what's
    read under the project's lock, and so do these: trashing what's in
    the trash already does nothing (two trashings at once recorded two
    events); copying a list trashed or moved away meanwhile is refused
    (`ops.Gone`, `refuse_moved_away()`, verification round 9); moving to
    or out of, sharing in and inviting into a project archived meanwhile
    are refused, and so is sharing a to-do whose list was archived
    meanwhile (round 9: it kept its link); adding somebody deactivated
    meanwhile is refused like somebody read inactive, read again under
    their row's lock (`Gone`, "This person has been deactivated: activate
    them first."; decided 2026-11-29 by the user, verification round 11:
    they were added and mailed). The row locks taken after it stay
    where they guard a read-decide-write (lists, roots, `Todo` and `Doc`
    rows; they can't deadlock under the project lock); what was only
    there for the order went: the projects' rows locked last
    (`lock_projects()` takes the advisory locks and reads the projects),
    `lock_project_items()`, the items locked ahead (`_lock_items()`),
    the selection's rows (`_lock_selection()`), the public links' rows
    (`lock_links()`), `lock_todo_lists()` pre-locking every list (it
    reads the lists again under the projects' locks), `lock_roots()`'s
    loop, the lists locked ahead for people's access changes in
    `save_typing()`, a share's loop over its parent.
  - **Subscriptions under the lock** (decided 2026-11-29 by the user,
    verification round 10): subscribing oneself (`subscribe_oneself()`,
    the pages and the API), a list's "Everything" (`set_level_override()`)
    and a question's mail (`checkins.set_mail_mode()`) take the item's
    project lock and check again that the person sees it (`Gone` else:
    404 on the page, 410 in the API); unsubscribing decides
    `StillAssigned` under it, so assigning at the same moment can't leave
    them unsubscribed. Activating is an access change (`lock_access()`),
    so it subscribes to the to-dos assigned to them that they see then.
    A file attached in a live doc is saved in the project the doc is in
    under the lock (the doc moved while the file was stored).
  - **Checked in tests:** under `settings.CHECK_LOCK_ORDER` (on in
    tests) a project lock after a row lock or a write (`INSERT`,
    `UPDATE`, `DELETE`, `FOR UPDATE`/`SHARE`) in the same transaction, or
    a project's lock after a higher one's, raises `LockOrderError` naming
    where the row lock was; so a new operation can't bring deadlocks
    back. A lock taken without waiting is free of the id order (it can't
    close a cycle). Outside projects, before
    anything else: an API token's day of use (`last_used_on`, written
    once a day), the rows ending a
    person's access deletes (`lock_sign_in()`), a mail received and
    its reply token's row (locked alone), an organization created for
    invitations or a move, a Google or Microsoft sign-in's callback
    saving the browser's session and updating the connected account
    before it knows whom it signs in (verification round 24).
- Comments, files attached to texts and events follow their item.
- **Events store whether their item was visible when they happened**
  (`Event.is_client_visible`, after the visibility review): events keep
  the title at the time, assignees and people mentioned, so a to-do
  created internally ("Raise the rate for Cleo"), renamed and moved into a
  visible list mustn't show clients its internal past. Clients see an
  event only if it was visible then and its item is visible now
  (`Event.objects.visible_to()`). An edit merges only into an event of the
  same visibility, so a visible event never takes in internal edits.
  Events from before this rule count as internal. The feed's filter, the
  API's `visible_to_clients` of an event and the feed agree.
  Notifications too: `notify()` leaves clients out of an internal event
  even if the item became visible before it ran, and `mails._deliverable()`
  (item mails and digests) drops a client's notification of an internal
  event. The one exception: a comment posted while its item was
  internal, edited to mention a client once the item is visible, makes
  its `commented` event visible to tell them (decided 2026-12-02,
  verification round 12, `core.md`, "Comments").
- **Drift** is the risk: tests compare the stored value with the one
  computed from the tree after every kind of change, and
  `check_visibility` does the same on real data, daily in `fairy_tasks`,
  mailing admins on any difference. It also lists items in another
  project than their parent (`visibility.check_projects()`; added
  2026-11-29, verification round 6: a to-do created while its list moved
  to another project stayed in the old one, its clients seeing it).

## No clients, no switch

Decided with the user 2026-11-23: the forms creating things (a list, a
folder, a message, uploading files, a check-in, a project link) offer
"Visible to clients" only in projects with a client member who hasn't
left (active, invited or waiting to be activated, decided 2026-11-28;
`Project.client_members()`, also what "visible to N clients" counts),
and in templates, whose visibility is copied
(`Project.offers_client_switch()`). Without it, what's created is
internal. "Show to clients…" in the "More" menu, the tiles' menu and the
palette stays everywhere: staff prepare what a client will see before
inviting them. The API refuses `visible_to_clients: true` there the
same way (decided 2026-11-28, verification round 1; before, it kept
its `visible` options): creating lists, folders, messages (staff),
docs, files, check-ins and project links answers 400
(`api_conventions.refuse_client_switch()`), so the CLI's `--visible`
and `--clients` say so too; its visibility switch
(`items/{id}/visibility/`) stays, like "Show to clients…" (`biwak
items show-to-clients ITEM`, `hide-from-clients`). Showing an internal
item through it asks first, like the page saying what clients will see
(decided 2026-11-28 by the user, verification round 3; before, the
command was the answer, as `--visible` is when creating): without
`show_to_clients: true` it's a 400 with the page's sentence
(`show_texts()`, `visibility.affected()`) and `send`, the CLI's
`--show-to-clients` as the moves'; showing what clients see already
and hiding don't ask, as on the page. Editing a
link keeps its switch, as on the page. Copying a list into a project
without clients makes an internal copy (the page, whose form offers
the switch before the project is chosen) or is refused (the API),
decided 2026-11-28. The selection's "Move…" into "New list" of a
project without clients makes an internal list (decided 2026-11-28 by
the user, verification round 2, `new_list_visible()`). Tests:
`biwak/projects/test_client_switch.py`.

## Making it obvious

Like Basecamp's bright yellow, quieter where it repeats (decided
2026-12-13 by the user, after a review of the interface: the saturated
pill on every row outshone "Overdue" and the titles on Home). The badge
and the banner are a pale yellow tint with dark yellow ink and a thin
dark yellow border, the badge with the tab's `eye` before "Clients"
(`--wb-client-tint-*`, light `#574400` on `#fff5c2`, 8.6:1; dark
`#ffe680` on `#342c06`, 11.2:1). The tab keeps the bright yellow
(`--wb-client-bg`): it's the only marker on an item's page, small at the
window's edge, and a pale tint would vanish against the page.
Yellow stays the clients' alone, never a palette color.

- **For staff only** (decided 2026-12-13 by the user): clients never see
  the badge, the tab or the banner; for them everything they see is
  visible to them, so the markers say nothing (`client_badge` takes the
  viewer from the context, the tab and the banner check
  `request.user.is_client`; the palette's results send
  `visible_to_clients` false to clients; live updates fetch the page
  through its view, so they follow). The API and the CLI's `--json`
  keep `visible_to_clients` (`biwak/test_client_markers.py`); a
  client's CLI doesn't print `[clients]` (decided 2026-12-13 by the
  user, verification round 27, `api-cli.md`). Mails to
  clients don't start with "Clients can see this." either (the
  templates' `to_client`, `build_mail()`; decided 2026-12-13 by the
  user), staff's still do; nor are their digests' to-dos and short
  entries marked "[Visible to clients]" (decided 2026-12-13 by the
  user, verification round 27), staff's still are.
- A badge on everything visible to clients wherever it's listed (lists,
  to-dos, messages, docs, files, search results, the to-dos by date); not
  in the feed and the lantern (`feed.md`).
- **The client tab** (decided 2026-11-21, like Basecamp's): the page of
  something visible to clients shows a slim tab at the window's right
  edge that stays while scrolling, "Clients can see this."
  (`items/_client_tab.html`, `.wb-client-tab`), instead of a banner
  taking a line of the page. No banner above the comment form, and no
  badge in the page's heading next to the tab (decided 2026-12-13 by the
  user: the same state shown twice; rows keep theirs). The check-in's
  answers by one person have the tab too. Forms in
  modals keep the banner (`items/_client_banner.html`): the dialog
  covers the page. Forms on pages of their own (without JavaScript, the
  edit pages of messages, files and check-ins) have the tab (decided
  2026-11-22). On phones the tab starts below the navigation's two rows,
  and the navigation's menus open above it. Editing a project with active client members says
  "The clients of this project can see this." (`clients_see` in
  `project_edit`, `modal_form.html`).
- **Showing to clients asks first, hiding is one click** (decided
  2026-11-21): `GET /items/<pk>/switch/` is the question (a page, a modal
  for `HX-Modal`; an item already visible redirects to itself), saying
  what changes: "Makes this list, 12 to-dos and 34 comments visible to 3
  clients." The text is built per kind by the view (`show_texts()` in
  `biwak/items/views.py`, `visibility.affected()`). It counts neither drafts
  (anybody's, only their creators see them) nor what's in the trash
  (decided 2026-11-21). "N clients" counts the project's active client
  members, invited ones included, deactivated ones not
  (`visibility.clients_of()`, decided 2026-11-28; before, every client
  membership), the same in every such question, the moves' too
  (`shown_by_moving_into()`, `new_clients()`; verification round 2,
  2026-11-28: they counted active clients only, so projects whose
  clients wait to be activated asked about "0 clients" or not at all). The POST with `visible=1`
  shows the item, without it hides it. Staff only (403 for clients).
  The switch is an entry of the item's "More" menu, "Show to clients…"
  or "Hide from clients" (`items/_more_entries.html`, also the tiles'
  "…" menu), not a button on the page (decided 2026-11-22: the user
  wanted it less visible; changing it later through "More" is fine).
  Hiding is one click there without a sentence about what it hides, as
  on the tiles (confirmed by the user 2026-11-22). Creating something
  visible right away ("Visible to clients" in "New list", "New folder",
  a new message, file or check-in) is still offered, in projects with
  clients. Not for docs: a new doc starts as a draft only its creator
  sees and follows its folder; at the top level it's internal until
  shown (decided 2026-11-23 with the user: clients come in after the
  first "Done", whose dialog says how).
- Notification mails about visible items say so in the first line.
- API and CLI output include the visibility (`visible_to_clients`); the
  agent skills, when they come, tell agents to check it before writing.

## Sign-in

No single sign-on as the only way in: not every client has a Google or
Microsoft account (decided 2026-11-20). No passwords: allauth's password
pages answer 404 (`biwak/urls.py`); add them only if somebody really
needs them. **Passwords are never checked** (decided 2026-11-29 by the
user, verification round 6: one set with `changepassword` or
`createsuperuser` opened the admin): `User.check_password()` is always
false and `has_usable_password()` too (allauth would offer to confirm
with it), so no backend signs anybody in with one; the admin's login
page (`/admin/login/`) sends to the normal sign-in with its `next`,
admins signed in go on there, others get a 403 (`signin.admin_login`).
The hash isn't audited (`auditing.md`). Nobody signs up: people are invited (`activation.md`).

**django-allauth** instead of Governance's `django-authlib` (decided
2026-11-20): codes, passkeys, authenticator apps, Google and Microsoft in
one maintained package (`biwak/settings.py`, `biwak/accounts/`).

The ways in, each specified in one place:

- **A code by mail** (allauth's login by code, 10 minutes, single-use):
  everybody, unless their organization requires single sign-on. A code
  works when the mail is read on the phone and the app is open on the
  laptop, which a link doesn't.
- **A passkey** (WebAuthn): a way in alone, not a second factor
  (`two-factor.md`).
- **The organization's identity provider** (Google Workspace, Microsoft
  Entra ID), allowed or required per organization (`sso.md`). The own
  organization allows Google.
- **An authenticator app** is an optional second factor after a code or
  the identity provider, never after a passkey; organizations may
  require a second factor (`two-factor.md`).

**The sign-in page** (`LOGIN_URL`, allauth's code page, our template
`account/request_login_code.html`): the address for a code and "Sign in
with a passkey" right there; single sign-on a little out of the way,
behind "Sign in through your organization" (decided 2026-11-21).
allauth's pages we show (signing in and out, codes, confirming access,
the identity providers' pages) are overridden in `biwak/templates/` to
say things in sentence case like the rest ("Sign in", "Remember me";
`accounts/test_sentence_case.py`).

**The passkey offer** (decided 2026-11-20: once, dismissable;
`biwak/accounts/passkeys.py`): the first page opened after a sign-in by
code leads to `/accounts/passkey-offer/` (and on to where they were
going), unless they have a passkey, dismissed it, or their organization
requires single sign-on. "Not now, don't ask again" and adding a passkey
set `User.passkey_offer_done`, which ends the offer for good; leaving
the page any other way brings it back after the next sign-in by code.
Not after passkey or single sign-on sign-ins, not for API and htmx
requests. Clients get it too.

**Addresses:** everybody's address is allauth's verified primary
address (`User.verify_email()`, also when it changes): allauth confirms
who someone is before adding a passkey (by code, sent only to verified
addresses; with an authenticator app by the app or a passkey,
`two-factor.md`). A changed address replaces the old one (after the second
visibility review): the old one no longer signs in and can be given to
somebody else. Nobody changes their own address (allauth's address pages
answer 404, `sso.md`); admins do (`mail-sending.md`).

**Sessions** (`biwak/settings.py`): in the database, 30 days, renewed
with every request; shorter where single sign-on is required (`sso.md`).
The settings page's "Sign-in" section (`accounts/settings.html`,
`biwak/accounts/signin.py`) shows:

- passkeys (name, added, last used, Remove, "Add a passkey" through
  allauth's flow), the authenticator app (`two-factor.md`) and the
  connected Google and Microsoft accounts (`sso.md`);
- the sessions, this one first: browser and device from the User-Agent,
  and when it signed in (`USERSESSIONS_TRACK_ACTIVITY` is off, decided
  2026-11-21: it writes the session's row on every request); no IP, it
  says little to people (decided 2026-11-25; the admin shows it). allauth
  takes the client's IP from `X-Forwarded-For` behind a proxy, for its
  rate limits and the admin: `ALLAUTH_TRUSTED_PROXY_COUNT` in the
  environment, 1 behind the ingress (without it, it saw the ingress's
  address and counted everybody together); "Sign out"
  on each other one (`session_end`, our view, since allauth only ends all
  others) and "Sign out everywhere else"; "Sign out" in the "Me" menu
  signs out of this browser;
- a link to the API tokens page.

allauth's `/accounts/2fa/…` and `/accounts/sessions/` pages lead there.

**Also:**

- Links in notification mails lead to the item, through the sign-in if
  needed.
- Rate limits on codes per address and per IP (allauth's defaults); no
  response says whether an address exists (`ACCOUNT_PREVENT_ENUMERATION`).
- Deactivated people can't sign in by any way (`activation.md`).
- Staff or client is a property of the person, chosen when inviting
  them (staff by own staff only as externals, `activation.md`) and
  changed by admins; everybody
  can belong to an organization (`organizations.md`), shown for clients
  and externals: "Ada, Example Ltd".
