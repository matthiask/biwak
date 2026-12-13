# Copying lists, moving across projects

Copying a to-do list (into the same or another project) and moving
top-level items to another project. Decided with the user 2026-11-22.
Templates copy lists the same way (`templates.md`).

**Status:** built (2026-11-22).

## Copying a list

- **"Copy…"** in a list's "More" menu and the palette: a modal with
  the target project (the combobox of projects the person can open and
  create lists in; the same project preselected), the new title and
  the dates (below). The title is the list's own; only when the target
  project already has a list of that name (ignoring case; mentions
  compared by the person they name, not their label, as the titles are
  shown: decided 2026-12-11 by the user, verification round 26) it gets
  " (copy)", then " (copy 2)" and so on (decided 2026-11-22); a title
  too long for it is cut before a mention, never inside its syntax
  (found 2026-12-11, verification round 25).
- **Mentions in the title** (decided 2026-12-11 by the user,
  verification round 25): the title field offers `@`, so a copied
  mention shows as a name, not syntax. A mention the list's own title
  didn't have is told as in a new list's title, to the people who see
  the copy in its project; the copied ones aren't told (copying a
  template tells nobody again), nor the description's. All of them are
  stored all the same, the title's, the description's and the to-dos'
  (`mentions.copied()`), silently: search finds the copy by the current
  names its page shows (decided 2026-12-13 by the user, verification
  round 27: found by the stored labels only). They don't count as
  known: a mention of the person typed into the copy later tells them
  (decided 2026-12-13 by the user, verification round 28,
  `notifications.md`). The `@` list is
  the list's (the people who see it): the target project is chosen in
  the same form and the list doesn't follow it, so who is told decides
  by who sees the copy. "From a template…" knows its project: its `@`
  list is a new list's there, following its switch.
- **The open work** (decided 2026-11-22): title, description, groups
  (in order, with their color and "Keep untouched to-dos for a year",
  decided 2026-11-28), open to-dos in order with their notes and checklists
  (unticked as they are). Not completed to-dos, comments, history,
  events, subscribers, reactions, public links.
- **Assignees stay** (decided 2026-11-22):
  those who see the copy in the target keep their assignments; own
  staff and externals who aren't members are added to the target as
  members, also own staff seeing an all-access target already (decided
  2026-11-29 by the user, verification round 5: automatic membership
  only for staff, as assigning does; else making the project limited
  left them assigned to what they couldn't open)
  (with the default notification choice, as assigning a non-member
  does); clients who don't see the copy are left out. The modal says
  who first: "Dan Example will be added to Website.", "Cleo Example
  won't see the copy: left unassigned." Deactivated people stay
  assigned where they see the copy, not subscribed (they can't be) and
  never added as members (decided 2026-11-28, verification round 1: the
  copy failed on them). Who assigned them stays too (`assigned_by`, also
  empty; decided 2026-11-29 by the user, verification round 4: the
  copier became the assigner).
- **Dates:** "Keep", "Move by N days" (due and start dates together),
  or "Remove"; recurrence rules stay.
- **Visibility** is the target's: the copy is internal unless "Visible
  to clients" is ticked in the modal (staff only), which asks first like
  showing to clients does.
- Attachments in notes are copied (new files, not shared rows).
- Through an operation `copy_list(list, project, title, dates, actor)`
  recording one `created` event for the list (not one per to-do) and
  subscribing the copier to the list (API and CLI below).

## Moving to another project

- **Top-level items** (decided 2026-11-22): lists, messages, folders,
  docs and files at the top of their project (anything inside a folder
  moves with its folder, or is moved out to the top first), and
  check-ins with their occurrences and answers (decided 2026-11-29 by
  the user, for merging projects, `merging-projects.md`). "Move to…"
  in the "More" menu offers other projects as targets (where the
  person may create such items); the API and CLI too. Single to-dos
  keep moving between lists of the same project only.
- **Everything comes along:** children, comments, reactions, events
  and history stay with the item (the new project's feed shows them,
  including past events; the old one's keeps a trace, below), checklist
  counts, bookmarks. Public links end (`public-links.md`, decided
  2026-11-28; this line said they keep working).
- **People** (decided 2026-11-22): assignees of open to-dos stay. Those who see the
  item in the target (members; own staff of an all-access project) just
  stay (the people asked on a check-in count as its assignees, decided
  2026-11-29, those who see it now only, verification round 9: staff added, clients who won't see it unsubscribed, kept
  in "People asked" and not asked there, as `checkins.md` keeps them), own staff and externals who aren't members are added as members
  (also own staff of an all-access project, decided 2026-11-29 by the
  user, verification round 5) (the
  default notification choice), clients who don't are dropped with
  their assignments and subscriptions. Subscribers who won't see it
  there are dropped, not added. Deactivated staff and externals
  assigned who wouldn't see it there are added as inactive members and
  stay assigned, for the handover, when moving or merging, not when
  copying (decided 2026-11-29 by the user, verification round 9: they
  were unassigned while active ones were added; `people_plan(inactive=True)`).
  The modal lists both first ("Dan
  Example will be added to Website.", "Cleo Example won't see it in
  Website: they'll be unassigned and unsubscribed."); one rule,
  `ops.staying()` and `people_plan()`.
- **Visibility** becomes the target's top level: the item keeps its
  switch, but if it would become visible to clients of the target
  (who aren't the source's clients), the modal asks first like
  "Show to clients…". Internal stays internal, and its events from
  before leave clients' sight (decided 2026-11-28 by the user,
  verification round 2, `access.md`), also to-dos moved into an internal
  list of another project.
- **Out of a limited project into an all-access one** all staff see
  it there: the modal says so first ("Pitch is limited: all staff will
  see its items in Website."), the API's 400 too, also for to-dos moved
  into a list of another project and for merging (decided 2026-11-29 by
  the user, verification round 9: nothing said so; `opening_note()`).
- **Mentions** of people not in the target stay as text, rendered as
  for non-members (`notifications.md`).
- **Records** a `moved` event in both projects' terms ("moved Launch
  checklist from Pitch to Website"); notifies nobody. **The old project
  keeps a trace** (decided 2026-11-22: hard to find otherwise): a line
  "moved Launch checklist to Website" in its feed, without a link.
- Moving into or out of an archived project is refused.

## How it's built

- **Operations** (`biwak/items/operations.py`): `copy_list()` (with
  `copy_title()`, `open_todos()`, `copy_people()`, attachments copied
  as new files with new keys and the text pointing at them) and
  `move_to_project()` (with `move_people()`, `new_clients()`): the
  subtree's items, events and attachments get the new project, people
  added go through `project_ops.add_member()` (recorded as added),
  dropped assignees through `unassign()` (recorded, telling nobody;
  completed to-dos keep theirs, as when someone is removed from a
  project), dropped subscriptions are deleted, open doc editors check
  their access again. Who stays: `staying(project, visible)`, who sees
  it there (inactive people included: they keep their assignments);
  `people_plan()` decides who is added and dropped.
- **Locked first** (verification round 6, 2026-11-29): the move saves
  the typing in it, then locks the item's row (`ops.lock_lists()`) and
  reads it again before collecting what's in it. Creating a to-do (doc,
  file) in it locks the same row and takes the project from the locked
  row, so one created at the same moment comes along, or waits and is
  created in the new project (it stayed in the old project inside the
  moved list, its clients seeing it; the other order was a 500).
  `move_todos_to()` takes the target list's project under its lock
  too (moved to another project meanwhile, refused since verification
  round 7: who's added and dropped was decided on the old one), and completing a repeating to-do moved meanwhile creates the
  next one in the project it's in now. `check_visibility` lists items
  in another project than their parent (`access.md`). Both projects'
  locks are taken first, in id order, and the projects read again under
  them (`ops.lock_projects()`, as archiving and creating messages and
  public links take them; verification round 7, 2026-11-29: a move into
  a project archived meanwhile went through; one lock per project,
  `access.md`, decided 2026-11-29) and the switch is taken from the
  locked row;
  shown meanwhile, the move is refused (`access.md`, "Decided under the
  locks").
- **Modals** (`biwak/items/across.py`, `items/across_form.html`):
  "Copy…" (`list_copy`, staff) and "Move to another project…" of
  lists, messages and check-ins (`item_move_project`; "Move to…" until
  2026-11-29, `ui.md`, "Menus"), the project as a combobox; folders, docs and
  files at the top keep their "Move to…" (`files/library.item_move`),
  the select becoming a combobox with "This project" (its folders) and
  "Other projects". The menu offers "Move to another project…" for lists, messages
  and check-ins only where there is another project to go to. **Asking** (decided
  2026-11-22): when people would be added or dropped or clients would
  see it, the dialog comes back with the sentences (who is added, who is
  dropped, as a warning; "Makes this list, 12
  to-dos and 34 comments visible to 3 clients.", counting the target's
  clients who aren't the source's) and `confirmed` set to the target;
  submitting it again with the same target does it; changing the target
  asks again; with nothing to say it acts at once. **What it confirms
  is the plan** (decided 2026-11-29 by the user, verification round
  10: confirming the target only, somebody assigned meanwhile was added
  to a limited project unannounced): `confirmed` is the target and the
  plan's key (`ops.move_key()`, `ops.plan_key()`: who's added and
  dropped, the clients who'd see it, all staff seeing it, like
  `MergePlan.key()`), and `move_to_project(key=)` compares it under the
  projects' locks; a plan changed meanwhile (also one with nothing to
  say when asked) moves nothing and asks again with what it does now
  ("Who this adds or drops changed meanwhile: nothing was moved. Check
  again.", `ops.PlanChanged`). Hiding the item meanwhile changes the
  clients who'd see it, so it asks again too. The dialog names
  only people the reader may know ("Bob Example and 1 other person
  won't see it…"). The palette offers "Copy…" on
  lists (staff).
- **The `moved` event** is one event in the target project, its data
  `from_project`, `to_project` and their IDs; shown "moved Launch from
  Pitch to Website", each project named only to people who may open it
  now (`feed.add_projects()`; the API's event data drops the other's
  keys), so clients of the target read "moved Launch to Website". It
  notifies nobody (`notify()`). The trace in the old project is an
  event without item (`title`, `kind`, `to_project`, `to_project_id`),
  so its own staff see it and clients don't; "moved Launch to another
  project" for readers who can't open the target. The history shows the
  project ("another project" for one the reader can't open).
- **Copies** (decided 2026-11-22): the copier creates the to-dos;
  assignees kept are subscribed to their to-dos (assigned means
  subscribed) without being told; mentions in notes stay text and tell
  nobody; the list's view (list or board), the groups' order and the
  repeat count come along. "Move by" moves "repeats until" too, also without a due date (as
  "Due date…" does since 2026-11-28),
  "Remove" keeps it. Lists in the trash don't count for the "(copy)"
  clash, archived ones do; the suffix is in the copier's language.
- **Who** (decided 2026-11-22): "Copy…" is staff only (like creating
  lists), into every open project the person can open, the same one
  preselected; copying an archived list or one of an archived project
  is possible. Moving to another project is staff only
  (`ops.can_move_to_project()`: not offered to clients, 403 on the page
  and in the API, refused by `move_to_project()` and, for to-dos from
  another project, `move_todos_to()`: verification, 2026-11-29), clients' own messages
  too (decided 2026-11-29 by the user, verification round 4: "Exposing
  to more staff is fine. I don't know why clients would need to move
  messages anyway."; before, clients moved messages they created into
  projects they're members of). Items inside a folder get no other projects as targets,
  and the selection's "Move to…" stays within the project. A moved item
  goes to the end of its kind at the target's top level.
- **Wording** (decided 2026-11-22): "Folder or project", "This
  project", "Other projects", "Due dates" with "Keep", "Move by" and
  "Remove" and a "Days" field ("For “Move by”: negative numbers move
  them earlier."), "Gets “(copy)” if the project has a list of that
  name.", "Makes the copy and 3 to-dos visible to 2 clients."
  The "Days" field shows only while "Move by" is chosen (decided
  2026-11-23, like "Due date…" for several to-dos, `handover.md`: a
  form field's `shown_for`, `frontend/shown-for.js`); without
  JavaScript it stays visible.
- **API:** `POST /lists/{id}/copy/` (`project_id`, `title`, `dates`
  keep|shift|remove, `days`, `visible_to_clients`; staff; `@Name` in
  `title` resolved for who sees the copy, mentions the list's own title
  didn't have told, decided 2026-12-11), and `POST
  /items/{id}/move/` with `project_id` (top-level items; a 400 with the
  sentences, people added or dropped and clients who'd see it, unless
  `confirm`; decided 2026-11-22). Since 2026-11-29 (the user,
  verification round 10, like merging projects) `confirm` is the plan's
  key, the 400's `send` value ("Send “confirm”: “KEY” to move it
  anyway."); another key gets the same 400 saying it changed
  meanwhile, also a change under the locks (`PlanChanged`, with the new
  plan and key since 2026-11-29, verification round 11: a plain 400
  without them before); `true` (older CLIs) only gets the 400.
  Copying asks the same about people (decided 2026-11-29 by the user,
  verification round 5: it added members without asking): a 400 naming
  who's added as a member or left unassigned unless `confirm: true`;
  not about clients who'd see it, `visible_to_clients` being explicit,
  as when creating a list. **CLI:** `biwak lists copy LIST --to PROJECT
  [--shift DAYS|--no-dates] [--title] [--visible] [--confirm]`, `biwak
  items move ITEM --to PROJECT [--confirm KEY]` (the key since CLI
  0.97.0; `MINIMUM` stays: older CLIs still move what asks nothing).
