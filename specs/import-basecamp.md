# Importing a Basecamp 4 account

For moving an existing team over: reads the Basecamp API and creates
projects, people and items.

**Status:** built (2026-11-21), the download cache 2026-11-22, fewer queries 2026-11-23, email forwards 2026-11-23, the answer cache 2026-11-23, organizations by domain 2026-11-23, renewing the token 2026-11-27, verification round 2's decisions (moved, read-only, restored, subscribers, undoing now, new in the trash) 2026-11-28, round 3's (moved into and out of the trash, subscribers who see the item, `--since` and restores, the project's fields) 2026-11-28, the verification's risks (questions' visibility, twins in the trash and in other projects, trashing dated now, shared files' projects, links to answers and columns, the answer cache's pages, people mapped meanwhile, occurrences' people asked, questions, forwards and groups missing from the listings) 2026-11-28, verification round 4's decisions (the Basecamp project on the mapping, groups' to-dos listed elsewhere, containers made visible, fresh listings for trashing, docs of creators who can't write, trashing dated now, inactive people asked) 2026-11-29, round 5's (interrupted runs, what staff moved out, containers' visibility only where Basecamp changed it, the trashed listing for restoring, answers given again, repeating past the end, pending typing) 2026-11-29, the risks checked again (moved into internal places across projects, two series, groups moved, missing columns, forwards' replies' links, dry runs and mappings, bookmarks of moved items, companies of both kinds) 2026-11-29, round 6's (groups moved out of internal lists, moved to the top as internal, groups' settings, typing inside what's switched or moved, today's imported occurrence, completed in both, card tables without columns) 2026-11-29, after round 6 (groups moved to another Basecamp project) 2026-11-29, round 7's (folders nested the other way, matched next to-dos as Biwak's, dry runs naming what moves into twins, titles too long) 2026-11-29, round 8's (dry runs and moves into what they don't create, dry runs' matches cut, folders nested the other way: the switch, the trash, one staying where it is; groups' internal to-dos named once) 2026-11-29, round 8's decisions (older comments on matched next to-dos, Basecamp's move after undoing an opposite nesting dated now; moves into an internal folder staying where it is, checked; internal ones into an internal folder staff moved into a visible one going into the twin; twins deleted in Biwak made again) 2026-11-29, round 9's (folders staff made visible, twins made again: dated now, their groups in later runs) 2026-11-29, round 10's (files stored before the projects' locks, only the import's projects' activity, what's new in something moved to another project locked in id order, a deleted twin's mapping before the locks, what follows an operation under the lock) 2026-11-29, round 14's risks (merges during a run followed, twins' mappings replaced in their transaction, files and organizations joined under their locks) 2026-12-03, one twin for a target imported from Basecamp 2026-12-03, round 15's (lists merged during a run into one of the other visibility, groups' twins in twins merged during a run) 2026-12-04, round 15's risks (lists made visible and merged during a run, the run's caches after a rollback, people added meanwhile) 2026-12-04, round 39's (completions without their person noted as the import's, the report naming what clients see again, places (to-dos', docs', files' and folders') followed only where Basecamp changed them, people deactivated in Biwak neither assigned nor subscribed) 2026-12-22. Not built: other people's bookmarks (the API
only gives the token owner's). Dropped (decided 2026-11-23):
`--lazy-files` (fetching old attachments when first opened: nothing to
fetch once the Basecamp account is cancelled). The import as a job in the
cluster was dropped then too; for the weeks of moving over there's the
update from a computer instead ("Updating while teams move over").
`--imported` (updating every imported project still active in Basecamp)
2026-12-13.

## Running it

The code is `biwak/importer/`: `client.py` the API, `convert.py` HTML
to Markdown, `importer.py`, `images.py`, `models.py` `ImportedObject`,
`support.py` recorded shapes with made-up data and a fake client for
the tests.

`BASECAMP_TOKEN=... ./manage.py import_basecamp --account ID {--project ID
[--project ID ...] [--templates] | --imported} [--dry-run] [--since YYYY-MM-DD] [--full]
[--include-disabled] [--user EMAIL] [--archive] [--cache-dir DIR | --no-cache]
[--answers-max-age HOURS] [--token-command CMD]`.
Always dry-run first: counts per kind, people to create, problems, what
goes into internal containers, archived recordings skipped. A dry run
writes nothing, also for projects imported before (found 2026-11-28 in
verification round 1: completions, assignees, archiving and their events
were written on what was imported before). What goes into internal
containers is listed as the run lists it, also what a followed move
puts there: a group's internal to-dos moved into a visible list, and a
to-do, doc, file or folder going into the twin where it is
(`Importer._untouched()`; found 2026-11-29 in verification round 7: the
dry run named neither). A move into a list or folder the dry run doesn't
have (new, so the run creates it first, or deleted in Biwak, so the run
skips the recording) isn't followed in the dry run (found 2026-11-29 in
verification round 8: the dry run crashed).

- **`--imported`** (decided 2026-12-13 by the user) updates every
  project imported before whose Basecamp project is still active: a
  project's mapping, not deleted, of a Biwak project that isn't a
  template (no templates are imported while Basecamp and Biwak run in
  parallel; their mappings are "Template", and a Biwak template is left
  out too), and listed in `/projects.json` (asked fresh, all pages), in
  that listing's order. The imported projects Basecamp doesn't list
  (archived or trashed there, or the token's owner isn't on them) are
  named on stderr before the run, by name, also with `-v 0`: "3 imported
  projects not listed by Basecamp (archived or trashed, or you aren't
  on them): Name (ID), …", the Biwak project's name (a merged one's
  target's, as the archived line: decided 2026-12-14 by the user,
  verification round 32) and the Basecamp ID (`not_listed()`; decided 2026-12-14 by the user, verification round
  30: they were left out silently; "or trashed" decided 2026-12-14 by
  the user, verification round 31). Two more lines the same way
  (decided 2026-12-14 by the user, verification round 31): the listed
  projects archived in Biwak, which it still updates ("2 imported
  projects archived in Biwak, still updated: Name (ID), …", the name of
  the project the updates go to, a merged one's target, archived:
  `archived_in_biwak()`), and the listed projects whose mapping's
  project was deleted in Biwak, which the run skips ("1 imported project
  deleted in Biwak, not imported again: Name (ID)", Basecamp's name:
  `deleted_in_biwak()`; one Basecamp doesn't list either is gone on both
  sides, not named; also a mapping a `--project` run marked deleted
  (`deleted_at`) while its project is gone, decided 2026-12-14 by the
  user, verification round 32). Not with `--project` or `--templates`. Each
  project runs in its own process (`manage.py import_basecamp --project
  N`, `run_project()`), so memory stays bounded, with "[2/14] Name (ID)"
  before it; the options are passed on (`--dry-run`, `--archive`,
  `--since`, `--full`, `--include-disabled`, `--user`, the cache's,
  `--answers-max-age`, `--token-command`, `--verbosity`, `--traceback`).
  The token never goes on a command line: the processes inherit
  `BASECAMP_TOKEN`, or run `--token-command` themselves. The token and
  the person running it are checked once before the first project. A
  project that fails (exit status not 0) is noted and the run goes on;
  the end says how many were updated, and the command fails naming the
  ones that failed, so a rerun of those continues where they stopped.
- The token must be an administrator's: only they get the people's
  addresses (others get them redacted; the importer reports it and
  creates placeholder people `basecamp-ID@import.invalid`).
- **The token expires** (found 2026-11-27: a big project's import
  stopped with a 401 after 50 minutes): the Basecamp CLI's OAuth tokens
  last an hour. `--token-command "basecamp auth token"` runs the command
  for the token (without `BASECAMP_TOKEN`, which the CLI would echo
  back) and again whenever Basecamp answers 401, retrying the request
  once with the new token ("token renewed" in the progress). A 401
  without the option, or with a token the command can't renew, stops
  the run (`client.Unauthorized`, not an `ApiError`, which would turn
  every remaining request into a problem in the report) and says how to
  go on: a rerun continues, since what was imported is skipped.
- The import runs as the token's owner (`/my/profile.json`, or
  `--user`), who must be Biwak staff: they create the projects and own
  the bookmarks.
- **Idempotent:** `ImportedObject(basecamp_id, basecamp_type,
  content_type, object_id)` maps what was imported, so a second run
  updates titles, texts, due dates, assignees, completion, archived
  lists, categories and visibility, and adds new comments (a project
  archived in Basecamp is archived only at its first import, decided
  2026-11-28 by the user: after `--archive` Basecamp says so of the
  project people work in, and archiving it ended its public links; both
  ways and for templates too, found 2026-11-28 in verification round 1:
  a later run unarchived a project archived in Biwak, and templates
  followed Basecamp's archiving); it doesn't
  change imported comments, positions or files. **Moves are followed**
  (decided 2026-11-28 by the user, found in verification round 1: a to-do
  moved into an internal list stayed visible to clients): a changed to-do
  moved to another list or group, a card to another column, a doc, file
  or folder to another folder is moved through the items' move
  operations, with the new place's visibility, as Basecamp's change.
  **A to-do's place is followed only where Basecamp changed it** (decided
  2026-12-22 by the user, verification round 39: one staff moved from a
  visible into an internal list went back, visible to clients, after any
  change in Basecamp, a new comment): the mapping of a to-do or card
  notes the Basecamp list, group or column that listed it (its ID,
  `done["place"]`) and whether it was visible there (`done["visible"]`),
  when it's created, with a move the run makes (so a run stopped after it
  doesn't make it again over staff's next one) and at every changed run
  (`Importer._follows_place()`). Only where the list, group or column
  differs is it moved to Basecamp's; otherwise the place staff gave it in
  Biwak stays, also with `--full`, while its title, dates and so on follow
  as before. Three things around it (chosen while building):
  - **Internal in Basecamp never stays visible to clients**, whatever is
    noted: made internal in Basecamp, or internal there and moved by staff
    into a list clients see, it goes at its next change where Basecamp has
    it (its internal list, or the "(internal)" twin), as what's internal
    in a list staff made visible does. Otherwise Basecamp's new internal
    comments on it would be shown. Moved by staff into another internal
    list, it stays there, isn't named in the report, dry runs too, and no
    twin is made for it.
  - **Made visible in Basecamp**, it leaves the twin the import put it in
    for its list (also when its list is internal in Biwak by now, switched
    or merged); one staff moved into another internal list, or a visible
    one they moved into the twin, stays there: the run never shows clients
    what staff put away.
  - **Mappings from before it was noted** follow Basecamp's place at
    their next changed run only when the to-do's last move wasn't made in
    Biwak (its `moved` events, merged lists' too): then a difference can
    only be Basecamp's. Moved in Biwak last, it stays, and Basecamp's place
    is noted from then on. The cost: a move made in Basecamp before that
    run, of a to-do last moved in Biwak, is missed, once.

  A group is its to-dos' place, so a group moved to another list takes
  along what's in it here, not what staff took out of it. A list merged
  in Biwak is the same place in Basecamp: its to-dos stay in the target,
  or where staff put them from there.
  **The same for docs, files and folders** (decided 2026-12-22 by the
  user, verification round 39: a doc staff moved from a visible into an
  internal folder went back, visible to clients, after any change in
  Basecamp). Their place is the Basecamp folder that listed them, 0 for
  the top level of Docs & Files (several are merged, so a move between
  their top levels is none), decided by the same function; the three
  things above hold for them too, "list" read as "folder". What's theirs
  alone (chosen while building):
  - **The switch at the top level** is Basecamp's only for what Basecamp
    has at the top level too: a doc's or file's followed at any change, a
    folder's only where Basecamp changed it ("Visibility" below). One
    staff moved out of its folder to the top level has no switch in
    Basecamp: it stays internal, as the move left it, or as staff switched
    it, unless it's internal in Basecamp and clients see it: then it goes
    back into its folder, or the "(internal)" twin. One staff moved from the top
    level into a folder has none here, so Basecamp's isn't followed; back
    at the top level it is again. The move and the switch are made in one
    transaction, with what is noted.
  - **At the top level of another project** the same: Basecamp's moves
    aren't made across projects, so one between folders only ever makes it
    internal there, never visible.
  - **What's in a folder** follows what the folder has in Biwak after the
    run, wherever it is: in one staff put away, everything new is simply
    internal, without a twin; in one clients see here, what's internal
    in Basecamp goes into the twin of its top-level Basecamp folder when
    new or changed, also when that one is internal itself (it went into
    the folder, visible to clients).
  - **A folder the run makes visible by moving it**, or a subfolder made
    visible in Basecamp: its internal, unchanged children go into the
    twin, as in a top-level folder made visible (they became visible with
    it; `Importer._container_visible()`).
  - **The report** names a doc or file staff moved into an internal
    folder, or out of a folder to the top level (which turns the switch
    off), when a run shows it to clients again, as one whose switch they
    turned off (`Importer._shown_again()`). Not one that stays.
  **Folders nested the other way** (decided 2026-11-29 by the user,
  verification round 7: Biwak moved "Mixed" into "Public", Basecamp
  "Public" into "Mixed", and "A folder can't be moved into itself."
  aborted every later run): Basecamp wins, Biwak's move is undone first.
  Only for a move made in Basecamp: without one, Biwak's nesting stays
  (2026-12-22, verification round 39).
  The folder holding the target goes where the run read it in Basecamp
  (else where the moved folder is: also for an internal one in a visible
  folder that stays where it is without its twin, found 2026-11-29
  among verification round 8's risks, which went to the top), now, as the import's change, then
  Basecamp's move is made, now too, as the import's change (decided
  2026-11-29 by the user, verification round 8: at Basecamp's older time
  it sorted before the undoing) (`Importer._unnest()`); the report lists it
  ("Folders nested the other way in Basecamp, moved out again:").
  At the top it gets Basecamp's switch back, as the run read it, else
  as noted on its mapping (found 2026-11-29 in verification round 8:
  Biwak's move had left it internal, with what it contains, for good),
  not one Basecamp has in a folder; one that couldn't go where Basecamp
  has it goes there at its next change (both 2026-12-22, round 39);
  into a folder in Biwak's trash it is in the trash with it, with what
  it contains, as the other moves ("Moved there in Basecamp" below;
  found 2026-11-29 in verification round 8: it stayed active).
  **Moved to another project or read-only in Biwak** (decided 2026-11-28
  by the user, verification round 2: a later run crashed for good): the
  import follows the item and writes on it. What was moved to another
  project in Biwak (a to-do, a list, a folder, a doc or file) stays
  there and is updated there; new to-dos, docs, files and folders of a
  list or folder moved away are created in its project (`_project_of()`,
  as `create_todo()` uses the list's). A move in Basecamp that would take
  it back across projects isn't made: the import never moves across
  projects (`move_todos_to()` and `move_to_project()` add members and drop
  assignees and subscribers, which a person decides in "Move…"), so it
  stays in its Biwak project, also when Basecamp moved it within the
  Basecamp project. **Made internal in Basecamp** inside a visible list
  or folder (decided 2026-11-28 by the user; it stayed visible to
  clients), a to-do, doc or file moved to another project in Biwak (or
  in a list or folder moved there) goes into the "(internal)" twin in
  its current project, made there when missing
  (`Importer._twin()`: mapped as "<type>::Internal::<project pk>", its
  groups the same), never across projects; the twin in the run's
  project stays as it is. **Moved in Basecamp into an internal list or
  folder** while its visible list or folder was moved to another project
  in Biwak (found 2026-11-29 in the risks checked again: the move wasn't
  made, so it stayed visible to clients), the same: into the twin of the
  list (or the top-level folder) it is in, in that project
  (`Importer._internal_where_it_is()`); a top-level doc, file or folder
  there is made internal instead. **Moved to the top level as
  internal** in Basecamp while its folder was moved to another project
  in Biwak, the same (found 2026-11-29 in verification round 6: the move
  wasn't made and it has no switch inside the folder, so it stayed
  visible to clients). One in a list or folder that
  wasn't imported from Basecamp has no twin: it stays, and the report
  names it as a problem. **A project's fields** (name, description,
  `is_all_access`; a template's name and description) are set only where
  Basecamp changed that field since the last run (decided 2026-11-28 by
  the user, verification round 3: a change of the project in Basecamp
  undid every field changed in Biwak): the project's mapping notes what
  Basecamp had (`done["fields"]`, `Importer._project_fields()`), so
  Biwak's change of a field stays until Basecamp changes that one.
  Projects imported before this was noted get all of them once at their
  next changed run, as before. A doc made read-only in Biwak gets Basecamp's text
  too: `update_doc()` lets the import past `DocReadOnly`
  (`is_importing()`), the doc stays read-only. **Basecamp wins**
  (decided 2026-11-22, for now): a recording changed in Basecamp since
  the last run (every one with `--full`) gets Basecamp's state, also
  where it was changed in Biwak meanwhile (a to-do completed in Biwak
  and open in Basecamp is reopened); comments made in Biwak stay.
  **Undoing Biwak's change happens now** (decided 2026-11-27): when the
  to-do's last completing (or reopening) in Biwak is newer than
  Basecamp's time (the completion's, or `updated_at`, Basecamp doesn't
  say when it was reopened), the importer completes or reopens it at the
  time of the run, without a person ("Biwak"), the event noted as its
  own (`data["imported"] = "basecamp"`, `importing(noted=)`): "Biwak
  reopened this (Basecamp import)" in the timeline and the feed, after
  what it undid. At Basecamp's time it sorted before the change it
  undid, in a line of the creator's, and the timeline left it out.
  **For every field** (decided 2026-11-28 by the user, verification round
  2: titles, notes, dates, assignees and moves were dated at Basecamp's
  older time, before the change they undid): whatever a run overwrites
  that was changed in Biwak after Basecamp's `updated_at` (an edit,
  assigning, a move, the switch, archiving, a project's or template's
  rename) happens now, noted as the import's. One helper decides,
  `Importer._changing()`: the item's (or project's) last event of the
  kind the change undoes, newer than Basecamp's time. A doc's edit stays
  in its creator's name (its versions need an author), now and noted,
  also when the creator is inactive or can't see the doc any more
  (decided 2026-11-29 by the user, verification round 4: `live.merge()`
  dropped it as their lost typing; `collaboration.md`); somebody's
  typing not saved yet is saved first, as theirs, now (decided
  2026-11-29 by the user, verification round 5: it was saved as part of
  the import), also in a doc inside a folder or list the import switches
  or moves, or in a project it makes limited (found 2026-11-29 in
  verification round 6: saved as the import's change, at Basecamp's
  time, its mentions never told; `files.operations.save_typing()` leaves
  `importing()`);
  an import's edit never merges into a person's edit event, or the other
  way round (`activity.operations._mergeable()`).
  **Basecamp's changes name nobody** (decided 2026-11-28 by the user,
  after a to-do's creator who had left months before "edited" it):
  Basecamp says when a recording changed, never who changed it, so what a
  later run brings over (edits, renames, visibility, archiving,
  reopening, assignments changed since) is recorded at Basecamp's time
  without a person, noted as the import's ("Biwak edited this (Basecamp
  import)", `Importer._from_basecamp()`); a completion without its
  person in Basecamp too, at the completion's time, also at the first
  import (found 2026-12-22 in verification round 39: it named nobody but
  wasn't noted), and renames and archiving of projects and
  templates (found 2026-11-28 in verification round 1: they named the
  importing person, now; `update_project()` takes `actor=None` only inside
  `importing()`). Assignments at a to-do's creation stay the
  creator's, and so do docs, whose versions need an author. The events
  earlier runs recorded in the creator's name were changed the same way
  (`activity` 0025: their times are Basecamp's, in milliseconds).
  Unchanged recordings aren't touched. `--since` skips leaves
  (to-dos, cards, messages, docs, files, answers, comments) last updated
  before the date; containers are always read, and so are the internal
  children of a container the run makes visible, which go into its
  twin (decided 2026-11-29 by the user, found in verification round 4:
  they stayed in it, visible to clients; `Importer._in_made_visible()`). A recording whose older
  comments `--since` skipped isn't stored as read completely, so the next
  run reads it again (found 2026-11-28 in verification round 1: the
  comments came only with `--full`). Skipped comments which are in Biwak
  as they are in Basecamp don't count (round 2: they kept the recording
  unread, so the next run took it for changed and reopened a to-do
  completed in Biwak).
- **`--archive`** (decided 2026-11-22): archives each project in
  Basecamp (`PUT /projects/ID/status/archived.json`) once its import went
  through; a failed import archives nothing, projects already archived
  are left alone, a dry run lists what it would archive. Accounts may
  limit archiving to administrators and the project's creator: Basecamp
  answers 403 and the import stops there (rerun without `--archive`, the
  import itself is done).
- **Progress** on stderr while it runs (decided 2026-11-22; `-v 0`
  silences it, the report goes to stdout at the end): each project
  ("[2/14]", its name, archived or not), its number of people, each
  tool as it starts, a line every 25 items with the requests sent and
  the time so far, a summary per project, and every wait of a second or
  more (the rate limit, a 429, a server error being retried).
- **Later runs skip what didn't change** (decided 2026-11-22): each
  imported recording remembers Basecamp's `updated_at` and comment
  count; when both are the same, the recording isn't updated and its
  comments and subscribers aren't fetched (the two requests per
  recording that made a second run as slow as the first). The report
  counts them as unchanged (a dry run too). Their times aren't written
  back either (found 2026-11-27: every rerun set Basecamp's `updated_at`
  again, also on items changed in Biwak since). Changed subscriptions don't
  change `updated_at`, so they come along only with `--full`, which reads
  everything. **Later runs only add subscribers** (decided 2026-11-28 by
  the user, verification round 2: a later run removed everybody not
  subscribed in Basecamp and subscribed again who unsubscribed in Biwak):
  the first import sets Basecamp's subscribers (until the recording was
  read completely once: a run stopped before its subscribers sets them
  the next time), later runs add who is new there, never remove anybody, and skip who unsubscribed in Biwak
  (`Unsubscription`, `subscribe(explicit=False)`). **Only who sees
  the item** is subscribed (found 2026-11-28 in verification round 3:
  later runs subscribed members removed in Biwak again, whose
  subscriptions `forget_lost_access()` had removed), inactive people as
  if they were active (`Importer._who_sees()`); the author of a comment
  the import adds isn't subscribed by commenting either when they can't
  see it (removed from the project, or the item moved to another project
  in Biwak). **People deactivated in Biwak are left out** (decided
  2026-12-22 by the user, verification round 39: a to-do handed over
  from somebody who left went back to them after any change in Basecamp,
  the new assignee taken off): `left_at` set, and not by the importer
  (`User.deactivated_here`). A run, the first one too, doesn't assign
  them (`Importer._assignees()`) or subscribe them, whether as
  Basecamp's subscriber, creator, commenter or mentioned (`subscribe()`
  inside `importing()`); where they still are assigned or subscribed
  they stay (`handover.md`). When Basecamp still has them on a to-do they
  were taken off here, it was handed over: who was assigned in Biwak
  (`assigned_by`, which the import leaves empty) stays, though Basecamp
  doesn't have them; who came from Basecamp and was taken off there goes,
  and once Basecamp doesn't have who left either, its assignees win as
  before. The report says it: "Deactivated in Biwak, not assigned or
  subscribed:", each to-do with who wasn't assigned and who was kept, a
  dry run too, and per person the number of items they weren't
  subscribed to (not in a dry run, which doesn't ask Basecamp for
  subscribers). People waiting to be activated and those who left in
  Basecamp are assigned and subscribed as before. `ImportedObject`'s `basecamp_updated_at` and `basecamp_comments_count` (cards say
  `comment_count`), stored once the recording's comments and subscribers
  are done, so an interrupted run reads it again; rows from before have
  none and are read completely once. The children of containers (lists,
  groups, folders, card tables' columns, questions' answers) are still
  listed, new children don't change the parent. **An unchanged recording
  isn't touched at all** (decided 2026-11-28 by the user, found in
  verification round 1: the listing's visibility, completion, assignees
  and archived state undid what was changed in Biwak, a to-do completed,
  a list hidden from clients, an archived project): what was changed in
  Biwak since stays, also where the listing gives Basecamp's state
  without a request. Changes in Basecamp which don't change `updated_at`
  (the visibility switch, like subscriptions) come along only with
  `--full` (a container's switch only where Basecamp changed it, see
  "Visibility" below); undoing a switch made in Biwak after Basecamp's `updated_at`
  happens now, noted as the import's, like reopening above. A check-in question asks those who answered since the last
  run; who answered before was asked then, and may have been taken off
  in Biwak. Inactive people too, as if they were active (decided
  2026-11-29 by the user, verification round 4: clients and externals,
  imported inactive, were left out): they're asked once activated
  (`checkins.md`; `set_people()` accepts them inside `importing()`), and
  those asked before stay unless they couldn't see the question even if
  active (removed from the project). An answer's state is stored once its author is asked, so a
  run stopped among the answers asks them the next time (round 2: they
  were never asked). `--since` skips older leaves before any of this.
- **Several tools of a kind** (two to-do sets, several message boards
  or Docs & Files) are merged as they come (decided 2026-11-22): their
  lists, messages and files land together in the project. The report
  lists the projects that had several, with the tools' names ("Camp
  kitchen, To-dos: "To-dos", "Kitchen to-dos"").
- **Switched-off tools** are skipped unless `--include-disabled`
  (decided 2026-11-22): the report (also a dry run's) lists those that
  aren't empty, with what's in them; empty ones (Basecamp's defaults)
  stay silent. Checking costs a request per switched-off tool: the
  tool's own record (`/todosets/ID.json`: `todolists_count` and the
  to-dos in `completed_ratio`; `/message_boards/ID.json`:
  `messages_count`; `/vaults/ID.json`: `vaults_count`,
  `documents_count`, `uploads_count`; `/card_tables/ID.json`: its
  columns' `cards_count`; `/questionnaires/ID.json`: `questions_count`),
  e.g. "Camp kitchen, Card table "Planning": 12 cards". A tool that can't
  be checked is a problem in the report. Tools never imported (schedule,
  chat, …) are ignored, on or off.
- **Files over the upload limit** (100 MB, `files.models.MAX_SIZE`;
  decided 2026-11-22: really large files belong elsewhere) aren't
  imported: the report lists each with its size, where it would have
  gone (project and folder, or "a text in" the project) and its link
  in Basecamp. Known sizes skip the download; a text keeps "name (not
  imported: too large)" in its place. The run goes on.
- **Download cache** (decided 2026-11-22): a run into a fresh or reset
  database, or with `--full`, would download every file again. Downloads
  (uploads and files in texts) are cached on disk, by default in
  `$XDG_CACHE_HOME/biwak/basecamp/` (`~/.cache/biwak/basecamp/` without
  it), `--cache-dir DIR` elsewhere, `--no-cache` neither reads nor writes
  it. **The key is where the API redirects to**, the storage location
  without its query (the signed, short-lived part): `FileCache` in
  `client.py`, a file per location named by its SHA-256 (in a
  subdirectory of its first two characters), nothing else stored. Not
  the API URL: an upload's `download_url`
  (`…/buckets/B/uploads/U/download/NAME`) stays the same when a new
  version replaces the file (Basecamp keeps the upload's ID and URL), so
  it would serve the old file; the storage location is a different one
  per version (verified 2026-11-22 with an upload of two versions; files
  in texts are `…/blobs/UUID/download/NAME`). So the API's request is
  still made (and counts against the rate limit), only the storage
  download is skipped. An answer without a redirect isn't cached.
  Written to a temporary file in the same directory and renamed, so an
  interrupted run leaves no half file; a failed download stores nothing;
  never cleaned up by the importer. **Profile images aren't cached**:
  `avatar_url` is the person's (`…/people/TOKEN/avatar`), the same
  whatever the image; people with an image are never fetched again
  anyway. The report counts files downloaded and from the cache ("Files:
  3 downloaded, 12 from the cache"), and those answered without a
  redirect. A dry run downloads nothing.
- **Answer cache** (decided 2026-11-23: the time goes into Basecamp's
  requests at 50 per 10 seconds, not into writing Biwak, so a dry run
  followed by the run cost the requests twice): the API's JSON answers
  (`get()`, `paginate()` with the `Link` header) are stored in the cache
  directory's `answers/` (`AnswerCache` in `client.py`) and reused while
  younger than `--answers-max-age` hours (default 1, 0 always asks;
  decided 2026-11-23 by the user, it was 6: a completion in Basecamp
  went unnoticed by a later run; the cache is for one work session,
  a dry run and the run after it;
  `--no-cache` neither). Keyed by the SHA-256 of who asks and the URL:
  what an answer contains depends on who asks (addresses only for
  administrators). A listing's pages are cached one by one; once a page
  is asked again, the following ones are asked too (found 2026-11-28 in
  the verification's risks: page 1 expired and page 2 not, so what moved
  onto page 2 in between was missed, a person marked left). Who asks is
  the token's person
  (`/my/profile.json`, asked at the start of every run, never from the
  cache; decided 2026-11-27, it was the token: a renewed token found
  nothing); the token itself isn't stored. Errors aren't cached,
  an older answer is fetched and overwritten, none is deleted. What
  changes in Basecamp within the hour is missed by that run, not lost:
  the run stores the `updated_at` it saw, so the next run after the
  answers expired takes it up. **Except a recording's comments**: the
  listing may be fresher than their cached answer, and the run stores
  the listing's count, so a comment added in between was lost for good
  (found 2026-11-28 in verification round 1). Comments are read again
  when the listing's `updated_at` is newer than the cached answer
  (`paginate(newer_than=)`) or the answer has another number of comments
  than the listing says. **The listings which decide trashing** are
  always asked (decided 2026-11-29 by the user, verification round 4: a
  dry run's answer, or another person's run, within the hour could trash
  what a run with `--no-cache` meanwhile restored, and the other way
  round): the recordings' `status=trashed` listings, and the questions',
  forwards' and groups' listings with their `status=archived` ones
  (`paginate(fresh=True)`; the answers are still stored), and card
  tables' records, which list the columns (`get(fresh=True)`, 2026-11-29).
  Not the to-dos'
  listings, which a missing group's to-dos are compared with: they are
  most of the requests. Downloads still ask the API for the
  redirect (the signed location is short-lived). The report counts
  "Basecamp answers: N from the cache".
- **Few queries** (decided 2026-11-23: the import may run locally
  against production through an SSH tunnel, ~6 ms per query): the
  mappings of a listing's records (`ImportedObject`) are read with one
  query per listing and kept for the project (`Importer._preload()`,
  `_remember()` keeps them up to date), not per Basecamp type for the
  whole account: what was moved to another project in Biwak is still
  found. What a transaction rolled back wrote into the kept mappings and
  the run's "(internal)" twins is read again (`_Cache`,
  `Importer._rolled_back()`; found 2026-12-04 among verification round 15's
  risks: a group's twin made in a to-do's transaction begun again, a
  file of its text deleted meanwhile, stayed in them, and the retry
  stopped the run; a risk then too for a twin made in a to-do imported
  again, its list merged meanwhile). Everybody (by ID and address)
  and the people's mappings are read once per run; people aren't made
  in a transaction begun again (a to-do's are read before it). The
  objects themselves are still read each time.
  Events recorded inside `importing()` don't touch the projects'
  activity times (an UPDATE each): they're recomputed once per project
  (`Importer._recompute()`, `recompute_activity()`'s query), also when
  the import stops halfway (as far as it got), the same times as before;
  only for the projects the import wrote in, the one imported into and
  those its recordings were moved to in Biwak (their mappings), each
  with `recompute_activity(project)` in a transaction of its own under
  its lock, skipped when somebody holds it (decided 2026-11-29 by the
  user, verification round 10:
  every project's, under the global lock, after every project: queued
  behind the import's locks, it stopped every change).
  What a new item can't have isn't asked (2026-11-29, verification
  round 5's still open: the first run's count had crept over
  `QueriesTest`'s limit): assignees and a completion of a new to-do,
  archiving to undo where nothing changes, a new item's switch (as the
  operation left it), and its state is stored with its mapping. Round
  5's additions (`_trashed()`, `_still_inside()`, `_visibility()`) ask
  once per project or only for what was imported before.
  `QueriesTest` keeps the first run's count from creeping back.
- **Under the projects' locks** (`access.md`, "One lock per project";
  found 2026-11-29 in verification round 10, decided by the user):
  every recording is written in a transaction of its own
  (`Importer._upsert()`), which takes its projects' locks at its start,
  in id order (`_lock()`): the one imported into, the one the object
  is in now, its twins', and for a new one the one of what it's created
  in (`into`: the list, folder, item commented on, question, a twin's
  project), which staff may have moved to another project, with a lower
  id (it locked only the imported project, then the other one out of
  order: a deadlock waiting to happen, refused in tests). An item moved
  in Biwak during the run is locked where it is now; moved again to a
  lower project somebody holds (`locks.Busy`, `ops.MovedAway`), its locks
  are taken again from a savepoint, up to `LOCK_TRIES` times, so the run
  goes on (decided 2026-11-29 by the user, verification round 10;
  `_lock_again()`). A twin deleted
  in Biwak is looked up before the transaction (its mapping is written:
  it wrote before the locks). **Files are downloaded and stored before
  the transaction**, as uploads and mail replies store theirs
  (`files.md`, "Uploading files"): an upload's file
  (`ops.stored_version()`, `create_upload()` takes it stored) and the
  files in its texts (`_store_files()`: those of its `bc-attachment`
  elements not imported yet); the transaction only saves their rows
  (`attachment()`). Downloading took up to minutes per file (rate limits,
  429 waits) under the lock, holding up everybody in the project. A
  file the transaction then refuses or skips is deleted again
  (`attachments.cleans_up_files`), and so is one the text didn't take.
  A file imported before is read again with its row locked `FOR KEY
  SHARE` in the transaction, as pasted files are
  (`attachments.share_seen()`), so the nightly `delete_unused()` skips
  it; deleted meanwhile, it's downloaded again, as one deleted before,
  and the transaction begun again (found 2026-12-03 among verification
  round 14's risks: the text kept the deleted row's key, or a new row
  pointed at a file deleted after the commit; `_own_attachment()`).
  A dry run downloads nothing, as before. **What follows an operation**
  (the original times, `_stamp()`; a completion's time; subscribers;
  in or out of the trash with a container, `_in_trash()`,
  `_out_of_trash()`; a move with those) is written in a transaction
  under the lock of the project it's in (`_locked()`), with what it
  follows where it does (a to-do's assignees, completion and times are
  one); it was written outside any transaction. `QueriesTest`'s limit
  went up with it (a lock and a read of where the item is now per
  transaction).
- **Rates:** at most 50 requests per 10 seconds, 429 waited out
  (`Retry-After`); one request per recording for its comments and its
  subscribers (on later runs only for changed ones), so big accounts take
  a while the first time.

## Importing the whole account (planned, 2026-11-22)

Goal: import everything still current in one go (all active projects,
archived ones changed in the last few years) instead of project by
project. Waiting for Basecamp's account export to confirm the plan.

- **The API only lists projects you're on:** `/projects.json` gave 115
  active and at least 15 archived projects (only the first page of
  archived ones counted) for an account owner and admin, which isn't all
  of them.
- **The export as the source: probably not.** As far as we know it is a
  browsable HTML archive with the files, not the API's JSON. Check it
  for what the importer relies on: client visibility per recording (the
  rule that a client never sees what was internal depends on it),
  people's email addresses, Basecamp's IDs (a second run updates),
  subscriptions, check-in schedules, assignees as people. Parsing HTML
  would be a second, worse importer.
- **Plan:** the export as the inventory, the API as the source. Compare
  the export's project IDs with what the API lists; the person importing
  gets added to the missing projects in Basecamp; then a bulk selection
  in `import_basecamp` (e.g. `--all-active --archived-since DATE`)
  walking `/projects.json` and `?status=archived`. The API has no
  archiving date, so the cutoff would be the project's `updated_at`.
  Built so far: `--imported` (2026-12-13, "Running it"), updating the
  active projects imported before, each in its own process; projects
  not imported yet still need `--project`.
- **Runtime:** about two requests per recording (comments,
  subscribers) at 50 per 10 seconds: hours for a big account. Reruns
  update, so an interrupted run is simply started again.
- **After importing in production:** merge the imported organization of
  the own company into the own organization, rename it and add the
  domain (done locally, 2026-11-22).
- **The person importing** becomes a member of every project they were
  only added to for the import (the importer copies Basecamp's
  members); that's fine (decided 2026-11-22).
- **Members and bookmarks once** (decided 2026-11-28 by the user,
  verification round 2: every run added all of Basecamp's people again,
  also who was removed in Biwak since, in the importing person's name
  at the project's creation; removed bookmarks came back too). The
  project's mapping notes what was done (`ImportedObject.done`): the
  Basecamp people made members, written person by person, and the
  importing person's bookmarks. A later run adds only who isn't noted,
  so a member removed in Biwak stays removed, a run stopped among the
  people (their profile images are fetched there) goes on where it
  stopped, and somebody new in the Basecamp project is added, by nobody
  and now, as the import's (Basecamp says neither who nor when).
  "Only at the first import" was the first idea; the user pointed out
  that an interrupted first import would have lost the rest for good.
  Projects imported before this was noted get everybody once more at
  their next run. People who left the Basecamp project stay members. A
  person removed in Biwak who is back in Basecamp with a new ID (removed
  and added again there) becomes a member again, as somebody new in the
  Basecamp project (decided 2026-11-28 by the user, verification round 3:
  no change). The bookmarks are those of the Basecamp project's
  recordings (`ImportedObject.basecamp_bucket`), wherever they are in
  Biwak now (found 2026-11-29 in the risks checked again: one moved to
  another project before a stopped run's bookmarks was never
  bookmarked).
- **Merged in Biwak** (decided 2026-11-29, `merging-projects.md`): a run
  for a Basecamp project whose Biwak project was merged into another
  one imports into that one (`Importer._merged()`, following
  `merged_into` to the end): recordings updated where they are, new
  people and recordings there; the merged project stays archived and
  keeps the mapping and Basecamp's field changes.
- **Lists merged in Biwak** (decided 2026-12-02 by the user,
  verification round 12, `merging-lists.md`: a later run moved the
  merged to-dos back into the trashed source, and Basecamp's new to-dos
  of it landed in the trash): the import follows the merge into the
  target. Merging moves the source's mappings (a list's, card table's
  or "(internal)" twin's) to the target, noted `merged_from`
  (`importer.models.list_merged()`, registered in
  `items.operations.LISTS_MERGED`), so it holds also after the source
  is deleted for good from the trash: the list's to-dos and groups,
  unchanged, changed and new ones, go into the target and stay there,
  internal ones too when the target is internal (they take its
  visibility; into a visible target they go into the list's "(internal)"
  twin as before). **Merged into or from its twin**, the twin's mapping
  goes to the list that stays: merged into the twin, everything of the
  Basecamp list goes there and it stays internal; the twin merged into
  its original, later runs put the internal to-dos into the original,
  visible, as the merge did with the twin's (no new twin is made). **The
  twin merged into another visible list** (decided 2026-12-02 by the
  user, verification round 13: later runs put Basecamp's new and changed
  internal to-dos there, visible to clients): they go into a new
  "<target> (internal)" twin of the target, in its project, made by the
  import now (`Importer._shown_by_merge()`); the twin's mapping moves
  there, still noted `merged_from` (in the new twin's transaction, as a
  twin made again), so it keeps the target's name. **A target imported
  from Basecamp has one "(internal)" twin**, its own (decided 2026-12-03
  by the user: Budget's own internal to-dos and the merged twin's went
  into two lists "Budget (internal)"): the merged twin's mapping adopts
  the one the target has (still noted `merged_from`), and one made for
  the merged twin is the target's own too (`Importer._own_twin()`), made
  again when staff deleted it, whichever path comes first; the target's
  internal to-dos go there. It's the target's: it follows Basecamp's
  renames, trashing and restoring of the target, not of the merged twin's
  original. One of the target's visible to clients (its twin merged into
  it) isn't taken; a twin made before for the merged twin alone stays
  the merge's. Dry runs report the same. What
  the merge brought into the target stays there until Basecamp changes
  it. Nothing internal becomes visible through the import: the run never
  keeps a visible list for internal to-dos, and an unchanged internal
  to-do doesn't take the target for the twin (found 2026-12-03 among
  verification round 14's risks: the next new internal one went into
  the visible target).
  Basecamp's changes of the list itself (title, description, visibility,
  archiving, trashing and restoring) don't change the target
  (`Importer._merged_list()`): it's another list, which may be imported
  itself; a twin's name follows only its own original. The target
  doesn't take the source's twins into the trash (`twins()` leaves out
  merged mappings). The source's twin, not merged, still follows
  Basecamp's trashing and restoring of that list (decided 2026-12-02 by
  the user, verification round 13: it stayed; `Importer._merged_twins()`,
  the one in the target's project); the merged to-dos in the
  target stay. Only a twin in the target's project, where the list was
  merged: a list moved to another project and merged there leaves its
  twin in the first project as it is, as without the merge (decided
  2026-12-03 by the user, verification round 14: it was trashed). A list
  merged into **its own** twin: Basecamp's trashing and restoring of the
  list doesn't change the twin, which is the target (decided 2026-12-03
  by the user, verification round 14: the twin went to the trash with
  everything in it). Another list merged into a twin is trashed with the
  twin's original (a different Basecamp list, not merged), as the twin
  follows it (`FOLLOWERS`), and comes back with it (decided 2026-12-02
  by the user, verification round 13, a test): that's Basecamp's change
  of the twin's own original, not of the merged list.
  **Merged back** (A into B, A restored from the trash, B into A):
  `merged_from` keeps the list a mapping was on before its first merge,
  and a mapping landing back on it loses the note, so Basecamp's renames
  of A are followed again (decided 2026-12-02 by the user, verification
  round 13); B's mapping is the merge's. A to-do of a merged list
  moved by Basecamp into an internal list while the target was moved to
  another project in Biwak goes into the twin of the target's own
  Basecamp list there, not of the list merged into it (found 2026-12-02
  among verification round 13's risks: the lowest mapping was taken,
  `Importer._internal_where_it_is()`). The source restored from the trash stays empty and
  isn't imported into (consistency: a merged project stays archived).
  **Merged during a run** (decided 2026-12-03 by the user, verification
  round 14: the run's cached mappings and the list it was working in put
  changed and new to-dos into the trashed source, lost after 30 days, and
  its notes on the mapping dropped `merged_from`): followed as if merged
  before the run. What's written in a list (a new to-do, card or group,
  the list itself, a to-do moved there) reads the mappings the run read
  the list through again under the project's lock, in its transaction
  (`Importer._follow_lists()`; the merge takes the same lock), and goes
  into the list they point at now; an internal to-do whose twin was
  merged into a list clients see goes into that list's new twin
  (`_TwinShownMeanwhile`, the to-do imported again). A to-do's writes
  and moves also read again the list it's read in (`Importer._reading()`,
  in the same query): merged into one of the other visibility, the to-do
  is imported again with the target's visibility, and so are the list's
  later to-dos (`_ListVisibilityMeanwhile`; found 2026-12-04 in
  verification round 15: an internal list merged into a visible one put
  the run's new and changed internal to-dos into the visible list, which
  go into the list's "(internal)" twin when merged before the run; the
  other way, a visible list merged into an internal one, its internal
  to-dos go into the target, not into its twin). The twin of the
  to-do's group (or column) in the "(internal)" twin is found or made
  with the to-do, under its lock, in the twin as it is then
  (`Importer._group_in()`; found 2026-12-04 in verification round 15: a
  grouped list's twin merged meanwhile got the group's twin made in it,
  outside the to-do's transaction, and "The group belongs to another
  list." stopped the run and, merged into a visible list, every later
  one); a group's twin mapped in another list of the project than the
  twin is replaced. Whether an internal to-do is still inside a list
  the run makes visible reads where the list's mapping points now,
  without following the merge on that copy of the list
  (`Importer._still_inside()`; found 2026-12-04 among verification
  round 15's risks: followed there, the run's own copy of the list never
  followed it, and its later new and changed to-dos went into the
  trashed source for good). What the run notes
  on a mapping is written into its `done` as it is now, not the run's
  copy of it (`Importer._save_mapping()`).
- **Archived projects** depend on the export: if it makes a browsable
  archive easily, archived projects may not be imported at all;
  otherwise a cutoff by `updated_at` (open).

## Running the whole import in production (idea, 2026-11-22)

The projects: the active and archived ones from Basecamp's project list
(`basecamp projects list`, `/projects.json?status=archived`), excluded
and sample projects skipped by the importer. Hours of runtime, memory
mostly one downloaded file (up to 100 MB): one process per project (so
memory stays bounded and one failure doesn't stop the rest; a rerun
skips what's done). For the projects imported before that's
`--imported` (2026-12-13, "Running it"); the first import of the others
is still a shell loop over the IDs. For now it runs locally
against production (`fl manage-remote biwak-feinheit-app
~/projects/sites/biwak "import_basecamp …"`, in the argocd repository),
so the download cache survives pod restarts; the checkout must match the
deployed version. Not as a job in the cluster (decided 2026-11-23).

## Updating while teams move over (decided 2026-12-30 by the user)

For some weeks people still work in Basecamp in some projects.
`import_basecamp --imported` brings over what changed there, run from a
computer against production with the Basecamp CLI's login
(`--token-command "basecamp auth token"`), as the imports are; the
commands are in the argocd repository, `biwak-feinheit-app/RUNBOOK.md`.

- **No cron job in the cluster:** it would need an administrator's
  personal access token there, and whoever can read the cluster's secrets
  could read everything its owner sees in Basecamp, also projects never
  imported (old HR data).
- **About once a day, not more:** Basecamp wins where an item changed
  there, so more frequent runs undo people's edits in Biwak sooner.
- **Without `--archive`:** a project is archived in Basecamp once its
  team has moved, which ends its updates.
- **HR projects aren't imported** (`access.md`). `--imported` only
  updates what was imported before; a project never to be imported goes
  into `EXCLUDED` in `importer.py`, by its ID alone (the repository is
  public).
- **Not built:** following Basecamp live (polling `/projects/recordings.json`
  by `updated_at`, or webhooks): not worth it for a few weeks. Webhooks
  are per project, unsigned as far as the documentation says, and leave
  out a to-do's assignees and completion.

## Mapping

| Basecamp | Biwak |
| --- | --- |
| Project | Project, members with staff/client from Basecamp |
| To-do set, to-do list | List |
| To-do list group | Group of the list |
| To-do | To-do (assignees, due and start dates, completion, notes, repeating) |
| Card table | List with its columns as groups, shown as board; the columns' colors as below |
| Card | To-do in its column's group; steps as a checklist in the notes (confirmed 2026-11-21: the reason for checklists in Markdown) |
| Message board, message | Message board, message (category by name, ignoring case, in the installation's one list; created when missing, with Basecamp's icon as its emoji; confirmed 2026-11-21) |
| Vault (folder), document, upload | Folder, doc, file |
| Questionnaire, question, answer | Check-in question, answer |
| Comment | Comment |
| Client visibility | Visible to clients on the container or item |
| Subscriptions, bookmarks | Subscriptions (who can see it), bookmarks |
| Email forwards, forward | Message (see below) |
| Schedule, chat, pings, wormholes | Not imported |
| Boosts | Not imported (decided 2026-11-23 by the user), though Biwak has reactions |

### Column colors

Decided 2026-11-23 by the user: a card table column's `color` (bc3-api,
"Change color of a column": white, red, orange, yellow, green, blue,
aqua, purple, gray, pink, brown, or `null`) becomes the group's color,
the nearest of the palette (`BASECAMP_COLORS` in
`biwak/importer/importer.py`); a second run takes over a changed color
like a changed title. A to-do list group with a `color` is mapped the
same way.

| Basecamp | Biwak |
| --- | --- |
| white, `null`, anything else | none |
| red, orange | Ember |
| yellow | Moss (the clients' amber is reserved) |
| green | Forest |
| blue | Lake |
| aqua | Glacier |
| purple | Heather |
| gray | Slate |
| pink | Alpenglow |
| brown | Bark |

## Rules

- **Through the operations** (`AGENTS.md`), inside
  `activity.operations.importing(at=...)`: events notify nobody and carry
  the original time; the original times are set on items, comments and
  projects afterwards. Open pages and live editors still check access at
  once when an import changes who sees what. Basecamp doesn't say when
  somebody was assigned: a new to-do's assignments are dated at its
  creation, so the timeline shows them before the comments; people
  assigned since the last run at the to-do's `updated_at` (decided
  2026-11-22).
- **No mails from an import** (decided 2026-11-22: nobody hears about
  anything before people use Biwak): no notifications, questions paused,
  and imported check-in occurrences count as summarized
  (`checkins.operations.add_occurrence()`), so `send_mails` sends no
  summaries of past check-ins (it did, found 2026-11-22), and are never
  "due" (`Occurrence.imported`; decided 2026-11-29 by the user,
  verification round 6: Basecamp's last one, months old, was due after
  "Resume" with its answer trashed), until Biwak asks the question for
  that date itself (resumed on the day): then it's Biwak's, those not
  asked yet are asked (`checkins.md`, found 2026-11-29 in verification
  round 6: nobody was asked that day). Nor do they count as asked for a
  date skipped while paused, trashed or archived (`skipped()`, found
  2026-12-14 in verification round 30: the question asked before stayed
  due). Tests run
  `send_mails` with the after-commit callbacks, where mails are sent.
- **Visibility** as in Basecamp, so a client never sees what was internal
  there: top-level containers and items get Basecamp's
  `visible_to_clients`, children inherit. What was **internal inside a
  visible container** goes into an internal "<container> (internal)"
  (decided 2026-11-21): a top-level folder for docs and files (nested
  folders flattened into it), a list for to-dos (groups of the same
  title; a board for a card table). They follow renames of their
  originals in Basecamp, as Basecamp's change, and so do their groups,
  found by their mapping (`Todolist::Group::Internal`,
  `Kanban::Column::Internal`), not their titles (found 2026-11-28 in
  verification round 1: they kept the old names, a renamed group got a
  second one; twins made before have none and are found by the title
  once). A folder renamed in Basecamp is renamed too (it wasn't).
  **A twin follows its original into the trash and back** (decided
  2026-11-28 by the user; found in the verification's risks: trashing a
  list or folder in Basecamp left its twin, and what was internal,
  active): `items.operations.trash()` and `restore()` take the items
  registered in `FOLLOWERS` along, as they take the descendants (the
  same `trashed_at`, so one trashed on its own stays; an event each, by
  the same person). The importer registers `importer.models.twins()`
  (`ImporterConfig.ready()`): the twins in the original's project,
  found by the mappings. Trashing the twin leaves the original alone,
  and so does merging a list (`merging-lists.md`): only the emptied
  source goes to the trash (decided 2026-12-02, verification round 12).
  **A list, card table or folder made visible in Basecamp** (decided
  2026-11-29 by the user, verification round 4: its unchanged internal
  children stayed in it, visible to clients, while the report said they
  went into the twin): its internal children go into the twin also when
  they're unchanged, now, as the import's change
  (`Importer._twin_of_visible()`); one changed in Basecamp at its time,
  as before. The report ("Internal inside containers visible to clients,
  moved:") names only what goes there in that run: new ones, and those
  not in the twin yet that are changed or in a container made visible
  (it named every internal child at every run). Only what is still
  inside the container (in one of its groups, or a subfolder of it)
  goes there: what staff moved out stays where they put it (decided
  2026-11-29 by the user, found in verification round 5: it was pulled
  into the twin; `Importer._still_inside()`). A twin is made only when
  something goes into it (decided 2026-11-29 by the user, found in
  verification round 5: an empty one was made when staff had moved
  everything internal out; `Importer._needs_twin()`). A twin staff
  deleted in Biwak is made again when something goes into it, a new
  "<container> (internal)" (its groups too), reported as usual, the dry
  run counting it as created (decided 2026-11-29 by the user, found
  among verification round 8's risks: nothing moved, while the report
  said it went into the twin; `Importer._twin()`). It's the import's
  reaction to Biwak's change: created now, by nobody, noted as the
  import's (decided on the way 2026-11-29 by round 8's rule for such
  reactions, verification round 9: it was dated at the container's
  creation in Basecamp, by the creator of what went into it). Its groups
  are made again in later runs too, and after a run stopped halfway: the
  twin's mapping notes when it was made again (`done["made_again"]`),
  written with the new twin in its transaction, which deletes the old
  mapping too (found 2026-12-03 among verification round 14's risks:
  deleted before it, a run stopped in between lost the note and made the
  twin as a first import's), and a group whose mapping is older and points at a deleted group was
  deleted with the old twin (verification round 9: only twins made
  again in the same run got their groups); one staff delete in the twin
  made again stays deleted. An internal folder
  staying where it is without its twin isn't taken for deleted
  (checked 2026-11-29 among verification round 8's risks:
  `_parent_gone()` asks only about the folder itself). What Basecamp
  moves into one staying where it is, or creates there, goes there when
  it's visible in Basecamp; what is internal there goes into the
  "(internal)" twin when staff moved the folder into a visible one, as
  other internal items inside visible containers, reported so, in dry
  runs too (decided 2026-11-29 by the user, found among verification
  round 8's risks: it went into the folder, visible to clients; its
  children inherit what it has in Biwak, `_place()`). Only folders
  have this case: lists and card tables are top level, where staff's
  switch is followed already. A run stopped among the
  children of a container it made visible goes on with them: the
  container's mapping remembers it (`done["made_visible"]`) until its
  children are done, and a folder is stored as read only after its
  children, as lists are (decided 2026-11-29 by the user, found in
  verification round 5: the next run didn't see it as made visible, so
  its unchanged internal children stayed visible to clients for good);
  a dry run knows it too. **A container's visibility is followed only
  where Basecamp changed it** (decided 2026-11-29 by the user,
  verification round 5: any change of a container in Basecamp undid
  staff's switch): lists, card tables, top-level folders and check-in
  questions (their answers are inside) get Basecamp's visibility when
  they're new, or when Basecamp's differs from what it had at the last
  run, noted on the mapping (`done["visible"]`,
  `Importer._visibility()`), as a project's fields are; otherwise
  staff's switch in Biwak stays, also with `--full`. What Basecamp had
  is noted with the recording's state once it was read completely, and
  right away when the run switches it (decided 2026-11-29 by the user,
  found in verification round 5: a run stopped before the container was
  stored as read followed Basecamp again at the next run, over a switch
  staff made in between). Rows from before it
  was noted follow Basecamp once, at their next changed run. **Messages,
  docs, files and email forwards follow Basecamp's switch** whenever
  they changed there (or with `--full`), as before round 5 (decided
  2026-11-29 by the user: "the importer should follow Basecamp"; round
  5's agent had made the rule cover everything with a switch). **The
  report names what clients see again** (decided 2026-12-22 by the user,
  verification round 39: the rule stays, but one made internal in Biwak
  was shown again, with the internal comments written meanwhile, and
  nothing said so): each message, doc and file staff made internal whose
  switch the run undoes, also by following its move into a visible
  folder (and one staff put away by moving it, 2026-12-22, see "Moves are
  followed"), and how many comments written in Biwak clients see with it
  (every one, also from before it was made internal; not imported or
  deleted ones), "Made internal in Biwak, visible to clients again:", a
  dry run "to show to clients again" (`Importer._shown_again()`). Not
  one that was internal in Basecamp until then: its last switch wasn't
  made in Biwak. Email forwards are always internal, so none is shown.
  Children inherit the container's visibility in
  Biwak after the run: in a list or top-level folder staff made visible,
  what's internal in Basecamp goes into the twin when new or changed
  (for folders since 2026-11-29, verification round 9: a top-level
  folder internal in Basecamp and shown to clients by staff had no twin,
  and every later run crashed on its internal children, dry runs too;
  `Importer._folder()` passes on the twin's factory for every top-level
  folder). An internal answer to a
  visible question can't move and is skipped and reported. A question
  made visible in Basecamp whose internal answers were imported stays
  internal and the report names it as a problem (decided 2026-11-29 by
  the user, verification round 4: its internal answers became visible to
  clients); the answers go where the question is in Biwak. A client's
  internal message stays internal.
- **People** by address. Those without an account are created (never
  admins) as staff or client as in Basecamp. **Own staff active in
  Basecamp are active** (decided 2026-11-22: they work in Biwak from
  the start): Basecamp's employees still among the account's people,
  not a tombstone, with a real address. **Everybody else is inactive**
  (clients, externals, placeholders, people gone from Basecamp), so
  nobody else gets mail or a login before someone decides
  (`activation.md`); the operations accept inactive people only inside
  `importing()`. Active people are never marked as left by a later run.
  Somebody added in Biwak with the address (capitals don't count) after
  the run read everybody stops the run with a plain message, "Somebody
  with the address … was added in Biwak meanwhile: run the import
  again." (`ImportRefused`, the command's error), not a traceback
  (decided 2026-12-04 by the user, verification round 15's risks); the
  next run finds them.
- **Excluded projects** (decided 2026-11-22): `importer.EXCLUDED` lists
  Basecamp project IDs never imported; a run for one reads only the
  project and reports it as skipped.
- **Basecamp's sample people are never imported** (decided 2026-11-22):
  `DummyUser` entries (made-up colleagues with `example.com` addresses,
  from the demo project every new account gets). A project with any of
  them among its people is Basecamp's sample project: skipped before
  anything is written, reported as a problem. One turning up anywhere
  else stops the run (`ImportRefused`, the command's error).
  Companies become organizations: employees get the own organization,
  clients and collaborators their company's (collaborators become
  externals). Existing people keep theirs. A company is the organization
  it was imported as before (by Basecamp's company ID, `Company` in the
  mapping), else the one of its name (ignoring case and spaces), else a
  new one: a client organization for a client, an external one for a
  collaborator (the kind is stored, decided 2026-11-28,
  `organizations.md`). Somebody whose company is an organization of the
  other kind (a client of an external one, a collaborator of a client
  one) gets none, and the report names them as a problem. **A company
  with clients and collaborators is a client organization** (decided
  2026-11-29 by the user: "clients win"): a new one is a client
  organization when any of the account's people of the company is a
  client (`/people.json`, read once per run), also when a collaborator
  comes first; its collaborators get none, reported. The run remembers
  the kind of each organization it creates (`Importer._new_organizations`,
  `_company_organization()`), so a dry run, which creates none, reports
  the same people and problems (found 2026-11-29 in the risks checked
  again: it didn't report the collaborator). **The account's own company** (its employees') never becomes
  an organization, whatever it or the own organization is called
  (decided 2026-11-22: renaming the own organization made every run
  create the company again); its collaborators are externals without
  one. **Merging organizations** moves the mapping to the organization
  merged into (`organizations.operations.merge()`), so a merge sticks,
  also one made during a run: the run reads the mapping again when its
  organization is gone and follows it (decided 2026-12-03 by the user,
  verification round 14: the run's copy pointed at the deleted source,
  and the next new person of the company made it again). **New people
  join their organization as invited ones do** (`lock_joined()`): its
  kind is decided on as it is under the lock, so one converted meanwhile
  to the other kind gets nobody who doesn't fit (imported without an
  organization, reported), and one merged or deleted meanwhile is looked
  up again (found 2026-12-03 among verification round 14's risks: a
  staff member went into an organization made a client one).
  **Without a company the domain decides** (decided by the user
  2026-11-23: people removed from Basecamp have no company, so staff of
  the own organization's domain who left were imported as individual
  externals): a new client or collaborator without a company gets the
  organization whose domains include the address's, as invitations do
  (`org_ops.for_new_person()`; free-mail domains never match; only where
  they fit its kind; the own and external organizations only when an
  admin imports, `org_ops.can_touch()`). A collaborator who gets the own organization
  so is own staff, still inactive like collaborators (waiting to be
  activated). The dry run says so after the kind: "Gus Example
  <gus@team.example> (staff, Example Team by the address)". People with
  a company (also the own company's collaborators) keep the rule above.
- **People who left** (decided 2026-11-22, `activation.md`): the
  account's people (`/people.json`) are read once per run, also when
  later runs skip unchanged recordings; inactive people who turn up in a
  project but aren't among them get `left_at` (the run's date). The
  report lists them ("People who left Basecamp:"), a dry run too
  without writing. People with `left_at` who are among the account's
  people again get it cleared ("Back in Basecamp:", decided 2026-11-22
  by the user), only when the importer set it (`left_in_basecamp`), not
  when somebody was deactivated in Biwak. **Back with a new Basecamp
  ID** (removed and added again, Basecamp makes a new person for the
  same address and keeps the old one as a tombstone): the new ID is
  matched by the address and mapped to the same person, so both are;
  who is among the account's people under any of their IDs hasn't left
  (found 2026-11-28 in verification round 1: marked left and cleared in
  every run, listed under both headings). The people's mappings are
  asked again before anybody is marked: another run may have mapped a
  new ID meanwhile (a race, found 2026-11-28 in the verification's
  risks).
- **Marks:** imported people get a drawn mark like everybody when
  they're created (`people.md`, "Stage 2: drawn marks"), counted with
  the organization's people who haven't left, so those imported
  together, waiting to be activated, get different ones.
- **Profile images** (decided 2026-11-21): for people without an image
  in Biwak, `avatar_url` from `people/<id>.json` (`people.json` has
  null), processed like an upload, never overwriting one. Basecamp's
  generated ones (a flat square with initials, its beige placeholder)
  are skipped, told apart by content (`looks_generated()`: scaled to 64
  pixels, the four corners within 12 per channel, and quantized to 8
  colors the most common covering at least 60 %). Images over 50
  megapixels aren't decoded at all (`biwak/images.py`, the previews'
  and uploads' limit, found 2026-11-29, verification round 7): a
  problem in the report like a missing image, the person keeps the
  drawn mark. A dry run fetches nothing; people with an image are never
  fetched again.
- **Titles too long** for Biwak's columns (decided 2026-11-29 by the
  user, verification round 7: a to-do's over 500 characters, a group's
  over 200, aborted the run; whether Basecamp allows them is unknown)
  are cut with "…" at a word boundary (`importer.fit()`; an item's 500,
  a group's or column's 200, an "(internal)" twin's to fit with its
  suffix). Nothing is lost where there's a text: the full title is the
  first paragraph of a to-do's (or card's) notes, a list's description,
  a message's or email forward's text, as plain text (Markdown's
  characters escaped), above Basecamp's text (`with_full_title()`).
  Built from Basecamp's text at every update, so a later run doesn't
  add it twice. A doc's full title stays its heading (its title is cut
  from it, `doc-titles.md`); folders, card tables, check-in questions,
  groups and columns are only cut. The report lists each new or changed
  one, a dry run too ("Titles too long for Biwak, cut:", with its length
  and the limit). Project and template names (200) and file names
  aren't cut (open: not seen too long).
- **Rich text:** HTML to Markdown with `markdownify`
  (`biwak/richtext/htmlmarkdown.py`, shared with pasting); mentions of the
  project's people become `[@Name](person:ID)`, others stay `@Name`;
  files in texts are downloaded once and attached, as the text's author;
new ones in a text changed in Basecamp are linked to its item by the
importer (found 2026-11-28 in verification round 1: the operations link
only their actor's uploads, Basecamp's changes name nobody, so the
cleanup deleted them a day later). A file in texts of several items (or
projects) is downloaded once and gets a row per item sharing the stored
file (`Importer._own_attachment()`, as the next to-do of a repeating
one, `files.md`; found 2026-11-28 in verification round 1: the second
text reused the first item's row and showed a plain "attachment"), in
the item's project (found 2026-11-28 in the verification's risks: an
item moved alone to another project got its row in the old one). **Links to
  recordings** (on `3.basecamp.com` and `app.basecamp.com`) keep
  Basecamp's address in the stored text and are shown as links to a
  trampoline, `/basecamp/?to=<address>` (`render_markdown()`,
  `biwak/importer/links.py`; decided 2026-11-28 by the user): it leads
  to what was imported from the recording when the person may see it (a
  comment's anchor, `#__recording_ID`, to the imported comment; a
  group's link, `todolists/ID` like a list's, to its list at the group,
  `#group-PK`, found 2026-11-28 in verification round 1: they led to
  Basecamp; a card table column's, `card_tables/columns/ID`, the same,
  and a check-in answer's, `question_answers/ID`, to the answer, found
  2026-11-28 in the verification's risks; a forward's reply's anchor to
  the comment, mapped as `Inbox::Reply`, found 2026-11-29 in the risks
  checked again: it led to the message), else to Basecamp. Nothing is looked up to show a text; whatever was imported
  first, links pasted later work too, and a link doesn't tell whether
  its target is in Biwak ("not imported" and "not visible" both lead to
  Basecamp). Only Basecamp's addresses of recordings (else 404: no open
  redirect), signed in only; public pages keep Basecamp's link. Before,
  the importer rewrote the stored texts at the end of each project,
  which missed targets imported in later runs.
- **Check-ins:** the schedule becomes a rule through
  `schedules.validate()` (`every_day` with days weekly on those,
  `every_other_week` interval 2, `every_month` by day or by
  `week_instance`: "the 2nd Monday", and "the last Monday" as the last
  one whether Basecamp says -1 or 5), in the installation's time zone
  (Basecamp's has none; confirmed 2026-11-21), `start_date` the first
  date. Imported **paused**, so Biwak doesn't start mailing people
  unasked; the pause is the import's own (`importing(noted=)`, "Biwak
  paused …" at the creation's time; decided 2026-12-13 by the user,
  verification round 29: it was in the Basecamp creator's name). Occurrences come from the
  answers' `group_on`, and count their answers' authors as asked
  (`Occurrence.asked`; decided 2026-11-28 by the user: they asked
  nobody; those imported before by `importer` 0005). A later run updates a changed question's title
  and schedule (it stays paused) and a changed answer's text, as
  Basecamp's changes (found 2026-11-28 in verification round 1: neither
  was updated). The question's visibility is followed like a message's
  (found 2026-11-28 in the verification's risks: it wasn't, so an
  internal answer to a question made internal landed visible to
  clients). A person's second answer for the same day is skipped and
  reported, unless the first is in the trash, here or in Basecamp's
  (its trashed listing, `Importer._answered()`): one active answer per
  person (round 4, `checkins.md`; found 2026-11-29 in verification round
  5: an answer given again after the old one was trashed in Basecamp was
  skipped for good).
- **Email forwards** (decided 2026-11-23 by the user): each forward
  becomes an internal message (also when a client forwarded it) in the
  category "Email forwards" with 📨, created when missing like the
  others. By the forwarder, with the line about the original sender above
  the text as when filing a forwarded mail (`forwarding.md`: "Forwarded
  from <ada@example.org>, 3 Dec 2026"; Basecamp gives only the sender's
  address, the date is the forward's), in the forwarder's language. The
  text is the mail's plain lines (Basecamp keeps them with autolinks,
  `convert.plain_to_markdown()`), files as in other texts; replies become
  comments. The API wants the bucket in the path here
  (`/buckets/ID/inboxes/ID/forwards.json`,
  `/buckets/ID/inbox_forwards/ID/replies.json`; without it 404, checked
  2026-11-23). Archived forwards can't be found: the recordings' listing
  refuses the type, the forwards' listing ignores `status=archived`
  (both checked 2026-11-23).
- **Repeating to-dos** (2026-11-23; an earlier version of this spec said
  the API has none): a to-do's `repetition_schedule`, in the to-do and
  in its list's listing, though not in Basecamp's documentation. Only
  the newest to-do of a series has it: Basecamp creates the next one
  ahead and moves the schedule on, as Biwak moves the rule
  (`todos.md`), so older ones, open or done, come in without a rule and
  nothing branches. Only open, active to-dos get a rule (completing one
  with a rule while importing would make a next one); `end_date` is the
  end date, the time of day is dropped (to-dos have dates). A schedule
  we don't know is a problem in the report and the to-do doesn't repeat.
  An end before the due date (postponed in Basecamp past the series'
  end) comes in as it is and the series ends (decided 2026-11-29 by the
  user, verification round 5: `check_repeats_until()`'s refusal aborted
  the run; it doesn't refuse while importing).
  `recurrence_of()`:

  | `frequency` | `days` | Rule |
  | --- | --- | --- |
  | `every_week` | weekdays (0 Sunday) | weekly on those days |
  | `every_day_of_month` | days of the month | monthly on those days |
  | `custom_month` (`month_interval`) | days of the month | every n months on those days |
  | `every_month` (`week_instance`) | a weekday | monthly on the nth weekday |
  | `every_day`, `every_other_week` | weekdays | as for check-ins |

  The 29th to 31st alone fall on the last day of shorter months. Seen in
  the API 2026-11-23: the first four. Unlike Basecamp, the next to-do
  only comes once the current one is completed.
  **Imported before** (decided 2026-11-23 by the user): to-dos imported
  before schedules were stay unchanged in Basecamp and are skipped by
  later runs; the listing gives their schedule anyway, so a later run
  adds it, without a request and without `--full`, to an open to-do
  without a rule which never had one in Biwak (no edit event of its
  repeat, by anybody or an import: a rule removed on purpose stays
  removed). Not one completed in Biwak, whose rule went on to the
  next to-do, and reopened (round 2 of the verification, 2026-11-28);
  nor one completed in Biwak and changed in Basecamp, open there: Basecamp
  wins and reopens it, without the rule, which stays with its next to-do
  (found 2026-11-29 in the risks checked again: two series).
  **Completed in both**, Biwak's next to-do and Basecamp's (a new
  recording with the schedule) are one series (decided 2026-11-29 by
  the user, verification round 6: two series; "people only start
  working in Biwak for real once the Basecamp project is archived, so it
  shouldn't happen often"): a new Basecamp to-do with a schedule is
  mapped to the open next to-do Biwak made (`previous`), not imported
  itself, with a rule, in the list it comes into, of the same title; of
  several, the one due on Basecamp's date, else none matches and it's
  created as before (`Importer._match_next()`). It's then updated as
  Basecamp's change (title, notes, dates, rule, assignees). **It is
  Biwak's to-do** (found 2026-11-29 in verification round 7: taken for
  new, its subscribers and unsubscriptions were replaced, Basecamp's
  change was dated at Basecamp's time, before the to-do existed, and its
  `created_at` moved back): the mapping notes the match
  (`done["matched"]`), so later-run rules apply from the start (only
  adding subscribers, skipping who unsubscribed), its creation counts as
  a change of every field, so what Basecamp's older change overwrites
  happens now (`_undoes_biwak()`, "For every field" above), and it keeps
  its own times (`_stamp()` leaves it). A comment on Basecamp's to-do
  older than Biwak's to-do is dated now, the import's time, still in its
  author's name and not noted as the import's (decided 2026-11-29 by the
  user, verification round 8: commented before the to-do existed). Not in a
  list the run creates. The report names each match ("Matched to
  Biwak's next to-do: list "Kitchen plan": Water the plants", a dry run
  "To match …"; a Biwak to-do once, also in a dry run, which maps
  nothing: found 2026-11-29 among verification round 7's risks; a title
  too long reported as cut, a dry run too: found 2026-11-29 in
  verification round 8) and counts it as an update, the dry run too (decided
  2026-11-29 by the user: easier to check). The report lists them ("Schedules added to to-dos imported
  before", a dry run "to add").
- **Archived** (decided 2026-11-21, `archiving.md`): archived to-dos
  come in completed at the recording's `updated_at`, by who completed
  them when Basecamp names them, else by nobody as Basecamp's change
  (`_from_basecamp()`; found 2026-11-28 in verification round 1: the
  importing person completed them), with their comments;
  archived lists and projects stay archived; archived messages, docs,
  files and questions are skipped and listed in the report.
- **Templates** (decided 2026-11-22, `templates.md`): `--templates`
  imports the account's project templates and its to-do list library
  as templates, once per import (with or without `--project`). The API
  serves them like projects: `GET /templates.json`, each template a
  bucket with a dock (fetched from `/templates/ID.json` when the listing
  has none), its tools imported as a project's; the library is `GET
  /template_library/todolists.json` → `{bucket, todolists}`, one
  template named "To-do list library" whatever the bucket's name
  (decided 2026-11-22: one library) holding those lists. Mapped as `Template`, so a second run
  updates them; created with `create_template()`, so no members
  (Basecamp's people of a template aren't added), visibility as in
  Basecamp, archived templates archived at their first import only. `Importer.run_templates()`.
- **Not imported:** trashed recordings (anything in Basecamp's trash:
  to-dos, messages, docs, files, comments; confirmed 2026-11-21), pins of
  messages (not in the API), older versions of files, docs' history.
- **Trashed and deleted** (decided 2026-11-28 by the user, found in
  verification round 1: both were ignored or came back): what is trashed
  in Basecamp after it was imported is trashed in Biwak, as Basecamp's
  change (at its `updated_at`, by nobody; now when it was changed in
  Biwak after that, `_changing()`, found 2026-11-28 in the
  verification's risks: the timeline said "restored" of what was in the
  trash; any change since decided 2026-11-29 by the user, verification
  round 4: it sorted before a completion in Biwak, "completed" after
  "trashed"), once: the mapping remembers it
  (`trashed_at`), so restoring it in Biwak sticks. Basecamp's listings
  leave trashed recordings out; `/projects/recordings.json?type=T&bucket=B&status=trashed`
  lists them (the Basecamp CLI's `recordings --status trashed`), a request
  per type and project on every run: lists, to-dos, cards, messages,
  folders, docs, files and check-in answers (`importer.TRASHED`). The
  report lists them ("Trashed in Basecamp, trashed here:", a dry run "to
  trash here"). **Missing from Basecamp's listings** (decided 2026-11-28
  by the user; the recordings' listing refuses their types, and Basecamp
  lists groups as `Todolist`): check-in questions
  (`questionnaires/ID/questions.json`), email forwards (`forwards.json`)
  and groups (`todolists/ID/groups.json`; columns, below) imported before and missing
  from their listing were trashed there (`importer.MISSING`,
  `Importer._missing()`, `_missing_groups()`): trashed here, now (Basecamp
  doesn't say when), by nobody, once (the mapping's `trashed_at`), and
  restored when they're listed again, as the others. Only from a listing
  read completely: a tool switched off and skipped, or a listing not
  found, concludes nothing; `--since` skips only leaves, never these
  listings. Archived questions and groups aren't missing: their
  `status=archived` listing is asked when something is (one request).
  Archived forwards can't be told apart (the listing ignores
  `status=archived`): one archived in Basecamp is trashed here too.
  **Only the listing of the Basecamp project it came from** decides
  (decided 2026-11-29 by the user, verification round 4: a forward moved
  in Biwak into another imported project was trashed by that project's
  runs and restored by its own's, back and forth): the mapping stores
  the Basecamp project (`ImportedObject.basecamp_bucket`, set whenever a
  listing of the project has it, so one Basecamp moves to another
  project follows; also what `--since` skips, decided 2026-11-29 by the
  user: rows `importer` 0006 guessed wrong were fixed only at their next
  change; no query unless it differs), and a run looks at the rows of its own, wherever the
  item is in Biwak now. Rows from before were filled by `importer` 0006
  from the project the item was in before its (or its top-level
  ancestor's) first move to another project; rows it couldn't tell are
  judged by what is in the project, as before, until a listing has them.
  Groups and columns too (found 2026-11-29 after verification round 6:
  a group moved in Basecamp to another imported project was trashed by
  its old project's runs and restored by the new one's, by turns): its
  mapping follows the Basecamp project whose listing has it, and only
  that project's runs find it missing. The old project's run before the
  new one's first trashes its to-dos once, and the new one's restores
  them, as for a forward. The group stays in its list in Biwak, as a list
  moved to another Basecamp project would (the import never moves across
  projects). Biwak has
  no trash for groups: a group's imported to-dos are trashed, those in
  its twin in the "(internal)" list too, the group stays; they come back
  with their own mappings when the group is listed again. **Only the
  to-dos no listing of the run had elsewhere** (decided 2026-11-29 by the
  user, verification round 4: a to-do moved in Biwak into a group trashed
  in Basecamp was trashed with the group's own), and only the Basecamp
  project's: they're trashed at the project's end, once every to-do
  listing was read (`Importer._missing_groups_todos()`), and only then
  is the group's mapping noted as trashed, so a run stopped before finds
  it missing again (found 2026-11-29 in verification round 5: its
  to-dos were never trashed). **A group moved to another list** in
  Basecamp (whether or not Basecamp allows it) is followed (decided
  2026-11-29 by the user, found in the risks checked again: the next run
  stopped at its to-dos, "The group belongs to another list", and every
  run after it): a group listed by another list of the run isn't
  missing; a group of its title and color is made in the new list, its
  to-dos are moved into it as Basecamp's change (those in its twin into
  the new list's twin, or into the group when the new list is internal),
  the mapping moves to it and the old one is deleted
  (`Importer._group_moved()`; Biwak can't move a group between lists).
  From an internal list into a visible one, its internal to-dos go into
  the new list's twin, also unchanged ones, reported like the others
  (found 2026-11-29 in verification round 6: they went along, visible to
  clients), each once, a dry run too (found 2026-11-29 among
  verification round 8's risks: a dry run named one changed in Basecamp
  twice). The new group keeps Biwak's "Keep untouched to-dos" (also
  its twins' groups take the original's) and comes where Basecamp has it
  among the list's groups, its `position` (found 2026-11-29 in
  verification round 6: made again with its title and color, at the
  end).
  One whose list was moved to another project in Biwak stays there, as
  the import never moves across projects: the run's new to-dos of it come
  into the list Basecamp has, ungrouped. **Columns** missing from their
  card table's record (its `lists`) are followed like groups (decided
  2026-11-29 by the user; they weren't, so their cards stayed active):
  trashed with the cards no listing had elsewhere, restored when listed
  again (`MISSING`, `GROUPED`). Columns aren't archived, so no archived
  listing is asked. A record without `lists` concludes nothing, as a
  listing not found (2026-11-29, verification round 6's risk: all its
  cards were trashed). **The report names what a missing group or column
  trashed** (decided 2026-11-29 by the user): under "group: Week 1",
  `to-do in group "Week 1": Peel potatoes` (`card in column …` for
  cards), each that wasn't in the trash already. **Comments** missing from a
  recording's comments (read completely, or a count of none) were
  trashed in Basecamp: only listed in the report ("Comments trashed in
  Basecamp, kept here:"), they stay (Biwak can't trash a comment).
  A comment **without text** in Basecamp reads "(empty comment)" (Biwak's
  can't be blank; stored in English like "(internal)"; found 2026-11-29
  in an import, it aborted the run; a placeholder decided by the user).
  **Restored in Basecamp** after the import trashed it (decided
  2026-11-28 by the user, verification round 2: it stayed in the trash,
  was deleted after 30 days and never imported again): restored here, as
  Basecamp's change (by nobody, now when Basecamp's `updated_at` is older
  than the trashing, `_changing()`), and the mapping's `trashed_at`
  cleared, so trashing it in Basecamp again is followed. Not when
  somebody trashed it in Biwak after the import did (its last trashing
  isn't the import's): it stays in the trash, the mapping is cleared all
  the same. Inside a list or folder trashed in Biwak it stays in the
  trash and comes back with it (its `trashed_at` the container's). Found
  by the listings before the check for changes (restoring may keep
  `updated_at`), and before `--since`'s: a leaf whose mapping has
  `trashed_at` isn't skipped (found 2026-11-28 in verification round 3:
  `--since` skipped it, so it stayed in the trash and was purged after
  30 days); the report lists them ("Restored in Basecamp, restored
  here:", a dry run "to restore here"). Not what Basecamp's trashed
  listing has, which is always asked (`Importer._still_trashed()`): a
  listing from the answer cache may be older than the trashing (found
  2026-11-29 in verification round 5: every run within the cache's hour
  restored it and trashed it again); it's skipped as unchanged.
  **New in a list or folder in Biwak's trash** (decided 2026-11-28 by the
  user, verification round 2: new Basecamp to-dos, docs, files and
  folders were created active inside it, `refuse_closed()` is off while
  importing): they arrive trashed, with the container's `trashed_at`
  (`Importer._in_trash()`), so they come back when it's restored and go
  when it's purged, like its other children. An "(internal)" twin made
  for one in the trash is in the trash with it, with its `trashed_at`,
  and so is what goes into it (found 2026-11-28 in the verification's
  risks: an internal to-do went into an active twin; `Importer._twin()`).
  **Moved there in Basecamp**
  the same (found 2026-11-28 in verification round 3: a to-do, doc, file
  or folder moved into a list or folder in Biwak's trash stayed active
  inside it): after the move it is in the trash with the container's
  `trashed_at`, and what it contains with it; one trashed on its own
  stays as it was. **Moved out of one in Biwak's trash** (decided
  2026-11-28 by the user, verification round 3: it was moved but stayed
  in the trash with the old container's `trashed_at`, and was purged
  with it): Basecamp's later change wins, into an active list or folder
  (or a project's top) it is restored, by nobody, as the other restores
  (`Importer._out_of_trash()`), with what it contains that went with
  it; into another one in the trash it takes that one's `trashed_at`.
  Not one somebody trashed on its own in Biwak (a `trashed_at` other
  than the old container's): it stays as it was.
  What was deleted in Biwak (from the trash after 30 days, or in the
  admin) **isn't imported again**: its mapping stays, marked deleted
  (`deleted_at`), nothing in it is imported either (new to-dos of a
  deleted list, docs of a deleted folder, answers of a deleted question,
  comments), and the report counts it ("1 deleted in Biwak"); a deleted
  project or template is skipped, reported as a problem. People,
  companies and files in texts are made again (`importer.REMADE`): the
  people and organizations are needed, and so is a file a text changed
  in Basecamp refers to. Their mappings are deleted by a run, never by a
dry run (found 2026-11-29 in the risks checked again: a dry run deleted
those of people and companies deleted in Biwak).
