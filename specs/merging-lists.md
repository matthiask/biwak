# Merging lists

Merging one to-do list into another list of the same project: its
groups and to-dos move there, and the emptied list goes to the trash.
For two lists which turned out to be one (an imported list next to the
one people started in Biwak, "Launch" and "Launch tasks"). GitHub
issue #9 ("to do list merge into other list in same project. If
different project, move list there first"); decided by the user
2026-11-29: "like project merges" (`merging-projects.md`).

**Status:** built (2026-11-29).

**Depends on:** `merging-projects.md` (the plan and its key,
`Confirming`, `--confirm KEY`), `todos.md` (moving to-dos, groups,
"Locks"), `archiving.md`, `access.md` ("One lock per project",
"Decided under the locks"), `lists-across-projects.md` ("Move to…").

Marked "(consistency)": decided on the way, 2026-11-29, by what the
rest of Biwak already does, not asked.
Confirmed by the user on 2026-11-29: clients don't merge (as they
don't move or copy lists); a list clients see merged into an internal
one is offered, with the plan's warning; to-dos in the source's trash
move along; the target's watchers aren't notified; no mark on a restored
source, the event in its history says where it went.

## What it does

- **"Merge into another list…"** (German "Mit einer anderen Liste
  zusammenführen…") in a list's "More" menu, right after "Move to…",
  and in the palette ("Merge into another list…"). For staff, own and
  externals, not clients (consistency: moving a list to another project
  and copying one are staff only, `ops.can_move_to_project()`; clients
  don't create lists, so `ops.can_change()` never lets them trash one).
  Offered only where there is a target: **the other active lists of
  the same project** the person sees (`ops.list_merge_targets()`); not
  archived lists (consistency: no to-dos move into an archived list,
  `archiving.md`), not lists in the trash. Not in archived projects or
  templates (consistency: `project.is_quiet`, as project merges and
  moves). The source may be archived (consistency: moving to-dos out of
  an archived list of an active project stays allowed).
- **Another project's list isn't offered.** The modal's field says
  so: "Only lists of this project. For a list in another project, move
  this list there first (“Move to…”)."
- **The modal says first what it does** (the user, "like project
  merges"), before anything happens: a modal like the other forms
  (`form_response`) with the target list (the combobox; lists clients
  see marked "clients can see this", as "Move to…" of a to-do marks
  them). The first submit shows the plan with `confirmed` set to the
  target and the plan's key (`Confirming`), the second merges; the
  button is "Merge", destructive. The plan:
  - what moves, counted: "Moves 5 open to-dos, 12 completed to-dos, 2
    groups and 1 to-do in the trash to Launch." ("Launch tasks is
    empty: nothing moves." for an empty list);
  - **an internal list into one clients see:** the to-dos' visibility
    is the list's (to-dos have no switch), so they become visible, as
    when moving to-dos into a visible list today, which asks with
    `shown_note()`: the same sentence in the client banner, with the
    groups it makes visible too (decided 2026-12-02 by the user,
    verification round 13), "Makes 17 to-dos, 2 groups and 4 comments
    visible to 3 clients." ("Makes 2 groups visible to 3 clients." for
    a list without to-dos; the to-dos not in the trash, open and
    completed; restoring one from the trash later asks as restores do,
    `visibility.shown_by_restoring()`);
  - **a list clients see into an internal one** (consistency: moving
    to-dos into an internal list hides them, `unassign_hidden()` takes
    clients off the open ones; the switch asks nothing when hiding, but
    the plan says what changes): a warning "Launch is internal:
    clients won't see the to-dos of Launch tasks anymore." and, when
    clients are assigned to open ones, "Cleo Example will be
    unassigned." (names only where the reader may know them,
    `_names()`; their `unassigned` events are marked `incidental`
    (`merged` before 2026-12-03), not activity for stale to-dos, decided
    2026-12-02 by the user, verification round 13);
  - "Then Launch tasks goes to the trash, empty."
- **Groups** (the user: appended, order kept): the source's groups
  become the target's last groups, in their order, the same rows (their
  color and "Keep untouched to-dos for a year" kept). **A same-named
  group stays side by side** (consistency: same-named lists stay side
  by side when merging projects; nothing is combined or renamed).
- **To-dos:** ungrouped ones go after the target's ungrouped ones, in
  their order; grouped ones stay in their group. Open, completed
  (obsolete ones too) and **those in the trash** (consistency: project
  merges move what's in the trash; they stay in the trash, restorable
  in the target) all move. Each keeps its comments, reactions, events,
  subscribers, assignees, dates, repeat rule and attachments: only its
  list (and with it its visibility) changes.
- **The to-dos' events:** each gets a `moved` event in the target list,
  as moving to-dos into another list records it, sharing a `batch`
  (the feed shows one line, "moved 17 to-dos", as for the selection's
  "Move…"), its data marked `merged`, which tells nobody (consistency:
  project merges notify nobody, the merge's event says it; moving
  to-dos one by one tells the target list's watchers,
  `notify.moved_in()`). They aren't activity for stale to-dos (decided
  2026-12-02 by the user, verification round 12, `stale-todos.md`).
- **The list's own subscribers** (consistency: a project merge's
  members join the target with their notification choice): those of
  the source who see the target are subscribed to it (automatically,
  an earlier unsubscribing from the target stays), with their level
  for the source (`LevelOverride`, "Everything new" makes them watch it)
  where they have none for the target. Watchers of the target are
  subscribed to the to-dos coming in, as for to-dos moved in
  (`subscribe_watchers()`), without being told.
- **To-dos added from text before the mail** (decided 2026-12-08 by
  the user, verification round 21: the trashed source's `added_todos`
  event told nobody): the adding is carried to the target, since to-dos
  were added there: its event moves to the target and tells its
  watchers (and still those the to-dos mention), once each, the
  source's watchers told already once (`ops._carry_additions()`).
  "Before the mail" (decided on the way): one of the event's
  notifications still waits, or none was mailed and the event is no
  older than a mail waits (`MERGE_AFTER`, 10 minutes); an older adding
  nobody waits for stays with the source, and so does one mailed to
  everybody. Carried also when others were mailed already (digest,
  quiet hours or a failing retry for some; decided 2026-12-09 by the
  user, verification round 23: once anyone was mailed, the rest were
  never told, theirs pointing at the trashed source); those mailed
  aren't told again. Waiting is unsent, unread
  in the lantern, not marked unread, of a person who gets mails
  (found 2026-12-09, verification round 22: one read in the lantern,
  or of a person without mails, was carried days later), and marked
  sent without a mail while unread (`skipped`: the list hidden from a
  client for now), which comes back unread with the to-dos (decided
  2026-12-11 by the user, verification round 25: it stayed with the
  trashed source when nobody else waited). Every such skip, whatever
  its reason (the list hidden or trashed for now, unsubscribing, an
  address that bounced; the notification doesn't say, no reason is
  stored), of someone who sees the source or the target now; not of
  someone who left the project (decided 2026-12-13 by the user,
  verification round 28, replacing round 27's "only while the list is
  hidden from the person at the merge", which lost one skipped while
  hidden and shown or restored before the merge, and counted a client
  removed from the project, telling the target's watchers). Of a person
  who gets mails only, as the unread one (decided 2026-12-13 by the
  user, verification round 29: a skip by unsubscribing of a person
  without mails waited; an address still bouncing at the merge is
  without mails too), and only for 7 days from the adding, at every
  merge (`mails.WAITING_FOR`; decided 2026-12-13 by the user,
  verification round 29: it made the adding wait at any age). The target
  counts too so that a client's adding in an internal list merged into
  one they see still comes back (round 25; chosen on the way). A mail that
  failed and waits for its retry counts as unmailed and waiting
  (decided 2026-12-09 by the user, verification round 22: the retry
  was dropped with the trashed source, nobody was told): the adding is
  carried; the retry itself goes as built (building it again for the
  target was reversed 2026-12-17 by the user, review of the notification code). Carried, the event tells only those
  it hasn't told yet: a reader made a watcher of the target by the
  merge doesn't get it unread and mailed again; nor those with nothing
  of it left (`mails.added_count()`, as `notify.forget_emptied()`): an
  adding emptied by trashing, then merged, tells nobody, also after a
  restore (found 2026-12-10, verification round 24: the target's
  watchers and those forgotten were told after the restore). An adding
  emptied (nothing of it left in its list, its notifications forgotten:
  `notify.forget_emptied()` notes it, `emptied`, not in the API) and
  restored before the merge isn't taken for one not mailed yet: it's
  carried only for those whose notification still waits, and tells
  nobody new, the target's watchers neither (found 2026-12-11,
  verification round 25: carried as not mailed yet, it told everyone;
  decided 2026-12-11 by the user). A watcher
  of the target whose mention was edited out of an added to-do before
  the merge is told as a watcher, not as mentioned (found 2026-12-10,
  verification round 24: `notify.candidates()` left them out as
  `unmentioned`). An internal list merged
  into one clients see carries an internal event: it was internal when
  it happened, the target's clients aren't told (decided 2026-12-09 by
  the user, verification round 23). Who watched the source
  before the adding still counts as watching it (decided 2026-12-09,
  verification round 23: a to-do mentioning them moved out of their
  sight after the merge told them nothing, the merge's subscription to
  the target being later than the mention): the event keeps the lists
  it was carried from (`carried_from`, not in the API), which
  `notify.told_anyway()` asks too, and when it was carried
  (`carried_at`, not in the API): watching the target before the carry
  counts as watching before the mention, a mention edited out (or its
  to-do out of sight) before or after the merge tells a watcher of the
  target alike (found 2026-12-11, verification round 25: after the merge,
  a watcher since the adding was forgotten). A watcher the merge made of
  the target counts for a carried adding only if they watched the source
  before the adding, as `carried_from` asks (decided 2026-12-11 by the
  user, verification round 26): one subscribed to the source after the
  adding isn't told, nor told anyway when a mention of them is edited
  out; `carried_at` is when the merge began, before its subscriptions.
  The carry tells after the merge's commit, under the event's row lock,
  read then (found 2026-12-11, verification round 26: read unlocked, a
  trashing emptying the adding meanwhile left the target's watcher a
  notification, mailed after a restore): what changes who's told of the
  adding (its to-dos trashed or moved, a mention edited out) locks the
  row too, waits and forgets what was written, or came first and is
  read. A carried adding counts only the
  to-dos that came with the merge (decided 2026-12-10 by the user,
  verification round 24: one moved into the target before, whose
  watchers were told "moved in", was counted again): those of the
  adding elsewhere then (`not_carried`, not in the API) count only
  where they mention the reader (`mails.added_count()`).
- **What stays with the source** (consistency: what's on a merged
  project rather than in it stays with it): its title, description,
  view, bookmarks of it, its subscriptions and events (but the adding
  above). Lists have no
  comments and no public links.
- **The source goes to the trash** (the user), through `ops.trash()`,
  restorable like any trashed list: restored, it comes back empty (and
  archived, if it was). Only the source: what follows a list into the
  trash (`FOLLOWERS`, an imported list's "(internal)" twin) stays
  (decided 2026-12-02, verification round 12: merging an imported list
  trashed its twin too, and merging it into its twin trashed
  everything; `trash(followers=False)`). No mark on the list (consistency with the
  trash; unlike projects, a list in the trash goes after 30 days, and
  the event says where it went).
- **A `merged` event in both lists** (the user: "in both lists'
  history"; `Action.MERGED`, as for projects, item the list, data
  `from_list`, `from_list_id`, `to_list`, `to_list_id`), notifying
  nobody (`SILENT`): "merged Launch tasks into Launch", each list named
  only to readers who see it now, the trashed source for staff
  (`feed.add_merged_lists()`): "merged another list into Launch" for
  a client of a visible target merged from an internal list. The API's
  event data drops the names (and IDs) the reader may not see.

## Under the locks

One transaction (`ops.merge_list()`, `@transaction.atomic`): the
project's lock first with both lists as the request read them
(`lock_projects_of()`: moved to another project meanwhile, either,
`MovedAway`), then both lists' rows (`lock_lists()`), read again.
Refused under them, rolling back whole (the form's error, the API's
400 or 410):

- either list in the trash meanwhile: `Gone` ("This isn’t here
  anymore: …", 410);
- the target archived meanwhile, or the project: "No to-dos can be
  added to this list." (`refuse_closed()`, 400);
- **the plan changed** (`ListMergePlan.key()`: the target, the counts,
  both lists' visibility, the to-dos clients would newly see, the
  clients unassigned): "Launch tasks or Launch changed meanwhile:
  nothing was merged." (`ops.ListMergeChanged`), sending it again shows
  the new plan. A to-do created or moved into the source at the same
  moment waits for the lists' lock: it's in the plan read under it, or
  is refused afterwards (the source is in the trash).

## Imported lists

The Basecamp import follows a merged list into the target, its
"(internal)" twin's too when merged into or from it (decided 2026-12-02
by the user, verification round 12; `import-basecamp.md`, "Lists merged
in Biwak"): `merge_list()` calls `LISTS_MERGED`, where the importer
moves the source's mappings to the target.

## API and CLI

- `POST /api/v1/lists/{id}/merge/ {"into_id": TARGET, "confirm": KEY}`
  (like `projects/{id}/merge/`): staff (403 for clients); 400 for a
  target in another project ("Only lists of the same project are
  merged. Move the list there first."), an archived target, the list
  itself; 400 with the plan's sentences (`Refused`, `send` naming
  `confirm` with the key as its `value`) unless `confirm` is the plan's
  key; the same 400 starting "… changed meanwhile: nothing was merged."
  with the new plan and key when it changed (also under the locks).
  Returns the target list.
- `biwak lists merge LIST --into TARGET [--confirm KEY]` (CLI 0.98.0;
  `MINIMUM` stays: older CLIs just don't have the command): without
  `--confirm` it prints what the merge would do and "Add --confirm KEY
  to merge."; with it, refused when the plan changed since.

## How it's built

`biwak/items/operations.py`: `can_merge_lists()`, `list_merge_targets()`,
`ListMergePlan`, `list_merge_plan()`, `merge_list()`,
`ListMergeChanged`; `biwak/items/list_merging.py`: the modal
(`list_merge`, `items/list_merge_form.html`), `merge_notes()`,
`merge_text()`; `biwak/items/api.py`: `list_merge`;
`cli/biwak_cli/todos.py`: `lists merge`; the menu entry
(`items/_more_entries.html`, `{% list_merge_url %}`) and the palette
(`_on_list()`).

## Done when

- `biwak/items/test_list_merging.py`: the operation (groups appended in
  order, same-named groups side by side, ungrouped to-dos after the
  target's, completed and trashed ones moved, comments, assignees and
  subscribers kept, the source in the trash and restorable, events in
  both lists, nobody told, subscribers of the source subscribed to the
  target), the plan and its key, the refusals (another project, archived
  target, the list itself, a client), changed meanwhile, and races under
  `CHECK_LOCK_ORDER` (the source trashed, the target moved to another
  project meanwhile; a to-do completed while merging); the page and
  modal as staff and as a client (no entry, 403), the menu and the
  palette offering it only where there's a target; the API.
- `biwak/test_cli.py`: `lists merge` without and with `--confirm`.
- The help (`docs/todos.md`, `docs/todos.de.md`) and `docs/cli.md`
  say it.
