# Verification rounds

Looking for behaviour the tests don't cover, above all scenarios combining
features over time, and keeping the open findings here until they're
fixed or decided (adapted from Workbench's `specs/verification.md`,
decided 2026-11-28 by the user).

**Status:** spec written (2026-11-28); rounds 1, 2 and 3 run on
2026-11-28; round 2's questions were answered and built the same day,
round 3's too; rounds 4 and 5 and a second check of the risks run,
decided and built on 2026-11-29; round 6 run, decided and built on 2026-11-29; round 7 run, decided and built on 2026-11-29; round 8 run, decided and built on 2026-11-29; round 9 run, decided and built on 2026-11-29; round 12 run, decided and built on 2026-12-02; round 13 run, decided and built on 2026-12-02, its and round 12's risks checked, decided and built the same day; round 14 run, decided and built on 2026-12-03, its risks checked, decided and built the same day; round 15 run, decided and built on 2026-12-04; rounds 16 and 17 and their risks run, decided and built the same day; round 18 run, decided and built on 2026-12-05; round 19 run, decided and built on 2026-12-07; round 20 run, decided and built on 2026-12-08; round 21 run, decided and built on 2026-12-08; round 22 run, decided and built on 2026-12-09; round 23 run, decided and built on 2026-12-09, its risks checked the same day, decided and built on 2026-12-10; round 24 run, decided and built on 2026-12-10; round 25 run, decided and built on 2026-12-11; round 26 run, decided and built on 2026-12-11; round 27 run, decided and built on 2026-12-13; round 28 run, decided and built on 2026-12-13; round 29 run, decided and built on 2026-12-13; round 30 run, decided and built on 2026-12-14; round 31 run, decided and built on 2026-12-14; round 32 run, decided and built on 2026-12-14; round 33 run, decided and built on 2026-12-16; round 34 run, decided and built on 2026-12-17 (its notification items held for the review); round 35 (integrations) run, decided and built on 2026-12-17; round 36 run, decided and built on 2026-12-18; round 37 run, decided and built on 2026-12-20; round 38 run, decided and built on 2026-12-21; round 39 run, decided and built on 2026-12-22. What's open now is under "Open now";
the rounds below are the history (each open list says where it was
settled).

## Why

Each part is tested on its own; the bugs found in use are in the
combinations and in what happens later. Found on 2026-11-28 alone: an
import run stopped halfway left a person "Inactive" instead of "People
who left" (later runs skip unchanged recordings, so she was never looked
at again); later runs recorded Basecamp's changes in the creator's name,
so somebody who had left months before "edited" a to-do; links between
projects imported in a different order stayed Basecamp's; every live
update marked the forms that scripts had changed as new.

## When

From time to time: after a batch of parts is merged, before a larger
Basecamp import, or when the user asks what we're missing. A round is
started by the user or proposed to them, never on its own (agents cost
time and load the machine).

## A round

1. **Pick the areas** (below) and give each to an agent of its own, at
   most four at once (`AGENTS.md`: several agents running tests had the
   machine at a load above 13). The brief: read `AGENTS.md`, `SPEC.md`,
   the area's specs, the code and the tests, **read-only and without our
   hypotheses**; what's covered already (the tests, the area's commits
   in `git log`, the findings of earlier rounds below); look for
   scenarios over time and across parts, through every entry point.
   Separate **verified bugs**, each shown with a throwaway test (run
   alone: `./runtests.sh <module> --exclude-tag e2e --parallel 1`; a
   browser test only for JavaScript or htmx) which it deletes
   afterwards, from **untested risks** and **questions** (behaviour the
   specs don't decide). Each finding: the scenario step by step, what
   happens, what the spec says or what would be expected, the code
   (`file:line`).
2. **Check every finding** against the code before relying on it: run
   the throwaway test again, read the lines. Agents' findings come back
   as sure as their mistakes.
3. **Ask the user** where the behaviour is a decision rather than a bug,
   several questions at once; the answer goes into the part's spec
   (dated) and here.
4. **Fix the bugs** as `AGENTS.md` says ("Fixing bugs": the failing test
   first): a branch per area, one commit per fix with its test, help and
   spec; merged, pushed in a batch. Tests go next to the code, browser
   tests only for JavaScript and htmx, CLI round trips into
   `biwak/test_cli.py`.
5. **Keep the open findings here** until they're done, so that the next
   session continues there; fixed ones are summed up in a line (git keeps
   the rest), decisions stay listed under their round.

**Data:** the user may pull a copy of production into the local
database; agents may read it to check a finding (counts, shapes), never
change it, and nothing of it goes into this file, tests or commits
(`AGENTS.md`, "Data": made-up names only; "a person who left", "a to-do
in a project imported later").

## Areas

What each agent looks at; scenarios over time, across parts and through
every entry point. Not CSS layout (screenshots, `AGENTS.md`).

- **Visibility** (`access.md`): switches on containers, moving items
  between visible and internal places, what clients create and change,
  members joining and leaving, the stored visibility against the tree
  (`check_visibility`). Through every entry point: pages, the feed and
  item histories, the lantern, search, Home, mails and digests, replies
  by mail, web pushes, live updates and the docs' websockets, the API and
  the CLI, public links, attachments' URLs, the calendar feed, the
  palette, the Basecamp trampoline.
- **The Basecamp import** (`import-basecamp.md`): later runs (skipping
  unchanged recordings, `--since`, `--full`), runs stopped halfway and
  started again, Basecamp winning over changes made in Biwak meanwhile,
  people leaving and coming back, who and when events name, links
  between projects imported in any order, the caches.
- **To-dos over time** (`todos.md`, `start-dates.md`, `stale-todos.md`):
  repeating to-dos completed, reopened and marked obsolete, start and due
  dates, moving between lists and projects, copying lists, templates,
  archiving lists, the trash and its 30 days, the to-dos page's filters
  and groupings.
- **People** (`people.md`, `organizations.md`, `activation.md`,
  `handover.md`, `teams.md`): activating, deactivating, leaving,
  handing over, changing organizations (externals), teams, inactive
  assignees and subscribers, mentions of people who can't see the item.
- **Notifications** (`notifications.md`, `lantern.md`, `quiet-hours.md`,
  `web-push.md`, `mail-sending.md`): subscriptions and levels, quiet
  hours, digests, replies by mail, pushes, the outbox's retries, bounces,
  the lantern's counts and reading by acting.
- **Docs and files** (`files.md`, `collaboration.md`, `editor.md`,
  `public-links.md`): editing live and through the API at once, versions,
  drafts, read-only docs, ticking checklists, attachments, moving between
  folders.
- **Check-ins** (`checkins.md`): schedules, pausing, summaries, people
  asked who leave or lose access.
- **API and CLI** (`api-cli.md`): the same operations, permissions and
  visibility as the pages, `MINIMUM`, the agent skills' commands.
- **Who did what** (`auditing.md`): the audit log's user names
  (requests, tokens, `fairy_tasks`, the importer), events' actors and
  times.

## Open now

What's still open after the rounds (2026-11-29), each found while
building; everything older is settled (see the rounds):

- Import: a group moved to another list in Basecamp leaves its unchanged
  internal to-dos behind in "(internal)" twins in other projects; a
  to-do in a list not imported from Basecamp, made internal there after
  staff moved it, stays visible (there's no twin; the report names it).
- A three-way race (completing a to-do moved meanwhile while another
  move goes the other way) can still deadlock: PostgreSQL aborts one
  request, which is rolled back whole and answers with an error; that
  person does it again (no automatic retry; accepted for now, the user).
  Since one lock per project it's the one exception to the order
  (`lock_projects_of()`: the project an item moved to while the
  operation waited for the old one's lock, `access.md`).
- The import's first run is near its query budget (`QueriesTest`).
- `TilesTest.test_the_trash_for_the_selection` failed once under heavy
  load: ignored unless it fails again (the user).

`check_visibility` in production found no differences (2026-12-09, the
user): round 6's first bug left nothing behind.

Found while building round 6 and fixed on 2026-11-29 (each in its
part's spec): answering a question trashed meanwhile is refused under
its lock ("This isn’t here anymore", a reply by mail answered as
`no_access`); filing a forwarded mail as a to-do into a list closed
meanwhile is the form's error or a 400, the mail kept; a public link
decides on the item read again under its project's lock, which archiving
the project takes first; `move_item()` checks that a folder isn't
moved into itself under its locks. Round 6's risks `stale.mark_warned()`
(each to-do checked again under `_locked_todo()`) and two restores at
once (`restore()` reads the item again under its lock; the second is
refused, one event) are fixed too.

**Accepted** (kept as they are, see the rounds): search paging may miss
what's edited while reading; things missing from Basecamp's listings
are trashed "now"; "(internal)" twins stay in the first project after a
move; archived forwards are trashed like trashed ones; a question kept
internal for its answers isn't checked again; a resumed question gets
Basecamp's schedule back; an event's title can be one request old; the
calendar's `DTSTAMP` counts internal events; a reply by mail racing a
trashing gives one logged error; a repeat moved to the next to-do
follows only what the editor sees; an old audit row of one person whose
short name has ", " shows as text; confirming who you are with an
authenticator app or a passkey that a sign-in reset deletes at that
moment is a 500 (allauth's `record_usage()` saving a deleted row; the
person is signed out by the reset anyway; decided 2026-12-10 by the
user: fixed when it happens), turning the app off then too (decided
2026-12-11 by the user, round 26).

## Rounds

Each round gets a section: the date, the areas and agents, a line on
what was fixed (the commits after "Verification: …"), and the open
findings:

- **To fix:** verified bugs and decided changes, by area, until fixed.
- **Decided, no change:** behaviour the user decided stays.
- **Data:** what to fix in production's data, without names.
- **Risks and questions:** open until tested or decided.
- **Ideas:** for later, not findings.

### Round 1 (2026-11-28)

All nine areas, an agent each, four at once, each in its own worktree
and database (`../biwak-verify-<area>`, `biwak_verify_<area>`, no
`STORAGE_URL` or `RESEND_API_KEY`). Every bug below was shown by a
throwaway test that was run again and failed before it was listed.
Fixed (each in its part's spec):

- **Import:** later runs leave recordings unchanged in Basecamp alone
  (Biwak's changes stay); a dry run writes nothing for projects imported
  before; moves in Basecamp are followed; trashed in Basecamp is trashed
  here, deleted here isn't imported again; a project archived in
  Basecamp is archived only at its first import; renames and archiving
  of projects and templates name nobody, at Basecamp's time; new files
  in texts changed in Basecamp are linked; `--since` doesn't store a
  recording as completely read when it skipped older comments; changed
  check-in questions and answers are updated; links to a list's group
  lead to the group on its list; archived to-dos without a completion
  are completed by nobody, at Basecamp's time; the same Basecamp file in
  texts of several items gets a row per item, sharing the stored file;
  "(internal)" lists and folders and their groups follow renames, and
  folders do too; a project's and a template's archived state comes from
  Basecamp only at the first import, both ways; people back with a new
  Basecamp ID haven't left (they were marked left and back in every
  run); a recording's comments are read again when its listing is newer
  than their cached answer.
- **To-dos:** stale to-dos are marked obsolete on the promised day;
  copies keep a group's "Keep untouched to-dos for a year" and
  deactivated assignees and people asked instead of failing; archived
  lists and lists in archived projects take no new or moved to-dos; the
  next to-do of a repeating one keeps deactivated assignees and
  subscribes the list's watchers; trashing the next to-do ends the
  series; the next to-do shares the files its notes show; `keep/`
  refuses completed and obsolete to-dos (page, API, CLI); the warning
  mail leaves out to-dos no longer stale since the run; `POST
  todos/{id}/move/` refuses completed to-dos and `previous_id` only
  names a to-do the reader sees.
- **People:** the API keeps deactivated assignees (one to-do and
  "Assign…" with `--replace`) and check-ins' people asked who were
  deactivated (the form too); the Django admin drops subscriptions when
  access is lost and activates through `activate()`; deactivating and
  "Reset sign-in…" remove push devices; single sign-on's 24-hour end
  keeps the push device; mentions of people deactivated later show
  their current name, linked, marked inactive; staff made client in the
  Django admin lose what they can't see and their teams, a client made
  staff only in the own or an external organization; inviting someone
  waiting to be activated activates them; activating with the mail
  someone in no project is refused; withdrawing an invitation unassigns
  before choosing between deleting and deactivating; "Reset sign-in…"
  counts push devices (CLI 0.78.0); an organization changed while
  somebody is inactive drops only the subscriptions they couldn't open
  once back.
- **Notifications:** a first mention merged into an edit marked unread
  is mailed and pushed; unsubscribing from a to-do stops its column
  moves, also through the mail's link; notifications of an item trashed
  or hidden when their mail is due are kept unmailed; one "Assign…"
  across projects is one entry in the digest; the outbox gives up
  retries to deactivated people and undeliverable addresses; the
  admins' notice names the outbox's retention (90 days); the
  "Subscriptions" bullet follows "Levels" (`notifications.md`);
  "Assign…" reads by acting like "Due date…" (`lantern.md`); a mention
  removed again within a merged edit doesn't count; mention syntax in
  forwarded mails isn't a mention (`forwarding.md`);
  `lantern.unread_counts()` counts in the database; switching from "No
  mails" to a mail per change sends what piled up as one digest-form
  mail (`lantern.md`); a list's watchers are subscribed to to-dos moved
  in or added from text, told of the latter by the list's one event
  (`notifications.md`), and of to-dos moved in by their moves, one
  entry and mail per "Move…" ("Ada moved 5 to-dos to Launch.",
  `notifications.md`); to-dos added from text tell the list's watchers
  only (`todos-from-text.md`); switching from the daily digest to a
  mail per change sends what waited as one digest-form mail
  (`lantern.md`).
- **Check-ins:** a held summary is checked again when it goes; a stored
  rule that isn't valid any more skips its question only; "People
  asked" marks who isn't asked, inactive or not seeing the question
  (page, API's `asked`, CLI 0.80.0); "away" is judged by the
  occurrence's date, not the run's.
- **Visibility:** a client's open list page is told when a to-do leaves
  it for an internal list; moving internal to-dos into a list clients
  see asks first, the API and CLI with `show_to_clients` (CLI 0.77.0);
  "visible to N clients" counts active and invited clients only; moving
  to another project ends public links; internal docs, files and
  folders into a visible folder, and visible to-dos into another
  project's visible list (new clients), ask first (CLI 0.79.0); "Move
  to…" of one to-do says when it hides; the API refuses
  `visible_to_clients` when creating in projects without clients; a
  client's `todos/?assignee=` with somebody they may not know finds
  nothing; the help says dragging stays within a list; clients who
  left don't count for the switch or "N clients", those waiting to be
  activated do; copying a list follows "no clients, no switch".
- **Docs and files:** a whole-text save from an old `base_version` is
  refused over the saver's own version with somebody else's typing
  merged into it (versions remember their co-authors); a form left open
  while its item moves to another project links what it uploaded;
  lists' descriptions link their files (the import's were deleted after
  a day); `fairy_tasks` saves typing left over before deleting unlinked
  files; the files in typing kept from somebody who lost access are
  linked; typing checks access again too, so a lost message doesn't let
  an open editor type into a doc made read-only.
- **API and CLI:** `biwak feed` and `biwak lantern` name events without
  an actor "Biwak" (CLI 0.76.0); the API's cursors are positions in the
  whole ordering.
- **Who did what:** the mails' signed links ("Keep open",
  unsubscribing) are logged as their recipient; names lose their
  accents instead of turning into escapes; a live save is logged as who
  typed it, not who caused it; nameless changes show 🧚, commands and
  migrations name themselves, sign-in addresses and linked accounts
  are audited, the webhook names "Inbound mail" and "Mail delivery"; PgBouncer keeps names per
  client (checked).

**To fix:** nothing left: the findings and the risks and questions
decided on 2026-11-28 are fixed (the "Fixed" list above).

**Decided, no change:**

- Clients see who completed a visible to-do, also somebody they
  otherwise may not know: acting in a visible place counts (decided
  2026-11-28).
- Unarchiving or restoring a list doesn't restart its to-dos' 90 days
  (decided 2026-11-28).
- The next to-do of a repeating one copies the old one's subscribers and
  adds the list's watchers; moving out of an archived list is allowed;
  the "Assign…" picker offers inactive people assigned to some of the
  selected to-dos; something deleted in Biwak is never imported again
  (agents' choices, kept).
- Summaries of an asked occurrence go out also when the project was
  archived or the question paused meanwhile (`checkins.md`).
- A doc told an hour after its last change names its creator also when
  they left or were removed (`files.md`).

**Data:** none. Checked 2026-11-28 (read-only, through `fl
manage-remote`): production has no check-in questions yet, so none with
a stored rule that isn't valid any more.

**Risks and questions** (all settled since: built in round 2 or decided in "The risks checked", 2026-11-28):

- Search pages by `-updated_at`: something edited while being read
  moves to the top and is missed (nothing repeats).
- `check_visibility` compares items only, not events or notifications;
  the live editor re-checks access every 5 seconds at most.
- "Move by N days" shifts the "repeats until" of to-dos without a due
  date when copying a list, not with "Due date…".
- Import: imported check-in occurrences have nobody asked; a check-in
  question's visibility isn't followed (it would show answers internal
  in Basecamp); comments, groups, check-in questions and email forwards
  trashed in Basecamp aren't followed (Biwak can't trash them, or the
  listing refuses the type); what was moved into an "(internal)" list or
  folder isn't trashed with its original.

### Round 2 (2026-11-28)

All nine areas again, an agent each, four at once, in the same worktrees
and databases as round 1; the briefs named no hypotheses and pointed at
round 1's fixes as new code. Every bug below was shown by a throwaway
test which was run again before it was fixed (two exceptions, read from
the code: the mail reply below the quote, the tick's version). Fixed
(each in its part's spec, CLI 0.81.0):

- **Import:** comments `--since` skips that are in Biwak already don't
  keep their recording unread (the next run reopened a to-do completed
  in Biwak); a run stopped among a check-in's answers asks their authors
  the next time; no schedule again for a to-do completed and reopened in
  Biwak; Basecamp's people become members once, noted per person on the
  project's mapping (`ImportedObject.done`), and the importing person's
  bookmarks too: what was removed in Biwak stays removed, an interrupted
  run goes on, people new in Basecamp are added by nobody (the user,
  2026-11-28: "only at the first import" would have lost members to an
  interrupted first import).
- **To-dos:** the last to-do of a counted series keeps its 0 in the form
  and the API (saving the form made the series endless); the stale
  banner and "Keep open" go once the to-do is touched or `STALE_TODOS`
  is off; the dragging endpoints and the API's `lists/{id}/todos/move/`
  refuse completed to-dos.
- **Visibility:** the moves' questions count clients waiting to be
  activated (`shown_by_moving_into()`, `new_clients()`: every client in
  production waited, so they asked about "0 clients" or not at all), the
  project form's hint too; the API's feed gives "Tell them now"'s note
  to its writer and those told only, and no title of a list in a project
  the reader can't open; `lists-across-projects.md` said public links
  keep working after a move.
- **Notifications:** switching from the digest to a mail per change and
  back doesn't send a digest at once; a bookmarked item of a batch
  counts in the lantern as the menu shows it.
- **People:** no admin clients (the Django admin took both); a team
  doesn't keep a withdrawn invitation's account; the API doesn't invite
  into archived projects.
- **Docs and files:** a doc's live state isn't rewritten behind the open
  editors (a space or a line just typed was lost with the next words
  whenever somebody else opened the doc); "Save as a version" is kept
  (`DocVersion.kept`); no public links in archived projects; a
  template's new doc asks nobody whom to tell.
- **Check-ins:** a question whose stored rule isn't valid any more can
  be edited (a 500).
- **API and CLI:** a refused request changes nothing (every error
  answered rolls back; a 409 had lifted a doc's read-only option); NUL
  characters and `"archived": null` are 400s; `invitations/` names only
  projects the reader can open; the CLI repeats an upload after logging
  in again from the file's start (it stored an empty file).
- **Who did what:** edits merge into the 10 minutes before, never into
  a later edit (an import's edit at Basecamp's time took a person's edit
  of today back with it); every save merging somebody else's typing is
  logged as who typed; the history hides the groups of lists the viewer
  can't see ("another group").

**To fix:** the verified findings above were fixed on 2026-11-28 with
the decisions below (the pickers keep people the reader may not know
without naming them; "assigned it to someone"; the conflict check and
the tick's version; the CLI's times in the installation's zone and
`biwak messages` reading every page; column titles only where their list
is seen; an `edited` event only for who typed).

**Still open** (found while building, not decided; all settled since in "The risks checked", 2026-11-28):

- A to-do moved in Biwak to another project and then made internal in
  Basecamp stays visible there (the import never moves across projects,
  its internal twin is in the import's project); a visible folder moved
  to another project keeps its "(internal)" twin in the first one.
- A template's check-in questions still ask own staff moved to an
  external organization (only assignments are dropped); marking another
  organization as the own drops nobody's assignments in templates.
- `biwak orgs merge` without `--confirm` doesn't say to add it.
- `record()` takes an event's project from the item in memory: an item
  loaded before a move to another project records in the old one.

**Decided and built** (the user, 2026-11-28; built the same day, each in
its part's spec, CLI 0.82.0):

- **Import:** Basecamp wins also over items moved to another project in
  Biwak and over read-only docs: the import follows the item and writes
  on the doc as the import (no crash, no skipping). Restored in Basecamp
  after the import trashed it: restored here, by nobody, unless somebody
  trashed it in Biwak since. Subscribers on later runs: only added,
  never removed, not who unsubscribed in Biwak. Undoing any change made
  in Biwak after Basecamp's last one happens now, noted as the import's
  (like completions, 2026-11-27). New Basecamp children of a list or
  folder in Biwak's trash arrive trashed.
- **To-dos:** a repeating series keeps its own anchor, so postponing one
  to-do doesn't shift the ones after it (existing series backfilled from
  their due date). "All to-dos" of an archived project or a template
  shows its to-dos (page and API, with a project given). The next to-do
  of a repeating one starts with its boxes unticked.
- **Visibility:** an item arriving internal in another project takes
  its earlier events out of clients' sight. A reply by mail through a
  mail sent while the item was internal is refused once clients see it
  ("clients see this now, reply in the app"). "New list" in "Move…" into
  a project without clients is internal. Restoring from the trash into a
  place clients see asks first, like moving.
- **Notifications:** a move into a list and back within the window
  tells nobody, the watchers of both lists; subscriptions stay. A reply
  by mail that ends up empty gets the one-line answer that it couldn't
  be posted. Pushes are judged when they'd go: one held by the working
  time goes at its start. A busy thread is mailed at the latest 30
  minutes after its oldest waiting change. A later successful delivery
  clears the undeliverable mark.
- **People:** "Deactivate…" for people waiting to be activated (marks
  them left); "Withdraw" only for accounts inviting created; resending
  an invitation to somebody in no project is refused; own staff moved to
  an external organization are unassigned in templates; a former staff
  member made a client changes only what clients may create.
- **Docs:** one version per 10-minute window, whoever types (everybody
  a co-author; "Save as a version" still starts one). Archiving a list
  ends its to-dos' public links, and none are made there.
- **Check-ins:** the question mail's "Unsubscribe from this" stops the
  summaries and says the person is still asked (a staff member can take
  them off). Summaries held while away go as one mail per question. An
  occurrence of a question in the trash waits unsummarized until it's
  restored or purged. An answer's author is linked only where the viewer
  can open their answers. People asked who get access back are
  subscribed again. The form allows asking nobody, like the API.
- **API and CLI:** empty uploads are a 400; refusals without a text say
  "You may not do this."; the CLI names its own options where the API
  says what to send; `todos show` says "Biwak" for a completion by
  nobody; `biwak messages` reads page by page up to `--limit` and prints
  a list (the from-mail skill follows). Added: archiving and unarchiving
  projects and editing check-in questions in the CLI; ticking a box, a
  doc's "Tell people", marking lantern entries unread, renaming a person
  and the files' bulk move and trash in the API (and CLI).
- **Organizations:** saving an organization asks about the people
  without one at any of its domains, not only at new ones (the user,
  2026-11-28: people who left at the own domain stayed without one).
- **Who did what:** the history leaves out the import's own stamping
  right after creating an item; API tokens' `key_hash` and push
  devices' `endpoint` are left out of the audit log; "Save as a version"
  gives an `edited` event only to who changed something.

**Decided, no change** (the user, 2026-11-28):

- New Basecamp to-dos in a list internal in Basecamp but shown in Biwak
  are visible: Biwak's switch wins. A move made in Biwak is undone by a
  change in Basecamp ("Basecamp wins", as above).
- Admins' "All public links" keeps listing limited projects' links:
  "Admins should get the visibility they need to actually protect the
  data they are responsible for."
- Assigned and unassigned again within 10 minutes still tells. A watcher
  who unsubscribed from a repeating to-do is subscribed to the next one.
- A doc whose project was archived within the hour is still told about.
- The next repeating to-do's `created` event names who completed the
  last one.

**Risks** (not shown by a test; all settled since in "The risks checked",
2026-11-28): a switch and a create or move at the
same moment can leave the stored visibility wrong until
`check_visibility` (no lock on the root); `move_item()` saves the whole
row; the outbox retries to an account deleted since, and after a 429
skips the check for deactivated people; what somebody who lost access
typed can come back with another editor's reconnect; an open editor
stays in its old project's channel group after the doc moves; a
transient storage error is stored as "no preview" for good; unlinked
attachments are deleted after a day while their form or offline editor
is still open; the answer cache's pages expire separately; a person back
with a new Basecamp ID is "left" between two processes; sign-in flows
are logged as anonymous; `user_name_kept()` can mask a database error;
column moves merge across a move to another list; `starts_on` of a
check-in has no lower bound (a mistyped year makes each asking slow);
an external's `PATCH` of "People asked" drops those they weren't shown;
moving something out of a visible folder to the top level hides it;
`STALE_TODOS` turned on again marks what was warned before obsolete at
once; the calendar feed's `DTSTAMP` doesn't move with the dates.

### Round 3 (2026-11-28)

All nine areas, an agent each, four at once, in new worktrees and
databases (`../biwak-verify-<area>`, `biwak_verify_<area>`; round 2's
were gone); the briefs named no hypotheses and pointed at round 2's
fixes (`6a338101..f0e71410`) as new code. Every bug below was shown by a
throwaway test, run again in this session before it was listed.

**Fixed** (verified bugs; built on 2026-11-28, each in its part's spec,
CLI 0.83.0):

- **To-dos:** "assigned to" on "All to-dos" of an archived project or a
  template is "Select a valid choice" (`by_due.py`: active projects'
  members only; templates have none). A to-do whose stored rule isn't
  valid any more is a 500 when saving its page, with "Due date…"'s "Move
  by" and the API's `PATCH` (`todos.md`: "no date, never an error";
  check-ins validate only a changed rule).
- **Notifications:** once the 30-minute cap mailed a merged edit, the
  edits merging into the same event afterwards are never told (no mail,
  the lantern stays read). A failing push held by the working time is
  retried every working day: the 12 hours count from the first start of
  the working time after it became due.
- **Import:** something moved in Basecamp into a list or folder in
  Biwak's trash stays active inside it (to-dos and docs). Later runs
  subscribe people again who lost access in Biwak. `--since` skips
  restores in Basecamp that kept `updated_at`, so the item is purged
  after 30 days.
- **Visibility:** answering an occurrence again restores its trashed
  answer with internal comments without asking. A to-do trashed while
  visible, moved with its list to another project, is restored there
  without asking.
- **Check-ins:** `subscribe_asked()` subscribes people asked later who
  were never subscribed (on activating, merging or changing
  organizations); people who get access back while the question is in
  the trash aren't subscribed when it's restored.
- **People:** the domain question moves staff without an organization
  (also somebody who left) into a client organization, which then is
  external (invitations from its domain suggest staff); "Activate with
  the mail" says to add somebody to a project, which inactive people
  can't be.
- **Docs and files:** "Save as a version" with nothing typed makes
  somebody else's whole-text save a conflict ("Ada saved a newer
  version"); the pages' attachment upload stores empty files; the API's
  bulk trash of a folder with something in it leaves that in the trash
  when the folder is restored.
- **API and CLI:** two schemas named `MoveIn`: OpenAPI documents
  `todos/{id}/move/` with the files' fields.
- **Who did what:** a to-do's page is a 500 when the one before it in
  its series was completed by nobody ("Previous:").

**Decided and built** (the user, 2026-11-28; each in its part's spec):

- **To-dos:** completed early, the next to-do counts from the later of
  the due date and the series' anchor (a monthly one moved earlier gets
  no second to-do in the same month). A rule given again to a completed
  to-do whose next one exists starts a new series. "Assigned to" on a
  project's "All to-dos" offers the people assigned to its to-dos.
- **Notifications:** a move into a list and back within the window
  cancels out whoever made the moves. "Clients see this now" refuses
  replies to comments' mails only, not answers to a question's mail.
  Outbox retries check the person's mail level; a bounce reported after
  a later delivery doesn't mark the address.
- **Import:** a person removed in Biwak who's back in Basecamp with a
  new ID becomes a member again (new in the Basecamp project). The
  project's fields are set only where Basecamp changed them since the
  last run.
- **Visibility:** restoring asks when clients who'd see it now didn't
  when it was trashed (judged by clients, also after a move to another
  project). Answering an occurrence whose answer is in the trash asks
  like the trash page (the form; the API's `show_to_clients`; a reply by
  mail is refused).
- **Check-ins:** people asked are subscribed only when a change gives
  them sight of the question they didn't have. Changing "People asked"
  records an event naming who was added and removed. "Unsubscribe from
  this" speaks of the person's mails: summaries or a mail per answer.
- **People:** "Activate with the mail" says to invite them to a
  project. The domain question doesn't offer staff for a client
  organization (as the Django admin refuses it; people who left still
  count). "Deactivate…" is enough for people waiting to be activated
  (nothing in the Django admin). The API's `withdrawable` follows who
  asks; resending an invitation to a bounced address says so;
  "Reset sign-in…" ends sessions again after the commit.
- **Docs and files:** the API's bulk move and trash drop what's inside a
  selected folder. "Save as a version" with nothing typed marks the
  newest version kept: no identical copy, the doc not marked changed.
- **API and CLI:** `biwak people rename` sends the short name only with
  `--short-name`, the API keeps it when left out. `biwak todos obsolete`
  and `keep` with several to-dos go through a bulk endpoint, all or
  nothing. Validation errors name the CLI's options, per command, like
  refusals. New commands: creating a to-do list, switching an item's
  visibility, `biwak items history`.
- **Who did what:** the history names actors also to externals (acting
  counts). "Someone" everywhere (the history said "somebody").

- **Organizations** (the user, while building): an organization's kind
  is stored, own, client or external (`Organization.kind`, replacing
  `is_own`; filled from the old derivation), instead of following from
  who's in it. A client organization has only clients, an external one
  only staff; moving, inviting, changing a role or merging what doesn't
  fit is refused for everybody, admins too. Staff create and edit
  organizations and their kind ("they just shouldn't be able to do
  nonsensical things, and neither should admins"); admin-only stays
  what decides who sees what (moving staff and externals, the own
  organization).
- **Later answers** (the user, while building): something Basecamp moves
  out of a list or folder in Biwak's trash is restored, by nobody,
  unless it was trashed on its own. A delivery of a mail sent after the
  bounced one clears the undeliverable mark, whichever is reported
  first. Showing an item to clients through the API asks first, like
  the page (`show_to_clients`, the CLI's `--show-to-clients`).

**Choices made while building** (agents', kept): "Assigned to" on a
project's "All to-dos" offers only people assigned there, also in active
projects; each next repeating to-do keeps its own due date as its
anchor; an edit event that was mailed takes no more merges (a long
editing session gives two events); activating subscribes nobody (sight
is judged as if active); a new organization typed into a field gets the
kind the person fits; staff may delete empty external organizations and
change their domains (not with single sign-on).

**Risks** (not shown by a test; all settled since in "The risks checked",
2026-11-28): stale to-dos cast dates to timestamps
in the database's time zone; the import dates trashing at Basecamp's
time even when Biwak changed the item after it; a file shared between texts of a to-do moved alone to another
project has its row in the old project; an internal to-do added in
Basecamp to a visible list in Biwak's trash goes into an active
"(internal)" twin; the trampoline doesn't map answers or card table
columns; a reply token's `internal` is the item's state, not the mail's
events; held summaries of somebody deactivated while away stay until
`away_until`; a no-op save sets `updated_at`; `save_version()` doesn't
check `read_only` (direct callers only); the newest version is made again within
its window, so its ID (and links to it) change; a refused restore in the
API has no `send`; `items/{id}/checklist/` lists the stored text, not
the live one; import stamping more than 10 minutes after creating shows
in the history; anonymous and deleted accounts show their audit names; a
trashed list or folder reads "another list" in the history, also for
staff; `biwak.collab.test_consumers`'s
`test_offline_edits_merge_on_reconnect` fails about every second run
(also on `main` before the round).

### The risks checked (2026-11-28)

The open risks of rounds 1 to 3 (and round 2's "Still open"), 46 in
all, settled by four agents (import, visibility, docs, the rest), each
read-only in a worktree at `main`; every bug below was shown by a
throwaway test, run again in this session.

**Fixed** (verified bugs; built on 2026-11-28, each in its part's spec,
CLI 0.84.0):

- **Visibility:** `move_item()` saves the whole row (a stale instance
  takes a trashing or a title back); `record()` takes the project from
  the item in memory (an edit right after a move to another project is
  recorded in the old one); a reply token is internal only when its item
  was, also when the mail showed events from while it was internal (a
  reply is posted, not "Clients see this now"); the API's refused
  restore has no `send`.
- **Import:** a check-in question's visibility isn't followed; trashing
  a list or folder in Basecamp doesn't trash its "(internal)" twin; an
  internal to-do new in Basecamp for a list in Biwak's trash goes into an
  active twin; trashing is dated at Basecamp's time also after a later
  Biwak change (the timeline says "restored" for something in the
  trash); a file shared between texts gets its row in the old project
  for an item moved alone; the trampoline doesn't map answers and card
  table columns; the answer cache's pages expire separately (a person on
  page 2 missed and marked left).
- **Docs:** typing dropped from somebody who lost access comes back
  through another editor's reconnect; an open editor stays in its old
  project's channel group after the doc moves (a client sees typing in a
  doc hidden in its new project); a storage error is stored as "no
  preview" for good.
- **To-dos, mail, audit:** stale to-dos compare dates in UTC; column
  moves merge across a move to another list; the calendar feed's
  `DTSTAMP` doesn't move with the dates; `biwak orgs merge` doesn't say
  to add `--confirm`; after a 429 the outbox skips the check for
  deactivated people, and a withdrawn invitation's deleted account still
  gets its retry; a first Google sign-in is audited as anonymous;
  `user_name_kept()` replaces a database error with "transaction
  aborted"; a trashed list reads "another list" in staff's history.
- **Races, cheap fixes:** `visibility.expected()` locks the root; the
  import checks the person mappings again before marking somebody left.
- **Tests:** `test_offline_edits_merge_on_reconnect` was a race in the
  test (`YClient.sync()` took 0.5 s of quiet for the server's answer).

**Decided and built** (the user, 2026-11-28):

- Clients aren't offered the top level of a project when moving files
  (it's internal; they lost what they moved); the API refuses it.
- Search pages newest changed first and may miss something edited while
  reading: accepted.
- Imported check-in occurrences count their answers' authors as asked.
- Check-in questions, email forwards and groups missing from Basecamp's
  listings are trashed (Basecamp lists trashed ones apart); comments
  trashed in Basecamp are listed in the import's report only.
- A to-do or doc moved in Biwak to another project and made internal in
  Basecamp goes into the "(internal)" twin in its current project.
- An "(internal)" twin follows its original into Biwak's trash and back.
- "Move by N days" shifts "repeats until" also without a due date, in
  copies and in "Due date…".
- Turning `STALE_TODOS` off withdraws the warnings: on again, they're
  warned again first.
- Own staff moved to an external organization leave templates' "People
  asked" too; marking another organization as the own does the same for
  everybody who stops being own staff.
- A check-in's start may be at most a year in the past when set or
  changed; due dates have no bound.
- An unknown version of a doc redirects to its versions list (the API
  keeps its 404).

**No issue:** `check_visibility` and events (events record what was
visible then; reading goes by the item); the live editor's 5 seconds
(a fallback, access is checked after every change); the external's
`PATCH` of "People asked" (fixed in round 2); no-op saves (fixed in
round 3); held summaries of people deactivated while away (nothing is
sent).

**Accepted** (agents' recommendation): unlinked attachments are deleted
after a day also while a form is open; `items/{id}/checklist/` lists
the stored text (up to 30 seconds behind typing); raw audit names for
accounts that never changed anything; import stamping more than 10
minutes after creating (doesn't happen: nothing is fetched in between).
`save_version()` checks `read_only` like the other saves (one line).

**Still open** (found while building; all settled since in "The risks
checked again", 2026-11-29): a to-do move or create racing a
visibility switch on the same list can deadlock (PostgreSQL aborts one;
the to-do is locked before the list, the switch locks the list first);
an "(internal)" twin follows its original into the trash only in the
same project (a twin left behind by moving the original stays); a doc
moved in Basecamp into an internal folder while its visible folder was
moved to another project in Biwak stays visible there; card table
columns missing from Basecamp aren't followed; an archived email forward
can't be told from a trashed one (Basecamp's listing ignores
`status=archived`), so it's trashed here too; things missing from
Basecamp's listings are trashed now (Basecamp gives no time).

### Round 4 (2026-11-29)

All nine areas, an agent each, four at once, in the same worktrees and
databases as round 3 on new branches (`verify4-<area>` at `b326f89b`);
the briefs named no hypotheses and pointed at round 3's and the risks'
fixes (`f0e71410..b326f89b`) as new code. Every bug below was shown by a
throwaway test, run again in this session before it was listed (two read
from the code, marked).

**Fixed** (verified bugs; built on 2026-11-29 with the decisions below,
each in its part's spec, CLI 0.85.0, `MINIMUM` 0.83.0):

- **Visibility:** a client whose check-in answer is in the trash is
  asked "Answering restores it with its comments. Makes 1 item and 1
  comment visible to 1 client." and, answering, restores it with staff's
  internal comments (page, API's `show_to_clients`, CLI); restoring is
  staff only everywhere else (`checkins/views.py`, `answer()`).
  `add_from_text()` stores the list's switch from the instance in
  memory, not under the root's lock (a switch meanwhile leaves the
  stored visibility wrong). The files' `move_items()` isn't atomic
  (round 3 put `@transaction.atomic` on `_outermost()`): a refused
  "Move to…" of a selection, e.g. into a folder somebody else moved
  into a selected one meanwhile, moves what came first.
- **To-dos:** an edit form opened before the to-do was completed gives
  the completed to-do its rule back when saved (its next one repeats
  too: two series once it's reopened and completed). Stale dates add
  the 90 days in UTC, an hour off local midnight across a DST change.
- **Notifications:** a push held by the working time is dropped untried
  when the person turns quiet hours off or adds working days (the 12
  hours are judged by the current settings and apply before any try).
- **Import:** an email forward moved in Biwak into another imported
  project is trashed by that project's runs and restored by its own's,
  back and forth (`_missing()` compares every forward now in the
  project). A to-do moved in Biwak into a group trashed in Basecamp is
  trashed with the group's own. A folder or list made visible in
  Basecamp keeps its unchanged internal children, visible to clients
  (without `--full`; the report says they went into the twin), and a
  question made visible shows its internal answers (also with
  `--full`). A later run drops Basecamp's change to a doc whose creator
  is inactive or can't see it any more (`live.merge()` drops the
  import's update as lost typing).
- **People:** a client made staff and client again loses what they
  created as a client (`client_since` is overwritten). Two invitation
  rows creating the same new organization are a 500. The Django admin
  refuses every change of somebody left in an organization they don't
  fit, deactivating too (read from the code).
- **Check-ins:** people asked who see the question again because the
  project became all-access again, or the question visible again, aren't
  subscribed again (only adding to the project and organizations do).
  Saving the form with the title and "People asked" changed never merges
  with the next save (four events instead of two, each told).
- **API and CLI:** `assigned_by` names people clients and externals may
  not know (also assigning while internal). `stale_warned_at` (and the
  group's `stale_after`, read from the code) go to clients. Admins set
  somebody who left as away (the page refuses). `biwak todos obsolete`
  says "Marked … as obsolete" for a completed to-do it left alone.
- **Who did what:** several typists are logged by short names, so a
  short name `user-<id>-…` makes the history name that person, and a
  short name without Latin letters vanishes (", Ada"). The import's
  trashing sorts before a later Biwak change other than a restore
  ("completed" after "trashed").

**Risks** (not shown by a test; all settled since: built in round 5 or
in "The risks checked again", 2026-11-29): listings that decide trashing come
from the hour's answer cache (another person's or a `--no-cache` run
meanwhile: trashed and restored again); a group moved to another list
in Basecamp; the trampoline doesn't map a forward's replies; a dry run
deletes the mappings of people and attachments deleted in Biwak; an
item moved to another project before the bookmark pass is never
bookmarked; Basecamp's companies with both clients and collaborators
get the kind of whoever comes first (a dry run doesn't show it); an
invitation naming a new organization for an existing account leaves it
empty; completing a repeating to-do while it's dragged can deadlock;
the import's update of a repeating to-do completed in Biwak can leave
two series; `record()` reads the switch and the title without a lock;
clients stay assigned to to-dos moved into an internal list (every
reader filters them); the calendar's `DTSTAMP` counts internal events;
a batch still uploading goes partly when held mails go; a merged edit
can push a mention from before turning pushes on; a late bounce sets
the mark again after an admin cleared it; switching back to a mail per
change skips the 10 minutes; a push failing just before the working
time's end is dropped on its next start; a template's copy misses
unsaved typing; restoring a version merges others' unsaved typing; the
API's `base_version` isn't checked to be the doc's; previews read whole
images into memory; `move_item()` can deadlock like round 3's switch;
a trashed imported answer can make an old occurrence due after
"Resume"; the import can overwrite a resumed question's schedule;
`completed_by` and files' `uploaded_by` go to clients unfiltered; CLIs
0.81 and 0.82 still reset short names (`MINIMUM` is 0.66.0); runs of
events without actor merge in the timeline and the feed; password
hashes would be audited (`createsuperuser`); writes in the ASGI process
outside `save_live()` are unnamed.

**Decided** (the user, 2026-11-29; to build, each into its part's
spec):

- **Visibility:** a client answering an occurrence whose answer of theirs
  is in the trash answers anew, told nothing about the old one; one
  active answer per person and occurrence (the trashed one stays
  restorable; restoring it next to a newer one is a staff decision).
  Clients don't move anything to another project, their messages
  neither: it's staff only (corrected 2026-11-29 by the user: "Exposing
  to more staff is fine. I don't know why clients would need to move
  messages anyway."; first decided as "only when the move asks
  nothing"). Filing a forwarded mail into a visible list stays marked only.
  Moving into an internal list doesn't ask anywhere, like the switch:
  the pages stop asking (it may say what it hid). `assigned_by` of
  somebody the reader may not know is "Someone".
- **Import:** an item is compared only with the listing of the Basecamp
  project it came from (stored on the mapping). A trashed group trashes
  only the to-dos no listing of the run had elsewhere. Internal children
  of a container made visible move into the twin also unchanged; an
  internal answer keeps its question internal and is reported. Listings
  that decide trashing are always asked fresh. The import's doc changes
  apply whoever the author is. Its trashing is dated now after any later
  Biwak change. Clients and externals imported inactive who answered are
  added to "People asked" (asked once activated).
- **Notifications:** a held push's 12 hours count from its first try.
  Reading clears "marked unread" (a merged edit is mailed again). What
  waited for digest people goes with the next 07:00. Retries to somebody
  who can't see the item any more are given up. What waits isn't mailed
  after unsubscribing.
- **To-dos:** changes by nobody don't count as project activity. Copies
  keep the original `assigned_by`. Restoring into a list archived
  meanwhile is allowed. Remembered filters that stopped being valid are
  dropped. The project cards count my open to-dos like "My to-dos"; a
  "repeats until" before the due date is refused.
- **People and check-ins:** subscriptions of inactive people are judged
  as if active also when they get sight back. Staff made a client in the
  Django admin leave templates' "People asked". Activating subscribes
  people to the to-dos assigned to them ("if they are assigned they have
  to receive updates"). Clients in the own organization see staff's
  addresses ("they know those addresses anyway"). Any change giving
  people asked sight of the question again subscribes them. A change of
  "People asked" is told only to the people added and removed. A paused
  question's occurrences aren't due ("paused is paused").
- **Docs, history, CLI:** "Save as a version" on an empty draft says
  "Nothing to save yet." Several typists are logged by their IDs.
  Typing is dated when saved. Mentions in the history are shown like on
  the pages. `MINIMUM` becomes 0.83.0. Externals change only their own
  notification choices (`organizations.md` corrected).

**Choices made while building** (agents', kept): staff may restore a
trashed answer next to a newer one, both show; a change of "People
asked" tells the people added and removed whether subscribed or not;
activating subscribes to open to-dos only; a person's periods as staff
(`User.staff_periods`, from the audit log) replace `client_since`;
moving into an internal list says nothing at all; `assigned_by` of
somebody unknown is `{"id": null, "name": "Someone"}`; `completed_by`
and `uploaded_by` stay unfiltered, like the pages; the import's to-do
listings may still come from the cache (one wrong trashing, undone by
the next run); a question's answers follow its visibility in Biwak; a
push's 12 hours count working time only with quiet hours; the outbox
knows the item of single-item notification and check-in mails only;
unsubscribing keeps what still concerns the person (mentions, assigning
them, reactions to their things); the to-do form carries the rule it
showed (`recurrence_shown`); several typists are `users-5,7`.

**Still open** (found while building; all settled since: "Built
afterwards" under round 5): with `--since`, unchanged
internal children of a container made visible aren't moved (built
2026-11-29: they're read); the
import's mapping migration guesses the Basecamp project wrong for to-dos
created inside a list moved to another project before (fixed by the next
listing, also of what `--since` skips since 2026-11-29); people added to and removed from "People asked" in one editing
session keep an unsent notification; an old audit row of several
typists whose first short name looks like `user-<id>-` is still read as
that person; `OutgoingMail.item` isn't in the outbox admin.

### Round 5 (2026-11-29)

All nine areas, an agent each, four at once, in the same worktrees and
databases on new branches (`verify5-<area>` at `d51c77fd`); the briefs
named no hypotheses and pointed at round 4's fixes (`b326f89b..d51c77fd`)
as new code. Every bug below was shown by a throwaway test, run again in
this session before it was listed (the image in other editors without a
browser). Visibility found no leak: a sweep of internal pasts through 13
pages, 8 API endpoints and the mails showed clients nothing.

**Fixed** (verified bugs; built on 2026-11-29 with the decisions below,
each in its part's spec, CLI 0.86.0):

- **Import:** a run stopped while reading the children of a container
  just made visible leaves its unchanged internal children visible for
  good (the restarted run doesn't see it as "made visible"; a folder is
  stored as read before its children). A run stopped after a group was
  trashed in Basecamp never trashes its to-dos (round 4 moved that to
  the project's end). Something staff moved out of an internal container
  is pulled into the twin when Basecamp makes the container visible. A
  recording trashed in Basecamp within the cache's hour is restored and
  trashed again on every run in that hour (the restoring listings come
  from the cache). An answer given again for the same day after the old
  one was trashed in Basecamp is skipped (the importer checks the old
  one-answer rule). A to-do whose "repeats until" is before its due
  date aborts the whole run (round 4's refusal). A later run's doc
  update saves somebody's unsaved typing as part of the import (audit
  name, Basecamp's time, mentions never told).
- **To-dos:** "Due date…" with "Move by" refuses a selection with a
  to-do postponed past its "repeats until" (allowed when postponing).
  An edit form left open undoes "Assign…" and "Due date…" made
  meanwhile (it posts what it showed; round 4 fixed the rule only).
- **Notifications:** unsubscribing from a check-in question or a watched
  list doesn't stop mails waiting through it (answers, column moves;
  the answer mail's "Unsubscribe" points at the question). Somebody
  unsubscribing splits another person's edits into two events (marked
  sent without a mail counts as mailed for merging).
- **Visibility:** the next to-do of a repeating one subscribes people
  who can't see it.
- **People:** own staff assigned to a to-do moved into an all-access
  project aren't made members, and stay assigned once they lose sight
  (moved to an external organization, the project made limited); back,
  they're assigned but not subscribed.
- **Check-ins:** "Edit" on the older of a person's two active answers
  edits the newer one; a person's answers page skips the second answer
  of a date at a page boundary; marking an organization as the own one
  again doesn't subscribe its people asked again.
- **Who did what:** externals see the names of people removed from a
  project in its "added" and "removed" events (page, API).
- **Docs:** an image attached in the live editor is broken in the other
  open editors until they reload (only the uploader may load it until
  the save links it); ticking a doc's boxes one after the other is
  refused as "Changed by Ada" when the first tick re-serialized a list
  not written the editor's way.
- **API and CLI:** `biwak todos obsolete` and `complete` on an obsolete
  to-do say "Marked …" and "Completed …" though nothing changed.

**Risks** (not shown by a test; all settled since in "The risks checked
again", 2026-11-29): a folder made visible by staff before
Basecamp can't be told from an interrupted run; the stored
`basecamp_bucket` can be wrong after moves until a listing fixes it
(`--since` skipped that; no more since 2026-11-29); a question kept internal for its answers is
never checked again; a dry run doesn't name the to-dos of a missing
group; `move_todos_to()` doesn't refuse clients itself; `stale._send()`
marks rows sent it didn't claim; `add_from_text()` checks archiving
before the lock; activating subscribes to assigned to-dos in templates
and archived places; "marked sent without a mail" cancels out
completing and reopening; switching the mail level back after "I'm
back" sends the held digest; a merged mention keeps an old
`push_tried_at`; `who_can_see()` ignores drafts (held notifications);
reactions made while internal show when shown; the history shows
externals old titles from a limited project; restoring a to-do doesn't
subscribe assignees activated meanwhile; `was_staff_at()` against
imported items' Basecamp times; the staff periods' backfill if the
audit log missed a change; watching lists outlives losing sight; the
older answer's in-place edit in the browser; a stale edit naming the
wrong person with two answers; replies by mail checked outside the
lock; a question mail's retry to somebody taken off "People asked"; the
import's own earlier events count as "Biwak changes"; an undoing doc
edit noted as the import's for other typists; the ASGI process could
lose a request's name; an old CLI can't revoke its token (426); the
API's list copy adds members without asking; clients' addresses differ
between the People page and the API; the public link's refusal message
in archived places; an image dropped and brought back by somebody else
isn't linked; ticks re-serialize whole blocks.

**Decided** (the user, 2026-11-29; to build, each into its part's
spec):

- **Import:** Basecamp's visibility of a container is followed only when
  it changed in Basecamp since the last run (staff's switch stays
  otherwise). A to-do whose "repeats until" is before its due date is
  imported with both dates (the series ends). Pending typing is saved as
  its typist's before the import's doc update (like "save first" below).
  Interrupted runs remember a container made visible until its children
  are done; only what's still inside it goes into the twin.
- **To-dos:** a form opened before completing, saved with a changed
  rule, saves its other edits on the completed to-do and gives the rule
  to the next one, which carries the series (the page says so); the
  form sends only what changed from what it showed. "Move by" doesn't
  check "repeats until" when both shift. A group kept for a year
  deleted, or a list moved to another project, isn't activity for its
  to-dos (written down). Completing an obsolete to-do makes it done,
  everywhere.
- **Notifications:** what waited for a digest person with quiet hours
  goes at the next start of the working time after "I'm back".
  Unsubscribing from a question or list also stops waiting mails they'd
  get only through it. Notifications marked sent without a mail don't
  stop edits from merging.
- **Visibility and people:** the next repeating to-do subscribes only
  people who see it. Reactions made while internal aren't counted when
  showing (they follow the item like comments). Nobody but its creator
  is notified about a draft until "Done". Staff assignees of to-dos
  moved or copied become members of the target project ("automatic
  membership only for staff": clients are never added to another
  client's project); people losing sight are unassigned from open to-dos
  they can't open any more. Invitation rows giving one new organization
  both kinds say the rows disagree. "Activate…" says it subscribes to
  the open to-dos assigned to them.
- **Check-ins:** deactivated people asked on a template are subscribed
  when it's copied. Staff answering again (restore and edit) isn't
  mailed as an answer (written down). Each of a person's active answers
  has its own "Edit" (page, API, CLI); their answers page pages by date.
- **History:** a project's "added"/"removed" events show the current
  name, "Someone" to readers who may not know them. A doc's history
  starts at its first save with text.
- **API and CLI:** the triage skill says marking read needs a write
  token. The API's list copy asks (`confirm`) before adding members or
  unassigning, like the moves. `biwak items trash|restore`. Revoking the
  current token is exempt from `MINIMUM`. `docs update --new-version`
  without edits keeps the newest version. `"content": null` is a 400.
- **Docs:** pending typing is saved before an operation takes access
  away (moves, switches, removing members). Images pasted from another
  item get their own attachment row on save. An image attached live is
  linked at once, so the other editors load it.

**Choices made while building** (agents', kept): a Basecamp switch is
followed only where Basecamp changed it for containers (lists, card
tables, folders, questions), children taking their container's
visibility in Biwak; messages, docs, files and forwards follow
Basecamp's switch always (decided 2026-11-29 by the user, "the importer
should follow Basecamp": the agent had made the rule cover everything
with a switch); the
to-do form carries what it showed (`shown`) and applies the differences,
assignees as a delta; a changed repeat of a to-do completed meanwhile
goes to the open to-do carrying the series (`series_carrier()`), or to
the to-do itself when none is left; completing an obsolete repeating
to-do makes its next one; the API's list copy asks about people only
(clients are explicit); `Notification.skipped` marks what was let go
without a mail, and a merged edit makes it waiting again; unsubscribing
from a container skips the waiting notifications of what's inside unless
subscribed to it; own staff assignees become members also of all-access
projects (also from templates); losing sight unassigns from open and
trashed to-dos, completed ones keep their assignees; editing a chosen
answer by `?answer=`, `answer_id`, `--answer`; a live upload is linked to
the doc at once (kept even if deleted from the text before the save);
pasted images get their own row in docs only; pending typing is saved
before moves, switches, removing a member and making a project limited.

**Still open** (found while building; all settled since: "Built
afterwards" below): a repeat moved to the next to-do
follows the series only as far as the editor sees it; pasted images in
to-dos, messages, comments, answers and API-made docs stay "attachment";
organization changes (moving people, marking another own organization,
made client, deactivating) take access away without saving pending
typing; an empty "(internal)" twin is made when everything internal was
moved out (built 2026-11-29: made only when something goes into it); a
run stopped between switching a container and storing it follows
Basecamp again (built 2026-11-29: noted with the switch); the import's
first-run query budget is nearly used up (it was over on `main`, 1,440
of 1,432; 1,378 since 2026-11-29: nothing asked of a new item that it
can't have; round 5's additions ask once per project); a held digest goes at once if no `send_mails` ran since the
working time's start; making a list internal while clients are assigned
wasn't looked at; Playwright's `set_input_files` on "Attach files" sent
no request (the browser test uploads with `fetch`);
`test_an_api_edit_arrives_in_the_editors` failed once in a long run.

**Built afterwards** (2026-11-29, rounds 4 and 5's open points for
notifications, to-dos and the admin): hiding a list or moving to-dos
into an internal one unassigns clients from the open ones they can't
open any more (showing it again doesn't bring them back, `access.md`;
no data migration for earlier ones, the user);
somebody added to and removed from "People asked" in one session isn't
told (`checkins.md`); "I'm back" and changing the quiet hours hold what
waits as of then, so it doesn't depend on a `send_mails` run
(`quiet-hours.md`); the outbox admin shows the item; an old row of
several typists isn't read as a person (`auditing.md`). Accepted: a
repeat moved to the next to-do follows only what the editor sees
(`todos.md`).
Docs and files: images pasted from another item get their own row in
every text, not only docs (`files.md`; staff pasting an internal item's
image into a visible text share it, confirmed by the user); pending typing is saved before
organization changes, merging, marking the own organization,
deactivating and the Django admin's changes (`collaboration.md`); "Attach
files" showed before the live editor's first sync and dropped what was
chosen (the browser test drives the real button again); the consumer
tests waited for quiet instead of the text. Import: messages, docs,
files and forwards follow Basecamp's switch always ("the importer should
follow Basecamp", the user), the "only where Basecamp changed it" rule
stays for lists, card tables, folders and questions; `--since` reads the
internal children of a container made visible; a skipped recording's
Basecamp project is noted. CI had failed on `main` since round 3 (the
admin's organization form needs its kind, a template's list asks before
making staff members, an old migration's test): fixed 2026-11-29.

### The risks checked again (2026-11-29)

The open risks of rounds 4 and 5 and the older "Still open" items, 48
in all, settled by four agents (import, visibility and people,
concurrency and notifications, docs, check-ins and audit), read-only in
worktrees at `372816c0`; every bug below was shown by a throwaway test,
run again in this session.

**Fixed** (verified bugs; built on 2026-11-29 with the decisions below, each in its part's spec):

- **Concurrency:** completing a repeating to-do while it's dragged to
  another column deadlocks (the `Todo` before the `TodoList` against the
  reverse), `delete_group()` the same; "Add from text" deadlocks with
  creating a to-do (the root's `Item` and the `TodoList` in opposite
  orders); a switch of the list a to-do (or the folder a file) just left
  stores it visible inside an internal list (`recompute()` updates rows
  moved out meanwhile; the move locks only the new root). A to-do added
  to a list trashed at the same moment is active in a trashed list (the
  check runs on the instance before the lock: creating, "Add from text",
  moving). `stale._send()` marks rows it didn't claim sent when another
  run fails.
- **Import:** a doc or to-do moved in Basecamp into an internal folder
  or list stays visible when its visible place was moved to another
  project in Biwak; a repeating to-do completed in Biwak and changed in
  Basecamp is reopened with its rule (two series); a group moved to
  another list in Basecamp aborts every later run; links to a forward's
  replies lead to the message; a dry run deletes mappings of people and
  companies deleted in Biwak; an item moved before the bookmark pass is
  never bookmarked; the dry run doesn't report a company with clients
  and collaborators.
- **Docs and check-ins:** a template's copy misses unsaved typing;
  restoring a version loses unsaved typing in a block it removes (and
  merges others' typing); the API's `base_version` can be another doc's
  or any number; a tall PDF page renders an unbounded bitmap (7.7 GB);
  the plain answer form with two active answers edits the newest, a
  stale edit then blames the person.
- **Notifications:** a merged edit pushes a mention from before turning
  pushes on (`created_at` moves); a completion skipped without a mail
  and its reopening don't cancel out in mails like in the lantern.
- **People and API:** inviting somebody with an account on a row naming
  a new organization leaves it empty; the public link refusal in
  archived places names the wrong reason.
- **Audit:** `changepassword` puts the password hash into the audit log.

**Decided** (the user, 2026-11-29; to build, each in its part's spec):

- An invitation row creates its organization only when it creates a
  person; the row says the existing person keeps theirs.
- Activating subscribes to trashed to-dos assigned too.
- Clients see their own organization's addresses everywhere (the
  project's people page, the API), as on the People page.
- The public link refusal says why ("Nothing in an archived project or
  list can be shared.").
- A Basecamp company with clients and collaborators is a client
  organization ("clients win"); its collaborators get none.
- A group moved to another list in Basecamp is followed (whether or not
  Basecamp allows it); missing card table columns are followed like
  groups, the report naming the to-dos and cards.
- A question kept internal for its answers isn't checked again
  (accepted). A resumed question still gets Basecamp's schedule
  ("Basecamp wins").
- Restoring a version restores it exactly, pending typing saved first;
  the person restoring is warned when somebody has unsaved typing.
- Imported occurrences are never due.
- Passwords are never checked: the admin's login goes to the normal
  sign-in; the hash isn't audited.
- Bounces of mails sent before the undeliverable mark was cleared are
  ignored. A batch still uploading waits also when held mails go.
  Biwak's jobs and the import are different "people" in the feed's
  runs, as in the history.

**Accepted** (agents' recommendations): `record()`'s title from the
instance (one request old); the calendar's `DTSTAMP` counting internal
events; `move_todos_to()` refusing clients only at its callers (to be
hardened with one line); archiving at the same moment as adding;
`staff_periods`' backfill; switching the mail level back and forth; a
question mail's retry to somebody taken off "People asked"; a reply by
mail racing a trashing (one logged error); `mark_own()` with admins in
the old own organization is unreachable; ticks re-serializing blocks
(one spacing change in 29 constructs); the import's own events as Biwak
changes; Basecamp times and staff periods; twins left behind; archived
forwards; missing things trashed now. **No issue:** watching after
losing sight; activating in templates; the ASGI audit names; history
for externals (decided); images brought back (fixed in round 5).

**Choices made while building** (agents', kept): one lock order for
lists and to-dos (`ops.lock_lists()`: the lists' `Item` rows, then their
`TodoList` rows, in pk order, then `Todo` rows; completing takes its
list's lock), moves lock the root they leave too
(`visibility.lock_roots()` for files); `User.mail_cleared_at`; a group
moved between lists in Basecamp becomes a group of the same title in the
new list (Biwak can't move groups between lists); passwords: existing
sessions stay, `check_password()` and `has_usable_password()` are always
false; restoring warns on the version page only (the API's restore
doesn't warn); `Occurrence.imported`. Browser tests on a Mac: the search
hint shows "⌘K" there; quick clicks on the theme toggle saved the wrong
theme (an app bug, any platform); `wait_for_function()` didn't wait for
promises (`wait_until()`); three people typing needed a longer wait; the
tiles' script says when it's ready.

**Still open** (found while building): images over 50 megapixels get no
preview (confirmed by the user); avatars and the
importer's images decode without that check (built 2026-11-29: the same
check, `biwak/images.py`); a moved group's unchanged
internal to-dos in twins in other projects don't follow it; a to-do
whose list wasn't imported, made internal in Basecamp after a move, stays
visible (reported); a three-way race while completing a to-do moved
meanwhile could still deadlock. `TilesTest.test_the_trash_for_the_selection`
failed once under heavy load and didn't again: ignored unless it does
(the user, 2026-11-29).

### Round 6 (2026-11-29)

All nine areas, an agent each, four at once, in the same worktrees and
databases on new branches (`verify6-<area>` at `928cc584`); the briefs
named no hypotheses and pointed at round 5's and the risks' fixes
(`d51c77fd..928cc584`) as new code. Every bug below was shown by a
throwaway test, run again in this session before it was listed (those
read from the code are marked). Most are races of the kind the risks
fixed for to-dos: an operation deciding on rows it read before its
locks.

**Fixed** (verified bugs; built on 2026-11-29 with the decisions below,
each in its part's spec, CLI 0.89.0 (0.87.0: `projects --discover`,
0.88.0: `invitations create --name`, 0.89.0: `versions`, `trash`);
choices made while building at the end):

- **Moves and projects:** `move_to_project()` collects what's inside
  before locking (`items/operations.py:2231`): a to-do (doc, file)
  created at the same moment stays in the old project inside a list of
  the new one, and the old project's clients see it; the other order is
  a 500 (`lock_lists()` drops the list whose project changed:
  `KeyError` in `create_todo()` and "Add from text"). `check_visibility`
  doesn't compare an item's project with its parent's (one-off query
  for production's data). `move_todos()` never reads the to-dos again
  under its locks: it locks the list they were in, so a client's drag
  of a to-do staff just moved into an internal list brings it back into
  a visible one with the internal comments (and staff's moves skip the
  question). Completing a repeating to-do moved to another project
  meanwhile is a 500 (`_create_next()` uses the old `item.project`).
  `move_item()` doesn't check the target folder under the lock: moved
  into a folder trashed meanwhile, a doc is active inside it and purged
  with it after 30 days (creating in it likely too). `archive()` and
  `unarchive()` decide on the instance: a list trashed meanwhile comes
  out of the trash without its to-dos. The API's to-do create answers
  500 when the list is trashed meanwhile (`create_todo()`'s `ValueError`
  isn't caught, read from the code).
- **Deadlocks** (new in `272eba26`): `move_item()` locks the roots'
  `Item` rows before saving pending typing (`Doc`), every doc save the
  other way round: moving a top-level doc while its typing is saved, and
  switching a folder while it's moved (typing pending inside), deadlock.
- **Import:** a group moved in Basecamp from an internal list into a
  visible one takes its unchanged internal to-dos along, visible
  (`_group_moved()`, only the twin's to-dos are handled). A doc moved
  in Basecamp to the top level as internal stays visible when its folder
  was moved to another project in Biwak (`_move_item()` returns early).
  A moved group loses its `stale_after` and its position. Pending
  typing in a doc inside a folder or list the import switches or moves
  is saved as the import's change (Basecamp's time, "(Basecamp
  import)", mentions never told; round 5 fixed only the doc's own
  update). An imported occurrence of today makes `_ask()` ask nobody
  that day once the question is resumed.
- **Notifications:** a read (or revived) notification's `waiting_since`
  moves, so a plain merged edit pushes its old mention again, also one
  from before subscribing (round 5's fix assumed it doesn't move).
  Signing out runs two submit scripts (`stored-docs.js` and `push.js`),
  each submitting the form: when the first wins, the push endpoint isn't
  sent and the logout is posted twice. That's why
  `test_signing_out_ends_it_on_this_device` fails now and then
  (reproduced by delaying `getRegistration()`).
- **Docs:** the live editor's upload is a 404 after its doc moved to
  another project (`_live_doc()` looks in the URL's project).
  `biwak docs update --new-version` without changes sends `base_version`
  and is refused when somebody typed meanwhile (read from the code).
- **Check-ins:** the answer form saved after its answer was trashed
  (another tab) is a 404 and the text is lost (the hidden `answer` since
  `0755140b`).
- **People:** people without a name are shown to clients by their
  address (`User.__str__`; the people page, the API's `name`, the `@`
  list; mails' senders), against "clients see only their own
  organization's addresses".

**Questions** (for the user):

1. A person without a name, to readers who may not see the address:
   what are they called? And should invitations require a name (the
   CLI has no `--name`)?
2. A repeating to-do completed both in Biwak and in Basecamp makes two
   series: which one keeps it, Basecamp's next to-do or Biwak's?
3. The answer form saved after its answer was trashed: answer anew
   (client) or restore (staff) as before `0755140b`, or refuse with the
   text kept?
4. Imported occurrences: also left out of "hasn't answered yet" (API
   `missing`) and of the default occurrence to answer (page, API, CLI),
   which otherwise is Basecamp's old one, never summarized?
5. The plain answer form opened without an answer, the person answering
   by mail meanwhile, then saving: replace silently (now), or the stale
   edit's refusal?
6. An edit form opened while the to-do was open, the to-do completed
   and reopened meanwhile, saved with a changed repeat: two series.
   Treat like "completed meanwhile"?
7. A bounce of a mail sent between the clearing mail and its delivery
   report is ignored (`mail_cleared_at` is the report's time): use the
   delivered mail's `sent_at`?
8. Digests in quiet hours take the held part of a batch of files still
   going up (the rest the next day): should a digest wait for the batch?
9. The API's restore of the current version (the page hides it) drops
   pending typing from the doc: a 400 or nothing?
10. CLI: list and restore a doc's versions, list a project's trash?
11. Activating without the mail brings an old invitation back under
    "Invited" (with "Resend"): clear `invited_at`?
12. Old audit rows emptied by the password scrub (updates with nothing
    changed): delete them or keep them?

**Decided** (the user, 2026-11-29; to build, each in its part's spec):
1. A person without a name is called after their organization ("Someone
   at Example Ltd") where the reader may not see the address; names stay
   optional on invitations, the CLI gets `--name`. 2. Completed in both:
   the importer matches Basecamp's next to-do to Biwak's as well as it
   can, one series ("people only start working in Biwak for real once
   the Basecamp project is archived, so it shouldn't happen often").
   3. As before `0755140b`: a client's text answers anew, staff's
   restores. 4. Imported occurrences are left out of "hasn't answered
   yet" and aren't the default to answer. 5. Refused like a stale edit,
   the text kept. 6. Like "completed meanwhile". 7. Counted from the
   delivered mail's `sent_at`. 8. Digests wait for a batch still going
   up. 9. A 400. 10. Yes, commands for both. 11. Activating without the
   mail clears `invited_at`. 12. The emptied rows are deleted. And (found
   by the user in an import): a Basecamp comment without text is
   skipped, the report naming it, instead of aborting the run.

**Small, to fix without asking** (consistency): the `@` list's
addresses follow `shows_email()` like the rest of the API; `PATCH
checkins/{id}/ {"paused": null}` a 400 like the other nulls; the
version page's restore button hidden on read-only docs, its typing
warning leaving out people who lost access; `people.md`'s 50 megapixels
"after a JPEG's smaller scale".

**Risks**: fixed with the bugs: `move_todos_to()` taking the target's
project before locking it, `reopen()` on an old instance, a card table
record without `lists`, a revived notification pushing a mention twice,
`delete_drafts()`'s lock order, a future `audit_tables()` letting
passwords back in (`audit/test_secrets.py`). Still open (not tested):
`stale.mark_warned()` doesn't check again under the lock; a group moved
between Basecamp projects is trashed and restored by turns; a slow PDF
holds the process's PDF lock (no time limit); a restored version loses
its trailing line break; `peek()` doesn't renew tokens (`todos
obsolete`'s message); two restores at once record two events.

**Accepted** (agents' checks): `MINIMUM` not raised for the list copy's
`confirm` (as before); the feed's paging keying runs on `actor_id`
(pages may be longer, never wrong).

**Choices made while building** (agents', kept): a move of to-dos one
of which was moved or changed meanwhile is refused whole ("A to-do was
moved or changed meanwhile: nothing was moved."; a group changed in the
same list goes ahead, the import takes the fresh values); archiving,
moving or creating into a list or folder trashed meanwhile is "This
isn't here anymore" (`ops.Gone`); `lock_lists()` locks without joining
the project (PostgreSQL dropped a row whose project changed: the
`KeyError`); moves save pending typing before locking the roots; the
import's twins follow Biwak's state for a group moved into a visible
list, a moved group keeps its settings at Basecamp's position, an
imported occurrence of the day becomes Biwak's (those Basecamp didn't
ask are asked), Basecamp's next to-do is matched to Biwak's open next
one of the same list, title and rule (the due date decides between
several); pending typing is always saved outside `importing()`; an
individual without organization is "Someone", where nobody reads (the
live editor's shared labels) names are hidden, `shows_email()` shows
everybody their own address; a digest with a batch still uploading
waits for the next run; activating clears the invitation, the mail sets
it again; the audit rows deleted are the scrubbed tables' only; one
sign-out script (`frontend/sign-out.js`) clears stored docs and ends
the push, then posts once; a trashed answer's form saves (the API and
CLI naming a trashed answer still refused); only imported occurrences:
the question isn't asked yet; the plain form without an answer posts
`base=none`; the live upload checks the doc's write access only, in its
current project; a new version alone is never a conflict (the server
too); the CLI's `biwak docs versions`, `docs restore-version` (nested in
`docs` by the user), `biwak trash
--project`. Discover projects (asked by the user meanwhile,
`projects-overview.md`) was built the same day.

### Round 7 (2026-11-29)

All nine areas, an agent each, four at once, in the same worktrees and
databases on new branches (`verify7-<area>` at `18d523fb`); the briefs
named no hypotheses and pointed at round 6's and the risks' fixes
(`928cc584..18d523fb`) as new code. Every bug below was shown by a
throwaway test, run again in this session before it was listed (those
read from the code are marked). The new "moved meanwhile" refusals
never refused what should go ahead; the bugs are the other way round:
what a request decided on that still isn't checked under the locks
(the target's visibility, a group, the moved item's own status or
switch, the target project's archiving).

**Fixed** (verified bugs; built on 2026-11-29 with the decisions below,
each in its part's spec, CLI 0.91.1, `MINIMUM` 0.87.0; choices made
while building at the end):

- **Visibility under the locks:** the switch on an old instance: a doc
  shown while it's moved into an internal folder is stored visible
  inside it (`set_visibility()`, `set_switch()`, `expected()`; page and
  API). `move_to_project()` recomputes from the request's switch: a
  list hidden while it moves stays visible in the new project. The
  "shows clients" question is decided before the locks and the
  target's switch isn't checked again: a to-do, a doc or a restore into
  a list or folder shown meanwhile becomes visible without the
  question. A client assigned while the list is hidden stays assigned
  (`assign()` and `unassign_hidden()` share no lock); `PATCH todos/{id}/`
  with a client assignee then answers 500 (`assign()`'s `ValueError`
  uncaught). `POST items/{id}/subscribers/` subscribes a client to an
  item made internal meanwhile (`share()` on the old instance). A
  client's to-do created in a list moved to another project meanwhile
  keeps them subscribed there.
- **Moves and creates:** a group deleted meanwhile is an
  `IntegrityError` 500 on creating or moving into it (and the inline
  form of a deleted column says "Not saved, please try again." for
  ever, read from the code). A to-do whose list moved to another project
  meanwhile: an untranslated refusal ("Moving to-dos between projects
  isn't possible"; two more raises without `gettext`), the selection's
  "Move…" goes across projects without the people confirmation, a
  client gets a 403. `move_item()` doesn't read the item's own status: a
  doc whose folder was trashed meanwhile is moved into an active folder,
  trashed, and doesn't come back with its folder. Moving to another
  project and copying a list into a project archived meanwhile go
  through (the instance's `archived_at`, no lock). Completing a repeating
  to-do trashed meanwhile completes it and starts an active next one.
- **Public links:** making one deadlocks with a move of the same item
  (`create_public_link()` locks the project `FOR UPDATE`, which blocks
  `record()`'s foreign key check; new with the risks' fix, `495f0f7e`;
  `no_key=True` would do). One made while its item is trashed outlives
  the trash and is live again after a restore. Refused because the
  project was archived meanwhile, it's a bare 403 "You may not do this."
  instead of the reason.
- **Import:** two folders nested the opposite way in Basecamp and in
  Biwak abort every later run ("A folder can't be moved into itself.",
  uncaught). Basecamp's next to-do matched to Biwak's is taken for new:
  Biwak's subscribers and unsubscriptions on it are replaced, and its
  change is dated at Basecamp's time, before the to-do existed, with
  its `created_at` moved back (the "Who did what" agent found the same).
  A dry run doesn't list what goes into "(internal)" containers for a
  group moved into a visible list or a doc moved to the top level as
  internal. Titles over Biwak's columns abort the run (a to-do's over
  500, a group's over 200 characters; whether Basecamp allows them is
  unknown).
- **Check-ins:** an imported occurrence newer than Biwak's latest hides
  Biwak's from "due" and its "Hasn't answered yet" (`_newer()` counts
  imported ones; the page's latest is the first row); taking over an
  imported occurrence of the day asks people who answered it in Biwak.
- **People without a name:** the invitation mail and the sign-in
  reset mail show a nameless sender's address to clients (not rendered
  for the recipient); a mention's stored label is the typist's view (the
  address's local part), read by clients in the API's text and on pages
  where the person isn't known; "Someone at Example Ltd, Example Ltd"
  (`display_name` adds the organization again).
- **Others:** the sign-out script never clears its flag: after the
  back/forward cache, "Sign out" does nothing, and ending the push has
  no time limit (read from the code). A forwarded mail filed twice at
  once makes two items. Invitation names over 200 characters (and
  addresses over 254) are a 500.

**Questions** (for the user):

1. Import: two folders nested the opposite way in Basecamp and Biwak:
   Basecamp's nesting (Biwak's move undone first), or skipped and
   reported?
2. Import: titles longer than Biwak allows: cut with "…" and reported?
3. Completing a repeating to-do trashed meanwhile: refused ("This isn't
   here anymore")?
4. Creating into a folder or list moved meanwhile to a project the
   creator can't open (or isn't a member of, for clients): refused like
   moves, instead of created there?
5. A mention never pushed because its item was trashed, revived by an
   edit after the restore: pushed then?
6. Clients searching the `@` list for nameless people: match what they
   read ("Someone at …") and their own organization's addresses?
7. A client's `@address` in the API and mail replies resolves to any
   member with that address (`notifications.md` allows it), which lets
   them test addresses: only addresses they may see?
8. "You joined X." when already a member (a second tab): "You're
   already a member of X."?
9. `invitations create --name` for an existing account: fill in the
   name when it has none, else say it was ignored?
10. Answering check-ins in archived projects: allowed like comments
    (the occurrence was asked), or refused like messages?
11. The API's `occurrence_id` and `answer_id` naming different
    occurrences: a 400?
12. `MINIMUM` to 0.87.0: older CLIs and their skills no longer find
    all-access projects one isn't in (no `--discover`)?

**Decided** (the user, 2026-11-29; to build, each in its part's spec):
1. Basecamp wins: Biwak's move is undone first, then Basecamp's
   nesting applied, noted in the report. 2. A title too long is cut
   (with "…"), the full title put at the top of the to-do's notes (a
   group's: reported). 3. Completed in the trash, no next to-do. 4.
   Refused like moves, the text kept; created in the new project when
   they can open it. 5. A push claimed but never delivered doesn't
   count: pushed then. 6. Clients match what they read ("Someone at
   <organization>") and their own organization's addresses. 7. A
   client's `@address` resolves only to people whose address they may
   see, otherwise stays text. 8. "You're already a member of Website."
   9. An account without a name gets it, one with a name keeps it, the
   CLI says "Kept <name>'s name." 10. Answering stays allowed in
   archived projects, like comments. 11. A 400 ("The answer belongs to
   another occurrence."). 12. `MINIMUM` 0.87.0.

**Small, to fix without asking:** a failed PDF child that pdfium didn't
refuse (killed for memory, an `OSError`) counted as broken: retried like
a timeout; `biwak projects --templates --discover` and `--discover
--order` silently ignoring one: a usage error; `audit/test_secrets.py`
also checking `socialaccount_socialaccount.extra_data` and the tables
left out (`socialaccount_socialtoken`, `inbound_replytoken`,
`public_links_publiclink`); `auditing.md` naming the PDF previews' log
lines; a refused drag (400) reloads without a message (`http.js`), as
files show it.

**Risks** (not tested): `_create_next()` copies the title and creator
from the request's instance; a client's drag, edit or comment on a
to-do hidden at the same moment within its list skips the visibility
check; a client's move into a list hidden meanwhile hides it from them;
`create_message()` locks the project before the items (lock order not
checked); restoring an answer while its question is trashed (`restore()`
doesn't lock the parent); `answer()`'s `NotAllowed` isn't a `ValueError`
(a 500 if access is lost between the check and the operation); inviting
into a project archived meanwhile; a folder moved under another root
meanwhile (three-way); a dry run may report one to-do matched twice;
a moved group's position counted among groups only; `display_names()`
two queries per nameless person; two nameless people of one
organization look the same to clients; `_seen_pushes()` can push one
mention twice with overlapping edit sessions; typing arriving between
`save_typing()` and a commit; a folder of slow PDFs holds a worker 10
seconds each.

**Choices made while building** (agents', kept): each operation
compares the instance it was given with the row it locked (no
"expected" parameter); a move or restore is refused when it turned
visible meanwhile (`ShownMeanwhile`), staff's goes ahead when it turned
internal, a client's is refused; showing an item moved into a folder
meanwhile: "the folder decides who sees it" (`SwitchMoved`); a move
into a list moved to another project meanwhile is refused (round 6 let
it through); "can't open" (decided 4) is "can't see that list or
folder", checked only when the project changed meanwhile; project rows
are locked `no_key` in pk order before items (`ops.lock_projects()`),
except `create_public_link()`, which locks the item first (project
first deadlocked with moves inside a project; replaced in round 8 by
one order, items first, projects last, `access.md`); `_trash()` ends links
after locking what it trashes; a refused drag's reason is a message
shown after the reload; a deleted group is "This group was deleted
meanwhile."; mention labels: never an address, old ones read as the
neutral name on pages and mails (the API's raw text of old texts keeps
them); `Notification.push_skipped` for pushes claimed but not
delivered; invitations' `name_given` (`set`, `kept`); the import's long
titles cut at a word, the full title first in the text; a dry run
doesn't report undoing an opposite nesting (it follows no moves).
Still open: a to-do's link made while its list is archived can outlive
it (the public page refuses it); `members/invite/`'s answer doesn't say
whether a name was set; project and file names over Biwak's columns
aren't cut by the import; `files.operations.tell()` now raises for
somebody who can't see the doc any more (watch `tell_unanswered()`);
`test_signing_out_ends_it_on_this_device` failed locally on a 400 from
`/lantern/count/` after signing out (CI decides).

### Round 8 (2026-11-29)

All nine areas, an agent each, four at once and each test run alone
(`--parallel 1`, decided by the user after four runs at once loaded the
machine; CI does the heavy lifting after merging), on new branches
(`verify8-<area>` at `0c3e98a8`, the last two at `b1135ea9`). Every bug
below was shown by a throwaway test, run again in this session.

**Fixed while the round ran** (the user: "fixing deadlocks now makes
more sense, it's needed for further work"): round 7's projects-first
lock order deadlocked with every change that records after locking its
items, and with public links, ticks, "Due date…" and "Assign…"
(`b1135ea9`: one order, items first, project rows last; 21 race tests).
The import's dry run crashed on a to-do moved into a list it doesn't
create; `_unnest()` left the folder moved out internal and active inside
a trashed folder; a dry run's match didn't report its cut title
(`a5b99aad`). Merging projects was built meanwhile (`specs/merging-projects.md`).

**To fix** (verified bugs):

- **Under the locks:** a client's to-do created in a list hidden
  meanwhile is created internal (hidden from them); "Add from text" into
  a list moved to a project the creator can't open isn't refused; a doc
  moved into a folder that moved meanwhile to a project the mover can't
  open goes there; a restore misses that its list moved to a project
  with other clients; a client adds subscribers to an item made internal
  meanwhile (`share()` checks only the people added); check-in answers:
  a client's answer in a question made internal meanwhile, staff's text
  saved into an answer trashed meanwhile, a 500 when it's restored
  meanwhile; `tell()` raising for somebody who can't see the doc any
  more (aborts `tell_unanswered()`, a 500 on the doc's pages).
- **500s:** the to-do's edit form assigning a client to a list hidden
  meanwhile; "Assign…" (page, API) on to-dos whose list moved to another
  project meanwhile (`lock_todo_lists()` takes the parent but not the
  project); renaming or moving a group deleted meanwhile.
- **People without a name:** a mention breaks when the organization's
  name has brackets (`syntax()` doesn't strip them; API, mail replies,
  import); the `@` list and the feed's person filter name the
  organization twice; staff's `@localpart` in a mail reply doesn't
  resolve (no reader during the webhook).
- **Others:** a comment on Basecamp's matched next to-do is dated before
  the to-do existed; a short name with a fullwidth comma makes the audit
  log stop naming the person (commas stripped before normalizing);
  `biwak projects --discover` with `--joinable` or `--all` ignores
  `--discover`.

**Decided** (the user, 2026-11-29; to build, each in its part's spec):
"Tell people about it?" tells whoever still sees the doc, skipping the
others (like new posts), the page saying who was left out; stored
neutral mention labels are shown as the reader's current name for the
person, in the reader's language; the palette and search find nameless
people like the `@` list (clients by what they read and by addresses
they may see, staff by address); inviting an account without a name by
somebody who may not name it says why ("Only admins name staff: … stays
without a name."); `biwak projects join` and the API say "Already a
member" like the page; a refusal of something gone meanwhile (`ops.Gone`,
also a public link for an item trashed meanwhile) answers **410 Gone**
in the API ("it's not really a bad request, just one we do not want to
honor"), with its message; the import dates a comment on a matched next
to-do, and Basecamp's own move after undoing an opposite nesting, now
when older; people who answered an imported occurrence in Biwak are
added to "asked" at the takeover, without a mail.

**Fixed** (2026-11-29, branch `fix12-locks`): under the locks, all
but the check-in answers (a client's to-do in a list hidden meanwhile
and "Add from text" into a list moved away refused with `ops.Gone`;
moves and switches of what moved away with its folder; restores
compared by `shown_by_restoring()`; `share()` refusing an actor who
can't see it; "Tell people about it?" telling whoever still sees the
doc); the 500s (`AssignRefused` from `assign()`, "Assign…" judged in
the project the to-dos are in now, `GroupGone` when renaming or moving a
group); **410 Gone** in the API (`refusal()`, a handler for `ops.Gone`,
the public link's `Gone`); the risks `ops.trash()` (locked and read
again, a second trashing does nothing; the moved item's event was
already recorded in the project it's in: `record()` reads it),
`replace_upload` (`Gone`), `save_typing()` (all its docs, items and
projects locked first) and the API's `show_to_clients: true`
(`ops.shown_anyway()`). Left: `mark_obsolete()` locks only the `Todo`
row, but nothing after it but the project's row, so no cycle;
a doc created in a folder moved meanwhile has its mentions and those
told filtered against the new project under the locks
(`mentions.update()`, `notify_people()`), only `resolve_for_new()`'s
labels and `also_people()`'s check use the old one; `save_typing(people=)`
before the locks of the organizations' operations (people's part).

**Risks** (not tested): `ops.trash()` doesn't lock or read the item again
(two trashings, two events; a moved item's event in the old project);
`replace_upload` doesn't check the file's status under the lock; a doc
created in a folder moved meanwhile has its people checked against the
old project; `ask_due()` decides `is_askable` unlocked; `RestoringShows`
in a mail reply after a trash meanwhile; `mark_obsolete()` locks the
`Todo` without its list; `save_typing(project=, people=)` records before
the locks of member and organization changes; children of an internal
nested folder that stays where it is are treated as deleted by the
import; old mention labels (addresses) still show in the live editor;
the API's `show_to_clients: true` is still refused with
`ShownMeanwhile`; a merge misses a top-level item created in the source
at the same moment.

**Built afterwards** (2026-11-29): all of round 8's bugs and decisions
(the branches `fix12-locks`, `fix12-checkins`, `fix12-people`,
`fix12-import`, CLI 0.93.0). Decided on the way by the user: an
internal Basecamp item moved or created in an internal folder staff
moved into a visible one goes into the "(internal)" twin, and a twin
staff deleted is made again when something goes into it ("merging or
moving files around is possible after all"). Agents' choices kept: a
client creating in a list hidden meanwhile gets `Gone`; a second
trashing does nothing; `ops.shown_anyway()` lets the API's
`show_to_clients: true` go ahead; a stored neutral label shows the
current name to readers who may know the person, the neutral name in
the reader's language (with the organization as written) to the others;
a comment on a matched next to-do older than it is dated now in its
author's name. Still open: a doc created in a folder moved meanwhile
has its stored mention labels and `also` people checked against the old
project; `save_typing(people=)` before the organizations' locks;
`mark_obsolete()` locks the `Todo` without its list (no cycle); a chosen
check-in answer trashed meanwhile says "That isn't one of your answers
to this question."; a merge misses a top-level item created in the
source at the same moment; the import report's `_label()` names a
nameless person with the address (admins only).

### Round 9 (2026-11-29)

All nine areas and one agent settling the open risks of rounds 6–8,
four at once, each test run alone (`--parallel 1`), on new branches
(`verify9-<area>` at `d90129f6`). Every bug was shown by a throwaway
test. Merging projects held up against eleven concurrent actions in
both orders.

**Fixed while the round ran:** the bulk actions' deadlocks (moving and
trashing a selection of docs, marking to-dos obsolete or keeping them,
alone and several at once, the to-do form saving its series' carrier,
templates, access changes of people, removing members, making a
project limited), the three-way folder leak (`lock_roots()` reads the
roots again), a to-do's public link surviving its list's archiving, a
list copied after it was trashed or moved away (`4824989c`, the rule for
bulk actions in `access.md`). Being fixed on `fix13-import`: every later
import run crashing once staff show an internal Basecamp folder, merging
back and forth (the import followed the loop to the archived project),
a twin made again losing its groups in later runs, a merged project's
date lost when it's brought back.

**To fix** (verified bugs): a merge showing clients an item shown after
confirming (the plan's key doesn't cover which items are visible); a
merge missing a draft created at the same moment; an answer given while
its check-in moves created in the old project (a leak to its clients);
moving or merging a check-in adding people asked who left or lost
access; editing "People asked" against the old project; a client's
drag, edit or comment on a to-do hidden or trashed meanwhile (the API
answering 201 and "visible"); moving to another project something
trashed meanwhile; inviting into a project archived meanwhile; ticking
a doc's box after losing access (dropped, "saved"); the form editors
showing clients the neutral name for a person the page names; saving a
form unchanged rewriting a renamed person's mention label (and
recording an edit); people added to a project never told; "Tell people
about it?" telling nobody when the creator was deactivated or removed;
`peek()` not renewing tokens; the import's project names over 200
characters aborting a run.

**Fixed after the round** (2026-11-29, `fix14-locks`): a client's
drag, edit or comment on a to-do hidden or trashed meanwhile (refused
under the locks, the API answering from the item read again); comments
on what was trashed meanwhile; moving to another project something
trashed meanwhile (the merge moves the trash on purpose); inviting into
a project archived meanwhile; ticking a doc's box (or a comment's)
after losing access, and a doc's PATCH (410); the API's "Tell people"
saying who was left out, 409 when answered meanwhile; "gone meanwhile"
410 for to-dos, lists, "Add from text" and a client's check-in answer;
trashing or restoring an item deleted meanwhile (an `IndexError`); the
help of `biwak items move` and the API's move naming check-ins.

**Fixed after the round** (2026-11-29, `fix14-merge`): a merge showing
clients an item shown after confirming (the plan's key covers which
items clients see); a merge missing a draft created at the same moment
(what's at the top read under the locks); an answer given while its
check-in moves (created where the question is now, a mail reply's
attachments too); moving or merging a check-in adding people asked who
left or lost access; editing "People asked" against the old project.
Built as decided: the API's and the CLI's merge sending the plan's key
(CLI 0.94.0, `MINIMUM` 0.94.0); the warning out of a limited project
into an all-access one (moves, to-dos moved, merges) and externals
named apart in the merge dialog; inactive assignees added as inactive
members; members joining through a merge keeping their notification
choice; "won't be asked" in the move dialog for check-ins.

**Decided** (the user, 2026-11-29): names are required when inviting
(page, API, CLI; replaces round 6's "optional"; existing and imported
nameless people keep the neutral name); moving or merging a limited
project's items into an all-access one warns ("all staff will see"),
and the merge dialog names externals apart like clients; inactive
assignees are added as inactive members when moved or merged into a
limited project (kept for handover); an outbox retry is dropped when
the person unsubscribed (or read it in the lantern) meanwhile, and waits
for working time during quiet hours or time away; members joining
through a merge keep their notification choice for the source; moving
or merging a check-in counts only the people asked who still see it;
"gone meanwhile" is 410 everywhere in the API (trashed, hidden or moved
out of sight; closed stays 400); the API's merge and `biwak projects
merge --confirm` send the plan's key and are refused when it changed;
PDF previews keep the 10 seconds ("we are using async and should move
to tasks anyway"); typing arriving while somebody is removed is accepted
(dropped). By consistency: a doc PATCH after losing access is 410; the
API's "Tell people" says who was left out and 409 when answered
meanwhile; an "(internal)" twin made again is dated now, by nobody.

**Ideas** (for later): previews and other slow work as background
tasks instead of on the request (the user).

**Accepted/not an issue** (the risks agent): `_create_next()`'s title
and creator, `create_message()`'s lock order, a moved group's position,
`_seen_pushes()` with overlapping edit sessions, a doc created in a
folder moved meanwhile, and the three-way to-do race (accepted before).

**Built afterwards** (2026-11-29): all of round 9's bugs and decisions
(`fix13-lock-order`, `fix13-import`, `fix14-locks`, `fix14-merge`,
`fix14-people`; CLI 0.95.0, `MINIMUM` 0.94.0). Confirmed by the user
afterwards: `MINIMUM` 0.94.0 (older CLIs can't confirm a merge by its
key); the "added to" mail (a mail only, not in the lantern or digest);
the all-access warning also for moving to-dos into another project's
list; the merge mark cleared when merged into; `PROTECT` on
`merged_into`; a rebuilt twin naming a person as its creator; old
local-part labels as built (there are no accounts without names).
Changed by the user: names when inviting are filled in by the form
(name and organization) when the address matches somebody the inviter
can know without doubt (a member of an all-access project, an existing
invitation); to build. Next (the user): one lock per project
(`pg_advisory_xact_lock`, transaction-scoped, works behind PgBouncer in
transaction mode) instead of the fine-grained row order; background
tasks (`background-tasks.md`).

**Built afterwards** (2026-11-29, `project-lock`): one lock per project
(`access.md`, "One lock per project", decided by the user): every
operation writing in a project takes its advisory lock first, those
across projects all of theirs in id order, people's access changes the
global one; the row order's machinery went, the refusals read under the
lock stay, and the tests refuse a project lock after a row lock or a
write, or out of order (`LockOrderError`). With it, two risks of "Open
now" went: a comment saved while the daily run marks its stale to-do
obsolete, and a public link made while its folder is trashed or its
list archived (both take the project's lock now).

### Round 10 (2026-11-29): the project lock

A focused round on one lock per project (`bea14377`..`78bf9f3a`), four
agents at `78bf9f3a`: write paths, operations across projects and
waiting, the import and jobs, live docs and websockets. Not deployed:
production stays on the version before the lock until these are built.

**To fix** (verified bugs): a waiting `lock_everything()` makes every
project's writes queue behind it (the global lock taken shared by every
project lock), so one long-held project lock stops the whole
installation; a live save or doc open waiting for its project's lock
freezes every websocket of the worker (the consumers' database calls
share one thread); the import downloads from Basecamp and stores files
under the lock, and recomputes all projects' activity under the global
lock after every project; `tell_unanswered()` and `summarize_due()` wait
for a held project instead of skipping it; the moved-meanwhile exception
(locking a second project out of order) deadlocks with copies too; the
import's creations in a container moved to a lower project lock out of
order (the order check misses it for ids), and it writes before its lock
when a twin was deleted, and some follow-up writes run outside any
transaction; a list, folder, doc or upload created at the top of a
project being merged lands in the archived source; "Move to…" confirms
the target, not the people plan; unsubscribing, subscribing, list level
overrides and activating take no lock (assigned but unsubscribed;
subscribed without access); a live doc's upload saves its attachment in
the doc's old project; nothing limits how long a request waits for a
lock.

**Decided** (the user, 2026-11-29): build all five lock fixes: access
changes lock the affected projects in id order instead of one global
lock; live saves and opening a doc take the lock without waiting (retry
on the next pause) and websocket database calls stop sharing one thread;
the import downloads and stores before locking and recomputes only its
project; jobs skip a held project; an item moved meanwhile is refused
instead of a second project locked out of order. Nothing new in archived
projects (lists, folders, docs, uploads, check-ins; comments and answers
stay). Moves confirm their people plan by a key like merges. Subscribing,
unsubscribing, level overrides and activating under the lock with a
re-check (activating is an access change). A lock timeout of 10 seconds
for web requests ("busy, try again"); jobs and the import skip or wait.
`send_mails` overlapping: already refused by the CronJob
(`concurrencyPolicy: Forbid`, the chart's default), nothing to change.
Issue #5: a new round's message replaces a stored one; people ticked in
the new project form get it in their "added you" mail; the label stays
"Persönliche Notiz", the message isn't shown in the lists.

**Risks** (not tested): reactions don't check again that the person
sees the item; `update_list()` doesn't check for a list trashed
meanwhile; `organizations.merge()` reads the people before the lock;
`stale.warn()` chooses before locking; `send_held_summaries` and
`delete_unlinked` unlocked; read-only paths (opening the editor, every
websocket connect) take the exclusive project lock through `prepare()`;
a failed live save is retried late; `specs/collaboration.md` says sync
views run one at a time per worker under ASGI (only websockets share
one thread: to correct).

**Built** (2026-11-29, branch `fix15-lock-core`): no global lock
(`lock_access()` locks the affected projects, the people's rows, and
retries from a savepoint when the set grew); live saves and `prepare()`
never wait, the websockets' database calls run in the thread pool; an
item moved meanwhile is refused (`MovedAway`, 410 also on pages), ids
are order-checked; 10 seconds' lock timeout for requests (503);
subscriptions, level overrides, a question's mail and activating under
the lock; a live doc's upload saved where the doc is; lock timeouts,
deadlocks, slow waits and jobs skipping for 10 minutes logged to Sentry.
Merged with the product and import branches: one helper for jobs
skipping a held project (`ops.try_lock_project_of(job=)`), the import
recomputing its projects' activity with `recompute_activity(project)`
and taking a recording's locks again when it moved meanwhile.

**Built** (2026-11-29, the product decisions): nothing new in archived
projects (`archiving.md`); moves confirm their people plan by a key
compared under the locks (`lists-across-projects.md`, `handover.md`;
CLI 0.97.0 `--confirm KEY`); `send_mails`' jobs skip a held project
and the stale to-dos' warnings choose under each project's lock
(`access.md`); issue #5's follow-ups (`activation.md`); reactions check
again that the person sees the item, and editing a list trashed
meanwhile is refused (`Gone`).

**Settled after round 10** (2026-11-29, branch `fix16-risks`): a
project made all-access while somebody asked on its check-ins changed
their access: the access change's set didn't have it (not committed,
not even when read again under the people's rows), and making it
all-access read them as they were before; subscribed as an external, or
not subscribed again as own staff. Making a project all-access now
locks those people's rows (`asked_sight(lock=True)`, `access.md`).
Making one limited needs nothing: it's in the set of everybody seeing
it.

`organizations.merge()` no longer reads the people before its locks
(`lock_access()` with a function, read again under them), but somebody
moving into the organization at the same moment wasn't seen: the
foreign key is checked only at the commit, so the merge went on without
them (their access changed without their projects' locks) or the move
failed at the commit (an `IntegrityError`, a 500); the same for marking
the own organization and changing the kind (a client in an external
organization). Now what reads an organization's people locks its row
first and who moves in locks it too (`org_ops.lock_joined()`,
`access.md`).

`delete_unlinked()` deleted an attachment by its id while a save linked
it (the race test shows it): now it locks the rows, skipping those being
linked (`files.md`). It takes no project lock: the rows are what's
shared, and `link()` takes attachments from the projects its item moved
from too, under its item's project's lock only.

The other risks are built: reactions and `update_list()` (checked again
under the lock), `stale.warn()` (chooses under each project's lock),
`send_held_summaries()` (`try_lock_project_of()`, rows `skip_locked`),
`prepare()` (takes the lock only for a missing or changed state, without
waiting), a failed live save (still due since the first typing, tried
again after the next pause, `access.md`),
`collaboration.md` (corrected). A reply by mail to an item moved to
another project meanwhile was refused "no access" (`MovedAway`) even
when the person sees it there: it follows the item now (decided
2026-11-29 by the user, `notifications.md`).

### Round 11 (2026-11-29): checking the project lock

A short round on round 10's lock before deploying it, in three areas:
write paths and refusals, operations across projects (access changes,
jobs, the import), live docs and websockets. Every bug was shown with a
throwaway test and run again before it was listed.

**Live docs and websockets**

1. Typing waits without a limit for the doc's row: `live.append()` and
   `editing.start()` take no project lock and no lock timeout, but their
   foreign keys wait for a doc or item row that a move, merge,
   visibility switch or access change (`save_live()`) holds. Every
   waiting typist holds a thread of the default executor; once they're
   all taken, every websocket of the process stops. With an access
   change to the typist (their row `FOR UPDATE`, then the doc's) it's a
   deadlock.
2. The doc's reading page and `doc_tell` save pending typing waiting for
   the lock: a 503 after the lock timeout while the project is held.
3. After one busy save, steady typing isn't saved until a pause of
   `SAVE_AFTER`: "at least every 30 seconds" no longer holds.
4. A live page (`/ws/live/?item=`) doesn't follow its item into another
   project's group: closed only by the 60-second check.
5. Two access checks at once after a move break `follow()`
   (`groups_joined.remove()` raises; needs Redis's round trip).

Risks: typing appended during an access change is dropped; a save in
flight when the editor leaves retries every 3 seconds without a limit;
a restart drops the saves after leaving.

Built (2026-11-29): the websockets' database calls wait for a row lock
at most 0.2 seconds (`locks.briefly()`, `lock_timeout`, quiet in the
log), busy typing is kept in the connection and stored a second later,
passed on once stored; the editing marker busy waits for the next check
(1, and the deadlock with an access change: the typing gives up). The
reading view and "Tell people about it?" save without waiting and show
the live text, a draft goes back to its editor (2). A busy save is
retried 3 seconds later however much is typed (3). The live page
follows its item into the new project's group (4); each consumer runs
one access check at a time (5). A save in flight when the editor left
retries like the save at leaving, 30 seconds (risk 2); `send_mails`
saves the typing of docs nobody edits (`save_left()`, the decision;
risk 3). Typing during an access change stays dropped when its typist
lost access (risk 1, `collaboration.md`): accepted by the user, who also
confirmed the 0.2 and 1 second and a busy draft's "Done" going back to
its editor (2026-11-29).

**Across projects, jobs and the import**

1. Inviting somebody waiting to be activated (an inactive member of an
   imported project) locks their projects after the invitation's: out
   of order, a deadlock with a move.
2. Moving staff without an organization into the own one locks the
   all-access projects after their row: a deadlock with adding them.
3. A Basecamp run racing a merge of its project creates new recordings
   in the archived source (the target is read before the lock).
4. Merging organizations into a target merged meanwhile: an
   `IntegrityError` at the commit (a 500).
5. Somebody deactivated while being added to a project is added and
   mailed (`add_member()` checks `is_active` before its locks).
6. `purge_trash()` and `delete_drafts()` stop at an item moved
   meanwhile (`MovedAway`); the rest waits a day.
7. Two admins activating the same person: a 500.
8. With the cache down, `try_lock_projects(job=)` raises (the skip
   counter): the jobs and every live save fail.

Risks: the skip counter keeps an old start for 24 hours (a false
"skipped for N minutes" later); `merge()` and `update_organization()`
decide `is_own` and the kind on instances read before the locks; a
`mark_own()` retry doesn't lock the organization marked own meanwhile;
a person added in the admin doesn't lock their organization's row.

**Built** (2026-11-29, branch `fix17-across`), each with the throwaway
test made a real one (two connections where it deadlocked, the order
check otherwise): inviting locks the projects of the people it
activates with the invitation's, at the start (`lock_access(projects=)`);
moving people along into the own organization locks the all-access
projects first (`lock_access(staff=org.is_own)`; the only caller of
`set_organization()` under an earlier `lock_access()` with another
set); the import reads its project again under the lock for what it
creates at the top and the people it adds, and follows a merge
meanwhile (`Importer._follow_merge()`, 12 queries more in the first
run); merging organizations and changing a kind decide on the rows
read again under their locks (`org_ops.read_again()`: gone, "…was
merged into another one or deleted meanwhile."; the target made the own
one, `Busy`), which settles the `is_own`/kind risk; adding somebody
deactivated meanwhile is refused (`Gone`, the message for somebody
read inactive, no mail); purging the trash and deleting drafts go by
id, following a move (one moved into a held project waits for the
next run), marking stale to-dos skips one moved meanwhile without an
error; a second admin activating somebody gets their page; the skip
counter catches the cache's errors (a warning) and a stretch ends after
10 minutes without a skip (the entry expires then too). The other
risks: marking the own organization reads which one is the own again
after its rows' locks and takes them again with one marked meanwhile
(`lock_access(organizations=)` takes a function); a person added in
the admin locks their organization's row (`lock_joined()`), like a
move.

**Write paths and refusals**

1. An error answer to an in-place edit (503, 410, 404) removes the form
   and the typed text without a message: htmx 4 swaps error responses,
   and `hx-select="#live-text"` finds nothing in the refused page. The
   same for reactions, the bookmark button, "Stop" on public links and
   the share modal; a checklist tick answered 503 flips back silently.
2. A modal form answered 503 or 410 goes to the form's page, empty and
   without a message (`modal.js`).
3. Editing a project link deleted meanwhile inserts it again.
4. A reply by mail is posted on an item shown to clients meanwhile: the
   "shown since" refusal is decided before the lock.
5. Several files on the upload page: the second and later are stored
   while holding the project lock (`ATOMIC_REQUESTS`).
6. Pages catching `Gone` answer `MovedAway` with a 404 instead of the
   spec's 410 (reactions, subscribing).

Risk: the API answers a plan changed under the locks (`PlanChanged`)
with a plain 400 without the new key.

Built (2026-11-29): error answers to htmx requests aren't swapped in
(`frontend/refusals.js`): the form keeps what was typed and the error
page's text (`[data-refusal]`) shows above it, or at the bottom of the
screen for buttons (reactions, bookmarks, "Stop"); an open modal
answered 503 or 410 keeps its fields and says why (`modal.js`); a tick
answered so goes back saying it (`specs/ui.md`, "Refusals"). Editing a
link deleted meanwhile is `Gone`; a reply by mail decides "shown since"
again under the lock (`ShownSince`); the upload page stores all its
files before the first takes the lock; reactions, subscribing, adding
subscribers and "New doc" let `MovedAway` through to its 410. No new
project links in archived projects (`add_link()`, the pages, the API,
the CLI). The API asks again with the new key when the plan changed
under the locks, for moves (`PlanChanged`) and merges (`MergeChanged`)
alike, so the CLI names the `--confirm` to add.

**Decided** (2026-11-29, the user): `send_mails` (every minute) saves
the pending typing of docs nobody edits anymore, skipping busy projects
without waiting; project links are refused in archived projects like
everything else. Daily jobs skip an item moved meanwhile quietly (as
`ask_due` does), and adding somebody deactivated meanwhile is refused
(as for somebody read inactive): what the code already does elsewhere.

### Round 12 (2026-12-02): what was built since round 11

Four areas, an agent each, read-only, each in its own worktree and
database: comments and mentions (editing and deleting comments, mentions
added or removed by edits), people, organizations and teams (converting
external organizations, team filters), to-dos and lists (merging lists,
the menus, date inputs, bookmarks), and the visibility of all of it.
Nothing leaked to clients or externals. Every bug was shown with a
throwaway test that failed, and checked against the code again.

**To fix: comments and mentions**

1. A client mentioned by editing a comment posted while its item was
   internal, the item visible now, is never told: `notify(only=)` goes
   through the comment's internal `commented` event.
2. A file edited out of a comment survives deleting the comment, its
   URL still serving it (`delete_comment()` drops only what the current
   text references).
3. Reacting to a comment deleted meanwhile succeeds: `can_react()` is
   checked before the project lock (`reactions/operations.py`).
4. Deleting a comment leaves its `reacted` events (feed, lantern), which
   `remove_reaction()` deletes.
5. A box ticked while the author has the comment's edit form open is
   undone by saving: no editing marker or `base` on the comment form.
6. A mention added by an edit and removed before the mail leaves a
   notification about a comment the person was never told about
   (`told_anyway()` compares with the mention's time, not the event's).
7. Mailed before being mentioned, the event keeps "mentioning" the
   person after the mention is removed.
8. `biwak comments update` from stdin sends a trailing newline the API
   doesn't strip: "edited" without a change.

**To fix: to-dos and lists**

9. Merging an imported list trashes its "(internal)" twin too
   (`trash()` takes the `FOLLOWERS`); merging into the twin trashes
   everything.
10. Shifting due dates past 9999 is a 500 (`date_todos()`).
11. The API takes `"due_on": 0` as 1970-01-01 and drops a date's
    offset (pydantic's lax mode).

**To fix: people and teams**

12. The last team deleted: a remembered `?team=` makes the to-dos
    across projects everybody's (`default_assignee()` reads the raw
    query), without an error or "Reset filters".
13. Converting an organization with an admin in it refuses only after
    the destructive confirmation, the error under "Domains".

**Decided** (2026-12-02, the user):

- Comments: a client mentioned by an edit is told when they see the
  item now (1); mentions on items clients don't see never tell them.
  A mention already read, pushed or marked unread stays when removed:
  only unread, unmailed notifications go. `unmentioned` leaves out only
  people whose one reason to be told was the mention (assigned,
  subscribing or commenting later brings them back). Deleted comments
  don't count (comment counts, a message's last activity and last
  commenter); the feed and pushes say "Deleted comment". The audit log
  keeps edited and deleted texts; the question says "deleted", not
  "for good". Editing a file out of a comment drops it, unless another
  text of the item uses it.
- Dates: what people enter is reasonable, not just technically
  possible: due and start dates (and repeats' ends) within 20 years of
  today, through the pages, the API and shifting; further is an editing
  error, refused with the form's error or a 400.
- Merging lists: the import follows a list merge into the target (as
  `_follow_merge()` for projects); merged into or from its twin, the
  twin's mapping goes to the list that stays. A merge isn't activity
  for stale to-dos. Mentions in lists' descriptions tell and subscribe
  like every other text.
- People: staff (not only admins) manage externals, clients and their
  organizations: converting, merging, moving people. The own team
  (staff, admins, who is admin) stays with admins. "Assigned by me" with
  an assignee and a team: assigned by me to the assignee, and one of the
  team assigned. Public links of somebody made a client stay, as when
  deactivated. A client's remembered `?team=` is dropped.

Built (2026-12-02, `fix18-comments`, `fix18-lists`, `fix18-people`,
`fix18-externals`): all thirteen findings and the decisions above, each
in its part's spec. Also decided while building: admins manage staff,
staff manage externals and clients, their accounts too (inviting,
activating, renaming, signing in again; `access.md`, "Who manages
people"); the import doesn't change a merged list's own fields any
more, nor brings anything into a restored merged source; dates stored
earlier outside the 20 years stay and move with a shift, only past
9999 refused; a client newly mentioned in a comment from the item's
internal time makes that comment's event visible.

**Accepted:** the "edited" time from an internal period shows once the
item is visible; answers' comments have no palette entry; an edit racing
`send_mails` may mail a text that no longer has the mention; the
importer's report lists a comment deleted in Biwak with an empty text.

**Risks** (not shown): a team edited while its member is converted can
keep a client in it; a doc's unsaved typing may reference a deleted
comment's attachment; `made_client()` may lock a project out of order
for imported assignments outside the person's projects.

### Round 13 (2026-12-02): round 12's fixes

Four areas, an agent each, read-only, each in its own worktree and
database (`verify13-<area>` at `2b5403b1`), pointed at round 12's fixes
(`dc91a7be..2b5403b1`): comments, mentions and notifications; people,
organizations and teams; to-dos, lists and the import; visibility and the
API and CLI. Nothing internal reached clients or externals but the IDs
below; staff who aren't admins reach nothing of the own team directly.
Every bug was shown with a throwaway test, run again in this session.

**To fix: notifications**

1. A mention removed after its mail was skipped (the item trashed or
   hidden at the time, then restored or shown) leaves the notification
   unread in the lantern: `forget_mentions()` deletes only rows with
   `sent_at=None` (`activity/notify.py`), though it counts a skipped
   mail as unmailed.
2. A push dropped while the person is away counts as pushed
   (`push.send_due()` sets `pushed_at` without `push_skipped`), so a
   mention removed meanwhile is still mailed.
3. The feed and lantern API (and `biwak feed --json`) show anybody the
   IDs under the event's `unmentioned`: not in `PEOPLE_KEYS`
   (`activity/api.py`), and it's `notify()`'s bookkeeping.

**To fix: people**

4. `set_organization()` decides on the person as the request read them,
   not under `lock_access()`: an admin moving an external into the own
   organization meanwhile, staff's move to none goes ahead; a conversion
   meanwhile leaves a client in an external organization.
5. `withdraw_invitation()` checks "not signed in" before its lock and
   doesn't read the person again: an account signed in meanwhile is
   deleted.

**To fix: to-dos**

6. A to-do due 9999-12-31 (stored earlier, or shifted there) makes its
   assignee's whole calendar feed a 500 (`by_due.calendar_for()`, the
   end date's day after).
7. Merging a visible list into an internal one unassigns clients, and
   those `unassigned` events make the to-dos active again for stale
   to-dos (a merge isn't activity, round 12; a question below).

**Decided** (2026-12-02, the user):

- Stale to-dos: the merge wins; the `unassigned` events of clients a
  merge into an internal list leaves out are the merge's, not activity
  (7).
- The digest's "2 comments by …" leaves out deleted comments.
- Check-ins' first dates and `away_until` are within 20 years of today
  too (the form's error or a 400).
- Merging an internal list into a visible one: the plan counts the
  groups it makes visible too.
- The own organization's domains are admins' only, with or without
  single sign-on.
- Staff's invitation round on an own-staff invitation replaces the
  message and inviter as now (round 10's rule stays).
- Staff can't invite an address at the own organization's domains,
  whatever organization they name ("Only admins invite your own staff").
- A known colleague's address in the invite form says "Staff", their
  role, not "Staff (external)".
- Import: a twin merged into a visible list other than its original
  gets later internal to-dos into a new "(internal)" twin of the
  target; the twin of a merged original follows Basecamp's trashing of
  that list; a list merged into a twin is trashed with the twin's
  original, and restoring it brings it back (a test); a mapping back on
  its own original list (merging back) loses `merged_from`, its renames
  followed again.

Built (2026-12-02, `fix19-notifications`, `fix19-todos`,
`fix19-import`, `fix19-people`): all seven findings and the decisions
above, each in its part's spec. Also on the way: a push dropped while
away is `push_dropped` (not only `push_skipped`, which would push the
old mention after coming back); an internal list with only groups
merged into a visible one now says so; resending invitations and
renaming somebody else read the person again under the lock too; the
risk `_internal_where_it_is()` was a bug (a merged list's to-do into the
twin of the wrong Basecamp list), fixed. The import's new twin of a
merged twin's target is named after the target.

**Risks left:** `notify()`'s people added and removed in one merged
change leaves skipped notifications (finding 1's pattern, not shown);
resetting the sign-in refused after its lock is a 500 on the page;
pushes dropped while away before `push_dropped` still look pushed.

**Risks** (not shown): an outbox retry mails a comment's text as built,
hours old; finding 1 for mentions in items' own texts (same line);
public links serve comments' attachments by key; `page_size=-1` on the
feed; resending invitations and renaming check without a lock;
`_internal_where_it_is()` picks the lowest mapping of a merged list;
`_merge_subscribers` copies inactive people's level overrides.

### The risks checked (2026-12-02)

The open risks of rounds 12 and 13 and one "Open now" line, ten in all,
settled by three agents (notifications and mail, people and access,
files, public links and the API), read-only in worktrees at `7fd13e98`.
Every bug was shown by a throwaway test, run again in this session
(two read from the code, marked).

**To fix**

1. Added to a check-in's people and removed again in one session, a
   notification marked sent without a mail (`skipped`, e.g. unsubscribed
   in between) stays unread: `notify()` deletes only `sent_at=None`
   (`activity/notify.py`, `people_asked_changed`), round 13's finding 1
   again.
2. A public link serves every attachment linked to its item, comments'
   included (`public_attachment()`), though the spec says its own only;
   a file edited out of an item's own text stays linked and served too.
   The key isn't guessable or on the public page: only somebody who saw
   the text once and has the link.
3. Deleting or editing a comment drops its files without saving a doc's
   pending typing first (`_other_texts()` reads the saved text): a file
   copied into the live editor is deleted, the doc saved with a dead
   reference (read from the code).
4. Resetting the sign-in, deactivating and activating refused after
   their row locks (made own staff or admin meanwhile) raise
   `PermissionError`, which the pages don't catch: a 500 (the API's
   403 is right; activating read from the code).
5. An organization change reaching `access_changed()` (converting,
   moving a person) unassigns from projects the person isn't a member
   of after `lock_access()`'s row locks: `LockOrderError` in tests, a
   deadlock risk deployed. Reachable without the importer: removed from
   a project with a completed to-do assigned, the to-do reopened.

**Decided** (2026-12-02, the user): an outbox retry of a notification
mail whose comment was deleted, or edited after the mail was built, is
given up quietly; editing a file out of an item's own text (notes,
messages, docs) drops it like a comment's, unless another text of the
item still uses it (public links serve only files the item's own text
uses either way); reopening a to-do unassigns those who can't see it
any more; a team form saved after a conversion putting the client back
in is accepted.

**No bug:** filing a forwarded mail into an archived project is refused
since `62c8966c` (the "Open now" line was out of date); `delete_unlinked()`
doesn't touch the live editor's uploads (linked at once); `page_size` is
clamped to 1–200 on every endpoint (`paginated()`); `_merge_subscribers`
copies overrides only to people who see the target (round 13's risk line
was wrong).

Built (2026-12-02, `fix20-notify`, `fix20-people`, `fix20-files`): all
five findings and the decisions above, each in its part's spec. Also
decided while building: a retry is given up only when every comment
its mail is about was deleted or edited since (as "everything read"); a
merged mail with another change still goes. A comment's files stay
while a doc's unsaved typing uses them (kept, not saved first); a doc
drops files no text uses (its versions, typing, comments) when a new
version starts, only those older than the version window; a file held
by a version stays with it. `lock_access()` takes the projects of the
person's open to-dos too. Reopening by the import unassigns too.

**Left:** a mail only about reactions to a comment deleted since is
still retried (the reactions' notifications go with the comment);
files edited out before this change stay until their item's next edit.

### Round 14 (2026-12-03): the fixes since round 13

Four areas, an agent each, read-only, each in its own worktree and
database (`verify14-<area>` at `bc2f35c7`), pointed at the fixes since
round 13 (`2b5403b1..bc2f35c7`): comments, mentions, notifications and
check-ins; people, organizations and access locks; to-dos, lists and the
import; docs, files, public links, visibility and the API and CLI.
Nothing internal reached clients, externals or public links. Every bug
was shown with a throwaway test, run again in this session.

**To fix**

1. Notifications: the outbox finds a mail's notifications by
   `sent_at=row.created_at` (`outbox/sending.py:166`), and `_prepare()`
   queues all of a run's mails with the run's `now`
   (`activity/mails.py:796`): two mails to one person in one run share
   their notifications. A mail about a comment deleted since is still
   retried when the other mail's comment wasn't (`_comments_changed()`,
   also "read"); away, `_hold()` of the first mail takes the second's
   notifications, the second is sent anyway and its comment mailed again
   after coming back.
2. To-dos: moving a list to another project unassigns clients who aren't
   members there (`items/operations.py:3505`) with `unassigned` events
   that aren't marked: their to-dos' stale clock restarts, though a move
   isn't activity (`stale-todos.md`).
3. Files: `update_list()` takes the old description from the request's
   item, not read again under the lock (`items/operations.py:2809`): a
   file saved into the description meanwhile and edited out stays
   linked; the same stale read overwrites the other's description
   without a `base`.
4. People: an account deleted meanwhile (its invitation withdrawn) is a
   500 when renaming on the page (`organizations/people.py:450` catches
   only `PermissionError`) and when deactivating or activating through
   the API (`refresh_from_db()`, `organizations/api.py:477`, `:528`);
   the deactivate page says "has been deactivated", the API's reset of
   the sign-in raises `DoesNotExist` (read from the code).

**Questions**

1. Notifications: a failed mail's comment edited without touching its
   mention (a typo) drops the retry: the mention is never mailed. Build
   the mail again (the notifications put back, like `_hold()`) instead
   of giving it up?
2. Notifications: a mention removed while its mail waits for a retry
   stays (`forget_mentions()` takes it as mailed), then the retry is
   given up: does a given-up mail count as unmailed?
3. Notifications: a digest whose notifications are all about comments
   changed since is given up whole, "needs you" and "waiting on others"
   included. Intended for retries?
4. Import: a list merged into its own "(internal)" twin, then trashed in
   Basecamp, trashes the twin with everything in it (`_merged_twins()`,
   `importer.py:2081`): "Basecamp's changes of the list itself don't
   change the target" or "a list merged into a twin is trashed with the
   twin's original"?
5. Import: a list moved to another project and merged there, then
   trashed in Basecamp, trashes its twin left in the first project;
   moved without a merge, the twin stays (`twins()` filters by project,
   `_merged_twins()` doesn't). Wanted?
6. To-dos: hiding a list (`unassign_hidden()`) and removing a client
   from a project (`unassign_dropped()`) unassign with events that count
   as activity for stale to-dos. Activity, or not, as merges and (bug 2)
   moves?
7. Import: a merge's target trashed in Basecamp and purged after 30
   days takes the source's mapping with it: the source, still active in
   Basecamp, is never imported again. Wanted?
8. Files: a file edited out goes at once, so a form open meanwhile saves
   a dead reference (saving again after "changed meanwhile", a comment
   quoting the file). Accept (like uploads unlinked for a day), or drop
   edited-out files later?
9. People: the own organization's domains match exactly; staff can
   invite `someone@team.<own domain>` as staff (external). Do subdomains
   count as own?

**Decided** (2026-12-03, the user):

- Notifications: a retry whose comments were edited since isn't given
  up but built again: its notifications are put back (as `_hold()`
  does) for the next `send_mails` with the current text; deleted
  comments' notifications go. A digest likewise, with its "needs you"
  and "waiting on others"; nothing left, no mail (1, 3). A mail given
  up or built again counts as never mailed: notifications about
  mentions removed since go (2).
- Import: Basecamp's trashing of a list merged away doesn't change the
  target, also when the target is its own twin (4); a merged list's
  twin left in another project stays, as without the merge (5); a
  merge's target purged takes the source's mapping with it, the source
  never imported again (7, accepted).
- Stale to-dos: unassignments a list's or project's change makes
  (hiding a list, removing a client from a project, moving a list) are
  no activity, as a merge's (6, bug 2).
- Files: an edited-out file goes in `fairy_tasks` once no text of its
  item has used it for a day, not at once; a text saved meanwhile keeps
  it (8). Public links still serve only what the item's own text uses.
- People: the own organization's domains match exactly; subdomains are
  other organizations (9).
- To-dos: a stale to-do without a subscriber who is staff warns, in
  this order, the list's watchers who are staff; else the list's
  creator (active staff who sees it); else the project's staff members
  (asked after question 6; first decided as the mover following the
  to-dos a move leaves without assignee, revised the same day: it
  covers every way to such a to-do and subscribes nobody). Those warned
  are told when it's marked obsolete too, like its subscribers, without
  being subscribed.

Built (2026-12-03, `fix21-notify`, `fix21-todos`, `fix21-files`,
`fix21-people`, `fix21-stale-fallback`, `fix21-stale-told`): all four
findings and the decisions above, each in its part's spec. Also decided
while building: a notification links to its mail (`Notification.mail`;
the migration links older mails by time, two of one run left as they
are); a mail with a deleted comment is built again even without an
edit; lists' forms carry `base`; docs mark files unused at a new version
instead of deleting them; the nightly deletion skips an item whose
project is locked; unassignments by people's access changes aren't
stale activity either; the fallback's project staff are the project's
members; a warned person who unsubscribed since isn't told of the
marking, one whose warning mail was dropped is.

**Risks** (not shown): the live editor's typing gives up after 0.2 s
(`locks.BRIEFLY`) and keeps it in memory, so a comment's file pasted
into a doc may be dropped by the comment's edit or delete anyway;
`share_seen()`, `_share_attachments()` and `_copy_attachments()` read
source rows unlocked while `drop_keys()` deletes them, so a paste racing
an edit-out may point at a deleted file; `copy_doc` copies without the
unsaved typing; edits during a `send_mails` run count as after its mails
(`created_at` is the run's start); "added you" mails are
`Kind.NOTIFICATION` with a whole-minute `created_at`; a list merge while
the import runs its project (`_settle()`, `_note()` write back `done`
from the cache, dropping `merged_from`); `_twin()` deletes the old
mapping outside the new twin's transaction; `withdraw_invitation()`
calls `lock_access()` twice (admins' rows after the invitee's);
the importer creates people in an existing organization without
`lock_joined()`; `update_organization()` checks domains on the
request's organization; `_invitee()` reads the person again without the
lock; `_name_given()` calls `set_name()` without `actor=`.

### The risks checked (2026-12-03)

Round 14's risks, settled by four agents (notifications; files and docs;
the import; people and locks), read-only in worktrees at `cec7f993`.
Every bug was shown by a throwaway test, run again in this session (the
importer's attachment race read from the code and the agent's test).

**To fix**

1. Import, a leak: with the "(internal)" twin merged into a visible
   list, a new internal to-do listed after an unchanged internal one goes
   into the visible list: `_twin()` takes the merge's replacement only
   with `make` (`importer.py:2668`), `_internal_list()` caches the
   visible list for the run (`:2618-2637`).
2. Import: a list merged while a run works on its project: the run's
   cached mappings put changed and new to-dos into the trashed source
   (lost after 30 days, a restart doesn't recover them); `_note()` and
   `_settle()` write back the cached `done`, dropping `merged_from`.
   Organizations likewise: merged during a run, the next new person of
   the company makes the source again (`REMADE`, `_mapping()`).
3. Import: `_twin()` deletes the old mapping outside the new twin's
   transaction (`importer.py:2681`): a run stopped in between loses
   `merged_from` and `made_again`.
4. Import: `_own_attachment()` reads the mapped row unlocked while
   `delete_unused()` may delete it: a new row pointing at a deleted file.
   The importer creates people without `lock_joined()`: an organization
   converted meanwhile gets a staff member.
5. Notifications: a mail only about reactions to a comment deleted
   since is retried with the deleted text (the reactions' notifications
   go, `_mailed()` finds none, nothing is checked).
6. Notifications: a held "added you" mail's first attempt skips the
   checks (no mails, deactivated, bounced): `retrying` is false
   (`outbox/sending.py:340`).
7. Files: files edited out before 2026-12-03 are never marked (only
   docs, at their next version); a doc never versioned again keeps files
   edited out within its last version window forever.
8. People: `withdraw_invitation()` locks the invitee's row, later the
   admins' (`lock_access(admins=True)`): a deadlock with a concurrent
   deactivation of an invitee in no project (a 500).
9. People: `update_organization()` and `set_signin()` check on the
   request's organization: single sign-on set meanwhile, staff clear its
   domains.
10. People: `_invitee()` reads the person again without the lock: one
    who started waiting meanwhile is activated out of lock order.
11. People: the Django admin's save of a person deleted meanwhile is an
    `IndexError` (`accounts/admin.py:154`); `add_member()` says
    "deactivated" for an account deleted meanwhile.

**Decided** (2026-12-03, the user):

- Import: each recording reads its mappings again under the project's
  lock, so a merge of a list or organization made during a run is
  followed as if made before it (2).
- Deadlocks stay a 500: they're lock-order bugs, Sentry shows them (8).
- Reactions aren't mailed or pushed any more: no mail per change, no
  digest lines, no pushes; the lantern only (5 goes with it).
- A held mail ("added you") is checked when it goes, like a retry (no
  mails, deactivated, bounced), and not sent when the person isn't in
  the project any more (6); one naming several projects is built again
  naming only those the person is still in.
- Files: a doc's unused files go after a day too (an editor offline or
  left open longer is accepted); the nightly job also marks the unused
  files of docs whose last version is older than the version window;
  a data migration marks every attachment no text of its item uses
  (7).
- A mention removed at the moment the outbox gives up or puts back its
  mail is accepted.

Built (2026-12-03, `fix22-import`, `fix22-notify`, `fix22-added`,
`fix22-files`, `fix22-people`): all eleven findings and the decisions
above, each in its part's spec. Also decided while building: every
outbox attempt but the first after the commit is checked; a migration
puts reactions' unsent notifications into the lantern only and builds
pending item mails and digests again (a row with a mention removed
meanwhile is retried as it is, accepted); a held "added you" mail keeps
its actor and message (`OutgoingMail.added`) so it can be built again;
docs' files are checked once per version (`DocVersion.files_checked`);
inviting somebody who started waiting meanwhile says "Somebody else is
changing this right now"; the Django admin refuses with a message.

**Left:** the import stops (the next run is right) when a group moves in
Basecamp at the moment its twin is merged into a visible list; a file
row gone inside a nested write is linked as not downloaded. Decided
(2026-12-03, the user): a twin merged into an imported visible list
that has internal to-dos of its own uses that list's own "(internal)"
twin, one list, not two of the same name (built 2026-12-03, `fix22-one-twin`).

**No bug or moot:** "added you" mails taken for notification mails
(`Notification.mail`); typing kept in memory (stored within a second,
seen by `delete_unused()`); pastes between projects racing the deletion
(`FOR KEY SHARE` against `SKIP LOCKED`, no deadlock); copying a doc in a
template (`save_typing()` first); marking a project the own one while
admins exist (refused). Edits during a `send_mails` run cost one needless
rebuild at most.

**Small risks left:** `_put_back()`'s delete and update racing a new
notification (an `IntegrityError`, the next minute heals it).

### Round 15 (2026-12-04): the fixes since round 14

Four areas, an agent each, read-only, each in its own worktree and
database (`biwak-verify-<area>` at `2991d848`, deployed), pointed at the
fixes since round 14 (`bc2f35c7..2991d848`): notifications and mails;
to-dos, lists and the import; files, docs and public links; people,
organizations and locks. Every bug was shown with a throwaway test, run
again in this session (people's 3 read from the code).

**To fix**

1. Import, a leak: an internal list merged into a visible list while a
   run works on it: its new internal to-dos go into the visible list
   (`_todolist()`/`_card_table()` pass the source's visibility down as
   `parent_visible`, `importer.py:3437`, `:3509`; `_todo_once()`
   decides `twinned` with it, `:3795`; `_follow_lists()` swaps the list
   without deciding again). Changed internal to-dos likewise
   (`_move_todo()`, `:4055`). Merged before the run, they go into its
   "(internal)" twin. The reverse merge (visible into internal) puts
   them into the source's twin, no leak.
2. Import: a grouped list's (or card table's) "(internal)" twin merged
   into another list during a run stops it with "The group belongs to
   another list." (`create_todo`); into a visible list every later run
   stops the same way: `_internal_group()` runs on the cached trashed
   twin before `_follow_lists()` (`importer.py:2879`), makes a group
   there and remembers it outside the to-do's transaction (`:3110-3131`).
3. Notifications: migration `activity/0034` gave up every waiting item
   mail and digest and put back their notifications; rows `0032` left
   unlinked (two mails to one person in one run) have none to put back:
   given up, their notifications marked sent, never mailed. Deployed
   (both migrations are in `2991d848`).
4. Notifications: a held "added you" mail isn't held while its person is
   away or in quiet hours again (`_hold()` holds only rows with
   notifications, `outbox/sending.py:359`): sent on Monday at 8 to
   somebody away until Wednesday; its retries after a failure go at
   night. A narrowed one waits (`tell_added()`).
5. Notifications (older than round 14): a retry after the person's
   address changed skips every check (`_mailed()` and
   `_undeliverable()` look the person up by the row's address,
   `sending.py:152`, `:196`): sent to the old address though they
   unsubscribed, read it or were deactivated.
6. Files: a doc whose versions were all checked keeps a live-editor
   upload never typed into it, or typed and undone, for good:
   `mark_unused_docs()` takes only docs with unchecked versions
   (`files/operations.py:286`), the unchanged content starts no version.
7. People, a leak: the Django admin's save of a person decides on and
   writes back the form as read before its locks
   (`accounts/admin.py:175-200`): a person converted to a client
   meanwhile (their organization made a client one) is made staff again
   by a rename; one deactivated meanwhile is active again.
8. People: "New organization" is a 500 when a person moving along
   changed meanwhile (`organizations/views.py:271` doesn't catch
   `create_organization()`'s `ValidationError`; the edit page and the API
   do); a name taken meanwhile likewise (read).
9. People: the Django admin's organization form checks the kind before
   any lock and saves the whole form unlocked
   (`organizations/admin.py:36`, `:129`): a client joining meanwhile
   stays in an organization made external; a conversion or single
   sign-on set meanwhile is undone by a save of the name (read from the
   code).
10. People: the Django admin adds an account whose address differs from
    another only in case (`User.email` unique, case-sensitive); every
    lookup is `iexact` with `.first()` (inviting, sign-in, the outbox).
11. A debug `print("PROV", …)` in `organizations/test_sso_decisions.py:177`.

**Questions**

1. Stale to-dos: `unassigned` events written before 2026-12-03 by hiding
   or moving a list or removing a member aren't marked `incidental`:
   mark them in a data migration, or accept?
2. Stale to-dos: the obsolete marking's event lists the staff warned
   (`data["warned"]`), shown in the API to clients who see the to-do.
   Leave it out for clients?
3. Notifications: should a held "added you" mail wait for time away and
   quiet hours like a notification mail's retry (4)?
4. Mails: check-in questions don't get "Open this …" at the top and the
   button (a546f0de changed notification mails only). Intended?
5. People: the Django admin's save of a person changed meanwhile:
   refused ("changed meanwhile") or only the changed fields written (7)?
6. People: addresses unique ignoring case in the database (production's
   case twins to merge first)?
7. Files: a download URL copied elsewhere dies a day after its file is
   edited out; `files.md` lists "links people copy to share" among the
   addresses that stay valid. Keep, or say editing out ends them?

**Risks** (not shown): `forget_after_mail()` rewrites `event.data`
without the project's lock, racing an edit's `forget_mentions()`; a doc
shares a pasted file when any co-typist of the save can see it, not only
the one who pasted (`files/operations.py:384-430`); a team's member
deleted meanwhile is a 500 at the commit (`teams/operations.py`
`_people()`); inviting somebody deleted meanwhile without a name is a
410 for the whole form; a deleted organization merged during an admin
save is made again; the importer reads people once per run and may make
a case twin of somebody invited meanwhile.

**Decided** (2026-12-04, the user):

- Stale to-dos: `unassigned` events before 2026-12-03 stay unmarked
  (accepted, 1); the obsolete marking's `warned` is left out of the API
  for clients, like "Tell them now"'s note (2).
- A held "added you" mail waits for time away and quiet hours like a
  notification mail's retry (3).
- Check-in question mails link to their question at the top and with a
  button, like other mails about one item (4).
- The Django admin's save of a person changed meanwhile is refused
  ("changed meanwhile, nothing saved"), as the other forms do (5).
- Addresses are unique ignoring case, in the database; production's
  case twins checked (and merged) first (6).
- An attachment's copied download URL ends a day after the file is
  edited out of every text of its item; `files.md` says so (7).

**Data** (a copy pulled 2026-12-04, after the deploy): no outbox row was
ever given up or failed in production, so `activity/0034` gave up
nothing (bug 3 left no damage, fixed in the migration for other
databases); no two accounts' addresses differ only in case (6).

Built (2026-12-04, `fix23-import`, `fix23-notify`, `fix23-files`,
`fix23-people`): all eleven findings and the decisions above, each in
its part's spec. Also decided while building: a mail's row names its
person (`OutgoingMail.person`); a retry goes to their address now and
is dropped when they were deleted; 0034 leaves a row alone only when
0032 left it unlinked; a held "added you" mail waiting for its person is
given up and built again for their next working time; the importer
reads the list a to-do was read in again under its lock and, merged
into the other visibility, imports the to-do again; groups' twins are
made under the to-do's lock, a stray one in another list replaced; a
file joining a doc unchecks its newest version; the Django admin's
organization form saves through `update_organization()` (`unchanged=`),
its domains and name checked as on the pages.

**Left:** a doc never versioned keeps an upload never typed into it
(the nightly job takes docs by their versions); the check-in summary
mail keeps its plain link (only question mails got "Open this …");
edits between opening a Django admin page and saving it aren't detected
(as before); `_still_inside()`'s second copy of a list may stop following
a merge (read from the code).

### The risks checked (2026-12-04)

Round 15's risks and what it built, settled by four agents
(notifications; files and docs; the import; people and the Django
admin), read-only in worktrees at `70a7d19f`. Every bug was shown by a
throwaway test, run again in this session (the two needing threads, 3
and 6, from the agents' tests and the code).

**To fix**

1. Files, a leak: `share_seen()` checks every foreign reference in the
   whole stored text against whoever saves now, not only those new in
   the save, by the one who typed them (`files/attachments.py:213-262`;
   docs pass every author and typist, `files/operations.py:398`): a
   client's raw reference to an internal item's file in a visible
   to-do's notes (or a doc) gets the item its own row, downloadable by
   the client, as soon as staff save that text for any reason.
   `files.md` says both "for references the one saving can see" and
   "whoever pastes it shares it".
2. Mails: invitations, "Reset sign-in" and security mails carry no
   `person`: a retry after the address was corrected and the person
   deactivated goes to the old address (round 15's bug 5 for these
   kinds; `projects/operations.py:826`, `organizations/activation.py:506`,
   `accounts/security_mails.py:72`).
3. Notifications: `forget_after_mail()` (from the outbox, without the
   project's lock) reads events unlocked and writes their whole `data`
   back (`activity/notify.py:464-526`); an edit removing a mention at the
   same moment is undone (the person back in `mentioned`), or the
   outbox's forgetting is. `bring_back()` and `_follow_text()` race the
   same way.
4. Import: `_still_inside()` follows a merge on a second copy of the
   list (`importer.py:2795-2802`), `_read_through()` moves the mapping
   keys away from the run's own copy, which never follows again: a list
   made visible in Basecamp and merged during the run puts its later
   new and changed to-dos into the trashed source, for good.
5. Import: a group's twin made in a to-do's transaction stays in the
   run's mapping cache (`_remember()`, `:3209`) when the transaction is
   begun again (`_FileGoneMeanwhile`): the retry stops the run with
   `NotUpdated` (`:829`).
6. Teams: `_people()` checks members unlocked; one deleted meanwhile
   (invitation withdrawn) fails at the commit: a 500 on the team form
   and the API (`teams/operations.py:53-89`).
7. People: inviting somebody deactivated meanwhile activates them again
   (`_name_given()` reads them again, `invite_people()` takes them for
   somebody waiting, `projects/operations.py:331`, `:506`).
8. Django admin: turning single sign-on off and clearing the domains in
   one save is refused (`update_organization(domains=[])` before
   `set_signin()`, `organizations/admin.py:135`, `:148`), a regression of
   round 15.
9. Django admin: the person's save writes back the fields the form
   doesn't show as read before the locks (`last_login`, `invited_at`,
   `left_at`, preferences; `accounts/admin.py:204`): a first sign-in
   meanwhile is undone, the person "invited" again.

**No bug or accepted:** a doc without a version is a draft, deleted
with its uploads after a day; every way a file joins a doc unchecks it;
an organization merged during the admin's save isn't made again (the
message names the form's new name); inviting somebody deleted meanwhile
without a name isn't reachable (a name is required everywhere);
somebody invited during an import run in other case stops the run at
the index (raw traceback), the next run is right (`people.md`).

**Small risks left:** `_readdress()` keeps Resend's idempotency key, so
a retry after an attempt that reached Resend is refused for a day, then
given up; the `_todo()` retry after a twin's `_upsert()` in the
"made again" case may hit the mapping's unique constraint; the importer
matches addresses with Python's `.upper()` ("ß" → "SS"), the index uses
PostgreSQL's `lower()`.

**Decided** (2026-12-04, the user): only references new in a save are
shared, and only when the person who typed them can see the file (docs:
per author, as `live.merge()` credits mentions), "whoever pastes it
shares it" (1); invitations, "Reset sign-in" and security mails carry
their person like notification mails, checked on a retry and sent to
the address the person has now (2); an import run stopped by somebody
added meanwhile with the same address says so plainly ("run it again")
instead of a traceback. The Django admin changes only people,
organizations and message categories, as before (the user: nothing
else).

Built (2026-12-04, `fix24-import`, `fix24-notify`, `fix24-files`,
`fix24-people`): all nine findings and the decisions above, each in its
part's spec. Also decided while building: `attachments.link()` takes
the text `before` the save, `live.merge()` credits pasted files per
author; a raw reference nobody who could see its file typed stays
"attachment" (pasting it again isn't new), and restoring a doc version
shares nothing (decided 2026-12-04 by the user: first built as the restorer's typing); refused replies' answers
carry their person too; a readdressed retry gets its own Resend key
(rows waiting at the deploy too: one that reached Resend just before may
go twice); the outbox's retries take their notifications' projects'
locks without waiting (`busy`, tried again next run); the importer's
caches are read again after a rolled-back transaction (people's aren't:
never written inside one); inviting reads every existing person again
under their row's lock; the team form names a member deleted meanwhile.

**Small risks left:** `give_up_to()` (an invitation withdrawn) forgets
mentions under the withdrawal's locks, not the item's project's.

### Round 16 (2026-12-04): since round 14's fixes, without the import

Four areas, an agent each, read-only in worktrees at `c546dab8`:
notifications and the outbox; files, docs and sharing; people, the
Django admin and teams; visibility through every entry point. The
Basecamp import was left out (the user). Every bug was shown with a
throwaway test, run again in this session.

**To fix**

1. Forwarding, a leak: filing a forwarded mail credits the attachment
   references its sender wrote to the filer (`create_todo()` →
   `link(before="")`, `items/operations.py:583`; `defused()` escapes
   only mentions, `forwarding/operations.py:270`, `:323`): a client
   mailing `attachment:KEY` of an internal file gets it shared into the
   visible to-do. Messages likewise, once shown.
2. Docs, a leak (narrow): within one merge the first person to type a
   key is credited (`pasted.setdefault()`, `collab/live.py:270`), even
   when the reference that stays was typed by somebody who can't see
   the file. Mentions likewise (`:268`).
3. Notifications: a digest (or held mails per change) built again after
   a failed attempt is put back with `held_at=None` during working time
   (`outbox/sending.py:355`, `:321-335`): a quiet-hours person's digest
   waits a day, held mails go separately.
4. Outbox: a retry holds its notifications' projects' locks while the
   mailer answers (up to 10 s; `outbox/sending.py:118-130`, `:530`):
   requests there wait, may get "Somebody else is changing this right
   now". New with `45b7e1cd`.
5. People: inviting a new person into an organization and an existing
   person in one round deadlocks with a merge, conversion or own mark of
   that organization (`lock_joined()` `FOR KEY SHARE` before the
   person's row, `projects/operations.py:423`, `:325`; `lock_access()`
   people first): a 500.
6. People: inviting into an organization merged or deleted meanwhile is
   a 500 on the invite page and "New project" (`gone_meanwhile()` is a
   `ValidationError`, `projects/operations.py:507-524`,
   `projects/invitations.py:198`, `projects/views.py:375`).
7. People: the same new address invited twice at once (any case) is a
   500 (`IntegrityError` on `accounts_user_email_ci`,
   `projects/operations.py:430`).
8. Django admin: "is admin" ticked while the own mark moved meanwhile
   saves an external admin (`User.clean()` before the locks,
   `accounts/admin.py:189-193`).
9. Django admin: adding an organization skips the pages' checks of name
   and domains (`organizations/admin.py:168-176`): the own domain (or a
   free-mail one) in a client organization, which defeats "own staff
   can't invite staff at the own domains" (`for_email()` takes the
   first by name).
10. Projects: the nightly `recompute_activity()` dates clients' projects
    by staff-only events (public links, "Keep open"):
    `RECOMPUTE_ACTIVITY_SQL` doesn't check `e.is_client_visible`
    (`projects/operations.py:1388-1394`); `record()` does.

**Questions**

1. Files: a client's raw reference that staff cut and paste (or undo)
   across a save is new in that save, credited to staff and shared
   (shown). Keep "taking out and pasting in a later save shares", or
   never share a key once stored raw in the item's texts?
2. Files: `attachment:KEY` inside code spans and blocks is shared and
   rewritten (shown), while rendering takes only links and images. Not
   a reference in code?
3. Notifications: digests, batch and stale mails are retried as they
   are (decided 2026-11-29), so a client's retried digest names a to-do
   moved into an internal list meanwhile (shown). Check per
   notification now that they're linked (`Notification.mail`) and build
   them again?
4. Notifications: only edited or deleted comments make a retry be built
   again; an answer or message edited meanwhile is mailed with the old
   text. Extend?
5. Notifications: check-in, stale and summary retries don't wait for
   quiet hours or time away. Should they?
6. People: two invitations of the same new address at once (7): the
   second adds the person who now exists, or refuses its row?
7. Visibility: a to-do completed while internal by somebody not a member
   (all-access staff) shows their name to clients once the list is shown
   (`completed_by`); `access.md` names people "who act in a visible
   place". Intended?

**Risks** (not shown): "added you" mails are never given up (a new row
each time a retry is held, while Resend is down rebuilt every evening,
admins never told); a question mail's retry doesn't check that the
person is still asked or the question running; a restore's second merge
credits nobody, so typing appended meanwhile stays raw (no leak);
`create_organization()` and `create_team()` check names (and domains)
unlocked: an `IntegrityError` or a domain in two organizations;
`delete_organization()` of one merged meanwhile succeeds silently; the
Django admin can't answer a conversion's question.

**Decided** (2026-12-04, the user):

- Files: taking a link out and pasting it back in a later save shares
  it when the paster can see the file, as before (1, kept);
  `attachment:KEY` inside code spans and blocks isn't a reference:
  neither shared nor rewritten (2).
- Notifications: a retry of a digest, batch or stale mail checks its
  notifications against who sees them now and is built again without
  those the person can't see, like comment mails (3); a retry whose
  answers or messages were edited or deleted since is built again with
  the current text, like comments (4); check-in, stale and summary
  mails' retries wait for working time and return like notification
  mails' (5).
- People: the second of two invitations of the same new address at once
  adds the person the first made (6).
- Visibility: the completer's name of a to-do completed while internal
  is shown once it's visible, like comments' authors (7, accepted).

### The risks checked (2026-12-04, round 16)

Round 16's risks, settled by one agent, read-only at `d138e085`; every
bug shown by a throwaway test, run again in this session.

**To fix**

1. Outbox: a retry held for quiet hours or time away is built again as
   a new row (`_hold_added()`, `_hold()` putting notifications back),
   whose `created_at` restarts the 24 hours: while the mailer is down a
   mail is never given up and the admins never told
   (`outbox/sending.py:418-459`, `:505`).
2. Check-ins: a question mail's retry goes to somebody removed from
   "People asked" or whose question was paused meanwhile
   (`_undeliverable()` checks only that they see the question).
3. Organizations and teams: names and domains are checked unlocked
   (`organizations/operations.py:345-391`, `:636`, `:741-757`;
   `teams/operations.py:82-96`): two creates (or renames) with one name
   at once are a 500 (`IntegrityError`), with one domain both
   organizations get it (then every save of either is refused).
4. Organizations: deleting one merged meanwhile "succeeds" ("… has been
   deleted.", the API a 200), deleting nothing
   (`delete_organization()`, `:925-940`, ignores its lock's answer).

**Decided** (2026-12-04, the user): a question mail's retry is dropped
once the person isn't due for it any more, as `due()` decides (2); a
held mail built again with a new Resend key may go twice when an
attempt that timed out had reached Resend (accepted).

**No bug:** the Django admin can't answer a conversion's question, but
its form refuses that conversion before saving, and the pages, the API
and the CLI convert; a restore's second merge can't hold anybody's
typing (the doc's row is locked `FOR UPDATE`, typing needs
`FOR KEY SHARE`).

Built (2026-12-04, `fix26-files`, `fix26-notify`, `fix26-people`,
`fix27-orgs`): round 16's ten findings, its decisions and the four
risks above, each in its part's spec. Also decided while building: a
key several people typed copies of in one save is shared only when
every one of them sees the file; file names' backticks are escaped in
links; `biwak/files/references.py` finds references outside code for
every caller; filed forwarded mails' texts count as typed by nobody;
`deliver()` decides under the locks, then sends in a second step under
the row's lock; `OutgoingMail.source` names what a summary, question or
stale mail was built from; `trying_since` carries the first attempt's
time onto every mail built again (replaced by `tried_for`, below); stale mails are rebuilt by their own
rule (kept, commented, done since); summaries wait and are rebuilt
through `HeldSummary`; invitations lock existing people before any
organization, a double invitation adds the person; the Django admin's
added organizations are checked as on the pages; organizations' and
teams' names and domains take advisory locks on their values
(`locks.lock_values()`); `recompute_activity()` counts only events
clients see; migration `projects/0002` keeps its own copy of the old
statement.

**Left:** a held mail released more than a day after its first failed
attempt was given up at release, without another attempt: decided
2026-12-04 by the user ("Holding a mail is great, but expiring a mail
which didn't go out when the contents still would be interesting to the
recipient is worse") and built (`fix28-trying`): the 24 hours count only
the time a mail is tried, `tried_for` carrying the time tried before a
hold or rebuild instead of the first attempt's time, so a released mail
gets its attempts again and a mailer down for days still ends in giving
up after 24 hours of trying (`specs/mail-sending.md`). Still left: the
importer creates organizations without the name locks; two new
people of one organization in one invitation, one of them invited twice
at once, lock out of order (three transactions at once).

### Round 17 (2026-12-04): round 16's fixes, without the import

Four areas, an agent each, read-only in worktrees at `c4ca2e3c`: the
outbox's delivery; what rebuilt mails say; file references; people,
organizations and locks. Every bug shown with a throwaway test, run
again in this session. The two-step `deliver()` held: no double send
found.

**To fix**

1. Files: `references.py` finds code spans with its own scanner, the
   renderer with markdown-it's inline rules and linkify: a backtick in a
   link's title or destination, an autolink or a linkified URL pairs
   differently, so a file still shown counts as unused and is deleted
   (also: uploads never linked, copies without the file, public links'
   404, mails' raw keys).
2. Files, a leak: a reference inside code is nobody's; an edit that
   doesn't touch it (staff closing a client's fence, deleting a
   backtick) makes it a reference again, new in that save, credited to
   the editor and shared (`new_references()`, `live.merge()`).
3. Files: forwarded mails' (and replies') attached files go below the
   text; an unclosed fence or an indented line in the text puts them in
   code: never linked, deleted the next day.
4. Mails, a leak: a digest retry's "Needs you today" and "Waiting on
   others" aren't checked (`activity/mails.py:1073`): a client's retried
   digest names a to-do moved into an internal list; a person removed
   from the project gets its title.
5. Stale mails go to somebody made a client (first send and retry;
   `stale._deliverable()`, `still_warned()`), with "Keep open" links a
   client can use.
6. "I'm back" (and working times changed) doesn't release held question,
   stale and "added you" mails (`held_until` fixed when held): a daily
   question is then dropped as not due, never mailed.
7. A summary's retry goes after unsubscribing or choosing no mails,
   unless an answer changed (then `send_held_summaries()` drops it).
8. Outbox: `retry()` tells the admins only after its loop: a run killed
   (the CronJob's 300 s deadline while Resend times out) or an exception
   in one row loses the notice of rows already given up, and one row
   that raises blocks those behind it.
9. Outbox: a held question, stale or "added you" mail for somebody away
   more than a year (`next_release()` looks 370 days ahead) is given up
   and never sent again; notifications are kept.
10. People: the invite page is a 500 when a new organization it names
    was created meanwhile (`create_organization()`'s `ValidationError`).
11. People: two invitations of the same two new addresses in opposite
    order deadlock (the email index), a 500.
12. Locks: `lock_values()` waits without the request's lock timeout
    (`locks.py:582`): a request waits as long as the holder runs.
13. Teams: renaming one deleted meanwhile is a 500 (`NotUpdated`).
14. Django admin: adding a person whose address an invitation creates at
    the same moment is a 500 (`IntegrityError`).

**Risks** (not shown): `_put_back()` drops `tried_for` of a merged
notification; a 429 doesn't count as trying, so a lasting quota block
never gives up (`_check()` and `tried()` disagree); a run judges expiry
and quiet hours by its start; `tried_for` survives a skipped
notification brought back; a stale mail with the same to-dos goes with
old titles; an existing person's role isn't named to the second of two
double invitations; `lock_values()` isn't in `CHECK_LOCK_ORDER`.

**Decided** (2026-12-04, the user):

- Files: code stays no reference everywhere; the finder finds code as
  the renderer does (its own parse, linkify included), a reference
  leaving code by somebody's edit is credited to nobody (not shared),
  and files the system attaches (forwarded mails, replies by mail) are
  linked whatever the text around them does (1-3).
- Mails: every digest retry is built again, with current sections and
  notifications (4); a summary's or stale mail's retry is dropped when
  the person doesn't want it any more (unsubscribed, mode changed, no
  longer staff for stale mails; 5, 7); held question, stale and "added
  you" mails follow "I'm back" and changed working times like
  notifications (6); time getting only 429s counts toward the 24 hours
  of trying.
- People: an invitation locks its new addresses (advisory locks,
  lowercased, sorted) before anything else (11); a new organization
  named on the invite page and created meanwhile is the row's error
  (10).

Built (2026-12-04, `fix29-files`, `fix29-notify`, `fix29-people`): round
17's fourteen findings, its decisions and the risks about `tried_for`
and double invitations, each in its part's spec. Also decided while
building: the renderer and `references.py` share one parser
(`markdown_parser()`), code spans placed back in the source, where one
can't be placed it counts as no code (keeps files); a key in the text
before, in code or not, isn't new (a fresh copy outside code next to
one in code isn't shared); system-added files are linked by their rows
(`attachments.attach()`) and a mail's open fence is closed; a rebuilt
digest's backoff continues from its `tried_for`; `next_release()` never
returns None (holds however far away); `follow_release()` moves held
rows on "I'm back", time away and working times changing;
`OutgoingMail.admins_to_tell`, told at a run's start and end; a row
that raises is logged and left, the others go; the logged-in "Keep
open" button stays for whoever sees the to-do; an invitation locks all
its addresses (`lock_addresses()`), before the organizations' names;
`lock_values()` raises `Busy` after the lock timeout and is checked by
`CHECK_LOCK_ORDER`; a team changed after it was deleted is a 410.

### Round 18 (2026-12-05): round 17's fixes, without the import

Four areas, an agent each, read-only in worktrees at `6a3efcf1`: the
outbox's delivery; what mails and their retries say; file references;
people, organizations, teams and locks. Every bug shown with a
throwaway test, run again in this session. Held: the two-step
`deliver()` (a four-day outage gave a digest up once, the admins told
once), "Keep open" staff's at every entry point, stale mails only to
staff, the shared parser (about 30 written cases and 120,000 random
texts: no key shown but not counted, none in code counted), the value
locks' order and `Busy` as a 503 everywhere.

**To fix**

1. Mails: a digest rebuilt after a failed attempt names items the
   person unsubscribed from meanwhile: `_put_back()` makes its
   notifications unsent after `_skip_waiting()` passed them by
   (`outbox/sending.py:439-466`, `activity/operations.py:470`);
   `_not_wanted()` checks only mails about one item (`:297-318`). The
   hold path (`_hold()`) and batch mails likewise.
2. Outbox: a skipped or read notification told again (`notify._tell`,
   `activity/notify.py:584-613`) keeps its old `tried_for`: its new mail
   is given up after the rest of the old mail's 24 hours (pushes get
   their own, `:629`). Round 17's risk.
3. Check-ins: question and summary mails are made one person at a time
   after the commit, each attempting at once (`checkins/mails.py:51-90`):
   a run killed while Resend times out leaves everybody after that
   person without a row, never mailed (the occurrence asked,
   `summarized_at` and `HeldSummary` already committed).
4. Forwarding: forwarded files' names don't escape backticks
   (`forwarding/models.py:101-104`, unlike `Attachment.markdown` and
   `_markdown_name`): two such names make a code span, the first file
   shown as code, not a link.
5. Files: a file `attach()` linked while in code is never marked unused
   (`mark_unused()` takes `references.keys(previous)`, which skips code;
   `items/operations.py:1021`): edited out of every text it stays for
   good.
6. Teams: deleting a team while its members are saved is a 500 at the
   commit (`delete_team()` doesn't lock the team's row first,
   `teams/operations.py:131-134`).
7. "New project": a new person and an existing person in its rows
   deadlock with a merge of the new person's organization: each row is
   its own `invite()` (`projects/views.py:323-330`), so round 16's order
   (people before organizations) holds only within a row.
8. "New project": a person waiting to be activated, member of another
   project, takes that project's lock after the new project was written
   (`LockOrderError` in tests; in production a possible cycle). Same
   cause as 7.

**Risks** (not shown): batch mails' retries aren't checked for
unsubscribing (as 1); a digest notification read and then put back has
`sent_at=None` with `read_at` set, which `record()`'s merging and
forgetting removed mentions read as unsent; a client's retry names a
list hidden since as a move's target; filing into a list moved meanwhile
leaves files in code in the old project (`attach()` sets no project);
replies' "too large" lines aren't escaped; mails' plain text replaces a
labelled reference whose key is in code; `attachment&#58;KEY` and
`attachment\:KEY` are shown but not counted; `retry()` runs last in
`send_mails` and can be starved by the CronJob's deadline while Resend
times out; `tell_admins_waiting()` mails inside its transaction (a kill
before the commit tells twice); "I'm back" can race a retry holding a
row; the API's team delete reads the team twice (a 500 in between); two
deletes of one team both "succeed" (organizations refuse the second
since round 16); a withdrawal between the invite page's read and
`invite_people()` creates the person without the new organization the
row named; the Django admin stores addresses as typed (non-ASCII
domains and the collation).

**Questions**

1. Mails: digests built again follow a changed language; one-change
   mails, summaries and held question or stale mails go in the old one.
   Follow the language everywhere?
2. Mails: only edited answers and messages make a retry be built
   again; mails also quote to-do notes, docs, descriptions. Every quoted
   text?
3. Check-ins: a per-answer mail's retry still goes after the person
   switched the question to the summary (then twice) or to none. Drop
   it?
4. Stale mails: a warned to-do the staff person unsubscribed from since
   is still named. Leave it out?
5. Outbox: held "added you" mails aren't merged: removed and added again
   overnight gives two identical mails. Merge them?
6. Outbox: every digest retry gets a new key now, so a timed-out attempt
   that reached Resend sends a second digest. Accepted like held mails?
7. Files: a file `attach()` linked in code (5): it goes once its key is
   in no text at all, or also while it's still in code?

**Decided** (2026-12-05, the user):

- Mails: every retry is built in the person's current language (1);
  a retry quoting any text edited since (notes, docs, descriptions too)
  is built again with the current one (2); a per-answer mail's retry is
  dropped once the person switched that question to the summary or to
  none (3); stale mails leave out to-dos the person unsubscribed from
  since the warning, first send and retry (4).
- Outbox: a held "added you" mail for the same person and project
  replaces the earlier one, and is dropped if they're no longer a member
  at release (5); a digest retry built again may go twice when a timed
  out attempt reached Resend (6, accepted like held mails).
- Files: a file `attach()` linked in code is marked unused once its key
  is in no text at all, in code or not; kept while it's still in code
  (7).

Built (2026-12-05, `fix31-files`, `fix31-people`, `fix31-checkins`,
`fix31-mails`): round 18's eight findings and its decisions, each in its
part's spec, and these risks: replies' "too large" lines escape names
(one `markdown_name()`); mails' plain text leaves a reference starting
or ending in code as written; a team's API delete reads it once (a
410), two deletes at once refuse the second; a withdrawal takes the
address's lock (a row created the person without its organization);
batch mails' retries are built again after unsubscribing. Also decided
while building: `Attachment.linked_in_code` marks the files `attach()`
linked in code (rows from before aren't flagged); "New project" calls
`create_project(members=, invite=)`, its locks (`lock_invitation()`)
taken before the project is written, the API and templates likewise,
the same address in two rows refused; check-in mails are queued in the
transaction that asks or summarizes (`checkins.mails.queue()`), the
first attempt not checking visibility again; answers' notifications
not wanted any more are marked sent without a mail, a mention still
goes; `OutgoingMail.language` keeps the language a mail was built in,
a retry in another one is built again; any list edit counts as an
edited text; a mention removed from notes while its mail waits is
forgotten, like comments'. Not a bug: a notification read and then put
back is read and never mailed (tested). Filing into a list moved
meanwhile was refused already (tested).

**Left:** a one-item mail's retry is dropped on unsubscribing even when
it carries a mention (round 9's decision); `record()` doesn't merge into
an event whose mail was given up, while `forget_mentions()` treats it as
never mailed (harmless).

### Round 19 (2026-12-07): round 18's fixes, without the import

Four areas, an agent each, read-only in worktrees at `e0270d4d`: the
outbox and mail retries; check-in and stale mails; file references;
people, new projects, teams and locks. Every bug shown with a throwaway
test, run again in this session. Held: no leak in rebuilt or held mails
(`_deliverable()`, `_unseen_now()`, `still_warned()`), `_relanguage()`,
`replace_added()` with `_narrow()`, `follow_release()` at every entry
point, per-answer mails dropped after a mode switch, check-in rows
committed in the asking transaction, `attach()`'s `linked_in_code`,
`markdown_name()`, mails' plain text, the address locks of invitations
and withdrawals, team deletes.

**To fix**

1. Locks, a deadlock: an admin adding or inviting an existing person
   while another admin deactivates (or withdraws, or saves in the Django
   admin) that person; `lock_access(admins=True)` locks the admins' rows
   `FOR UPDATE` before the person's, the invitation locks the person's
   row first and then the actor's (`FOR KEY SHARE`, a foreign key to the
   actor: `Membership(user=actor)`, `record()`'s event). "New project"
   (`create_project(members=)`, `projects/operations.py:955-968`, since
   round 18) and the invite page, `members/invite/`, `invitations/`
   (`add_member()` → `record()`, `:139`, since round 16). A 500
   (`is_busy()` doesn't cover 40P01).
2. Locks: inviting own staff waiting to be activated while an
   all-access project is created meanwhile: `activate()`'s own
   `lock_access()` (`organizations/activation.py:91`) finds the new
   project and locks it after rows and writes (`LockOrderError` in
   tests; invite page and "New project" rows).
3. Check-ins: a failed summary whose question is trashed before the
   retry is dropped for good, not kept until it's restored: `_check()`
   runs `_undeliverable()` before `_rebuild_from_source()`
   (`outbox/sending.py:1029-1031`); trashing only an answer waits.
4. Stale: a warned to-do whose list is archived at mail time and
   unarchived before the next run is marked obsolete without the
   warning ever mailed: `stale._send()` marks every claimed row sent
   before `still_warned()` filters (`items/stale.py:614-616`).
5. Files, a leak: rows `share_seen()` makes keep the original uploader
   (`files/attachments.py:316`), which the API shows to everybody
   (`files/api.py:89`): a client learns the name, organization and away
   note of another client organization's uploader.
6. Files: "Add from text" never calls `attachments.link()`
   (`items/operations.py:4192`): referenced files of other items aren't
   shared ("attachment" for good), an own upload is never linked and
   deleted the next day.
7. Files and mentions: mention labels don't escape backticks
   (`safe_label()`, `organizations/names.py:109-113`;
   `frontend/mentions.js:287-292`; `frontend/editor/markdown.js:407-410`):
   a short name with a backtick makes the rest of the paragraph code, its
   files never linked and deleted.
8. Outbox: a put-back notification read and then told again (a mention)
   keeps the old mail's `tried_for` (`activity/notify.py:657`; round
   18 reset only skipped ones): given up early.
9. Outbox: ticking a box in a comment doesn't rebuild its retry
   (`tick()` sets no `edited_at`, `_changed_comments()` looks only at it,
   `outbox/sending.py:406`): the retry shows the old box.

**Risks** (not shown): `set_organization()` → `unassign_unseen(actor=)`
and `activate()` on a person in no project, deadlocking like 1; an
address change in the Django admin locks only the new address
(`accounts/admin.py:171`), the withdrawal shape of round 18; the
importer creates people without `lock_addresses()` (outside this round);
a question mail's retry keeps the old question text and schedule, a
summary's retry an old question title (`_edited_texts()` covers
notification mails only); a summary's retry leaves out answers restored
or new since it was built; a held summary built later includes answers
after 07:00; marked unread by hand, then mentioned keeps `tried_for` (as
8); a waiting (not held) "added you" retry isn't replaced; `_skipped()`
judges the tree at put-back time; mails' plain text swaps mention labels
before finding code; template copies copy a doc's saved content, not its
live typing.

**Questions**

1. Files: whom does a shared row name as uploader (5)?
2. Files: does "Add from text" link like the to-do form, references
   credited to the adder, or as typed by nobody (6)?
3. Files: do copies (lists, templates, repeats, messages, docs) carry
   files `attach()` linked in code, or is code no reference there too?
4. Mentions: escape backticks in labels, or strip them like brackets (7)?
5. Stale: a warning whose mail was dropped (4): warn again, or accept?
6. Check-ins: switching from the summary to "a mail each" between the
   answers and 07:00 loses those answers: send them?
7. Check-ins: switching from "a mail each" to the summary after the
   occurrence was summarized drops a late answer's mail: keep it?
8. Stale: people warned by the fallback (list watchers, creator,
   members) who unsubscribed from the to-do before the warning are still
   warned; and a watcher who stops watching the list after the warning
   is still named. Leave them out?
9. Outbox: a digest retry after switching to "each change" goes as a
   mail per item: put back held, so it goes as one mail?
10. Outbox: is ticking a box in a comment an edit for retries (9)?
11. "New project": a picked person deactivated or withdrawn meanwhile
    makes the whole request a 410: a form error instead?
12. API: `POST projects/` `member_ids` accepts any active person, the
    page only the chosen organizations' people and own staff: the same?

**Decided** (2026-12-07, the user, as recommended):

- Files: a shared row names the person who shared it, shown only to
  whoever may know them (like `assigned_by`, 1); "Add from text" links
  like the to-do form, references credited to the adder (2); copies
  keep code as no reference, files `attach()` linked in code aren't
  carried (3); mention labels strip backticks like brackets, on the
  server, in `mentions.js` and in the editor (4).
- Stale: a warning whose mail was dropped is cleared, the to-do warned
  again at the next run (5); people warned by the fallback who
  unsubscribed from the to-do before the warning aren't warned, and a
  watcher who stops watching the list after it isn't named (8).
- Check-ins: answers given before switching from the summary to "a mail
  each" go as their per-answer mails (6); a late answer's mail is kept
  when its occurrence was summarized already (7).
- Outbox: a digest's retry is put back held, so it goes as one mail
  after switching to "each change" (9); ticking a box in a comment is
  an edit for retries (10).
- "New project": a picked person deactivated or withdrawn meanwhile is
  a form error (11); the API's `member_ids` accepts what the page offers
  (12).

Built (2026-12-07, `fix32-people`, `fix32-files`, `fix32-mails`,
`fix32-checkins`): round 19's nine findings and its decisions, each in
its part's spec, and these risks: the Django admin locks an address's
old value too; marked unread by hand, then mentioned starts its own 24
hours; a waiting "added you" retry is replaced like a held one; mails'
plain text finds references before swapping mentions. Also decided
while building: `lock_access(admins=True)` locks the admins' rows
`FOR NO KEY UPDATE` (a row only kept as it is), a second
`lock_access()` for people it covers already doesn't chase projects
created since; the API's `member_ids` ignores the creator's own id;
no migration for shared rows' uploaders (unknown ones are "Someone");
a stale warning is cleared for the whole to-do when it isn't stale at
mail time, a fallback step emptied by unsubscriptions gives way to the
next, a watcher who stopped watching isn't told when it's marked
either (`StaleWarning.watching`); a late answer is one after its
occurrence's `summarized_at`. Changed by the user: to-dos added from
text tell the list's watchers and the mentioned, once each per adding
(`specs/todos-from-text.md`). Also fixed: the stale mails' tests ran
their commit callbacks after the frozen time (failing from 2026-12-07).

**Decided, no change** (2026-12-07, the user): file versions'
`uploaded_by` and to-dos' `completed_by` stay named to clients even when
the version was uploaded (or the to-do completed) while the item was
internal, as decided in round 4: they acted on that item.

### Round 20 (2026-12-08): round 19's fixes and the feed's day-long conversations

Four areas, an agent each, read-only in worktrees at `7a7ce92e`: the
feed; people and locks; notifications and mails; files and mentions.
Every bug shown with a throwaway test, run again in this session. Held:
no leak in the feed's completed conversations (`_older_comments()` and
the exclusion start from the same filtered events), cursors at midnight
and on DST days; admins' rows `FOR NO KEY UPDATE` still serialize
deactivations, admin changes and the last-admin check; `_covered()`'s
marks dropped on commit and rollback; `new_project_people()` as the
page; the held digest retry; `even_trashed` summaries; `clear_unstale()`
with other people's warnings; the API's uploader the only one shown.

**To fix**

1. Feed: "Older" can lead to an empty page: `more` and the cursor are
   decided before `_older_comments()` completes the conversations
   (`activity/feed.py:173-177`).
2. Feed: a cursor near year 9999 is a 500 (`OverflowError` in
   `timezone.localtime()` and `_day_range()`, `feed.py:122,147`; the
   view catches `ValueError` only).
3. Feed: a comment created between two page loads with an earlier time
   (the import's Basecamp time; in a transaction committed after the
   read) hides a conversation no page showed: `until` is a time
   (`feed.py:156-157`).
4. Notifications, a leak: a client mentioned in a to-do added from
   text is still told ("added 2 to-dos", "You were mentioned") after
   the to-do moved into an internal list or another project: the list's
   event checks only the list (`activity/notify.py:373`, mails).
5. Notifications: removing a mention from a to-do added from text after
   it moved to another list doesn't forget it: `forget_mentions()` looks
   for the event on `item.parent_id` (`notify.py:546-554`).
6. Check-ins: switching from the summary to "a mail each" while a failed
   summary waits for its retry loses those answers (`_not_theirs()`
   drops the retry, `_tell_unsummarized()` doesn't cover it;
   `checkins/operations.py:1087-1111`, `outbox/sending.py:361-388`).
7. Files: the server's serializer of live docs keeps backticks in
   mention labels (`richtext/serialize.py:522-524`), unlike the
   browser's: an old label and inline code typed later make a file's
   reference code, the file deleted.
8. Add from text: a heading with a mention becomes a group titled with
   the raw syntax (`_plain()`, `items/from_text.py:90-112,246`), shown
   to clients with the person's ID.
9. CLI: `--attach` after an unclosed fence puts the reference in code,
   the file deleted the next day (`cli/biwak_cli/core.py:461-475`).
10. Locks, a deadlock: deactivating someone (or resetting their
    sign-in) while their own API request writes: the request updates
    its token row first, `end_access()` deletes the tokens while holding
    the project locks and the person's row (`organizations/activation.py:243,334`,
    `accounts/models.py:679`). A 500.

**Risks** (not shown): the exclusion's query plan with clients' and
teams' subqueries not measured again; legacy two-part cursors count less
after one page; `forget_after_mail()` on an `added_todos` notification
can forget a list description's mention; switching to "each" with all
answers trashed loses an answer restored later; `stopped_watching()`
judges the to-do's list now, not the one warned for; `clear_unstale()`
in the retry path without a project lock; `added_todos` mentions' time
taken from an arbitrary Mention; hand-typed labels with backticks (API,
CLI, mail replies, forms) stored as written; a label ending in a
backslash is a mention to the server, text to the renderer; the API's
`mentioning` IDs unfiltered; titles cut at 500 characters cut a
mention; `|` in names inserted into textarea tables; `end_access()`
holding locks while deleting sessions, calendar tokens and push
subscriptions; a covered `lock_access(admins=True)` re-locking admins
after writes.

**Questions**

1. Feed: an "Older" page left empty or nearly empty by completed
   conversations: drop the link, or read on to fill the page?
2. Feed: visibility changing between pages (an item restored, moved in,
   a filter's kind) can leave its older comments of that day on no
   page of that pass (back on reload): accept?
3. Feed: a whole day's conversation comes complete, however long: a cap?
4. Notifications: a to-do added from text and trashed or moved away
   before the mail: drop its mentions, as removing them does?
5. Notifications: "added 12 to-dos" counts the adding; count what the
   reader sees now?
6. Check-ins: a summary retry dropped for switching to "a mail each":
   turn it into per-answer mails?
7. Mentions: strip backticks and backslashes from every label new in a
   save (API, CLI, mail replies, forms), and clean stored texts?
8. Add from text: headings with mentions become "Ask @Bob" again?
9. Add from text: a file reference on a to-do's first line goes into
   its notes (now it's lost)?
10. CLI: `--attach` after an open fence: the CLI closes the fence first?
11. Locks: the API request and the deactivation run one after the other
    (the deactivation locks the person's tokens first), or a 503?

**Decided** (2026-12-08, the user, as recommended):

- Feed: a page left short by completed conversations reads on until it
  has a page of its own events (no empty "Older") (1); visibility
  changing between pages is accepted, right again on reload (2); no cap
  on a conversation's length (3).
- Notifications: a to-do added from text and trashed or moved away
  before the mail drops its mentions, as removing them does (4); the
  "added N to-dos" mail counts what the reader sees now (5).
- Check-ins: a summary retry dropped for a switch to "a mail each"
  goes as the answers' own mails (6).
- Mentions: every label new in a save has backticks and backslashes
  stripped, through every entry point, and stored texts are cleaned in
  a migration (7); headings with mentions give "Ask @Bob" again (8).
- Add from text: a file reference on a to-do's first line goes into its
  notes (9).
- CLI: `--attach` closes an open fence before the reference (10).
- Locks: a deactivation and a sign-in reset lock the person's API tokens
  before anything else, so the person's own request finishes first (11).

Built (2026-12-08, `fix33-feed`, `fix33-people`, `fix33-files`,
`fix33-mails`): round 20's ten findings and its decisions, each in its
part's spec, and these risks: legacy feed cursors (the third part is an
event ID now, old ones get one); `forget_after_mail()` forgetting a list
description's mention; switching to "a mail each" with answers in the
trash; `stopped_watching()` judging the list warned for
(`StaleWarning.todolist`; a list merge showed it); labels ending in a
backslash are text everywhere; the API's `mentioning` filtered; long
titles not cut inside a mention; calendar links, push devices and
authenticators locked up front with the API tokens (`lock_sign_in()`).
Also decided while building: a page has 50 events of its own (all but
older comments of conversations further up), read in at most four
bounded reads; the feed's cursor condition starts its index scan at the
cursor (`created_at <= t` added: 85–210 ms to 8–15 ms 20,000 events
deep); a request whose token a deactivation deleted meanwhile is a 401;
stored labels cleaned by `items/0033`, group titles with mention syntax
renamed by `items/0034`; a to-do whose first line is a file keeps the
file's name as its title; the CLI closes an open fence as the server
does (0.101.2); a to-do restored or moved back doesn't tell its mentions
again; an adding with nothing left tells nobody; the feed keeps the
adding's count, mails count what's there.

**Open** (risks, not shown): single sign-on made required (or a person
moved into such an organization) updates API tokens and deletes calendar
links under project locks, the deactivation's deadlock shape
(`sso.enforce_required()`, `organizations/operations.py:797,946,1217`);
a covered `lock_access(admins=True)` re-locks admins after writes
(`locks.py:535-545`). The lantern, search, the files board and
completed to-dos page with the feed's cursor condition now
(`cursors.older()`, 2026-12-08).

### Round 21 (2026-12-08): round 20's fixes and the time cursors

Four areas, an agent each, read-only in worktrees at `43bda2d3`: the
feed and time cursors; mentions, "Add from text" and file references;
notifications, check-ins and stale warnings; people, locks and sign-in.
Every bug shown with a throwaway test, run again in this session (the
API's cursor by its query plan). Held: `cursors.older()` in the lantern,
search, the files board and completed to-dos (no null sort keys, forged
cursors 200, 400 or 404); visibility of "Older" and `more`; the live
docs' serializer and the browser's labels; the CLI's `closed()` in lists
and quotes; 0033's repeat loop; the importer's labels; pushes and a zero
count; `StaleWarning.todolist` after a merge; `set_mail_mode()` before
`dropped_summaries()`.

**To fix**

1. Feed: past a long conversation the page reads too little beyond its
   50th own event to find its end, so a merged entry ("edited 8 to-dos")
   or a pair that cancels out is split across pages
   (`activity/feed.py:190-191,236`; before `d0b7d588` it read a page
   beyond).
2. Completed to-dos: `?completed=` with a number beyond a bigint is a
   500 (`_shown()`, `items/views.py:285-288`, the SQL `LIMIT`).
3. API: cursor pagination (`_after()`, `api_conventions.py:324-334`;
   the API's feeds and lantern, `biwak feed`) doesn't start its index
   scan at the cursor, the condition `7bd0cf8e` fixed for the pages.
4. Lantern: the badge (and the API's counts) counts an "added N to-dos"
   notification whose to-dos are all gone, which the menu hides
   (`lantern.unread_counts()`, `activity/lantern.py:187-226`); for
   people without mails for good.
5. Outbox, a leak: a retry of an "added N to-dos" mail isn't rebuilt
   when an added to-do moves into an internal list or is trashed:
   `_unseen_now()` judges only the list (`outbox/sending.py:544-645`);
   a client mentioned in it is still told, staff get the old count.
6. Mentions: `MENTION` matches from an escaped `\[@` (or a label ending
   in a backslash) to a later mention on the line
   (`activity/mentions.py:45`): every save strips that text's
   backticks (forms, API, mail replies, "Add from text"), `plain()`
   swallows the sentence, and migration 0033 (deployed) did the same to
   stored texts (`0033_mention_labels_cleaned.py:43`).
7. Add from text: a title within 500 characters gets longer when
   `safe_labels()` turns an address label into "Someone at …"
   (`items/operations.py:4196`): a 500 on the page, a confusing 400 in
   the API.
8. Add from text: a heading's mention keeps an address label in the
   group title clients read (`_plain(mentions=False)`,
   `items/from_text.py:297`; `items/0034` too).
9. Locks, deadlocks: single sign-on made required or a person moved
   into such an organization (`sso.enforce_required()`,
   `accounts/sso.py:417-452`: merge, `set_organization()` with its API
   and the Django admin, `set_signin()`, `update_organization()` with
   domains) while the person's own API request or sign-in writes: no
   `lock_sign_in()` first. A 500 (round 20's open risk).
10. People: a calendar link made by the person's own request while
    they're deactivated survives `end_access()`'s after-commit run and
    works again once they come back (`CalendarToken.renew()`,
    `accounts/models.py:770`; API tokens and push devices the same
    shape, not shown).

**Risks** (not shown): check-ins: switching back to the summary after
the answers' own mails went sends the waiting summary too; a switch
between `summarize_due()`'s commit and its fresh send sends both; a
token request that waited for a move into single sign-on writes 30 days
over the 24 hours (`extend()` with the old organization), living on
after the person moves out; the board's "Older" without `order=` after
staff change the order; a lantern page whose rows `wanted()` filters
out still links on; brackets pairing inside a hand-written label
(`[@Cleo [x]](person:1)`) are a mention to the editor only, an
unrelated edit notifies; a long title kept as the notes' first line
unescaped can open a fence; `@` names inside a span like 6 aren't
resolved; the channel layer's retry resends a timed-out command (a
duplicate live message); admins re-locked after writes, no cycle
found; the feed's cursor carries the newest event ID across all
projects.

**Questions**

1. Lantern: "Older" never leads to an empty page, as the feed?
2. Completed to-dos: a bad cursor a 400 like the other pages (now 404),
   and `?completed=` capped at the list's completed count?
3. Notifications: an adding with nothing left, then a to-do restored or
   moved back: the watchers' notification comes back (as a form's
   to-do's does), or accepted?
4. Notifications: a list merged into another before the adding's mail:
   covered by "moved away drops its mentions", or carried to the target?
5. Add from text: a file in a heading (`## Plan ![sketch](…)`) is lost:
   into the notes of the group's first to-do, or the preview says it's
   left out?
6. Mentions: texts 0033 stripped in production (6): restore them from
   the audit log's old values?
7. Single sign-on made required: lock the people's sign-in rows first,
   as deactivating does (for `set_signin()` and `update_organization()`
   all the organization's people, before its row)?
8. Rows made while access ends (calendar links, API tokens, push
   devices): refused under the person's row lock when inactive, or
   cleared on reactivation?
9. A sign-in reset keeps calendar links: end them too?

**Decided** (2026-12-08, the user):

- Lantern: "Older" never leads to an empty page, as the feed (1).
- Completed to-dos: a bad cursor is a 400, `?completed=` is capped at
  the list's completed count (2).
- Notifications: an adding with nothing left tells nobody, also after a
  restore or a move back (3). A move by itself tells nobody new (4):
  watchers follow the list (the old list's are told what's still in
  it; a single to-do moved away tells the target list's watchers
  nothing, a list merged into another before the adding's mail carries
  the adding to the target's watchers, since to-dos were added); mentions
  follow the to-do, as a form's to-do's do: a person mentioned in a to-do
  added from text and moved before the mail is still told while they can
  see it in its new place (round 20's "moved away drops its mentions"
  changed; trashed ones still drop theirs).
- Add from text: a heading with a file is refused (the form's error, a
  400), like the text's other refusals (5); the page's field has no
  toolbar, so such references come only typed or pasted, through the
  API or the CLI.
- Mentions: the texts 0033 stripped by mistake are restored from the
  audit log's old values (its rows by "manage.py migrate"), in a
  migration: a text still as 0033 left it gets the old value cleaned
  the right way (6). The local copy is empty, so it isn't counted
  first.
- Single sign-on made required locks the people's sign-in rows first,
  as deactivating does (7); rows made while access ends are refused
  under the person's row lock when inactive (8); a sign-in reset ends
  calendar links too (9).
- API tokens (the locking question, 2026-12-08): a request writes its
  token at most once a day, so most requests never lock its row:
  `last_used_at` becomes `last_used_on` and `expires_at` becomes
  `expires_on` (dates, in the installation's time zone; a token works
  until the end of that day), `expires_on` is `last_used_on` plus 30
  days; tokens of people whose organization requires single sign-on
  last three days after the day they were made (was 24 hours), sessions
  keep their 24 hours (`SSO_MAX_AGE`; they don't lock that way); the
  API's token list renamed alike. A request that doesn't write its
  token no longer waits for a deactivation: check that operations judge
  the actor again under their locks.

Built (2026-12-08, `fix34-feed`, `fix34-files`, `fix34-mails`,
`fix34-people`): round 21's ten findings and its decisions, each in its
part's spec. Also decided while building (the user agreed to the
notifications' three): a feed page reads one more page beyond its 50th
own event even past its read cap; the lantern reads on without a cap
(the rows it skips are few) and fills its 50, the API's lantern pages
may still hold fewer; `MENTION` doesn't start after an unescaped
backslash and stops at an unescaped `[`; `items/0036` restores what 0033
stripped by mistake (doc versions aren't audited: theirs stay), `items/0037`
names group titles 0034 made from an address label neutrally (groups
made since 0034 was deployed stay "Ask @zed": matching by an address's
local part could rename an ordinary "@team"); a heading with a file is
refused, naming it; an adding is carried by a merge when nobody was
mailed about it and a notification still waits or it's at most
`MERGE_AFTER` (10 minutes) old, a failed mail waiting for its retry
counts as mailed; the merge moves the adding's event to the target
list (the feed shows it there); a to-do moved into a list still tells
its watchers "moved it to …" (the rule is about the adding only); a
retry of an adding is built again after a trash, move or restore of
its to-dos since it was built; sign-in locked first only for moves into
an organization requiring single sign-on (an organization created in
the same request can't be locked after its write); a calendar link
isn't renewed once single sign-on is required; a token written after a
move into single sign-on is cut again (`extend()` reads the person
again, once a day per token); the actor judged again at a web request's
first project lock (`locks.check_actor()`: inactive, or the API token
gone: a 401 in the API, a 403 on pages); `accounts/0036` converts the
token times to days in the installation's time zone.

**Open** (risks, not shown): a member removed while their request waits
for a lock still gets through (item access is judged before the locks,
as before); creating a project takes no lock a deactivation holds and
can finish with an inactive creator (`access.md`); a session request
that waited for a sign-in reset isn't refused (only "active" is checked
for sessions); round 21's risks above.

### Round 22 (2026-12-09): round 21's fixes

Four areas, an agent each, read-only in worktrees at `becfb381` (all of
it deployed, `d2ceecca`): the feed, the lantern and time cursors;
mentions, "Add from text" and the data migrations; notifications about
added to-dos, merges and check-ins; people, locks, sign-in and API
tokens. Every bug shown with a throwaway test, run again in this
session. Held: the API cursor's first-key bound in both directions,
with ties and every ordering; the lantern page's reading on (no row
repeated or skipped) and the badge, the API and the menu agreeing on
empty addings; `?completed=` and `shown=` capped; `MENTION` against
markdown-it on about 40 edge cases; 0036 restoring only texts still as
0033 left them, the same people mentioned; 0037 only titles still as
0034 left them; a chained merge carrying an adding once; the 30-day
purge; held digests forgetting on a move; token days in the
installation's time zone, on DST days and across midnight; single
sign-on's tokens cut again after a move out and back in; 0036's
conversion and its reverse; no old token field names left.

**To fix**

1. Lantern: the menu decides "more" after `wanted()` drops rows, so a
   cancelled pair or an empty adding at the top leaves the unread part
   empty, without "More unread" and "Mark all as read", while the badge
   counts (`activity/lantern.py:487-506`; the shape `44884038` fixed
   for the page).
2. Feed: older comments of a conversation further up fill the look
   ahead, so an edit chain around them is still split
   (`activity/feed.py:230-253`; `feed.md` says only a merge reaching
   beyond another 50 own events is split).
3. Completed to-dos: a list's completed count read as 0 and a to-do
   completed before the page's read: `_completed_page(size=0)` is an
   `IndexError`, a 500 (`items/views.py:280-283,433-437`; shown on the
   function, not the race).
4. Notifications: a merge carries an adding read in the lantern, or of
   a watcher without mails, days later: `_carry_additions()` takes
   `sent_at=None` for "still waits" (`items/operations.py:4088-4092`);
   the target's watchers are mailed, and a reader made a watcher of the
   target gets it unread and mailed again (`notify._tell()`,
   `notify.py:785`).
5. Notifications, a leak: a client mentioned in a to-do added from text,
   moved to another visible list which is then made internal, trashed or
   merged into an internal list, is still mailed, shown "You were
   mentioned" and pushed: `forget_left()` runs only on the to-do's own
   move or trash (`items/operations.py:2443,2707`); the outbox's
   rebuild misses it too (no event on the to-do,
   `outbox/sending.py:564`). Moving the list to another project or
   removing the client from it: the same shape, not shown.
6. Check-ins: switching to "a mail each" and back to the summary after
   the answers' own mails went sends the waiting summary too (the
   switch only reads the retry, `checkins/operations.py:1109`).
7. Check-ins: a switch between `summarize_due()`'s commit and its first
   send sends both: the fresh attempt skips `_not_theirs()`
   (`outbox/sending.py:1090`).
8. Add from text: a long title starting with a code span of backticks
   opens a fence as the notes' first line; the file reference below is
   code, the file deleted the next day (`items/from_text.py:200-205`).
9. Add from text: an escaped mention (`\[@Bob\](person:N)`) or one in
   a code span becomes a real mention in the title and notifies
   (`_plain()` takes markdown-it's unescaped content, `from_text.py:125`).
10. Add from text: an address label in a mention written
    `(<person:N>)` or with a link title stays in the title (the people
    are looked up with the regex, `from_text.py:295`; `fe197b9b` dropped
    the `safe_labels()` after it, `items/operations.py:4222`).
11. Forms: titles skip `safe_labels()` (`biwak/forms.py:101-121` cleans
    textareas only): backticks and addresses typed into a title's label
    are stored as written (the spec: every entry point).
12. Mentions: `resolve()` (API, mail replies) turns `@name` in a URL
    into a mention (`https://…/@bob/post`, the URL broken, Bob told),
    and nests one in a link's text (`activity/mentions.py:345-350`).
13. Mentions: 5, 7, 9 or 11 backslashes before `[@` still start a
    mention (the lookbehind is four deep, `mentions.py:50-54`).
14. Sign-in reset: an API token, calendar link or push device made by
    the person's own session request that waited for the reset
    survives it (`lock_active()` refuses only inactive people,
    `accounts/models.py:673-680`; the after-commit run ends sessions
    only, `organizations/activation.py:437-447`).
15. Locks: a request that waited for a deactivation at a person's row
    and takes no project lock (resetting or deactivating somebody,
    `set_signin()`, `set_organization()`, `PUT me/`) isn't judged
    again: its token is gone, it answers 200 (`check_actor()` only in
    `_take()` and `lock_created()`, `projects/locks.py:303-331`).
16. Locks, a deadlock: two admins' first requests of the day resetting
    each other: `extend()` updates its own token row outside
    `lock_sign_in()`'s order (`accounts/models.py:730`), each then
    wants the other's. A 500 (40P01; `busy()` handles 55P03 only).
17. Django admin: marking an organization requiring single sign-on as
    the own one while allowing single sign-on in the same save locks
    sign-in after the project and row locks (`organizations/admin.py:150-158`,
    `operations.py:724-731,763`): a `LockOrderError` in tests.

**Risks** (not shown): the lantern page reading on without a cap
(about six queries per 51 skipped rows; few in practice); the board's
"Older" and the files API's `next` without `order=` after staff change
the order; `_carry_additions()` moving the source watchers' unsent
notifications forward 10 minutes; `_changed_additions()` rebuilding
after a move within the list; hand-written labels with brackets, `<…>`
or a title are mentions to the editor and markdown-it, not to
`MENTION` (an edit nearby notifies); live docs with unsaved typing
between 0033's and 0036's deploys writing 0033's text back; `extend()`
capping a token by the person as read before a move out of single
sign-on; `reset_sign_in()` locking the person `FOR UPDATE` (no cycle
found); the API's `SignedOut` (a 401) committing what the request wrote
before its first project lock (`ATOMIC_REQUESTS`).

**Questions**

1. Lantern menu: read on until it fills its 100, as the page (or only
   fix the "More unread" note)?
2. Feed: the cursor's event ID is the installation's newest (polling it
   shows how busy other clients' projects are): accept, or the newest
   the viewer sees?
3. The board's "Older" and the files API's `next`: always carry the
   order they were read in?
4. Notifications: an adding whose only mail failed and waits for its
   retry, then its list merged: nobody is ever told. Carry it to the
   target as unmailed?
5. Notifications: "added N to-dos" counts a to-do moved away for anyone
   with any mention on it now (a later edit's too, `mails.py:266-280`):
   count only the adding's own mentions?
6. Mentions in code spans and blocks, URLs and link text: not counted,
   not notified, not rewritten or resolved (as file references in code,
   decided 2026-12-04)?
7. Add from text: a title keeps the text's escapes (syntax from code
   spans escaped), and a long title's notes start with the source line?
8. Sign-in reset (14): refuse a request whose session or token the reset
   ended once it has the person's lock, or delete again after the
   commit, as deactivating does?
9. Judging the actor (15): again at an operation's first row lock of a
   person or organization too, or narrow the rule in `access.md`?

**Decided** (2026-12-09, the user, as recommended):

- Lantern: the menu reads on until it fills its 100, as the page (1).
- Feed: the cursor's event ID stays the installation's newest
  (accepted: the gaps between visible IDs show as much) (2).
- Files: the board's "Older" and the files API's `next` always carry
  the order they were read in (3).
- Notifications: a merge carries an adding whose only mail failed and
  waits for its retry, as unmailed (4); "added N to-dos" counts a
  to-do moved away only for the adding's own mentions (5).
- Mentions: in code spans and blocks, URLs and link text they aren't
  counted, notified, rewritten or resolved, as file references in
  code (6).
- Add from text: a title keeps the text's escapes (syntax from code
  spans escaped), and a long title's notes start with the source
  line (7).
- Sign-in reset: a request whose session or token the reset ended is
  refused once it has the person's lock (8); the actor is judged again
  at an operation's first lock of a person's or organization's row
  too, as at the first project lock (9).

Built (2026-12-09, `fix35-feed`, `fix35-mails`, `fix35-files`,
`fix35-people`): round 22's seventeen findings and its decisions, each
in its part's spec. Also decided while building: the feed's look ahead
past the 50th own event counts own events and isn't capped by the
reads (bounded by the conversations, loaded whole anyway); the
lantern's page and menu share `read_on()`; the CLI follows the whole
`next` URL (0.101.4; older CLIs not refused); a merge tells only people
with no notification of the adding yet, a mail given up counts as not
mailed but not as waiting (carried within `MERGE_AFTER` only), a
carried failed retry is built again whole; a person told as mentioned
whose mention left their sight still gets the adding when they watched
the list before (`told_anyway()`), not marked "mentioned" and left out
of "Mentions only"; the count checks the adding's own mentioning to-dos
with a mention of them now, not the mentions' dates; switching to "a
mail each" gives the waiting summary retry up at once, under the row's
lock (both findings 6 and 7); `MENTION` stays for the migrations, the
new `mentions.matches()` and `sub()` take any odd number of
backslashes; file references' `spans()` also record links, mention
links and images; a title keeps only the mention syntax's escapes
(`\[@Bob](person:12)`), other escapes dropped as before; backticks
inside a mention's label hide nothing (saving strips them); where code
or a link can't be placed the mention counts, as file references; a
long line from a code block goes into the notes indented; every string
field of a form gets `safe_labels()`; the actor is judged at the first
lock or write of a person's or organization's row by a query hook on
every connection (`locks._judge_at_peoples_rows()`, web requests only,
one query), like the lock order check; a session request refused after
a reset ends with Django's 400 (`SessionInterrupted`), nothing
written (changed 2026-12-09, round 23: the 403 page, an ended session
isn't saved again); a day's first token write marks the request
(`locks.token_written()`), and a later `lock_sign_in()` in a
transaction holding sign-in rows locks with `NOWAIT` (busy instead of a
deadlock); the admin locks sign-in first when the form or the stored
value requires single sign-on.

**Open** (risks, not shown): existing `Mention` rows for mentions in
code stay until the text is saved again; hand-written `(<person:N>)`
and titled mention links in notes and texts are mentions to the pages
and the editor, not to the server; removing someone from a project
rebuilds waiting "added N to-dos" retries of the project; `NOWAIT` can
answer busy where no deadlock would have come; the admin reads the
stored "required" before its locks; a to-do completed between the
completed count and the page's read stays hidden until a reload.

### Round 23 (2026-12-09): round 22's fixes

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `1d88d3d7` (round 22's fixes not deployed yet, `d2ceecca`): the feed,
the lantern and paging; mentions, "Add from text" and form cleaning;
notifications about added to-dos, merges and check-ins; people, locks,
sign-in and API tokens. Every bug shown with a throwaway test; the
fence, `resolve()` and the lantern's restore run again in this session,
the rest read against the lines. Held: `read_on()` in the menu and the
page (no row repeated or skipped, cancelled pairs across batches); the
feed's look ahead against the next page's `_following()`; `size=0` and
forged `?completed=`, `?shown=` and cursors on every page and API list
(200 or 400, no 500); the board's and the API's `order`, the CLI's
`paginate()`; `matches()` against markdown-it on about 75 cases and the
editor's markdown-it on 29; `safe_labels()` idempotent; a merge not
telling readers again; a carried failed retry built for the target;
check-ins' summary switch in both orders; the actor's query hook
(rollback on refusal in pages, admin and API; no false positives in
sign-in, allauth, the admin, logout, websockets, commands); the token's
day write outside the projects with and without `NOWAIT`; no deadlock
cycle with a first token write, deactivation, reset or a move into
single sign-on; the admin's sign-in lock order.

**To fix**

1. Notifications: a merge carries an adding to the target, then a
   to-do mentioning a watcher of the source moves out of their sight:
   they're told nothing, `told_anyway()` asks for a subscription to the
   target older than the event, which `_merge_subscribers()` makes at
   the merge (`activity/notify.py:502-509`, `items/operations.py:4144`);
   `forget_mentions()` asks it too.
2. Notifications: a retry of "added N to-dos" keeps its old count after
   a mention is edited out of a to-do moved away: `_changed_additions()`
   looks for trash, move and restore only (`outbox/sending.py:584-620`).
3. Lantern: an adding emptied by trashing comes back unread after a
   restore for people without mails (and digest people until their
   digest): only claimed notifications are deleted
   (`activity/mails.py:857-859,978`; `todos-from-text.md` says nothing
   is told, also after a restore).
4. Mentions: a title starting with a fence (```` ``` ````, `~~~`) makes
   the notes code for `mentions.update()`, which reads
   `f"{title}\n\n{notes}"` (`items/operations.py:599` and seven more):
   the page shows the mention, nobody is told; renaming the title later
   tells them, credited to the renamer.
5. Forms: `safe_labels()` runs after `max_length`
   (`biwak/forms.py:102-126`): a title near 500 characters with an
   address label grows past it, a 500 (round 21's 7 in the page forms);
   the API's 400 names the resolved length.
6. Mentions: `resolve()` (API, mail replies) writes the syntax after a
   backslash or `!`: `Thanks \@Bob` shows the raw syntax, `Done!@Bob` an
   image (`activity/mentions.py:61,415-423`).
7. Add from text: a mention between escaped backticks
   (`` \`x [@Bob](person:N) y\` ``) is code in the title, shown raw and
   not told (`items/from_text.py:132,159`); a URL right before a mention
   is linkified with it.
8. Sign-in reset: an authenticator app (and a passkey, once
   `passkey_offer_done`) turned on by the person's own session while
   the reset runs survives it: the insert waits only at commit, unseen
   by the query hooks (`accounts/signin.py:349-372`,
   `organizations/activation.py:430-448`).
9. Pages: a session request refused during a real deactivation is
   Django's 400, never the 403 page: the deactivation ended the session,
   `SESSION_SAVE_EVERY_REQUEST` fails to save it (`access.md`: a page's
   403).

**Risks** (not shown): the feed's look ahead costs a query per 101
older comments of a conversation (accepted as bounded); the lantern
menu reading on without a cap, opened far more often than the page;
the editor serializing a link over a mention chip, or `!` before a chip,
into syntax that breaks; `@Bob` in a reference definition's title
counted, never shown; a carry decided on a first attempt being sent at
that moment; a client's undeliverable waiting notification carrying an
old adding to the target's staff; a source watcher unsubscribed from the
target still told the carried adding; two admins truly at once both
busy (503); a person's own first token request of the day busy behind
a reset holding their lower token; requests waiting only at commit (a
foreign key to the actor) not judged; the hook judging early on a
`FOR UPDATE` with a subquery on people; a token cut by a move into
single sign-on passing `check_actor()`.

**Questions**

1. Notifications: once anyone was mailed about an adding, others whose
   notification still waits (digest, quiet hours, a failing retry) are
   never told after a merge (theirs points at the trashed source): carry
   it for them?
2. Notifications: an internal list merged into a visible one carries an
   internal event, so the target's client watchers are never told:
   accept ("internal when it happened")?
3. Board and messages API: a pin, unpin or new comment (latest order)
   between two pages skips or repeats a message: accept, as search?
4. Lantern menu: only bookmarked items unread, the badge counts, the
   menu has no "Mark all as read": offer it whenever the badge counts?
5. Titles: read as plain text by `matches()`, `plain()` and `resolve()`
   (a title isn't Markdown, `todos-from-text.md`), separately from the
   notes (fixes 4 and 7)?
6. Add from text: a first line that's a quote keeps its mention escaped
   in the title (the line as written): take `_plain()` for quotes?
7. Mentions: one leaving code by an edit that doesn't type it: new and
   told (now), or not new, as file references (`files.md`)?
8. API: a title `resolve()` makes longer than 500: refused with a
   message saying mentions count as written out?
9. Sign-in reset: authenticator apps and passkeys made by the person's
   own request during it refused too (8)?
10. A session request not refused that commits while its person is
    reset or deactivated answers 400 with its change kept: don't save an
    ended session (the response stands), and refused ones get the 403
    page (9)?

**Decided** (2026-12-09, the user, as recommended):

- Notifications: after a merge, people whose notification of an adding
  still waits get it carried to the target also when someone else was
  mailed already (1); an internal list merged into a visible one
  carries an internal event, its clients aren't told (accepted, 2).
- Board and messages API: a pin, unpin or new comment between two pages
  may skip or repeat a message (accepted, as search, 3).
- Lantern menu: "Mark all as read" whenever the badge counts something
  (4).
- Titles are read as plain text by `matches()`, `plain()` and
  `resolve()`, separately from the notes (5); "Add from text" reads a
  quote's line like the others (6); a mention leaving code without being
  typed isn't new, as file references (7); the API refuses a title made
  longer than 500 by resolving, saying mentions count as written out (8).
- Sign-in reset: authenticator apps and passkeys made by the person's
  own request meanwhile are refused too (9); an ended session isn't
  saved again (the response stands), and a refused page request gets the
  403 page (10).

Built (2026-12-09, `fix36-mails`, `fix36-mentions`, `fix36-people`):
round 23's nine findings and its decisions, each in its part's spec.
Also decided while building: a carried adding records its source list
(`carried_from`), whose watchers before it count for `told_anyway()`;
a retry of an adding is built again after any edit of a mentioning
to-do's title or notes; trashing or moving a to-do away deletes the
adding's notifications of people left with nothing to see unless they
told them already (mailed, pushed, read or marked unread); a carry
after some were mailed is a carry like any other; titles keep the
backslash's escaping, and `resolve()` makes `@Name` in something
URL-like in a title a mention; any `](person:N)` in the text before
counts as not new; a quote's first line is read inline only in list
items; a field made too long by mentions is the form's error or a 400,
"Too long: at most N characters, mentions counted as written out.";
authenticator apps and passkeys are added under `lock_active()`
(`signin.lock_own_sign_in()`); the session engine
(`biwak.accounts.sessions`) doesn't save a session deleted meanwhile; a
refused page request whose person is still active says "You have been
signed out meanwhile."

**Open** (risks, not shown): an adding emptied by its list leaving
someone's sight (made internal, trashed, removed from the project)
still comes back after a restore; a person's syntax already in code
kept a later real mention of them from being new (fixed the same day:
the syntax counted, `all_counts()`); connected Google or
Microsoft accounts survive a sign-in reset (decided 2026-12-09 by the
user: they stay, `two-factor.md`); a
sign-in finishing while a reset runs keeps its new session;
`ResettingEachOtherTest`'s pause can be too short under load (all
checked in "The risks checked (2026-12-09, round 23)").

### The risks checked (2026-12-09, round 23)

Round 23's three open risks, one agent, in `fix38-risks`.

- **The `Race` helper's pause** (`biwak/items/test_lock_order.py`): the
  first transaction went on after a fixed 0.3 s, so under load the
  second sometimes started only after the first had committed
  (`ResettingEachOtherTest` gave `[200, 401]` once: the reset done,
  the other admin's token gone). Every test using `Race` had that
  weakness. Built: the first goes on once the second's connection waits
  for a lock (`pg_blocking_pids()`) or the second has finished (a
  `NOWAIT` refusal), at most 10 s; `RaceTest` shows it with a second
  slower to start than the old pause.
- **An adding emptied by its list leaving someone's sight** (trashed,
  made internal, the client removed from the project), then shown
  again: it comes back unread (lantern, its counts, the API, pushes),
  and the mail due while hidden was marked sent without a mail, so
  nothing is mailed late: the rule for items hidden for now
  (`notifications.md`, `mails._unseen()`), which every other
  notification of the list and of its to-dos follows too.
  `forget_emptied()` runs only when to-dos are trashed or moved away one
  by one. Not changed: the decided rule for addings ("nothing left,
  nothing is told, also after a restore", `todos-from-text.md`) and
  the rule for items hidden for now disagree here, a question (below).
  `ListHiddenForNowTest` (`biwak/activity/test_added_todos.py`) shows
  what happens now.
- **A sign-in finishing while a reset runs**
  (`biwak/organizations/test_signing_in_during_reset.py`): it waits for
  the reset at the person's row (`last_login`) or at its authenticator's
  (recording its use), so it commits after the reset's after-commit run
  ended the sessions. By code (also a code asked for before the reset:
  codes last 10 minutes, `ACCOUNT_LOGIN_BY_CODE_TIMEOUT`) and by Google
  or Microsoft (connected accounts stay, decided 2026-12-09), the new
  session stays, as it would signing in the same way right after the
  reset. By a passkey or an authenticator app the reset removes:
  recording its use updates no row, Django's `DatabaseError`, a 500;
  nobody is signed in. Not changed: a question (below).

**Questions**

1. An "added N to-dos" whose whole list left the reader's sight (list
   trashed or made internal, the reader removed from the project), then
   shown again: back unread, as every notification of an item hidden for
   now (now), or deleted as when its to-dos leave one by one? Recommended:
   as now. It's the list that's hidden, not the adding that's emptied;
   the list's comments and edits and its to-dos' own notifications come
   back with it, and only the adding missing would look like a gap.
2. A sign-in finishing while a reset of the person's sign-in runs keeps
   its session (by code, Google or Microsoft); by a passkey or an app
   the reset removes it's a 500, nobody signed in. End sessions made
   during a reset too? Recommended: no, keep them. Such a session is the
   one the same code or account would give a moment later, the intended
   way back; ending it protects nothing while a code asked for before the
   reset still works for 10 minutes after it (ending those codes would
   be the change that protects, a question of its own). The passkey's
   and the app's 500 should become the usual refusal ("try again"),
   since the outcome, not signed in, is right.

**Decided** (2026-12-10, the user, as recommended):

- An "added N to-dos" whose whole list was hidden for now comes back
  unread with it, as every notification of an item hidden for now (1).
- A sign-in finishing while a reset runs keeps its session (2); a
  passkey or authenticator app the reset removed meanwhile is the usual
  refusal ("try again"), not a 500.
- A reset ends the sign-in codes asked for before it, so a code mailed
  before the reset doesn't sign in after it.

Built (2026-12-10, in `fix39-reset`): the reset stamps
`User.sign_in_reset_at`; `signin.ConfirmLoginCodeView` treats a code
asked for before it (allauth keeps pending codes in the asking browser's
session, out of the reset's reach) like an expired one, back to asking
for a code, judged under the person's row so a code entered while the
reset runs waits for it. A passkey or an authenticator app the reset
removed while a sign-in with it finishes is refused as a wrong code
(`accounts.forms.AuthenticateForm`, `LoginWebAuthnForm`: the
authenticator locked before its use is recorded), nobody signed in.
Sessions made by a sign-in finishing during a reset stay (Google,
Microsoft, a code asked for after it). `test_signing_in_during_reset.py`
shows all three; `specs/two-factor.md` ("Resets"), the help's
`sign-in.md`.

### Round 24 (2026-12-10): round 23's fixes and risks

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `f5774281` (deployed): signing in, resets, sessions and tokens;
mentions, titles as plain text and "Add from text"; notifications of
added to-dos (merges, retries, forgetting, hidden lists); the lantern's
reading and the `Race` helper. Every bug shown with a throwaway test; the
loop after a reset, the adding deleted while its list was hidden and the
bookmark read with its batch run again in this session, the rest read
against the lines. Held: the code page reached for every code sign-in,
login-exempt, no loop of its own; locking the authenticator before
recording its use (passkeys keep the reset's order); `lock_own_sign_in()`
on every way a passkey or app is added; "deactivated" against "signed
out meanwhile"; `titled()` wherever `update()` runs, `all_counts()`
across title and notes, the live `merge()` credit, `resolve(markdown=False)`
and its 400, `_plain()`/`_literal()`; `told_anyway()` with `carried_from`,
pushes and `forget_emptied()`, retries built again after an edit, carried
digest and quiet-hours notifications, the API leaving out `carried_from`;
"Mark all as read" leaving items hidden for now unread, the menu's
`any_unread` against the badge, a client's reading limited to what
clients saw.

**To fix**

1. Sign-in reset: a sign-in waiting at the authenticator app's step when
   the reset removes the app loops: `/accounts/2fa/authenticate/` sends
   to `/accounts/login/`, which sends back (allauth's
   `AuthenticateView.dispatch` and `RedirectAuthenticatedUserMixin`
   with the stashed login, `accounts/signin.py:192-210`), until allauth's
   `LOGIN_TIMEOUT` (15 minutes) or cleared cookies: the "lost my phone"
   case. The same after e86351f6's refusal "as a wrong code", likely
   after `sso.enforce_required()` too. `two-factor.md`: they sign in by
   code then.
2. Locks: a sign-in (code, likely Google and Microsoft) against a reset
   or deactivation of the same person with an expired `UserSession`
   deadlocks: the sign-in writes the person's row (`last_login`, and
   since bfd9050a `asked_before_reset()` locks it for the whole code
   check), then allauth's `purge_and_list()` deletes the stale
   `UserSession` rows; the reset locks those first, then the person
   (`projects/locks.py:868-934`, `organizations/activation.py:420-423`,
   `214-217`). 40P01 isn't `is_busy()`: the reset or deactivation is a
   500, the sign-in goes through.
3. Two tabs turning on the authenticator app at once: the second is a
   500 (`unique_authenticator_type`): `activate_app` checks before
   `lock_own_sign_in()` and not again after it (`signin.py:410-431`).
4. Lantern: following a bookmarked item's entry reads the rest of its
   batch, following the batch reads the bookmarked item:
   `lantern_open` reads `entry_items()`, which ignores bookmarks
   (`activity/views.py:674-680`, `activity/lantern.py:163-186`); the
   entry's "Mark as read" reads only what it lists.
5. Added to-dos: an adding emptied by trashing, its list merged within
   `MERGE_AFTER`, is carried anyway (`items/operations.py:4124`: recent,
   nothing waiting) and `_tell_carried()` tells the target's watchers and
   those whose notification was just forgotten: after restoring a to-do
   they're mailed "added 1 to-do" (or have it unread), against
   `todos-from-text.md` ("nothing is told, also after a restore").
6. Added to-dos: a to-do trashed or moved away while its list is hidden
   for now (made internal, the client removed) deletes the client's
   adding for good: `forget_emptied()` takes `added_count() == 0` (they
   see nothing now) for emptied (`activity/notify.py:619`); against the
   decision of 2026-12-10 (back unread with its list, here "added 1
   to-do").
7. Added to-dos: a watcher of the target whose mention was edited out
   of an added to-do before the merge is never told of the carried
   adding: `candidates()` takes them out as `unmentioned`
   (`activity/notify.py:335`) although they watch the event's item now
   (`merging-lists.md`: its watchers, once each).
8. Doc titles: the first line's escaped mention or one in code (also the
   editor's `\[@Bob\](person:N)` for typed syntax) becomes a real
   mention: `doc_title()` renders the line and strips the tags
   (`files/titles.py:27`), so the stored title holds the syntax, read as
   a mention, told (older than round 23).
9. Doc titles: a real mention in the first line is stored as the saver
   sees the name (`excerpt()` renders with the request's reader): a
   staff member without a name shows as "@quin" to clients, a renamed
   person's old name stays.
10. API: the titles of lists, messages, docs, files and folders skip
    `safe_labels()` (backticks and addresses in labels kept as typed;
    clients read an address in a visible message's title): only to-do
    titles go through `resolve()` (`items/api.py:179`, `files/api.py:404,
    450,615,875,1248`; round 22's fix was the forms').
11. Tests: `Race` passes when the second never waited for a lock (it
    finished first): tests asserting only `assertNoErrors()` don't show
    the lock is taken (`items/test_lock_order.py:92-102`).

**Risks** (not shown): the session engine swallows every `UpdateError`
(`accounts/sessions.py`), so a failing last save after signing in (lock
timeout, lost connection) leaves an anonymous next request silently;
turning the app off while a reset removes it (likely the accepted 500);
`_carry_additions()` writing back `event.data` read before a concurrent
`forget_mentions()` on the same event; after chained merges
`carried_from` counting the middle list's watchers as watching before
the adding; "added N" from a file name or a Basecamp title holding the
syntax; the lantern page's "Mark all as read" shown with nothing unread;
the API's and CLI's reading one file of an upload batch while the menu
reads the whole batch; a menu batch split at its 100 limit read whole by
following.

**Questions**

1. Lantern: "Mark all as read" and following an entry also read
   notifications the lantern never lists (a completed-and-reopened pair
   cancelling out), which then show in the read part; "Mark as unread"
   can pick such a pair and change nothing visible while the API says
   `unread: true`. Read and mark unread only what's listed (`wanted()`)?
   Recommended: yes, `lantern.md` already says "touch only what's
   listed".
2. Lantern: an unread item trashed or hidden from someone drops their
   count, but their open tabs keep the dot and favicon until the next
   page (`announce.lantern_changed()` pings only who sees the item
   now). Ping those who lost it too, without the item? Recommended: yes,
   the ping carries nothing.
3. Lantern: "Mark all as read" reads what arrived after the menu or page
   was shown, and on the page ignores the filters ("Mentions only",
   "Older"). Read only up to the newest shown, and what the filter
   shows? Recommended: yes, both.
4. Doc titles (8, 9): keep a real mention's syntax in the stored title
   (each reader sees their label, as other titles) and escape syntax
   that isn't one, as "Add from text"'s `_literal()`? Recommended: yes.
5. API (10): besides `safe_labels()`, resolve `@Name` in the titles of
   lists, messages, docs and files as in to-dos'? `notifications.md`
   says "`resolve()` (the API's titles)", `api-cli.md` names to-dos only.
   Recommended: yes, every title that's a mention text.
6. Sign-in (1): when the app goes away during a sign-in (reset, single
   sign-on required), drop the pending sign-in, back to asking for a
   code, or go on without the app's step? Recommended: drop it (going on
   would let a code asked before the reset sign in after it).
7. Added to-dos: a to-do of the adding moved into the target (its
   watchers told "moved in"), then the source merged into it: the
   carried adding counts that to-do again. Count only the to-dos that
   came with the merge? Recommended: yes, once each (not shown).
8. Help: `sign-in.md` says the organization's Google or Microsoft
   account stays after a reset; every connected account stays, also a
   personal one where single sign-on is only allowed. Say "connected
   Google or Microsoft accounts"? Recommended: yes.

**Decided** (2026-12-10, the user):

- Lantern: "Mark all as read" reads all notifications of items the
  person sees now, not only what's listed: a cancelled-out pair is read
  too and shows in the read part (1; `lantern.md`).
- Lantern: "Mark as unread" takes the newest read notification the
  lantern shows (not a pair cancelling out); an unread item trashed or
  hidden from someone pings their tabs too, without the item (2); "Mark
  all as read" reads up to the newest notification shown, on the page
  what its "mentions only" filter selects (3; "Older" pages read all,
  all is all).
- Doc titles keep a real mention's syntax and escape syntax that isn't
  one, as "Add from text" (4); the API resolves `@Name` in the titles of
  lists, messages, docs and files too, labels made safe (5).
- Sign-in: an app gone during a sign-in drops the pending sign-in, back
  to asking for a code (6); the help says connected Google or Microsoft
  accounts stay (8).
- Added to-dos: a carried adding counts only the to-dos that came with
  the merge (7).

Built (2026-12-10, `fix40-people`): to fix 1 with decision 6,
`signin.TwoFactorView` drops a pending sign-in whose app is gone (a
reset, single sign-on required, turned off elsewhere) and sends back to
asking for a code, no loop, the code asked for before not signing in
after it; to fix 2, every sign-in locks the person's sign-in rows
before their row (`locks.lock_sign_in()` when a code is entered, at the
authenticator for the app and passkeys, in `pre_social_login` for
Google and Microsoft, and in `pre_login`), shown for code, Google and
passkeys against a reset and a deactivation with `Race` paused at
`purge_and_list()`; the order check lets a Google or Microsoft
callback's session save and connected account update come first
(before it knows whom it signs in; left open: only somebody signing in
again in a browser signed in as them already, while their session is
ended, could still wait in a cycle); to fix 3, `activate_app` checks
again under `lock_own_sign_in()` and goes back to the settings; decision
8 in `sign-in.md`, `sign-in.de.md` and `two-factor.md`; the session
risk shown and fixed: `accounts.sessions.SessionStore` swallows an
`UpdateError` only when the session row is gone.

Built (2026-12-10, `fix40-mails`): to fix 5, 6, 7, decision 7 and the
risk of `_carry_additions()` writing back stale `data` (shown, then
closed), each in its part's spec. Decided while building: a carried
adding tells nobody with nothing of it left (`_tell_carried()` asks
`added_count()`; the event still moves to the target); an adding whose
list is hidden for now is judged by its to-dos still in the list
(`mails.adding_left()`); an unmentioned watcher of the list the adding
is on now stays a candidate (only a carry asks again); the to-dos that
came with a merge are taken at each carry (`not_carried`, the rest of
the adding, replaced by a later merge); `forget_mentions()` and
`_carry_additions()` lock the events' rows (locked first, then read with
the item joined).

Built (2026-12-10, `fix40-mentions`): 8 and 9 with 4, `doc_title()`
reads the first line as "Add from text" does (`from_text._plain()`):
a mention keeps its syntax, the syntax that isn't one is escaped, no
names looked up, images left out, a long title cut before a mention;
stored titles made again in `items/0038_doc_titles_with_mentions`
(`files.md`). 10 with 5: `api_conventions.mention_title()` for lists',
messages' and files' titles, creating and changing (labels safe,
`@Ada` resolved, the 400); folders' and copied lists' titles, which
mention nobody, only their labels made safe (`safe_title()`); a doc's
title resolved as the Markdown heading it becomes, still cut rather
than refused (decided while building: it was cut before, and the
heading keeps the whole line); CLI 0.101.5 says so in the help of the
commands taking such titles (`api-cli.md`, `notifications.md`).

Built (2026-12-10, `fix40-lantern`): To fix 4 (following a bookmarked
item of a batch reads only its own entry, `entry_items()`), 11 (`Race`
records `waited`, `pg_blocking_pids()`, and `refused`, a `NOWAIT` or
`lock_timeout` error, a try-lock held or `Busy`, and fails unless the
second did one, `waits=False` to opt out; run over every module using
it: one pause was wrong, `test_two_moves_in_opposite_directions_one_with_typing`
paused before its project locks, now at `_save_typing()`; four races
are meant not to wait and say so: archiving before a move takes its
locks, a stale move refused before its pause, a project created before
an invitation activates, `delete_unlinked()` skipping a locked row; no
operation turned out not to lock), and the decisions (2): "Mark as
unread" takes the newest read notification that shows unread
(`lantern._to_mark_unread()`), none when only a cancelling pair is
read; an unread item trashed, made internal, moved to another project,
its person removed or the project limited pings who had it unread
(`announce.lantern_lost()`), a changed role or organization pings the
person (`access_changed()`); "Mark all as read" posts `until` (the
newest notification when shown, `lantern.newest()`) and on the page
with "Mentions only" `mentions`, the page's button only with something
unread; the API's `all` takes `until` (a `created_at`, to the
millisecond as the API gives it) and `mentions`, the CLI `--all
--until TIME [--mentions]` (0.102.0, the triage skill uses it). Decided
on the way: "Older" pages read all up to the newest when shown (the
cut-off is the person's newest notification, not the page's).

### Round 25 (2026-12-11): round 24's fixes

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `feb02071` (deployed): signing in, resets, sessions and locks; the
lantern's reading and pings; titles as mention texts; added to-dos across
merges, trashing, restoring and hiding. Every bug shown with a throwaway
test by the agents; the lines read again in this session. Held: the
dropped pending sign-in for a reset, single sign-on required and the app
turned off elsewhere (no loop, no code asked before a reset signing in);
every sign-in locking its sign-in rows first, never refused `NOWAIT`;
`SessionStore` raising on other errors; the help in both languages;
`until` (microseconds and offset kept, 400 without a time zone, the API's
millisecond rounded up, merged and revived notifications moved forward,
clients' `newest()` leaking nothing, old CLIs' `--all`); "Mentions only"
against forgotten mentions; `_to_mark_unread()`; `lantern_lost()` on
every way an item leaves sight, sent after the commit; `Race`'s
`waits=False` opt-outs; `doc_title()` on 23 edge lines, `_cut()`,
telling a title's mention once, 0038 (idempotent, newest version only),
`mention_title()` the same on create and update and as the pages; titles
of docs, messages and files in their pages, mails, pushes, the lantern,
search and the palette; `not_carried` over several carries, the hide,
show, hide adding, the lock order of 8e36a86c (no cycle).

**To fix**

1. Sign-in: a sign-in (code, Google, likely a passkey) waiting at
   `lock_sign_in()` for a deactivation goes on with the `User` read before
   the lock (`is_active` still true): allauth's `pre_login`
   (`accounts/adapters.py:104-106`) lets it in, its `Session` and
   `UserSession` are made after the deactivation's after-commit run, and
   after `activate()` the same browser is signed in again (within 30
   days); `activation.md`: what other requests made meanwhile goes too.
2. Sign-in: an invitee entering the code while the invitation is
   withdrawn (the account deleted) is a 500: `asked_before_reset()` reads
   `None` and goes on, `update_last_login` raises `NotUpdated`
   (`accounts/signin.py:205-215`; older than round 24).
3. Authenticator app (likely passkeys and moving into an organization
   too): turning it on while single sign-on becomes required keeps it:
   single sign-on is checked before `lock_own_sign_in()` only
   (`signin.py:442-461`); `sso.enforce_required()` removes them,
   `CalendarToken.renew()` checks again under its lock.
4. Sessions: a request still running with a session whose key a new
   sign-in of the same person cycled swallows the `UpdateError` (the row
   is gone) and Django's middleware sets the old cookie again, so the
   browser is signed out right after signing in (`accounts/sessions.py`).
5. Lantern: following an entry reads other entries of the same chain:
   `entry_items()` groups all of the person's notifications, read and
   unread, the menu its unread and read ones apart
   (`activity/lantern.py:165-197`, `508-541`); three batches A, B, C,
   B read alone: following A reads C too (round 24's risk at the 100
   limit, without it).
6. Added to-dos: an adding emptied by trashing (notifications forgotten),
   restored, then its list merged within `MERGE_AFTER` is carried as "not
   mailed yet" and `_tell_carried()` tells everyone
   (`items/operations.py:4142-4186`); `todos-from-text.md`: restored,
   nobody is told again.
7. Added to-dos: trashing a to-do moved to another project races a merge
   of its old list: `forget_emptied()` reads the event unlocked
   (`activity/notify.py:615`), `adding_left()` then counts against the
   trashed source and deletes a waiting notification `_tell_carried()`
   skipped as told: never told.
8. Mentions: removing a mention from a list's description forgets the
   adding's mention of the same person although a to-do still mentions
   them: `still_mentioned()` is asked only for other items' events
   (`notify.py:682`, `_telling()` at `747`; older than round 24).
9. Merging lists: a watcher of the target whose mention is edited out
   after the merge isn't told (before the merge they are, d6f51fb4):
   `told_anyway()` wants a subscription before the mention, but the
   to-dos came into the target at the merge (`notify.py:510-523`,
   `mails.py:548-563`).
10. Titles: lists' titles with a mention (API since a4673e88) show the raw
    syntax wherever `{{ item }}`, `str()` or `.title` names them: the
    list page's `<h1>` and `<title>`, the project page, the to-dos page,
    the merge form and its message, "Move to…", forwarding's choices,
    archived lists, the trash page, the stale mail, the lantern's and the
    push's batch titles and the mail subject of a moved batch.
11. Titles: the trash's messages ("… is in the trash for 30 days",
    `items/views.py:1567`, `files/library.py:434,513,530`) and "Share
    “…”" (`public_links/views.py:54`) show a mention's syntax: common for
    docs since 47796652.

**Risks** (not shown): turning the app off while a reset removes it (the
accepted 500); `push.send()` holding a device row during its HTTP calls
if inside a transaction; "Mark all as read" reading a notification
stamped before the newest shown but committed after it (`_tell()` stamps
before its commit); fixed sleeps in race tests outside `Race`
(`projects/test_access_locks.py:84`, `projects/test_locks.py:90`,
`items/test_stale.py:1433`); the importer's trashing pings nobody's tabs;
after chained merges `not_carried` counting a to-do moved in before the
first; `_tell_carried()` after the commit, unlocked, racing like 7;
`added_count()` per person; 0038 missing a first line with hand-escaped
syntax (until its next save); `copy_title()` cutting inside a mention
near 500 characters; `biwak todos update --title` not saying `@Ada`
mentions, no CLI commands for the other titles' PATCH.

**Questions**

1. Sign-in: a pending sign-in dropped because the app went away lands on
   "ask for a code" without a word, also right after typing the app's
   code. Say why? Recommended: yes.
2. Sign-in: a person deactivated while at the app's step gets the 403
   page and the pending sign-in stays (`/accounts/login/` sends back for
   15 minutes). Drop it too, with allauth's "account inactive"?
   Recommended: yes.
3. Authenticator app: the second tab turning it on goes back to the
   settings silently, its QR code maybe scanned. Say "An authenticator
   app is on already"? Recommended: yes.
4. Lantern: an unread item coming back (moved back, a list visible again,
   a client added back) pings nobody's tabs. Ping as `lantern_lost()`?
   Recommended: yes.
5. Lantern: following a row on Home (and to-do titles, due check-ins)
   reads the whole batch when its newest notification is a batch's (one
   "Assign…" of two to-dos). Read only the row's item? Recommended: yes.
6. Triage skill: name the notification's top-level `created_at` for
   `--until` (not the event's)? Recommended: yes.
7. Added to-dos: a client's skipped, unread notification (the list
   hidden for now) isn't "waiting" for a merge's carry, so it stays on
   the trashed source when nobody else waits. Count it as waiting, so it
   comes back with the to-dos? Recommended: yes.
8. Added to-dos (6): an adding emptied and restored before the merge:
   tell nobody, the target's watchers included? Recommended: yes.
9. Doc versions: the version list and page show stored labels and
   pre-0038 titles; read them with the doc as item? Recommended: yes.
10. Lists' titles: their forms don't offer `@` (messages' and files' do),
    so a mention made by the API shows as syntax there. Offer it?
    Recommended: yes.

**Decided** (2026-12-11, the user):

- Sign-in: a pending sign-in dropped because the app went away goes back
  to asking for a code without a word (1); a person deactivated at the
  app's step keeps the 403 page, the pending sign-in isn't dropped (2);
  the second tab turning the app on says "An authenticator app is on
  already" (3).
- Lantern: an unread item coming back into sight pings the tabs of who
  sees it again, without the item (4); following a row on Home, a to-do's
  title or a due check-in reads only that item (5); the triage skill
  names the notification's top-level `created_at` for `--until` (6).
- Added to-dos: a skipped, unread notification counts as waiting for a
  merge's carry and comes back with the to-dos (7); an adding emptied and
  restored before the merge tells nobody, the target's watchers included
  (8).
- Titles: doc versions' titles are read with the doc as item (9); lists'
  title fields offer `@` as messages' do (10).

Built (2026-12-11, `fix41-people`): to fix 1, a sign-in reads the person
again under their row after their sign-in rows
(`adapters.read_again()`, in `pre_social_login` and `pre_login`): one
deactivated while it waited is refused as an inactive account is
(allauth's "account inactive" page for a code and a passkey, "no active
account" for Google and Microsoft), shown with `Race` for code, Google
(first and again) and a passkey against a deactivation holding its
locks, not signed in after `activate()`; found on the way: a first
Google sign-in by address waiting there saved the person read before
(allauth connects the account with `user.save()`), active again. To fix
2, `ConfirmLoginCodeView` answers a code whose account was deleted while
it waited (an invitation withdrawn) as an address without an account,
back to asking for a code (shown with `Race` against
`withdraw_invitation()`). To fix 3, `signin.lock_own_sign_in()` returns
the person read again, and turning on the app or adding a passkey
refuses as the page does when single sign-on became required meanwhile.
To fix 4, `accounts.sessions.SessionMiddleware` answers a request whose
session ended meanwhile without setting its cookie (shown with another
tab's sign-in cycling the key mid-request). Decision 3: "An authenticator
app is on already", also when the page is opened again.

Built (2026-12-11, `fix41-titles`): To fix 10 and 11 at their cause,
`Item.shown_title` (what `{{ item }}`, `str(item)` and `|item_title`
show) reads the title through `mentions.title()` with the item, so
every page, form choice, message and mail naming an item shows `@` and
the name; `title` stays the stored syntax (forms, the API). The Python
naming items by `title` uses it: merging's intro, notes, choices,
message and its "changed meanwhile" error, the lantern's batch title,
line and subject (pushes and mails take them), "Share “…”", "Assign…"'s
intro, the history's lists, template lists' choices, the outbox admin,
`stale_todos`' lines; the public links' list reads it too.
`biwak/items/test_titles_shown.py` renders the pages named in the
findings (a list titled by the API with `@Bob`, a doc whose first line
mentions him) and fails on `](person:` anywhere in them, the trash's
messages, the merge, the stale mail and a moved batch. Decision 9:
`|title_for:item` on the doc versions' list and page. Decision 10:
lists' new, edit and copy forms offer `@` in the title (`form.mentions()`,
a new list `mentionable_new` with its switch), stored through the forms'
`safe_labels()` as messages'; decided on the way: the edit form's
description offers it too (it had an empty `data-mentions`, unlike a new
list's), a new list's `@` list follows its switch as a new message's;
no JavaScript changed. The risk: `biwak todos update --title` says that
`@Ada` mentions (CLI 0.102.1).

Built (2026-12-11, `fix41-mails`): to fix 6 with decision 8 (an
adding emptied, nothing of it left in its list, is noted on its event by
`forget_emptied()`, `emptied`, not in the API: a merge carries it only
for those still waiting and `_tell_carried()` tells nobody new, the
target's watchers neither), 7 (`forget_emptied()` locks the events'
rows, then reads them, as `forget_mentions()` and `_carry_additions()`;
shown with `Race`, the trashing paused at `adding_left()`: the merge
waits), 8 (a list's own `added_todos` events aren't among those a
removed mention of its texts forgets, `_telling()`: the adding tells of
its to-dos' mentions only; also the target's for a carried adding), 9
(a carry stores `carried_at`, not in the API; `told_anyway()` counts
watching the target up to then, so a mention edited out, or its to-do
out of sight, tells a watcher since the adding alike before and after
the merge, both orders tested) and decision 7 (a skipped, unread
notification of an active person waits for the carry, whatever their
mails). Decided on the way: "emptied" is judged by the to-dos in the
list, whoever sees them (as `adding_left()`'s hidden-for-now case,
`mails.left_in_list()`), and stays once set ("restored or moved back,
nobody is told again"); for 8 the list's adding is left out rather than
asked `still_mentioned()`, since its `mentioned` never comes from the
description (a client's list hidden for now would otherwise lose it).
The events' rows are documented as locked after the projects' and
items' locks, in ID order (`notifications.md`). Not closed: the risk of
`_tell_carried()` after the commit, unlocked; `forget_mentions()` and
`forget_emptied()` in one trashing lock their events in two passes, each
in ID order, not one.

Built (2026-12-11, `fix41-lantern`): to fix 5 (shown with the A, B, C
moves of two to-dos each, 8 minutes apart, B read alone: following A
read C too), `entry_items()` chains on the notification's side of the
menu, the unread ones with the read ones of items still unread or the
read ones of items read, after `wanted()`; and the decisions: 4,
`announce.lantern_found()` (and `lantern_moved()` for both ways, the
same comparison as `lantern_lost()`) on a restore, a list or item shown
to clients again, a move to another project or list, a person added
back to the project and a project open to all staff again (the
importer's first run 1,708 queries); 5, rows outside the lantern
(`unread_by_item()`: Home, to-do titles, due check-ins, bookmarks) post
to `/lantern/<id>/item/` (`lantern_open_item`), which reads only the
notification's item, the lantern's entries still read their entry; 6,
the triage skill names the notification's top-level `created_at` (CLI
0.102.1). Left as it was: merging projects moves items without a
lantern ping either way (not checked here).

**Left open after building** (2026-12-11), questions for the next
round: the copy form's `@` list offers the source list's people while a
copy's title mentions nobody (keep it, tell on copy, or drop `@` there?);
the lantern page without "Unread" still chains read and unread
notifications into one entry, which following reads as the menu chains
them (match the page to the menu?). Risks: merging projects pings no
lantern; `_tell_carried()` after the commit, unlocked; one trashing locks
events twice in ID order, in `forget_mentions()` and `forget_emptied()`.

**Decided** (2026-12-11, the user): the lantern page groups its entries
as the menu does, unread and read apart, also without "Unread"; the copy
form's `@`: the best UI (decided by the user, chosen while building): it
stays, so a copied mention shows as a name, not syntax; a mention picked
in the copy form that the source's title didn't have is told as in a new
list's title, the copied ones aren't (copying a template doesn't tell
anybody again).

Built (2026-12-11, `fix42-lantern-page`): the lantern page groups its
entries as the menu, unread and read apart, also without "Unread" and on
"Older" pages (shown with the A, B, C moves of `fix41-lantern`, B read
alone: the page showed one entry of all six to-dos; now A and C unread,
B read, and following A or C reads only it). The menu and the page share
`lantern.entries()` (`by_item()` on each side); the page's sides come
from `unread_items()`, the same as `entry_items()`: an item with an
unread notification on another page has its read ones on this page on
the unread side, so following them reads what the menu would. The API's
listing and the CLI's `biwak lantern` list notifications flat (the CLI
rows per item, read and unread of one item together, as the menu), left
as they are.

Built (2026-12-11, `fix42-copy-title`): the copy form's `@` with the
decision: `copy_list()` records the copy's title mentions on its
`created` event with the list's own title as the text before
(`mentions.update()`), so a mention picked in the copy form that the
list's title didn't have is told, to the people who see the copy in
its project (internal or shown to clients), and the copied ones aren't,
nor the description's; nothing into or from a template (a template's
mentions tell nobody, copying one tells nobody again). The copy form's
`@` list stays the list's (the people who see it): the target project
is chosen in the same form and the list doesn't follow it, so telling
decides by who sees the copy; "From a template…" knows its project, its
`@` list is a new list's there (`mentionable_new`, following its
switch). The API's `title` for a copy goes through `mention_title()`
for who sees the copy, the list's title as `previous` (`@Dan`
resolved, new mentions told), no longer `safe_title()`; `biwak lists
copy --title` says so (CLI 0.102.2). The risk closed: `copy_title()`
cuts for " (copy)" before a mention, never inside its syntax.
`biwak/items/test_copy_mentions.py`.

### Round 26 (2026-12-11): round 25's fixes and reading from mail

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `762c0013` (`main`, not deployed: production at `feb02071`): signing
in, single sign-on and sessions; the lantern's reading and the `?read=`
links; titles with mentions; added to-dos across merges. Every bug shown
with a throwaway test by the agents; the lines read again in this
session. Held: `read_again()` for code, Google and a passkey, the app's
step during a deactivation, the new `SessionMiddleware` (sign-out, a
sign-in cycling its key, messages, websockets), `lock_active()` for
tokens, calendar links and devices; `lantern_found()`/`lantern_moved()`,
tokens of another person, tampered, deleted or merged notifications,
HEAD and the API reading nothing; `shown_title` showing clients labels
as comments do, every mail, push, digest, calendar and lantern title
read with its item, no `|safe` on titles; an emptied adding restored
then merged telling nobody, `forget_emptied()`'s lock, `_telling()`
without the list's own adding, the API hiding the events' marks.

**To fix**

1. Reading from mail: an open redirect. A signed-in person opening
   `//evil.example/?read=x` is redirected to `//evil.example/` (any
   token, valid or not): `reading.middleware` redirects to
   `request.path` (`activity/reading.py:96-100`); Django's
   `escape_leading_slashes` (CVE-2018-14574). Not deployed.
2. Reading from mail: a batch's own link reads nothing once its newest
   to-do was read alone (its link, Home, its title): the token names the
   newest notification, `entry_items()` then picks the read side
   (`mails.py:722`, `push.py:287`, `lantern.py:200-202`); the older
   to-dos of the batch stay unread.
3. Passkeys: allauth's rename page (`/accounts/2fa/webauthn/keys/<pk>/
   edit/`, through `include("allauth.urls")`, linked nowhere) takes no
   lock; waiting for a sign-in reset, its `save()` inserts the deleted
   passkey again (round 23: one's own request is refused meanwhile).
4. Added to-dos: moving several to-dos added from text locks their
   addings' events per to-do, not in ID order (`activity/notify.py:
   591-599`), and deadlocks against a merge of their old list locking
   them in ID order (`items/operations.py:4175-4180`).
5. Added to-dos: `_tell_carried()` after the merge's commit, unlocked
   (round 25's risk): a trashing committing meanwhile marks the adding
   emptied, `notify()` still writes the target's watcher's notification,
   mailed after a restore (`items/operations.py:4212-4246`).
6. Titles: the palette (search and bookmarks) shows a list's title with
   the mentions' stored labels, not current names (`palette/queries.py:
   101,187`, `plain_title()` without the item).
7. Titles: the feed's "moved … to <list>" and merge lines and a moved
   batch's mail line show the list's current title with stored labels
   (`activity/feed.py:436-441,476-487`, `_event.html:155,186-190`,
   `mails.py:226`).

**Risks** (not shown): the redirect's decoded `request.path` (`%3F`,
`%23`); two-factor setup, single sign-on and the passkey offer keeping
`?read=` in `next`; a batch's link reading files chained into the entry
after the mail; confirming with a passkey during a reset (the accepted
500); `sso.enforce_required()` against the passkey rename; connecting a
Google or Microsoft account unlocked (harmless while resets keep them);
`_tell_carried()` racing a mention edited out (the mail filters it, the
lantern and pushes not checked); chained merges and a watcher who
unsubscribed from the last target; the importer trashing without
`forget_left()`; `str(item)` costing queries since 5fd7a20d (about two
per row with a mention); `title_text` without an item still looking up
people (its docstring says not); escaped mention syntax in a title
shown as written.

**Questions**

1. Reading from mail: a batch's link whose newest to-do was read: read
   what's still unread of the batch mailed? Recommended: yes.
2. Reading from mail: a batch's link reads only what the mail or push
   told about, not files chained into the entry since? Recommended:
   yes.
3. Reading from mail: a token still reads after its person lost access
   and got it back (no expiry)? Recommended: yes, it reads only what
   they see again.
4. Passkeys: allauth's rename page: turn it off (404) or offer renaming
   on the settings page under the lock? Recommended: off.
5. Authenticator app: turning it off while a reset removes it is a 500
   (`DeactivateAppForm`, `record_usage()`): accepted as confirming is
   (2026-12-10)? Recommended: yes.
6. Merging lists: a watcher made by the merge counts for a carried
   adding only if they watched the source before the adding (as
   `carried_from`)? Recommended: yes.
7. Copying lists: "a list of that name" for " (copy)" compares shown
   titles (mentions by person, not label)? Recommended: yes.
8. Search: matches the mention syntax ("person", a person's ID, the old
   label) and not the current name; a client can find what mentions a
   person shown to them as "Someone at …" by ID. Match what the page
   shows? Recommended: yes.

**Decided** (2026-12-11, the user, all as recommended): a batch's link
whose newest to-do was read reads what's still unread of the batch
mailed (1), only what the mail or push told about, not files chained
into the entry since (2); a token still reads after its person lost
access and got it back (3); allauth's passkey rename page is turned off
(4); turning the app off while a reset removes it is accepted as
confirming is (5); a watcher made by a merge counts for a carried adding
only if they watched the source before the adding (6); " (copy)"
compares shown titles, mentions by person (7); search matches what the
page shows, never the mention syntax (8).

Built (2026-12-11, `fix43-people`, `fix43-lantern`, `fix43-mails`,
`fix43-titles`): to fix 1, `reading.middleware` redirects to
`escape_leading_slashes(escape_uri_path(request.path))`, so `//`, `///`
and `/\` stay on the site and `%3F`/`%23` stay in the path (the risk
shown); 2 with decisions 1–3, a batch's token signs the newest
notification's ID with the batches' IDs and reads those batches'
notifications up to it, still unread or not, nothing chained in since,
no bookmarked item (an entry of its own, as in the lantern; chosen on
the way); old batch tokens read nothing (none sent: not deployed); 3
with decision 4, the rename page answers 404 (the other allauth pages
through the include checked: nothing else of the kind); decision 5 in
`two-factor.md`; 4, `forget_left()` locks all its to-dos' addings'
events at once in ID order (`_lock_addings()`), closing round 25's two
passes too; 5, `_tell_carried()` runs in its own transaction holding
the event's row, reading `emptied` and who to tell under it (covers the
mention edited out); decision 6, `carried_at` taken before the merge's
subscriptions and `_tell_carried()` telling only the mentioned and
`told_anyway()`'s; 6, the palette's hits and bookmarks use
`shown_title`; 7, the feed's, the timeline's and the mails' move and
merge lines read the lists' titles for their reader
(`feed.shown_titles()`), the API's stay stored; decision 7,
`copy_title()` compares by `_title_key()` (case, mentions by person);
decision 8, the eight text indexes rebuilt with mentions reduced to
`@Label` (`search` 0002), current names matched through `Mention` rows
where the searcher reads them (`named()`, `mentioning()`), excerpts
rendered with the item.

**Left open after building:** a stored label still matches for a
searcher who reads the current name (stopping it would need the label
per mention); mentions without a `Mention` row (typed by hand, or of a
person who couldn't see the item then) are found by their label only;
search queries in the test database take seconds of PostgreSQL JIT
(older than this round).

**Decided** (2026-12-11, the user): a stored label keeps matching for
searchers who read the current name (`search.md`); the tests turn
PostgreSQL's JIT off (`settings.py`, `-c jit=off` when `TESTING`):
`biwak.search.test_search` went from four minutes to one.

### Round 27 (2026-12-13): round 26's fixes and the UI review

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `bbbea71d` (`main`, deployed): reading from mail and the lantern;
to-dos over time (added to-dos, merges, the completed row staying 5
seconds); search and titles with mentions; what the UI review of
2026-12-13 changed in behaviour. Every bug shown with a throwaway test by
the agents; the lines read again in this session. Held: the `?read=`
redirect, batch tokens, HEAD and the API reading nothing, `next` kept
through sign-in, two-factor setup and single sign-on; the passkey rename
page's 404; merged created-and-assigned rows never pairing what a client
can't see, reading and "Mark as unread" on the whole item;
`_lock_addings()`, the importer trashing through `forget_left()`,
`_tell_carried()` under the event's lock, chained merges, `copy_title()`;
search never leaking a current name a client reads as a label, all eight
indexes used, the feed's and mails' move lines; Home's counts through
`visible_to`, "Not a member", the clients' badge, tab and banner gone
for clients (palette, feed filter, card), staff mails still saying
"Clients can see this.", the Heather migration, the manifest's hash.

**To fix**

1. Digests: a client's digest still marks to-do rows and short entries
   "[Visible to clients]" (text and HTML; `mails/_digest_todos.txt:2`,
   `_digest_todos.html:8`, `mails/digest.txt:13`, `digest.html:32`;
   `digest.py:47`, `mails.py:867`), against 758eac0c/50ae0dd2.
2. Lantern: every assignment within the minute pairs with the creation
   (`lantern.py:311,337-347`, not popped as `feed._created_with()`
   does): two rows "added it and assigned …".
3. Lantern, batch mail and push: assigning oneself several to-dos with
   "Assign…" says "assigned people to 2 to-dos" (`lantern.py:405-414`,
   `assigned_line()`), not "took on" (feed.md, 2026-12-13).
4. API: `mentioned` true on a paired assignment that doesn't mention the
   person (`lantern.py:347`), an entry `?mentions=true` leaves out.
5. Search: an item found by a comment's mention of a renamed person gets
   no excerpt; the comment is picked by its raw syntax
   (`search/queries.py:344-352`), also preferring an old comment matching
   only the syntax.
6. Search, palette: copies (lists, messages, docs, files, projects from
   templates) have no `Mention` rows (`items/operations.py:3466-3472,
   4480-4546`), found by the stored label only, though their pages show
   the current name (see question 9).
7. Palette: an escaped mention in a title (`\[@Bob](person:N)`) matches
   by `item__title__contains` when the description mentions the person
   (`search/queries.py:137-150`). Rare, API only.
8. To-dos: reopening "in place" puts the to-do at the end of its group
   (`items/operations.py:2128`): others and a reload see it moved.
9. To-dos: dragging next to a row completed a moment ago counts it as
   the neighbour (`todos.js:45-62`, `_index_among()`): one off.
10. To-dos: the row completed a moment ago can be dragged and selected
    for 5 seconds; moving it is a `BadRequest` (`items/views.py:763`)
    and reloads the page without a word.
11. Merging lists: one person who unsubscribed (or whose address bounces)
    makes the merge tell the target's watchers about an old adding:
    any `SKIPPED_UNREAD` counts as waiting (`items/operations.py:
    4194-4204`); round 25's decision 7 meant a list hidden for now.

**Risks** (not shown): the completed row's JavaScript against live
updates: a row reopened from the completed section gone until the next
update (`live.js:281-282,324-328`), toggled rows reordered by index
(`live.js:345-346`), others' changes in the 5 seconds lost until the
next update, the same `#todo-N` twice after a refresh, Shift+x during
the collapse (`celebrate.js:87-88,164-173`), emptied headings left on
pages without live updates, the keyboard's current row lost; the lantern
page's creation on the next page or past `MENU_READ`, the project page's
8 events cut between a creation and its assignment, the timeline hiding
a second self-assignment within the minute, `unread_counts()` counting
the hidden creation; allauth's passkey remove page unlocked (a second
mail during a reset); `client_badge` without a request treated as staff;
neutral labels and address labels from before round 7 in the index; the
palette's 20 cut by the stored title; a deleted last commenter on a
message row.

**Questions**

1. Lantern: only the first assignment within the minute pairs with the
   creation, as the feed? Recommended: yes.
2. "Assign…" of oneself reads "took on 2 to-dos" in the lantern, push
   and mail subject? Recommended: yes.
3. Mails and digests say the lantern's one line ("added it and assigned
   you") for a creation and its assignment? Recommended: yes.
4. Pushes and bookmarked items in the lantern say the merged line too?
   Recommended: yes.
5. The API's `mentioned` stays the notification's own? Recommended: yes.
6. The timeline's "Ada removed Ada": its own wording? Recommended: yes,
   "dropped it" or similar (wording yours).
7. A repeating to-do completed and reopened within the 5 seconds: take
   the next one back? Recommended: yes.
8. A reopened row stops being `is-toggled` once the server answered
   (covers the live-update risks)? Recommended: yes.
9. Copies get `Mention` rows silently (nobody told)? Recommended: yes.
10. Merging: only the hidden-for-now skip counts as waiting?
    Recommended: yes.
11. The clients' eye on Home's rows and the projects page leaves out
    clients who left, as `client_members()`
    (`projects/overview.py:142-144`)? Recommended: yes.
12. A client's CLI hides `[clients]` outside `--json`? Recommended: yes.
13. Check-in page: "Edit answer" once answered; a paused check-in
    offering no "Answer"? Recommended: yes to both.
14. A project with only check-ins says "No to-do lists, messages, docs
    or files yet.": mention check-ins? Recommended: yes.
15. Feed subjects read with current names, as the move lines?
    Recommended: yes.
16. The API and CLI get a shown title (mentions as names) for search
    results? Recommended: yes, the CLI printing it.

**Decided** (2026-12-13, the user): all of a minute's assignments join
the creation's one line ("added it and assigned you and Dan"), not only
the first (1, to fix 2); "Assign…" of oneself reads "took on 2 to-dos"
in the lantern, push and mail subject (2); mails and digests (3), pushes
and bookmarked items (4) say the lantern's one line; the API's
`mentioned` stays the notification's own (5); unassigning oneself reads
"gave it up" in the timeline (6); a repeating to-do reopened within the
5 seconds keeps the next one, as "One series" decided (7, no change); a
row completed or reopened here stops being skipped by live updates once
the server answered, the completed row still staying 5 seconds (8);
copies and projects from templates get their `Mention` rows silently,
nobody told (9); a merge counts only the hidden-for-now skip as waiting,
not unsubscribing or a bouncing address (10); the clients' eye leaves
out clients who left (11); a client's CLI hides `[clients]` outside
`--json` (12); the check-in page says "Edit answer" once answered and
offers no "Answer" while paused (13); a project with check-ins isn't
empty (14); feed subjects show their titles' mentions with current names
(15); the API's search results get a shown title, which the CLI prints
(16).

Built (2026-12-13, `fix44-lantern`, `fix44-todos`, `fix44-search`,
`fix44-clients`): to fix 1, a client's digest without the clients'
marker (`to_client`); 2 with decision 1, the creation and every
assignment of its minute one line on the newest assignment
(`mails.join_creations()`; the feed's `_created_with()` joins all of
them too), the assignees joined with ", " as other assignment lines
("assigned you, Dan"; chosen on the way); 3, `assigned_line(took_on=)`
in the lantern's batch and the batch mail (self-assignments are never
pushed: the push part is moot); 4, `mentioned` the notification's own,
the menu's mention from `shows_mentioned`; decisions 3 and 4 through
`mails.joined_lines()` and `lantern.prepare_joined()` (joined only for
whoever got the creation's notification); decision 6, "gave this up" in
the timeline; 5, `hits()` picks the comment as the searcher reads it; 6
with decision 9, `mentions.copied()` for copied lists, to-dos, messages,
docs, files and projects from templates; 7, titles matched for unescaped
mentions only; decision 15, feed subjects through `title_for`; decision
16, the search API's `shown_title`, printed by `biwak search`; 8,
`reopen()` keeps the stored position, the end only when it's taken; 9
and 10, the row completed a moment ago loses `data-todo` (no grip, not
selectable, drags place by the open rows), a refused drag answers with
`refused_drag()`; decision 8, `is-toggled` ends with the server's
answer, the staying row without `id` and `data-live`, `updateChildren()`
placing rows after their predecessor (the round's live-update risks);
11 with decision 10, only a source list hidden at the merge makes a
skipped notification wait; decisions 11–14, the clients' eye without
clients who left, a client's CLI without `[clients]` (`X-Biwak-Client`
on the API's answers), "Edit answer" and none while paused, check-ins
making a project not empty. CLI 0.102.5.

**Left open after building:** pages without live updates keep a heading
whose rows all collapsed until a reload; a row reopened from the
completed section stays there for its own tab until another change or a
reload; the feed still says "removed Ada from …" where the timeline says
"gave this up"; a paused check-in's older occurrences still offer
"Answer"; check-in questions and folders store no `Mention` rows for
their titles (older than this round); the agent skills biwak-triage and
biwak-weekly-summary mark "[clients]" also for a client (question); the
new browser tests ran first in CI.

**Decided** (2026-12-13, the user): several assignees in the joined line
stay joined with ", " ("assigned you, Dan"); the agent skills
biwak-triage and biwak-weekly-summary leave out "[clients]" when the
user is a client (`is_client` from `biwak me --json`), CLI 0.102.6.

### Round 28 (2026-12-13): round 27's fixes

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `6a304729` (`main`, not deployed: production at `bbbea71d`): the
joined creation-and-assignment lines; to-dos over time (reopening,
positions, the completed row, merges); search, mentions and copies;
clients and check-ins over time. Every bug shown with a throwaway test
by the agents (the to-dos page's "undefined" read in the script); the
lines read again in this session. Held: clients' filtering of joined
lines, reading and "Mark as unread" on the whole item, pushes, the API
and CLI's raw notifications; `reopen()`'s positions from every entry
point (renumbering, groups deleted, merges, copies, the repeating next
one, concurrent reopens), `refused_drag()`, `next()` around id-less
rows, Shift+x during the collapse, `leaving()`; copies' silent rows
telling nobody (also after edits), found by current names by staff and
clients, moved or made internal following the page, `UNESCAPED_SQL`
against `mentions.matches()`, feed subjects; `X-Biwak-Client` per
request from the token's person, externals `0`, mails to clients
without the marker, the clients' eye, "Edit answer", the empty project,
`due()` without paused, trashed or internal questions.

**To fix**

1. Feed and project page: a to-do taken on, given up and taken on again
   within the minute reads as unassigned: every assignment of the minute
   joins the creation's line (`activity/feed.py:814-833`), below the
   newer removal.
2. Timeline: the same shows only "Ada gave this up"; `_with_creation()`
   hides every self-assignment by the creator within the minute
   (`activity/timeline.py:582-591`); assigned to Bob then taken on
   shows only "Ada assigned Bob".
3. Mails, digests, lantern: the joined line sits at the newest
   assignment's place (`activity/mails.py:263`), after a comment or edit
   made in between.
4. Lantern page and menu: the joined line split by a page's edge
   ("assigned you." here, "added it." on the next) or `MENU_READ`'s
   cut (`lantern.py:642,821`; `prepare_joined()` only for bookmarks and
   pushes).
5. Merging lists: round 27's "hidden at the merge"
   (`items/operations.py:4180-4194`) loses an unread notification
   skipped while the list was hidden or trashed and shown or restored
   before the merge, and counts a client removed from the project as
   waiting (the target's watchers told).
6. To-dos page and Home: completed then reopened in place, a row gets
   `data-select-row="undefined"` (`_due_row.html:2` has no `data-todo`,
   `celebrate.js:69-74`); the selection bar then answers 404 for the
   whole selection.
7. CLI: a client still gets "Clients can see this …" on stderr
   (`todos.py:894`, `checkins.py:146`, `files.py:570`,
   `notifications.py:94`; before any request on `--visible`:
   `files.py:361,533`, `messages.py:141`).

**Risks** (not shown): `prepare_joined()` building names twice (25, 29,
33 queries for 1–3 bookmarked joined to-dos, 21 without); `_names()` in
the user table's order, not the assignees'; "Assign…" within the
creation's minute joined in the digest only; a creation and assignment
across the digest's midnight; someone else reopening my just-completed
row shows it twice for up to 5 seconds (`live.js:336-343`); reopening
from the completed section leaves a server-rendered "All done."
(`celebrate.js:162`, `openRows()`); a row reopened in place where the
server put it at the end, a drop next to it then going to the end; a
drag waiting for the lock moves a to-do completed meanwhile
(`_read_again()` doesn't check completion); a completion during a live
update missing from the completed section until the next; answers'
titles (their question's) without `Mention` rows; a deleted person's
mention showing a raw pre-round-7 address label; an old CLI printing
`[clients]` to clients, a new CLI against an older server; the admins'
all-projects page counting client organizations by `is_active`.

**Questions**

1. The joined line at the creation's place, as the feed? Recommended:
   yes.
2. People unassigned again within the minute left out of the joined
   line (lantern, mails, pushes, feed)? Recommended: yes.
3. The timeline hides only the self-assignment made with the creation?
   Recommended: yes.
4. The lantern page looks up a creation beyond its edge; the menu's
   `MENU_READ` cut accepted? Recommended: yes.
5. Merging: why a notification was skipped stored (hidden for now or
   not) and the carry deciding by it? Recommended: yes.
6. Pausing and resuming a check-in tell subscribers "Ada changed it."
   (`checkins/operations.py:364,378`, `EDITED` not silent): silent?
   Recommended: silent.
7. Resuming: an occurrence asked before the pause due again (Home, the
   project page, `me/checkins/due/`, `biwak checkins due`)? Recommended:
   no.
8. A paused check-in answered through the mail's link, the API, the CLI
   and replies by mail? Recommended: still allowed (answering late is
   fine; only the header stops offering it).
9. The biwak-from-mail skill leaves out "whether clients can see it" for
   a client? Recommended: yes.
10. Reopened in place where the server put it at the end: its own tab
    moves it there? Recommended: yes.
11. A mention typed into a copy that already mentions the person stays
    silent, as in originals? Recommended: yes.
12. Questions', folders' and answers' titles get `Mention` rows (silent
    for answers' copied titles)? Recommended: yes.

**Decided** (2026-12-13, the user): the joined line at the creation's
place (1); people unassigned again within the minute left out of it (2);
the timeline hides only the self-assignment made with the creation (3);
the lantern page looks up a creation beyond its edge, the menu's
`MENU_READ` cut accepted (4); merging counts every skipped, unread
notification of someone who sees the source now as waiting (no reason
stored; unsubscribing counts again, a person who left doesn't; replaces
round 27's decision 10) (5); pausing and resuming a check-in are silent
(6); an occurrence asked before a pause isn't due after resuming (7); a
paused check-in can still be answered through the mail's link, the API,
the CLI and replies by mail (8, no change); the biwak-from-mail skill
leaves out whether clients can see it for a client (9); a to-do reopened
in place whose position was taken moves to where the server put it in
its own tab too (10); a mention typed into a copy of a person whose
mention was only copied tells them: copied mentions don't count as
known (11, not as recommended); questions', folders' and answers' titles
get `Mention` rows, silent for answers' copied titles (12).

Built (2026-12-13, `fix45-lantern`, `fix45-todos`, `fix45-mentions`,
`fix45-checkins`): to fix 1–4 with decisions 1–4, `feed.joined_with()`
for the feed, lantern, mails, digests and pushes: joining stops at the
first removal within the creation's minute (`feed.removals()`, one
query), nobody taken off again is named ("Ada added it." when nobody is
left), the line at the creation's place; the timeline hides only the
creator's first self-assignment of the minute, before any removal and
not given up again; the lantern page looks up a creation beyond its
edge (`_to_creations()`), the menu's cuts (30 read, 100 unread) stay;
lines built once (24/26/28 queries), names in the order assigned; to fix
5 with decision 5, a skipped, unread notification waits when its person
sees the source or the target now (the target kept for round 25's
decision 7; chosen on the way); 6, `movable()` restores each attribute's
own value; decision 10, a reopen in place answers 204 with
`X-Biwak-Moved: end` and the tab fetches the page as for a live update;
the risks: a staying row replaced by someone else's reopened one
(`data-staying`), reopening clears any "All done.", the page's drag and
the API's move refuse a to-do completed while waiting for the lock;
decision 11, `Mention.copied`, a typed mention of a person whose only
mention was copied tells them and makes the row known; decision 12,
questions' and folders' titles store and tell mentions as other titles
do, answers carry the question's silently (`mentions.carried()`), a
backfill (activity 0038) for titles with mentions; to fix 7, a client's
CLI prints no "Clients can see this …", `--visible`'s warning after the
answer (`core.warn_clients()`); decision 6, `Action.PAUSED` and
`RESUMED`, silent, in the feed; decision 7, `Question.resumed_at`,
`due()` only since then; decision 9, the biwak-from-mail skill. CLI
0.102.8.

**Left open after building:** someone else's reopened row replacing my
staying one drops the keyboard's current mark; a completion during a
live update missing from the completed section until the next one;
someone assigned and taken off within the minute still gets the
assignment's push ("Ada added it."); the menu's cut of 100 unread
(written as accepted, to confirm); questions resumed before this change
keep the old "due" until paused and resumed again (no backfill);
question and folder title fields offer no `@`; answers' copied rows on a
question moved to another project not checked; "Assign…" joined in the
digest only; a creation and assignment across the digest's midnight.

**Decided** (2026-12-13, the user): the menu's cut of 100 unread is
accepted as the 30 read are; someone assigned as a to-do was created and
taken off again within the minute gets no push (built:
`push.taken_off_again()`, marked skipped). Deployed the same day
(`0fcbdada`, rounds 27 and 28).

### Round 29 (2026-12-13): round 28's fixes

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `52158e43` (`main`, deployed): the joined creation-and-assignment
lines; to-dos over time (reopening, the completed row, drags, merges);
mentions and search; check-ins over time and clients through the CLI.
Every bug shown with a throwaway test by the agents (4 and 5 of the
to-dos read in the scripts); the lines read again in this session.
Held: `removals()`, `left_out` for removals by anyone, taken off and
assigned again, assigning and unassigning in one edit, clients'
filtering of joined lines; `reopen()`'s `to_end` and the 204 only in
place, `movable()` on Home and the to-dos page, `data-staying` against
fresh ids, the drag endpoints' `open_only`, the merge's `seeing`;
`update()`'s known set for copies (typed again told, copies of copies),
`carried()` on create, update and rename, copied rows never in
`forget_mentions()`, 0038 on a new database; `PAUSED`/`RESUMED` silent
and client-filtered, `resumed_at` from every entry point, answering a
paused check-in everywhere, `X-Biwak-Client` and `warn_clients()` at
every call site, the skills' `[clients]`.

**To fix**

1. Lantern page: to-dos created and assigned interleaved within the
   minute still split a creation from its assignment across pages:
   `_to_creations()` looks up creations only for the page's own rows,
   not for the assignments it adds (`activity/lantern.py:831`).
2. Lantern and mails: assigned and mentioned at the creation, taken off
   within the minute, a person reads "assigned you (and mentioned you)":
   the mention moves onto the assignment's notification
   (`items/operations.py:1421-1444`), so there's no creation
   notification to join (`activity/mails.py:262-297`). Expected "Ada
   added it (and mentioned you)."
3. Pushes: in that case the mention isn't pushed:
   `taken_off_again()` drops the whole notification
   (`activity/push.py:268-305`), mention included (since 52158e43).
4. Project page: the 8 latest events are cut before joining
   (`projects/views.py:830`, `with_assignments()` at 839): "Ada assigned
   Bob" without its creation (round 27's risk).
5. To-dos: a single to-do's move (the page's `todos/<pk>/move/`, "Move
   to…", the API's `todos/{id}/move/`) moves a to-do completed while
   waiting for the lock: `move_todo()` calls `move_todos()` without
   `open_only` (`items/operations.py:2161-2164`); bf977ff6 covered the
   drags only.
6. To-dos: "All done." appears while a to-do reopened from the
   completed section is open: `openRows()` counts only `.wb-todolist`
   (`celebrate.js:41-44,152,167-172`), not `#live-completed` (read).
7. Mentions: the next to-do of a repeating one gets no `Mention` rows
   (`_create_next()`, `items/operations.py:1985-2070`): found by the
   stored label only, and typing the person again tells nobody.
8. Mentions: an answer keeps a typed mention row after the edit drops
   it while the question's title still mentions the person; renaming
   the question then leaves it (`carried()` deletes only `copied` rows,
   `activity/mentions.py:664-673`).
9. Check-ins API: questions' titles are stored as sent (`checkins/
   api.py:229-249` and the PATCH): an address as a mention's label,
   `@Bob` not resolved, unlike the form (`checkins/forms.py:117-131`)
   and other titles' `mention_title()`.
10. Import: every imported check-in shows "<Basecamp creator> paused
    <question>" in the feed and on the project page
    (`importer/importer.py:5190`, `pause()` in the creator's name since
    674a484c; before "edited", misattributed as well).
11. Check-ins: unarchiving a project or restoring a question makes an
    occurrence asked before due again, weeks old (`due()` looks at
    `resumed_at` only, `checkins/operations.py:1179-1218`).

**Risks** (not shown): the API's lantern list joining though it never
shows the line (a query); the timeline's minute from `item.created_at`,
the feed's from the event (imported dates); a to-do moved to another
project within the minute, its assignment there without the creation;
a row reopened from the completed section while a live update replaces
`#live-completed` gone until a reload (`live.js:281-282,329`); a staying
row reopened after someone moved the to-do left in the old place;
restoring an open to-do keeping a taken position; `data-staying=""` on
rows without id; 0038 loading today's models (a database restored from
before it, migrated later); `update_folder()`'s and `update_answer()`'s
`previous` read before the lock; withdrawing an invitation counting
copied mentions; a question mail's retry dropped by a pause and resume
meanwhile (`_not_due()`); the question page's "Hasn't answered yet" for
the occurrence before a pause; editing and pausing in one PATCH two
events. Test databases migrated between 2582ccc8 and 7d844d69 stop on
activity 0038's history: dropped and made again.

**Questions**

1. Import: the importer's pause recorded as the importer's own
   ("Biwak paused …", as `importing(noted=…)`) or no line at all?
   Recommended: the importer's own.
2. Unarchiving a project or restoring a question: occurrences asked
   before aren't due, as after resuming? Recommended: yes.
3. A pause that skipped no scheduled date (paused and resumed on the
   same day after the question went out): today's question stays due?
   Recommended: yes (`resumed_at` only when a date was skipped).
4. Someone subscribed only by an assignment taken back within the
   minute gets no mail and no lantern entry either, as no push?
   Recommended: yes.
5. The menu joins an unread assignment with a creation already read;
   the unread lantern page shows the assignment alone: accepted?
   Recommended: yes.
6. The next to-do of a repeating one gets its mentions as a copy's
   (silent `copied` rows)? Recommended: yes.
7. An answer's typed mention row that the edit dropped goes back to
   `copied` while the title still mentions the person? Recommended: yes.
8. The API resolves `@Ada` and makes labels safe in questions' and
   folders' titles, as in lists'? Recommended: yes.
9. The weekly-summary skill tells a client the post is visible to the
   project's clients (not "internal")? Recommended: yes.
10. The triage skill lists check-ins waiting for an answer under "act"?
    Recommended: yes.
11. Merging: a skip by unsubscribing of a person without mails counts as
    waiting? Recommended: no, as their unread doesn't (round 22).
12. Merging: a skipped, unread notification makes its adding wait at
    every later merge, at any age: an age limit? Recommended: yes, the
    limit yours.
13. The to-dos page (no live updates): a to-do reopened where its
    position was taken moves to the end there too (fetching the page)?
    Recommended: yes.

**Decided** (2026-12-13, the user): all as recommended: the importer's
pause is its own ("Biwak paused …") (1); unarchiving or restoring makes
earlier occurrences not due, as resuming (2); a pause that skipped no
scheduled date keeps today's question due (3); someone subscribed only
by an assignment taken back within the minute gets no mail and no
lantern entry either (4); the menu and the unread page may differ (5,
no change); the next to-do of a repeating one gets its mentions as a
copy's (6); an answer's typed row dropped by an edit goes back to
`copied` while the title mentions the person (7); the API resolves
mentions and makes labels safe in questions' and folders' titles (8);
the weekly-summary skill tells a client the post is visible to the
project's clients (9); the triage skill lists check-ins waiting for an
answer under "act" (10); a skip by unsubscribing of a person without
mails doesn't wait (11); a skipped, unread notification waits only for
7 days from the adding, at every merge (12); the to-dos page moves a
to-do reopened where its position was taken to the end too (13).

Built (2026-12-13, `fix46-mentions`, `fix46-todos`, `fix46-checkins`,
`fix46-lantern` in part): to fix 1, the lantern page looks up the
creations of the assignments it added for its edge too; 5, single moves
(the page's, "Move to…", the API's) refuse a to-do completed while
waiting, the importer still moving completed ones; 6, "All done." counts
rows reopened in the completed section; 7 with decision 6,
`_create_next()` stores the next to-do's mentions as a copy's (the
person completing it deciding who's known, as copies); 8 with decision
7, `mentions.uncarried()` in `update_answer()`; 9 with decision 8, the
API's questions' and folders' titles through `mention_title()`
(`safe_title()` gone); 10 with decision 1, the importer's pause under
`importing(noted="basecamp")`, "Biwak paused …" at the creation's time;
11 with decisions 2 and 3, `resumed_at` only when a scheduled date was
skipped (`skipped()`, the schedule as it is at resuming), set too by
restoring a question and unarchiving its project (`came_back()`);
decisions 11 and 12, a skipped, unread notification waits only for a
person who gets mails at the merge (as round 22's unread ones) and only
for `mails.WAITING_FOR` (7 days) from the adding; decision 13, the
to-dos page and Home fetch the page and place the rows in the server's
order (`placeAsServed()`; `biwak:live-refresh` cancelable); decisions 9
and 10, the skills, CLI 0.102.9; 4, `feed.latest()` reads on until
the project page has 8 lines after joining; 2 and 3 with decision 4,
`notify.forget_taken_off()` on unassigning within the creation's
minute marks the joined assignment `taken_off`, deletes its unmailed
notifications and the creation's of those only the assignment told; a
mention stays, "Ada added it (and mentioned you)." in the lantern,
mails and pushes (`push.taken_off_again()` gone).

**Left open after building:** someone assigned again after a removal
within the minute and taken off a second time still reads "Ada
assigned you." (an assignment after a removal is its own line, round
28).

**Decided** (2026-12-13, the user): a skip from an address still
bouncing at the merge doesn't wait (chosen on the way, kept); the
existing imported check-ins keep their events (no data migration); the
next to-do's mentions as built.

Also built (2026-12-13, decided by the user): `import_basecamp --imported`
updates every imported project still active in Basecamp, one process
each, never templates (`specs/import-basecamp.md`).

### Round 30 (2026-12-14): round 29's fixes and the feed's new layout

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `21b0e5fc` (`main`): notifications and the joined lines; to-dos,
merges and check-ins; mentions, API titles and the importer; the
reworked feed and Home templates. Every bug shown with a throwaway test
by the agents; the lines read again in this session. Held: only
unmailed notifications deleted, `taken_off` stripped from the API,
`unassign()` the one way assignees go; `feed.latest()`'s cut never
leaving an assignment alone; `WAITING_FOR`'s boundary and chained
merges, single moves refused, "All done." against the server,
`placeAsServed()` with filters and groupings (read); `skipped()` across
time zones and DST, schedule edits while paused; the next to-do's and
answers' mentions, questions' API titles, the importer's pause on later
runs; `--imported` (excluded mappings, options, the token, exit codes,
`--dry-run --archive`); rows' details for clients (shares, removed
people, move targets), conversations' avatars, translations and CSS.
Found on the way and fixed in this session: a merged move's rows had
lost where each came from ("from Website to Shop", `92c5d771`).

**To fix**

1. Notifications: someone at the default level subscribed to the list,
   taken off within the minute, keeps "Ada added it.":
   `forget_taken_off()` counts every subscriber of the list as told of
   the creation (`activity/notify.py:856-862`), though only watchers
   ("everything") are (`notify.py:256-266`).
2. Notifications: a mention edited out of the notes within the minute
   (before or after the taking off) keeps the assignment's notification
   ("added it (and mentioned you)"): `forget_mentions()` skips ASSIGNED
   events (`notify.py:891`), whose `mentioned` stays.
3. Notifications: a to-do moved to another list within the minute and
   then taken off deletes the creation's notification of the old list's
   subscriber: the list is read as it is now (`notify.py:858`).
4. Check-ins: a date skipped while paused, archived or trashed doesn't
   count when the importer brought Basecamp's occurrence for it:
   `skipped()` counts imported occurrences (`checkins/operations.py:
   426-428`), `due()` doesn't.
5. Check-ins: `skipped()` walks every date since the pause, parsing the
   rule again each time: up to 2 seconds a question for old daily
   schedules, under the project's lock (`resume_all()`,
   `unarchive_project()`, `_restore()`).
6. API: a folder made inside a folder resolves its title's mentions for
   the request's switch, not the parent's visibility it takes
   (`files/api.py:636-640`; docs and files use `visible_in()`).
7. Feed rows: merged entries without an item ("added Dan", "added Eve",
   "removed", "edited the project") read "Untitled"; merged bulk moves
   to another project lose their counts ("Untitled to Other"); merged
   visibility changes don't say which way each went
   (`activity/_row.html`, no branches for them).
8. Avatars: a client sees the away note of staff they may not know, now
   on every entry (`templatetags/biwak.py:562-564`;
   `quiet-hours.md`).

**Risks** (not shown): the project page reading every event of a huge
minute (an "Assign…" of 150 to-dos: 302 events for 8 lines, until 16
newer ones); the lantern page's `_to_creations()` growing with to-dos
created and assigned interleaved; a removal committed before the
creation's `notify()` runs; a push shown or a digest mailed within the
minute, the lantern then saying "added it"; bulk "Assign…" with replace
one query per to-do; `--imported` silently skipping projects the
token's owner isn't on, and every project failing after the token
expires without `--token-command`; `--pythonpath` not passed on;
`update_answer()` reading the title before the lock; `placeAsServed()`
taking a staying completed row along, two reopens' fetches racing;
`_read_again()` answering 400 for a to-do completed and trashed; rows
copying `_event.html`'s branches.

**Questions**

1. Edits and comments made within the minute before the taking off still
   tell the person through the subscription kept: accepted?
   Recommended: yes.
2. Merged entries without an item: the line says "added 2 people",
   "removed 2 people", "moved 3 to-dos", and the rows name each?
   Recommended: yes.
3. The project page reads at most a fixed number of events (say 100):
   past that, an assignment may show without its creation? Recommended:
   yes, the number yours.
4. `--imported` reports imported projects Basecamp doesn't list
   ("3 imported projects not listed: archived, or you aren't on them")?
   Recommended: yes.
5. A row's move into a list: "nach Erledigt" or "in Erledigt"?
   Recommended: as the single line says it.

**Decided** (2026-12-14, the user): all as recommended: edits and
comments within the minute before the taking off still tell through the
subscription kept (1, no change); merged entries without an item say
"added 2 people", "removed 2 people", "moved 3 to-dos", the rows naming
each (2); the project page reads at most 100 events, past that an
assignment may show without its creation (3); `--imported` reports the
imported projects Basecamp doesn't list (4); a row's move into a list
says "nach", as the single line (5, no change).

Built (2026-12-14, `fix47-misc`): to fix 6, the API's folder create
resolves the title's mentions for the visibility the folder gets
(`visible_in()`, in a folder its parent's); the PATCH resolves for the
folder as it is, a move resolves no title (as every item's); decision
4, `import_basecamp --imported` names the imported projects Basecamp
doesn't list on stderr before the run (`not_listed()`).

Also built meanwhile (2026-12-14, decided by the user): merged entries
show a row per item in its final state, counted by items
(`feed.final_state()`, `specs/feed.md`).

Built (2026-12-14, `fix47-notify`): to fix 1, `forget_taken_off()`
keeps the creation's notification only for the list's watchers
(`watchers()`), not every subscriber; 3, of the list it was created
in (`_created_in()`: where its first move since took it from); 2,
a mention edited out within the minute goes with the taking off in
either order (`forget_mentions()` forgets the mentions of those taken
off, `forget_taken_off()` asks the texts), an assignment still standing
keeping "(and mentioned you)" (decided 2026-12-14 by the user);
decision 3, `feed.latest()` reads at most 100 events
(`feed.LATEST_AT_MOST`), in the same queries.

Built (2026-12-14, `fix47-feed`): to fix 7 with decision 2, merged
entries of events without an item count what they're about ("added 2
people", "moved 3 to-dos", "merged 2 projects"), the rows naming each
(the member, "Someone" where the viewer may not know them; a bulk
move's count and target), the project's own events one row; rows say
which way a visibility went and, as the single lines, a check-in's
people asked, a public link's end, a list merge, "to another project",
"to another group", "out of its group" (`EveryActionRowTest` renders a
merged entry of every action). Found on the way: a project's archiving
and bringing back read "Ada brought Untitled back from the archive" in
the feed and on the project page; the project's name now. To fix 8,
`{% avatar %}` shows the away sign and note only where the viewer may
know the person (`_known_people()`, as the image); the title keeps the
full name, as a comment's header shows it to the same readers.

**Decided** (2026-12-14, the user): the live editor's presence, one
message for everybody in the doc, carries no away note (built the same
day, `collab/consumers.py`).

### Round 31 (2026-12-14): round 30's fixes and the feed's conversations

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `0b3c16c5` (`main`): notifications after round 30's fixes; the feed's
merged entries and rows; conversations, avatars, project links and the
filters' row; check-ins, the API's mentions and `--imported`. Every bug
shown with a throwaway test by the agents; the lines read again in this
session. Held: `_created_in()` across moves and merges, `watchers()`
against `wanting()`, `forget_mentions()` in both orders, `latest()`'s
cap; `final_state()` for assignments, shares and check-ins' people,
counts by items, clients' rows naming only visible targets;
`Conversation.faces()` (order, the viewer behind, "+N"), avatars known
per request, away notes elsewhere only to people the viewer may know,
the live editor's presence, project links moving with their events;
`skipped()` and `latest_due()` over pauses, edits, trash and Basecamp's
occurrences, the API's mentions through every create and PATCH,
`--imported` with excluded projects and the dry run.

**To fix**

1. Notifications: a list watcher assigned and mentioned at the creation,
   the mention edited out and taken off within the minute (either
   order), gets nothing: `assign()` moves them from the creation's
   `mentioned` to `assigned` (`items/operations.py:1444-1449`), so they
   never had the creation's notification that `forget_taken_off()`
   keeps for watchers (`activity/notify.py:884-891`); an edit assigning
   and mentioning them the same way never tells them "changed it".
2. Notifications: someone subscribed to the to-do before the assignment
   (the next to-do of a repeating one, its creator assigned) loses the
   creation when taken off within the minute: only watchers and those
   mentioned are spared (`notify.py:884-891`).
3. Project page: `feed.latest()` extends once and stops
   (`activity/feed.py:1144-1148`); the extension joins the 8th line's
   assignment, the next one moves up without its creation (about 30
   events, far below 100).
4. Home: "Recent updates" cuts at 50 events before joining
   (`projects/home.py:76`), an assignment shown without its creation,
   as round 29 found on the project page.
5. Project page: its latest events never net out completing and
   reopening or moves back and forth (`projects/views.py:827-846`, no
   `cancelled()`/`moved_back()`), though `feed.md` says they do.
6. Feed: moved to another project and then into a column there, the
   line reads "moved Open point from Website", the column lost:
   `final_state()` copies the first move's `source_project` and the
   templates test it before the group (`feed.py:801-804`,
   `_event.html:149-152`, `_row.html`); a client sees "to Doing".
7. Feed: bulk "Assign…" with "Instead of" records `unassign()` and
   `assign()` per to-do in turn (`items/operations.py:1549-1562`), so
   nothing merges: two lines per to-do.
8. Feed: a to-do moved to another project and back leaves the bulk
   move's trace ("moved 1 to-do to Inbox in Shop") though its moves are
   hidden (`items/operations.py:3910-3920`).
9. Feed: moved from a visible list to an internal one and back, a client
   sees "moved Open point to Shared", staff nothing: the internal move
   isn't the client's, `moved_back()` never pairs them
   (`timeline.py:224-260`).
10. Feed: two lists merged into the same list within the hour show only
    the later merge (`_row_key()`, `feed.py:730-741`: same item, the
    latest kept).
11. Feed: merged removals of assignees read "Ada removed 2 to-dos in
    Shared" (`_event.html:71`); the German is right.
12. API: `person_out()` gives clients the away note of staff they may
    not know (`api_conventions.py:228-229`: no viewer), in comments, the
    feed, histories, reactions, answers; `quiet-hours.md` still says
    "on every person".
13. Filters: on a list's page the menu's "Reset filters" drops `?view=`
    (`items/_list_filters.html:21`, `reset_url=request.path`), the
    line's keeps it.
14. Feed faces: an away person's front face is wrapped in
    `.wb-away-mark`, which `.wb-feed-faces > .wb-avatar`
    (`main.css:2143`) doesn't lift, so the first crescent covers it
    (read in the markup; a screenshot to confirm).
15. Projects: archiving an archived project archives it again
    (`projects/operations.py:1223-1234`, no check under the lock):
    `archived_at` moves, a second event, and bringing it back makes a
    question asked before the first archiving due again (`came_back()`
    from the second); bringing back one that isn't archived records
    another event. Lists ignore both (`items/operations.py:3049-3080`).

Fixed (2026-12-14, `away-ring`): 14, with the away mark's new ring
(decided by the user, `quiet-hours.md`).

**Risks** (not shown): `forget_taken_off()` ignoring a notification
marked unread within the minute; the watchers read when taken off, not
at the creation; `latest_due()`'s fallback after the installation's
time zone changed; `previous_date()`'s rrule still iterating from
`starts_on`; the API's creates in a folder reading its visibility before
the lock (`mentions.update()` filters who's told); `refuse_client_switch()`
in a folder refusing a switch it would ignore; the person filter's
merged rows naming people since taken off; `Entry.where` the parent now;
the feed's person combobox in the one-line row, `:not(.dropdown-menu *)`
in older Safari; screen readers reading up to eight faces; a digest at
07:00 within the creation's minute.

**Questions**

1. Made visible, internal and visible again within the hour: net out
   like completing and reopening? Recommended: yes.
2. Bug 11's wording: "removed people from 2 to-dos"? Recommended: yes.
3. Moved to another project, then to another list there within the
   hour: keep "from Website" though `moved_back()` hides the first
   move? Recommended: yes, the first move's source.
4. Bulk moves' traces after a round trip (bug 8): hidden as the moves
   are? Recommended: yes.
5. Bulk replace (bug 7): all removals recorded first, then the
   assignments, so each merges ("took on 3 to-dos", "removed Bob from 3
   to-dos")? Recommended: yes.
6. A subscription to the to-do older than the assignment (bug 2,
   carried to the next to-do of a repeating one too) counts as told
   otherwise, the subscription's `created_at` deciding (which also
   settles watchers changing within the minute)? Recommended: yes.
7. Home: leave out assignments whose `taken_off` names the viewer
   (lantern, mails and pushes drop them already)? Recommended: yes.
8. Home's cut (bug 4): read on like `feed.latest()`, capped?
   Recommended: yes.
9. API (bug 12): `away_until` null and `away_note` "" for people the
   reader may not know (`known_ids()`), as the pages? Recommended: yes.
10. The to-dos page's "Reset filters" keeps `?grouping=` (a view, not a
    filter, as the list keeps `view`)? Recommended: yes.
11. The faces' "+N" gets a title naming whom it stands for?
    Recommended: yes.
12. `--imported` names projects archived in Biwak it still updates
    ("archived in Biwak") and mappings whose project was deleted
    ("deleted in Biwak")? Recommended: yes.
13. The not-listed line: "archived or trashed, or you aren't on them"?
    Recommended: yes.

**Decided** (2026-12-14, the user): all as recommended: visibility
switched back and forth within the hour nets out (1); "removed people
from 2 to-dos" (2); a move to another project then to another list
there keeps the first move's source project (3); bulk moves' traces
after a round trip hidden as the moves are (4); bulk replace records
all removals first, then the assignments (5); a subscription to the
to-do older than the assignment counts as told otherwise, its
`created_at` deciding (6); Home leaves out assignments whose
`taken_off` names the viewer (7); Home reads on like `feed.latest()`,
capped (8); the API's `away_until`/`away_note` empty for people the
reader may not know (9); the to-dos page's "Reset filters" keeps
`?grouping=` (10); "+N" gets a title naming whom it stands for (11);
`--imported` names projects archived in Biwak it still updates and
mappings whose project was deleted (12); the not-listed line says
"archived or trashed, or you aren't on them" (13).

Built (2026-12-14, `fix48-misc`): 12 and decision 9, the API's
`person_out()` gives `away_until` null and `away_note` "" for people the
reader may not know (`known_ids()` of the request's user, looked up once
per request and shared with `{% avatar %}`: `known_ids_of()`; the
request from `locks.current_request()`, which `RefusedMiddleware`
sets); 13, a list's menu's "Reset filters" keeps `?view=` (one
`reset_url` for both links); decision 10, the to-dos page's keeps
`?grouping=` (`frontend/filters.js` unchanged: the reset forgets the
stored query and the page stores the grouping again when it loads);
decision 11, "+N" titled with the names it stands for; 15, archiving an
archived project and bringing back one that isn't change nothing,
read under the lock (`merge_project()` refuses an archived source
already, the API's check before the lock now only a shortcut);
decisions 12 and 13, `--imported` names the listed projects archived in
Biwak ("archived in Biwak, still updated", the name of the project the
updates go to, a merged one's target) and those whose project was
deleted in Biwak ("deleted in Biwak, not imported again", Basecamp's
name; not named when Basecamp doesn't list them either), the not-listed
line says "archived or trashed".

Built (2026-12-14, `fix48-feed`): to fix 6 with decision 3, a move to
another project and on into a column or list there within the hour
reads "Ada moved Open point from Website to Doing", the first move to
another project's source and the last move's target, also when
`moved_back()` hides the move to the other project
(`timeline.moved_from()`, `feed.final_state()`; each named only where
the viewer may see it, a client never more than staff); 7 with decision
5, `assign_todos()` with "Instead of" records all removals first, then
the assignments ("Ada removed people from 3 to-dos", "Ada took on 3
to-dos"; the lantern's, mails' and pushes' tests unchanged); 8 with
decision 4, the line a project keeps for to-dos moved to another
project leaves out those whose moves are hidden, counting the others
or gone (`feed.without_round_trips()`, also in a project's own feed,
where the to-dos' moves aren't); 9, the same person's moves and
switches out of clients' sight are part of their run
(`timeline._runs()`, `feed._others()` reading from an hour before the
page's first change): a client no longer sees "moved Open point to
Shared" after a round trip through an internal list; 10, each list
merge is a row of its own ("Ada merged 2 lists", "Shared – from
Plans", "Shared – from Drafts"); 11 with decision 2, "removed people
from 2 to-dos" (the German "hat Zuweisungen bei 2 To-dos entfernt"
kept); decision 1, visibility switched back and forth within the hour
nets out (`timeline.NET_TOGGLES`, in the lantern and mails too, as
completing). Decided on the way: those out of clients' sight count
for staff too where they fall beyond a page (an hour before its first
change), so a pair split past `_edge()`'s look ahead may hide on the
newer page while the older still shows its half; the projects' lines
recorded before today need no new data (matched by actor, projects,
list and time).

**Data** (2026-12-14): a person's image imported from Basecamp while
they were out of office carried Basecamp's "OUT" banner; replaced by
hand with their image from Basecamp (the importer never overwrites an
image). Idea: the importer leaves out Basecamp's out-of-office images,
as generated ones.

Built (2026-12-14, `fix48-latest`): to fix 3, `feed.latest()` checks
again after reading on to the 8th line's creation, so the line moving up
gets its creation too (still at most `LATEST_AT_MOST`, no query more
where the first read is enough); to fix 5, the project page's latest
events net out completing and reopening and moves back and forth
(`feed.netted()`, `timeline.cancelled()` and `moved_back()` with
`_others()`, as `merge()`), `latest()` counting its lines netted (without
the others' events: never fewer lines than the page shows); to fix 4
with decision 8, Home's recent updates read the newest 50 lines after
joining through `feed.latest()` (one query, at most 100 events) instead of
cutting at 50 events; decision 7, Home leaves out assignments whose
`taken_off` names the viewer, unless a mention brings them in (as the
lantern's "(and mentioned you)").

Built (2026-12-14, `fix48-notify`): to fix 1 and 2 with decision 6,
one model for those taken off within the creation's minute: told as if
the assignment hadn't been made. Told of the creation otherwise means
mentioned by it, or subscribed to the to-do no later than its creation
(`notify._told_of_creation()`): its list's watchers, now subscribed
before the creation's event (`create_todo()`), and the subscribers a
repeating one's next to-do copies before assigning; not those the
assignment or a mention subscribed (a subscription older than the
assignment, as decided, read against the creation so that a creation's
mention edited out doesn't count through its subscription, as
`told_anyway()`'s "not by it"). The list's watchers aren't read when
taken off any more (`_created_in()` gone): who stopped watching within
the minute keeps the creation, who started doesn't get it. Assigned and
mentioned by the same change, the assignment had told them in that
change's place (`assigned`): once its notification goes, in either
order (`forget_taken_off()`, `forget_mentions()`), the change's event
tells them as without it (`_tell_instead()`, after the commit), the
creation those told of it otherwise, an edit through the subscription
kept ("changed it", round 30's decision 1).

### Round 32 (2026-12-14): round 31's fixes

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `3f7b0bb2` (`main`): notifications after round 31's fixes; the
feed's merged entries; the project page, Home and archiving; the API,
avatars, filters and `--imported`. Every bug shown with a throwaway test
by the agents; the lines read again in this session. Held: the list's
watchers subscribed before the creation's event changing nobody's
creation elsewhere (one `create_todo()`; copied lists, templates, "Add
from text" and the next to-do of a repeating one), `_tell_instead()`
within the minute in both orders and through the API, bulk "Instead
of" for notifications; a move to another project and on there, plain
round trips, a client's round trip through an internal list within a
page, visibility toggles in the feed, list merges as rows, the German
"removed people"; `latest()`'s loop and cap, the project page netting
both halves loaded, Home's sources, archiving under the lock through
every entry point; `current_request()` per request and thread,
`person_out()` only in the API, away notes on pages, mails, pushes,
live updates and the presence, "+N" escaped, a list's reset,
`--imported`'s lines on stderr, merge chains, exit codes.

**To fix**

1. Notifications: a mention edited out after the creation's minute (but
   before the mail) of someone taken off within it never tells them
   instead: `_assignment_forgotten()` asks `_creation_within_the_minute()`
   at the edit's time (`activity/notify.py:830-835`), though `taken_off`
   says it was. A list watcher loses "Ada added it."; someone assigned
   and mentioned by an edit within the minute gets nothing, the edit's
   `assigned` keeping them out of every later save (`notify.py:360`).
2. Notifications: taken off after reading the assignment, the read
   notification is deleted (`forget_taken_off()` deletes every unmailed
   one, `notify.py:904-911`) and `_tell_instead()` makes a new unread
   "Ada added it.", mailed later; in the other order `forget_mentions()`
   keeps the read one (`notify.py:760-778`).
3. Mails: held notifications released at once ("I'm back", quiet hours
   or working time changed, delivery switched to each change) go out
   without `MERGE_AFTER` (`activity/mails.py:1259-1300`), within the
   creation's minute: a person taken off right after keeps the mail and
   "Ada added it." (round 29's decision 4).
4. Feed: a to-do moved to another project and on (to another list there
   or a third project) within the hour loses the first project's line
   "moved 1 to-do to Inbox in Shop": `without_round_trips()` counts every
   move `moved_back()` hides as come back (`activity/feed.py:1038-1050`),
   though `_net_moves()` also hides moves simply followed by another.
5. Feed: moved to another project and back into another list of the
   first within the hour reads "Ada moved Open point from Website to
   Website" (`timeline.moved_from()`, `timeline.py:311-326`, the last
   move itself across projects; `final_state()`, `feed.py:817`).
6. Feed: a client's moves through an internal list and back split by a
   page's edge (Shared→Plans, Plans→Internal 50 minutes later,
   Internal→Shared 50 minutes after that): staff see nothing, the client
   "moved Open point to Shared" on one page and "to Plans" on the next
   (`_edge()` links only the client's own events, `feed.py:908`;
   `_others()` reads an hour back, `feed.py:960`). Not round 31's
   accepted staff case. The same wherever a cut is made (a person's
   preview, Home, the project page).
7. Lantern and mails: a client subscribed to a message made internal and
   visible again within the hour gets "Ada made it visible to clients."
   (and the mail), staff nothing: `notify()` never gave them the switch
   to internal, `mails._cancelled()` sees only the reader's own
   notifications (`mails.py:668`), nothing reads the missing half as
   `_move_partners()` does for moves.
8. Digests: a visibility switched at 23:50 and back at 00:10 is in both
   days' digests: `done_neighbours()` reads only `DONE`
   (`mails.py:604`), not `NET_TOGGLES`; the same for lantern pages and
   menus.
9. Project page: the line a project keeps for to-dos moved to another
   project stays after a round trip (no `without_round_trips()`,
   `projects/views.py:843`), and a move to another project and on there
   reads without "from Website" (no `moved_from()`).
10. Project page: a client may get 7 lines where there are more:
    `latest()` counts with `netted(loaded, others=())`
    (`feed.py:1257`), the page with the real `_others()`, which since
    round 31 also join runs (`timeline._unseen()`), hiding a line
    counted.
11. Project page: a completion (or move) and its undoing more than 16
    events and a minute apart: the page shows "Ada reopened X", the
    activity nothing (`latest()` has no look ahead for pairs, as
    `_edge()`; `_others()` counts only what clients can't see).
12. Home: someone taken off within the creation's minute and mentioned
    shows as assigned, on their Home and everybody else's ("Ada assigned
    Bob, Dan to Asked"): a lone assignment ignores `taken_off`
    (`_event.html:56-67`, `left_out` only when joined to the creation).
13. To-dos page: "Reset filters" after a refused filter
    (`?assignee=` somebody no longer offered, an archived `?project=`)
    drops the grouping: `data = {}` for an invalid form
    (`items/by_due.py:148`); `form.cleaned_data` keeps the valid
    grouping.
14. API: the away time and note of people who left (deactivating keeps
    them): `person_out()` has no `is_active` check
    (`api_conventions.py:240`); `{% avatar %}`, `away_detail` and
    `away_notice` do.
15. Archiving: archiving a project already archived (a stale page) says
    "Archived Website." with an Undo that brings back the earlier
    archiving (`projects/views.py:709-710`); the CLI's `projects
    archive` says "Archived …" too.
16. `dashboard.md`'s "the newest 50 lines after joining": Home's
    `latest(events, 50)` reads 100 events in one query and never reads
    on (`size = 100 = LATEST_AT_MOST`); the spec should say so.

**Risks** (not shown): a chain of "Assign…" batches over 30 minutes due
through `WAIT_AT_MOST`, its newest batch within a creation's minute; a
`send_mails` run overlapping the next minute releasing what it held;
the importer's `unassign()` on a next to-do Biwak created within the
minute; `_tell_instead()` reading every event naming the person;
`moved_from` with the first move among `_others()` (no
`source_project`); `event.moved_from` left set on look-ahead events;
`without_round_trips()` matching two "Move…" into the same list within
the minute; "to another project" after the other project is merged into
this one; `person_out()` outside a request giving no away for anybody;
"+N" only on hover (no focus, `aria-label`); `?grouping=foo` alone
showing nothing without a reset.

**Questions**

1. Feed (to fix 4 and 5): a project's line stays unless the to-do comes
   back to that project; out and back into another list of the same
   project reads as the move within it ("moved Open point to Plans");
   the intermediate project's line ("moved 1 to-do to Plans in
   Website") hidden too? Recommended: yes.
2. Lantern and mails (to fix 7): a client's "made it visible to
   clients" left out when the same person made it internal within the
   hour before (reading the missing half, as `_move_partners()`)?
   Recommended: yes.
3. A list merged and restored within the hour reads "merged 2 lists"
   ("Shared – from Plans", "Plans – into Shared"): one row per pair of
   lists? Recommended: yes.
4. The feed says "Ada removed Ada from Pack", the timeline "Ada gave
   this up": the feed's line "gave up" too, as it says "took on"?
   Recommended: yes.
5. Replaced within the minute (one edit, or bulk "Assign…" with
   "Instead of"): Bob, subscribed only by the assignment taken back,
   gets "Ada assigned Dan." in the lantern and by mail. The change
   taking someone off, and the assignment replacing them in the same
   change or "Assign…", don't tell them? Recommended: yes.
6. Taken off after reading (to fix 2): a notification read or marked
   unread stays, and nothing new is told in its place, in either order?
   Recommended: yes.
7. Home (to fix 12): a lone assignment leaves out the people in its
   `taken_off` ("Ada assigned Dan to Asked"), on everybody's Home and
   the filtered activity; the mention still brings it to the person
   taken off? Recommended: yes.
8. Archiving one already archived (to fix 15): no "Archived …" and no
   Undo; the CLI says "Website is archived already." (exit 0)?
   Recommended: yes.
9. `--imported`: a mapping the importer marked deleted (a `--project`
   run on a project deleted in Biwak) still named "deleted in Biwak"?
   Recommended: yes.
10. The faces' "+N" never stands for the viewer (eight or more others
    hide them behind "+1" with their own name): the viewer's face
    always among those shown, behind? Recommended: yes.
11. "+N" names people who left "(inactive)", as their avatars' titles?
    Recommended: yes.
12. The not-listed line names a merged source by its own name, the
    archived line by the merge's target: both the target? Recommended:
    yes.

**Decided** (2026-12-14, the user): all as recommended: a project's
line stays unless the to-do comes back to that project, out and back
into another list of the same project reads as the move within it, the
intermediate project's line hidden too (1); a client's "made it visible
to clients" left out after the same person's switch to internal within
the hour (2); a list merged and restored within the hour one row per
pair (3); the feed's "gave up" for removing oneself (4); the change
taking someone off within the creation's minute, and the assignment
replacing them in it or in "Assign…", don't tell them (5); a read or
marked unread notification stays when taken off, nothing told in its
place, in either order (6); a lone assignment leaves out those in its
`taken_off`, the mention still bringing it to them (7); archiving one
archived already says nothing, no Undo, the CLI "Website is archived
already." (8); `--imported` names mappings marked deleted (9); the
viewer's face always among the faces, behind (10); "+N" marks people
who left "(inactive)" (11); the not-listed line names the merge's
target (12).

Built (2026-12-14, `fix49-misc`): to fix 7 with decision 2, a client's
"made it visible to clients" is left out when the same person made it
internal within the hour before: `mails._internal_switches()` reads
the switches to internal they were never told of (the missing half, as
`_move_partners()` for moves), which `timeline.cancelled()` counts as
that person's run (`_unseen()`), in the lantern and mails alike; made
visible again by someone else or after the hour, they're told. To fix
8, `done_neighbours()` reads every action of `timeline.NET_TOGGLES`
(`mails.NETTED`), so a switch at 23:50 and back at 00:10 is in no
digest and a page's edge or the menu's limit doesn't split it; found
on the way, the badge (`unread_counts()`) counted such a pair as one
unread for staff, now loaded with the others that may cancel out. To
fix 13, the to-dos page reads the grouping from `form.cleaned_data`, so
a refused filter keeps it, in "Reset filters" and the page. To fix 14,
`person_out()` gives no away time or note for people who left. Decision
9, `--imported` names a mapping marked deleted by a `--project` run
while its project is gone (one marked deleted whose project exists
isn't). Decision 10, `{% conversation_faces %}` puts the viewer's own
face last among the eight shown when there are more, "+N" standing for
the others only. Decision 11, "+N"'s title marks people who left
"(inactive)". Decision 12, the not-listed line names a merged source by
`merged_end()`.

Built (2026-12-14, `fix49-notify`): to fix 1, `_assignment_forgotten()`
tells instead for an assignment's `taken_off` whatever the creation's
age (`_creation()`), so a mention edited out after the minute leaves a
list's watcher "Ada added it." and one assigned and mentioned by an edit
within the minute "Ada changed it."; to fix 2 with decision 6,
`forget_taken_off()` keeps notifications read, marked unread or pushed
(the seen of `forget_mentions()`, pushes counted as there) and tells
nothing in their place; to fix 3, `_send_held()` releases only what is
`MERGE_AFTER` old, newer notifications stop being held and wait for
`due()`; decision 5, the change taking someone off within the
creation's minute (the edit's event in `update_todo()`) and the
assignment replacing them there or in "Assign…" with "Instead of" carry
`replaced` (`notify.keep_out()`, from what `forget_taken_off()` returns
through `items.operations._unassign()`), which `candidates()` leaves
out unless the event mentions them and `bring_back()` clears like
`unmentioned`; the API drops it.

Built (2026-12-14, `fix49-feed`): to fix 4 with decision 1, a project's
line for to-dos moved to another project goes only when the to-do comes
back to that project within the hour; moved on there (another list, a
third project) the line stays, and the project a to-do only passed
through keeps none (`timeline.passed_through()`, in
`feed.without_round_trips()`: a person's consecutive moves of the
to-do, a move to another project hidden when a later one goes back into
the project it left, or when it leaves a project the to-do only came to
among them); to fix 5 with decision 1, out to another project and back
into another list of the first within the hour reads as the move within
it, "Ada moved Open point to Plans" (`timeline.moved_from()` maps the
shown moves of such a run to None, `final_state()` drops their
projects; its signature unchanged, its values may be None now); to fix
6, `feed._edge()` links a person's moves and switches of an item
through those the viewer doesn't get (`_others()`, read once and passed
to `merge()`, which takes `others=` now), so a client's moves through an
internal list and back stay on one page and cancel out as for staff;
decision 3, a list merge's rows are per pair of lists (`_row_key()`), so
merged and restored within the hour reads "Ada merged Plans into
Shared"; decision 4, removing oneself reads "Ada gave up Pack", merged
"Ada gave up 3 to-dos", a row among other removals "given up"
(`feed.is_self_removal()`, `Entry.gave_up`; German "hat … abgegeben",
the row's "abgegeben" with the context "to-do", the outbox's "given up"
being "aufgegeben"). Decided on the way: where a list is cut instead of
paged (a person's page, Home, the project page), nothing more is read:
the client's events being a part of staff's, their cut is never newer,
so the newest half shows (or hides) for both alike, the other half
beyond the cut.

Built (2026-12-14, `fix49-latest`): to fix 9, the project page's latest
events go through what the activity does before joining
(`feed.netted()`, which `merge()` now calls too: netting with the
others' events, `moved_from` on the moves shown, `without_round_trips()`)
and each through `final_state()`, so a round trip leaves no line in the
project it left and a move on there reads "from Website"; to fix 10,
`feed.latest()` counts its lines with that same `netted()`, the others'
events read (a query per check, only where there are toggles or moves),
round trips' lines included; to fix 11, it also reads on to the older
half of a toggle or move a loaded one may cancel out with (the same item
and person within the hour, from `_others()`, `_paired_below()`), still
at most `LATEST_AT_MOST`; to fix 12 with decision 7, an assignment alone
names only `feed.assigned_ids()` (its assignees without `taken_off`),
also for "took on" (`took_it_on()`; the timeline, which tells the
taking off, still names them: `attach(…, taken_off=True)`), and with
everybody taken off it reads as the creation, "Ada created Asked"
(chosen while building it, confirmed by the user the same day); to fix 15 with decision 8,
`archive_project()` says whether it archived, the page sets the Undo's
session key only then, the CLI reads the project before the change, as
`todos obsolete` does, and says "#4 Website is archived already." (CLI
0.102.10), and, decided afterwards by the user, `projects unarchive` "#4
Website isn't archived." (CLI 0.102.11; the page's bringing back says
nothing anyway, now tested); to fix 16, `dashboard.md` says Home reads the newest 100 events
in one query, `latest(events, 50)` never reading on.

### Round 33 (2026-12-16): round 32's fixes and the feed's scrolling

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `8c3ce983` (`main`): notifications, mails and digests after round
32's fixes; the feed's netting; the project page, Home, archiving, the
API and CLI; the feed's older pages appended as you scroll. Every bug
shown with a throwaway test by the agents (the scrolling's JavaScript by
reading, not run); the lines read again in this session. Held:
`keep_out()` through an edit, the API and bulk "Instead of", a
replacing edit mentioning the person, `bring_back()` clearing
`replaced`, `_internal_switches()` with several people's toggles,
`done_neighbours()` and `unread_counts()` with `NETTED`,
`forget_taken_off()` keeping what was read; stale `moved_from` cleared
by each `netted()`, two "Move…" into the same list within the minute,
`passed_through()` with a third project and bulk moves partly coming
back, list merges' rows, "gave up" in both languages; `latest()`'s
bound, floor and cap, chains across projects for staff, Home's
`taken_off`, archiving under the lock through every entry point,
`person_out()` only within API requests, the faces, `--imported`; the
paging's cursor (strictly older, `until` carried through every page),
conversations at the seam, days joined at the seam, filters in the next
page's address, `Vary: HX-Feed-Page`, no live regions on the feed,
shortcuts and delegated scripts on appended entries, "Older" without
JavaScript, the ring under reduced motion.

**To fix**

1. Notifications: an edit merging into an earlier one (`EDIT_SESSION`)
   that replaces Bob within the creation's minute marks the merged
   event `replaced`, but Bob's unsent notification of the first edit
   stays ("Ada changed it."): `keep_out()` only stops new ones
   (`activity/notify.py:935-948`, `notify.py:365`).
2. Notifications: `told_anyway()` ignores `replaced`
   (`notify.py:509-584`): Bob replaced, then mentioned and the mention
   edited out again (all merged into one edit) keeps "Ada changed it."
   through the old assignment's subscription.
3. Notifications: `_tell_instead()` reaches later events
   (`notify.py:1007-1032`, no creation-age limit since round 32): Bob
   assigned and mentioned at the creation, taken off within the minute,
   reads it, the mention edited out; twenty minutes later an edit
   assigns and mentions him again and the mention is edited out:
   `forget_mentions()` judges the old creation's mention against the new
   mention's time (`notify.py:760-830`), deletes the read notification
   (round 32's decision 6) and adds "Ada changed it." next to "assigned
   you".
4. Mails: a digest at the start of working time includes a to-do from
   its creation's minute (`mails.py:1404-1455`); only `_send_held()` got
   the `MERGE_AFTER` limit (round 32's to fix 3; round 31's risk "a
   digest at 07:00" shown).
5. Mails: a chain of "Assign…" batches through `WAIT_AT_MOST` mails a
   to-do created seconds before (`due()`, `mails.py:1208-1216`), before
   somebody taken off within its minute is forgotten (round 32's risk
   shown).
6. Feed: a client sees "Ada moved Open point to Shared" where staff see
   nothing when the chain through internal lists began more than an
   hour before the client's next move (Shared→Internal 10:00,
   Internal→Drafts 10:50, Drafts→Shared 11:40): `_others()` reads a
   fixed `MERGE_WINDOW` back (`activity/feed.py:1058`). Also staff with
   "visible to clients", the project page and Home.
7. Feed: staff filtered by `?action=completed`: a completion reopened
   within the hour shows for a visible to-do and not for an internal
   one, and only when something newer is on the page: `_unseen()`
   doesn't depend on the viewer (`timeline.py:148-155`), `_others()`
   reads only up to the page's newest change (`feed.py:1058`). See
   question 5.
8. Feed: filtered by person (or as a client, or staff with `kind=todo`),
   Ada's moves to another project and back with Bob's move between
   them merge into "Ada moved Open point from Website to Website":
   `final_state()` joins the first source and the last target across
   runs (`feed.py:884-897`); a run that came back followed by a move to
   a third project drops every project name.
9. Project page: a client's round trip through an internal list shows
   "Ada moved Open point to Shared" there while their activity and
   staff's page show nothing: `_paired_below()` (`feed.py:1383-1403`)
   only finds the partner of the oldest loaded event, and the client's
   hidden middle move is never loaded.
10. Feed scrolling: the filtered person (or team) stops being a choice
    between two pages (removed from the project): the next page's
    invalid form drops every filter (`activity/views.py:107`) and
    everybody's entries are appended under the filtered ones, internal
    ones under a client view for staff, without the form's error. See
    question 2.
11. Feed scrolling: signed out (or sent to set up a second factor)
    between pages, the sign-in page is appended into the feed:
    `feed.js:59` checks only `response.ok`, the redirect followed;
    `live.js:180-183` handles `response.redirected`.
12. Feed scrolling: the address follows the page fetched, 600 px ahead
    (`feed.js:12,70`), so a short first page (a run merged into one
    line) changes it before any scrolling, and reload or Back after
    opening an entry near a page's end skip what was read; the help
    says "opens the part you got to". See question 1.
13. Feed scrolling (by reading): "Older" activated while a scroll's
    fetch runs does nothing and loses the focus (`feed.js:50,94-95`);
    an activated page coming back empty removes the focused link with
    nothing to focus.

**Risks** (not shown): the project page's queries grow by two per step
of a chain of moves or toggles an hour apart (`latest()` reads one
`_others()` hour per pass; measured 32 queries without, 54 with 12
steps); a `send_mails` run overlapping the next minute; the importer's
`unassign()` within a creation's minute (quiet, at Basecamp's time);
tests freezing time make the assignment's subscription as old as the
creation (`_told_of_creation()`), tests of this area need a ticking
clock; the 400 for an invalid cursor without `Vary`; a failed fetch at
the very bottom never retried; day labels of a page appended after
midnight; appended entries not announced to screen readers.

**Questions**

1. Feed scrolling (to fix 12): the address follows the page whose
   entries are in view (replaced when an appended page's first entry
   reaches the top), never before the reader scrolls? Recommended: yes.
2. Feed scrolling (to fix 10): a refused filter on an appended page is
   refused (an error status), so "Older" stays and, activated, opens the
   page with the form's error? Recommended: yes.
3. Lists, messages, docs and folders moved to another project and back
   within the hour net out like to-dos (now four lines, both projects'
   trace lines included)? Recommended: yes.
4. Trashed and restored within the hour (an Undo) net out in the feed,
   as the timeline combines them? Recommended: yes.
5. The action filter (to fix 7): a completion the same person reopened
   within the hour shows nothing, as unfiltered, whatever the to-do's
   visibility? Recommended: yes.
6. Feed: assignments with everybody taken off within the minute are
   left out under `?action=assigned` and not counted in a merged
   "assigned 2 to-dos" (now "Ada created Pack" under the filter, a row
   "Pack" with nobody), unless a mention brings them in (Home)?
   Recommended: yes.
7. Mails: released from quiet hours, one item's held changes split into
   two mails since round 32's fix 3 (the older at 08:00, the newer six
   minutes later): release whole groups whose newest change is
   `MERGE_AFTER` old, a group with a newer change waiting as a whole?
   Recommended: yes.
8. Notifications: replaced within the creation's minute, what the
   assignment's subscription alone told meanwhile (a comment, a title
   edit) goes too, unseen, as round 29's "as if the assignment hadn't
   been made"? Recommended: yes.
9. `replaced` stays on a merged edit until `bring_back()`, as
   `unmentioned` does: a later edit by Ada merged into it doesn't tell
   Bob, who holds the subscription? Recommended: yes.
10. Home keeps "Ada assigned Bob to X" after Ada takes Bob off later
    (after the minute), as the lantern keeps the notification: said in
    `dashboard.md`? Recommended: yes.
11. History after a project merge: "moved 1 to-do to Inbox in Shop" and
    "to another project" stay as recorded? Recommended: yes.
12. A move to another project whose first half only staff see names no
    source for the client ("moved Open point to Later"), never more than
    staff's: accepted? Recommended: yes.
13. `?grouping=foo` alone: an unknown grouping falls back to Project,
    ignored like a parameter without a field (now "Nothing to do." with
    the error and no reset)? Recommended: yes.
14. The faces' "+N" gets an `aria-label` naming the people (now a
    `title` on hover only)? Recommended: yes.
15. The scrolled feed's address shared or bookmarked is a deep page
    (`?before=…`), "Newest" leading back: accepted? Recommended: yes.

**Decided** (2026-12-16, the user): all as recommended: the scrolled
feed's address follows the page in view, never before the reader
scrolls (1); a refused filter on an appended page is refused, "Older"
opening the page with the form's error (2); lists, messages, docs and
folders moved to another project and back within the hour net out like
to-dos (3); trashed and restored within the hour net out in the feed
(4); a completion the same person reopened within the hour shows
nothing under the action filter, whatever the visibility (5);
assignments with everybody taken off within the minute left out under
`?action=assigned` and not counted in merged lines, unless a mention
brings them in (6); released from quiet hours, whole groups whose newest
change is `MERGE_AFTER` old, a group with a newer change waiting as a
whole (7); replaced within the creation's minute, what only the
assignment's subscription told meanwhile goes too, unseen (8);
`replaced` stays until `bring_back()` (9); Home keeps an assignment
taken back later, said in `dashboard.md` (10); history after a project
merge stays as recorded (11); a client's move without the source only
staff see is accepted (12); an unknown `?grouping=` falls back to
Project (13); "+N" gets an `aria-label` naming the people (14); the
scrolled feed's deep address is accepted (15).

Built (2026-12-16, `fix50-scroll`): to fix 10 with decision 2, a
filter refused on a page asked for with `HX-Feed-Page` (the filtered
person or team removed from the project between two pages) answers 400
instead of everybody's entries, so `feed.js` keeps "Older" and,
activated, opens the page, whose filter is marked refused
(`aria-invalid`, as before; the page alone still ignores it); to fix
11, `feed.js` treats `response.redirected` as a failure, as `live.js`,
so the sign-in page isn't appended and "Older" activated leads to it;
to fix 12 with decision 1, the address follows the page whose entries
are in view, on scroll only (an appended page's once its first entry
reaches the top of the window, the address the page was opened at again
above it), `scrollRestoration` "manual" at an appended page's address
and "auto" back at the opened one; to fix 13, "Older" activated while
scrolling's fetch runs is remembered and applied when that ends (the
focus on the first new entry, or the page when it failed), and an
activated page coming back empty puts the focus on the new "Older" or
else the last entry; the risk "the 400 for an invalid cursor without
`Vary`" fixed, both 400s with `Vary: HX-Feed-Page`. Browser tests for
each in `test_e2e_feed.py`, not run in the worktree (CI runs them).

Built (2026-12-16, `fix50-latest`): to fix 9, `feed._paired_below()`
follows each person's chain of toggles and moves of an item down from
their oldest loaded one through `_others()`, each within `_together()`
of the one after it, as `_edge()` links them, so a client's first move
is reached through the move into an internal list they don't get and
the round trip nets out on their project page as in their activity and
staff's page; with it the risk of the queries growing by two per step:
what lies below `_others()`'s hour is read once, the rest of the day (a
chain doesn't cross midnight), and the chain followed in memory (12
steps 50 minutes apart now as many queries as 2). Decision 10,
`dashboard.md` says Home keeps "Ada assigned Bob to Later" when Bob is
taken off after the creation's minute, now tested. Decision 13, an
unknown `?grouping=` on the to-dos page is dropped before the form, as
"project" spelled out: by project, no error, "Reset filters" only for
filters. Decision 14, the faces' "+N" is `role="img"` with an
`aria-label` "3 more: …" naming the people (German "3 weitere Personen:
…"), the title as before. `_others()` itself is unchanged (to fix 6, a
chain beginning more than an hour below the client's oldest loaded
change, is `fix50-feed`'s).

Built (2026-12-16, `fix50-notify`): to fix 1 with decision 8, taken
off within the creation's minute (replaced or not), the unseen
notifications that only the assignment's subscription brought meanwhile
go too (`notify._forget_told_meanwhile()`, from
`forget_taken_off()`): a comment, an edit, another assignment; not what
an event tells by itself (a mention, an assignment, a warning, a
reaction, a sharing, a list's watchers), nor for those subscribed no
later than the creation or mentioned by the to-do at any time (whose
mention subscribed them too, keeping round 30's "an edit through the
subscription kept"), so an edit replacing Bob that merges into an
earlier one leaves him nothing; to fix 2, `told_anyway()` is False for
those in the event's `replaced`; to fix 3, `forget_mentions()` judges an
assignment's mention from the assignment's own time
(`_told_mention_at()`), so one read before a mention made anew stays,
and `_tell_instead()` reaches only the changes up to the assignments
whose `taken_off` names the person, never a later edit assigning and
mentioning them again; decision 9, a test pins that `replaced` stays on
a merged edit until `bring_back()`; to fix 5, `mails.due()` sends a
group through `WAIT_AT_MOST` only when none of its items is within its
creation's minute (`within_creations_minute()`, the items' `created_at`
from `_groups()`; pushes alike); decision 7, `_send_held()` groups each
held person's unsent notifications (what came since the holding
included) and releases a group only when its newest change is
`MERGE_AFTER` old, a newer one unheld as a whole with `waiting_since`
set to the release, so it waits its `MERGE_AFTER` (or `WAIT_AT_MOST`
from the release) instead of going at once through the held time; to
fix 4, a digest leaves out what's about an item within its creation's
minute, held after it for the next digest (`_not_too_new()`). Decided on
the way: decision 8 also for someone simply taken off within the minute,
not only replaced (round 29's "as if the assignment hadn't been made");
for digests the creation's minute, not `MERGE_AFTER` (that would hold
back a day what came in the ten minutes before the working time, and
broke round 6's batch taken whole at 09:36); a batch still going up at
the release waits from the release too.

Built (2026-12-16, `fix50-feed`): to fix 6, `feed._others()` reads on
along a run beyond its first hour (`_run_reach()`: per item and kind of
change, the moves or a group of `NET_TOGGLES`, the oldest and newest
known event in a run with one of the page's, a query per further hour,
never across midnight), so a client's move through internal lists begun
earlier nets out as staff's, on the project page and Home too; to fix 7
with decision 5, `_others()` reads up to an hour after the page's newest
too, and `timeline._runs()` takes every event left out as its person's
(`timeline._unseen()` is gone): those out of clients' sight as before,
those a filter leaves out, those on another page (so both pages of a
pair a page's edge had to split agree), and `_edge()` links through all
of them; to fix 8, `final_state()` puts runs one after another
(`timeline.run_spans()`, replacing `moved_from()`: each run's first and
last project and its first move to another project), from where the
first began to where the last ended, the move within it when that's the
same project; the person filter keeps its one entry (decided 2026-12-14
by the user), so entries aren't split by run; decision 3, a move of an
item at the top of a project is a "list" move between `("project", ID)`s
in `timeline._move_kind()`, for every kind that moves there (files and
check-in questions too), and `without_round_trips()` matches such a
line to its item's move by kind (`feed._of_trace()`); decision 4, a
"trash" group in `NET_TOGGLES`, `TRASHED` and `RESTORED` in
`NET_CHANGES`; `mails.NETTED` takes them too, but trashing tells nobody,
so the lantern and mails still tell a restoring the feed nets out with
its trashing (unchanged, open: below); decision 6,
`attach()` marks an assignment with nobody left `left_out` unless it
mentions the reader, and `merge()` leaves it out after joining, the
action filter and merged lines alike; "a mention brings them in" read
as the reader mentioned, in the activity filtered by "assigned" as on
Home. Open: after an Undo of trashing, should the lantern and mails
still say "Ada restored it from the trash."? `latest()`'s comment still
names `timeline._unseen()` (left alone for the branch working on it).

**Decided afterwards** (2026-12-16, the user, from what came up while
building): the lantern and mails don't tell "restored it from the
trash" when the same person trashed it within the hour before, as the
feed nets them out; a filter refused on the activity's page shows a
short error text by its field, not only `aria-invalid`.

Built (2026-12-16, `fix51-followups`): the lantern and mails (digests
and pushes alike, all through `mails._deliverable()`) leave out "Ada
restored it from the trash." when Ada trashed the item within the hour
before (`feed.MERGE_WINDOW`): `mails._untold_halves()`, replacing
`_internal_switches()`, reads in one query the missing halves nobody was
told of, the trashing before a restoring for everybody and, for
clients, the switch to internal before a switch back, which
`timeline.cancelled()` counts as that person's run; restored by someone
else, or after the hour, it's told (`test_lantern.BackAndForthTest`;
`test_mails`' restoring of a trashed to-do now restores after the hour,
an Undo telling nothing); said in the help's "The lantern". A filter
refused on the activity's page shows "Not a choice here, ignored."
(German "Hier nicht wählbar, ignoriert.") by its field, every field's
`invalid_choice`, in the same `invalid-feedback` markup as the to-dos
page, `aria-invalid` as before (`filters.js` unchanged, it still drops
the refused filter from what it remembers); said in the help's
"Activity". Decided on the way: the text's wording, saying the page
ignores the filter, as it does.

### Round 34 (2026-12-17): round 33's fixes and the integrations

Four areas, an agent each, read-only in the `biwak-verify-*` worktrees
at `0698cd5c` (`main`): integration accounts and their tokens (new,
`integrations.md`); notifications, mails, digests and pushes after
round 33's fixes; the feed's netting, the project page and Home; the
feed's paging and filters, the to-dos page and the faces. Every bug
shown with a throwaway test by the agents; the lines read again in this
session. Held: integrations' tokens without expiry, written once a day,
left alone by pruning and single sign-on, read-only tokens refused,
revoking only their own, the integrations API and pages only for
admins, the unused mail's 30th day, language and working time; never
assigned, mentioned, subscribed, told, in teams or check-ins, counted as
staff or matched by address (replies, forwarding, the importer,
organizations by domain); `_not_too_new()`, `_send_held()` without
starving a group, `due()`'s creation minute, `_untold_halves()` across
midnight and in the badge, `_tell_instead()`'s cut with merged edits;
`_others()` in one query following runs both ways, never across
midnight, `_runs()` with filters, trash netting with lists and moves,
traces of lists and messages, `_paired_below()`'s constant queries;
`feed.js`'s activation during a fetch, redirects, `Vary` on every
answer, `pages` across joined days, bfcache; the to-dos page's grouping
fallback, "+N" in both languages.

**To fix**

1. Integrations: activating one "with the invitation mail" (the People
   page, `POST people/<id>/activate/ {"mail": true}`, `biwak people
   activate --mail`) queues an invitation without recipients and marks
   it invited; `GET invitations/` is then a 500 (`InvitationOut.email:
   str`, `projects/api.py:753`): `activation.activate()` doesn't refuse
   integrations (`organizations/activation.py:97-143`), nor do
   `person_to_change()` and `people_for()`.
2. Integrations: its own token renames it (`PUT people/<its id>/name/`,
   e.g. to a person's name; `organizations/api.py:353-355`,
   `accounts/operations.py:47` skips the check for oneself); the spec:
   renaming by admins only.
3. Integrations: set away by its own token and by admins (`PUT
   people/<id>/away/`, the page): `can_set_away()` has no integration
   rule (`accounts/operations.py:101-106`); the spec: never away.
4. Integrations: `POST projects/<id>/join/` (and `biwak projects join`)
   with its token is a 500, the `PermissionError` of `add_member()`
   uncaught (`projects/operations.py:110-118`, `projects/api.py:301-307`,
   `projects/views.py:404-410`).
5. Integrations: `PUT items/<id>/subscription/` with its token answers
   `"subscribed": true` and subscribes nothing
   (`activity/operations.py:317`, `items/api.py:1658-1662`).
6. Integrations: a project merge's plan doesn't name an integration of
   the source that the target's items will reach, and names one of the
   target "(external)" (`projects/merging.py:108-112`,
   `projects/operations.py:1393-1400`). See question 2.
7. Pushes: released from quiet hours or away with a newer change in its
   group, a mention made before the phone was subscribed is pushed:
   `_send_held()` resets `waiting_since` (`activity/mails.py:1355-1357`),
   which `push.pending()` compares with the subscription
   (`activity/push.py:98`).
8. Notifications: taken off within the creation's minute, what Bob
   would be told anyway goes too when that reason came after the
   assignment: his own comment, the to-do moved into a list he watches
   (likewise subscribed by someone, a column move a later watcher is
   told of): `_forget_told_meanwhile()` judges by the one subscription
   row's `created_at` (`activity/notify.py:912,973,1046-1063`).
9. Feed: a filter refused on the opened page (a person removed, a team
   deleted, `?kind=foo`, a staff-only `?action=` for a client; also
   from remembered filters) stops scrolling: "Older" carries it, every
   appended page is refused with 400 (`activity/views.py:112-117,
   142-149`).
10. Feed: one refused filter drops the valid ones too
    (`views.py:118`), though the text by the field says only that one is
    ignored. See question 9.
11. Feed: a page's edge between a move to another project and a move on
    there loses "from Website": the first move is among `others`, which
    get no `add_projects()` (`activity/feed.py:907`); also Home and a
    person's page.
12. Feed: a list (message, doc …) back in its project across two runs
    reads "Ada moved Plans", naming nowhere: `final_state()`'s "the move
    within it" (`feed.py:887-901`, `_event.html:180`) has nothing to
    name for an item at the top of a project. See question 10.

**Risks** (not shown): `filters.js` remembering an unknown `?grouping=`
on the to-dos page (dropped before the form, so not `aria-invalid`);
the focus after an activated page whose entries have no link; the
address not followed on resize or zoom; `modal.js` resetting
`scrollRestoration` on load; the unused-token mail retried to admins
whose address bounced (`Kind.INTEGRATION` not in
`STOPPED_BY_UNDELIVERABLE`); `tell_unused()` with no active admin
(theoretical); `_run_reach()` counting folder moves `_move_kind()`
drops; `_beyond()` subtracting the hour in wall time on the night the
clocks change; `_others()` reading whole days for every item on a quiet
page spanning months; `_edge()` merging before `attach()` drops
`left_out` assignments; comment edits after `_forget_told_meanwhile()`;
the creation's minute measured from `Item.created_at` and from the
event.

**Questions**

1. Integrations (to fix 1–3): managed only on `/integrations/<id>/`:
   the person paths (activate, deactivate, away, name; pages, API, CLI)
   refuse integrations ("Newsletter outreach is an integration: manage
   it on its page.")? Recommended: yes.
2. Integrations (to fix 6): a merge's plan says "Newsletter outreach
   (integration) will see Shop's items." in both directions, no admin
   needed (the spec decided a merge takes it along)? Recommended: yes.
3. Integrations (to fix 4, 5): joining with its token a 403 "Only staff
   can join projects.", subscribing a 400 "Integrations aren't
   subscribed."? Recommended: yes.
4. The all-access switch and archiving (`PATCH projects/<id>/`): own
   staff only, externals and integrations not (now `not
   user.is_client`, `projects/operations.py:940-942`; the integrations'
   spec says no project settings)? Recommended: yes, in `access.md`.
5. The unused-token mail goes on to admins whose address bounced
   (about the installation, like "also on No mails"), said in the spec?
   Recommended: yes.
6. Notifications: an edit merging into one whose notification
   `_forget_told_meanwhile()` deleted doesn't tell that person again
   (the event gets `replaced` for them, cleared by `bring_back()`);
   later events still tell through the kept subscription? Recommended:
   yes.
7. Notifications: a list's watcher replaced within the minute hears of
   the replacing assignment like the other watchers ("Ada added it and
   assigned Dan."): `keep_out()` leaves out those told of the creation
   as watchers, as `_forget_told_meanwhile()` keeps them? Recommended:
   yes.
8. To-dos page: an unknown `?grouping=` isn't remembered by
   `filters.js` (as what the page ignored isn't, `ui.md`)? Recommended:
   yes.
9. Feed (to fix 10): a refused filter drops only itself, the valid ones
   applied? Recommended: yes.
10. Feed (to fix 12): a list, message, doc … back in its project within
    the hour (across runs) is left out as a round trip, like to-dos?
    Recommended: yes.
11. Feed: a to-do moved into a list that's then moved back to the
    to-do's project reads "moved Open point from Website to Shop" and
    "1 to-do to Plans in Shop", the list's round trip netted out: the
    list's round trip stays shown when something was moved into it
    meanwhile? Recommended: yes (truthful without reading containers'
    moves as their contents').
12. Cheap risks fixed on the way: `_beyond()` in real time on the night
    the clocks change, `_run_reach()` grouping only the moves
    `_move_kind()` accepts; the focus after an activated page without
    links, the address on resize: accepted? Recommended: fix the two
    feed ones, accept the two scrolling ones.

**Decided** (2026-12-17, the user): all as recommended (questions 1–12).
Held for the review of the mail sending and notification code that
follows (the user, the same day: "a simple model with some rough edges
instead of a complex model with unknown edge cases"): to fix 7 and 8 and
decisions 6 and 7 are built only if that review keeps the rules they
refine.

Built (2026-12-17, `fix51-filters`): to fix 9, the feed's opened page
builds "Older" and "Newest" without the fields it refused
(`form.errors`), so scrolling goes on without them; a filter refused
only after the page was opened still makes its appended page a 400; to
fix 10 with decision 9, a refused filter drops only itself, the valid
ones apply (an invalid form's `cleaned_data` keeps its valid fields;
the help already said "the activity shows as without it"); decision 8,
`filters.js` doesn't remember a value its select has no option for
(the to-dos page's unknown `?grouping=`, also a spelled-out
`?grouping=project`, both ignored by the page), the valid ones are.
Django tests in `activity/test_feed_pages.py`; the browser test in
`test_e2e_page.py`, not run in the worktree (CI runs it).

Built (2026-12-17, `fix51-integrations`): to fix 1–3 with decision 1,
integrations managed only on `/integrations/<id>/`: the People pages'
and `people/` endpoints' activating and deactivating (`people_for()`,
`person_to_change()`) refuse one with "Newsletter outreach is an
integration: manage it on its page." (403), `activation.activate()`
refuses the mail for one, `User.objects.invited()` and `is_invited`
leave integrations out (one invited before isn't listed, `GET
invitations/` answers); `accounts.operations.set_name()` refuses an
integration whoever asks, its own token too; `can_set_away()` is false
for it and `set_away()`/`end_away()` say why. To fix 4 and 5 with
decision 3: joining with its token is a 403 "Only staff can join
projects.", `PUT items/<id>/subscription/` a 400 "Integrations aren't
subscribed.". To fix 6 with decision 2: `merging.merge_notes()` names
integrations "(integration)", the source's and the target's. Decision
4: `project_ops.can_change_settings()` (own staff) for the all-access
switch and archiving: `PATCH projects/<id>/` a 403 for externals and
integrations ("Only own staff switch projects between all-access and
limited.", "Only own staff archive projects."), the edit form without
the switch, the project menu without archiving, `update_project()`
refusing the switch; the palette offers neither; `access.md`, the
help's "Orientation", CLI 0.103.1 (help texts "(own staff)"). Decision
5 said in `integrations.md`, no code. Tests: `biwak/integrations/
test_person_paths.py`, `biwak/projects/test_own_staff_settings.py`,
`test_merging_views`. Decided on the way: the person paths answer 403
(the pages a plain 403, as they never offer these for integrations;
"Set away…" stays a 404 like for anybody one can't set away); the
help's CLI chapter says integrations are managed only on their page and
never away.

Built (2026-12-17, `fix51-feed`): to fix 11, `netted()` (and `merge()`)
take the viewer and name a run's first move to another project for
them with `add_projects()` where it's among `_others()`, beyond the
events read (a page's edge, a person's page, Home; the project page
passes the viewer too), a query only then; to fix 12 with decision 10,
`final_state()` is None for a list, message, doc … back in its project
across runs, `Entry.rows` leaves it out and `merge()` the entries left
without rows; decision 11, `feed._filled()`: the moves of an item at
the top of a project hidden as a round trip stay shown, each with its
own projects, when something was moved into it (`data.to_id`) between
the first and the last of them, in `netted()` and for the projects'
lines in `without_round_trips()`, a query only where there are such
moves (the help says so); decision 12, `_beyond()` adds the hour in
real time and then keeps to the local day, `_run_reach()` skips the
moves `timeline._move_kind()` drops (folder moves, which broke up the
run read). Tests in `activity/test_feed_netting.py`.

## Review of the notification and mail code (2026-12-17)

After round 34 the user asked for a review of the mail sending and
notification code: "a simple model with some rough edges instead of a
complex model with unknown edge cases and problems. We do not have to
write hundreds of lines of code just to avoid the odd mail or
notification." The review (read-only, one agent) found the core model
small (subscriptions, mentions and assignments tell; visibility always
checked; mails 10 minutes after the newest change, 30 at the latest;
digests; quiet hours; the outbox's retries) and eight layers of special
cases added in rounds 3–34, about 2,500 lines of code and 4,000–5,000 of
tests, most of the recent bugs among them.

**Decided** (2026-12-17, the user): all as the review recommended:

1. Taken off within the creation's minute: the rule goes
   (`forget_taken_off()`, `keep_out()`/`replaced`, `_tell_instead()`,
   `_forget_told_meanwhile()`, `due()`'s creation minute,
   `_not_too_new()`, `_send_held()`'s groups); somebody assigned by
   mistake and taken off at once gets the assignment's notification,
   mail and push. The feed and Home keep `taken_off` (a small writer).
2. Removed mentions: once told, it stays told (`forget_mentions()`,
   `told_anyway()`, `unmentioned`, `bring_back()`, `removed_mention_at`
   go).
3. Retries send the mail as built, checking only: deactivated, the
   address undeliverable, "No mails", and items the person can't see
   any more (given up quietly, the lantern keeps them); no rebuilding,
   holding, narrowing or translating again.
4. No netting in the lantern, mails and pushes (the feed keeps its
   own); restoring from the trash tells nobody, like trashing.
5. To-dos added from text tell the list's watchers and the people
   mentioned then; the mail shows what the reader sees when it's built;
   a list merge carries nothing.
6. A notification is pushed at most once; turning pushes on for a device
   marks the person's earlier notifications as pushed; a mention merged
   in later isn't pushed again; a push is given up 12 hours after the
   notification.
7. The joined line "Ada added it and assigned you, Dan." stays; a page's
   edge may split it (`_to_creations()` goes).
8. The "added you" mail still waits for the working time, without
   narrowing or replacing (removed and added again overnight: two
   mails).

Round 34's held items (to fix 7 and 8, decisions 6 and 7) are moot: the
rules they refine go. The decisions these reverse are marked in their
parts' specs (dated) as the steps are built. The unused columns
(`Notification.removed_mention_at`, `tried_for`, `push_tried_at`,
`push_skipped`, `push_dropped`; `OutgoingMail.tried_for`, `added`,
`source`, `language`; `HeldSummary.tried_for`) and the events' keys
`unmentioned`, `replaced`, `carried_from`, `carried_at`, `not_carried`
and `emptied` go in the same deploy (decided 2026-12-17 by the user,
replacing "in a later deploy"): migrations `activity` 0040/0041,
`outbox` 0015, `checkins` 0013; the API no longer strips those keys.

### Round 35 (2026-12-17): the integrations

Two agents, read-only in the `biwak-verify-*` worktrees at `50e066b9`
(`main`, after the notification code's simplification): an
integration's reach and its tokens (every route of the OpenAPI schema
with read-only and write tokens, other projects' IDs, every GET for
leaks); the integration as an actor and everything that lists or names
people. No leak, no elevation, no crash, no wrong recipient. Held:
read-only tokens refused on every write but revoking their own; no
2xx or 500 on another project's IDs; `known_people()` as externals';
round 34's fixes through every caller; `add_member()` the only way to
members; tokens' expiry, single sign-on, pruning, revoking under
`lock_sign_in`; mails per change from its changes, nothing notifying or
subscribing it, every mail path guarded against a missing address,
stale to-dos, handover, the importer by address only, merges, the audit
log's `user-<id>-Newsletter outreach`, the plug avatar, the CLI.

**To fix**

1. Staff and externals see "None" as an integration's address on its
   page, the People page's and a project's people page's "Integrations"
   groups, and the People page's inactive and left lists: `shows_email()`
   answers yes without an address (`accounts/models.py:134`), and
   `organizations/people.html:95,139` print `user.email` unconditionally.
2. The unused-token mail's plural subject counts tokens but says "2
   integrations' tokens" (`integrations/operations.py:239-243`): "%(count)d
   tokens of integrations weren't used for 30 days".

**Risks** (not shown): no rate limit on the API anywhere (a leaked
integration token never expires; "Tell them now" without limit), the
same for personal tokens and externals.

**Questions**

1. An integration's write token copying or moving a list into a limited
   project it's in adds the list's assignees as members (the plan names
   them before the confirm), as for externals (`lists-across-projects.md`):
   accepted, said in `integrations.md`? Recommended: yes.
2. `PUT checkins/<id>/mail/` with its token answers the mode and
   subscribes nothing: accepted like the notification levels ("Chosen
   while building" 4)? Recommended: yes.
3. An admin may read a limited project through a token they make for an
   integration that's in it (only the audit log records the token): said
   in `integrations.md`? Recommended: yes.
4. Admins see "Remove image" on an integration's person page (they manage
   it on its page anyway); "Assigned to" on the to-dos page lists
   integrations (picking one lists nothing); a deactivated integration
   shows under "People who left"; the API answers in the language of an
   `Accept-Language` header for an integration (it has no language of
   its own, like a person without one): all accepted, `integrations.md`'s
   wording about the language adjusted? Recommended: yes.
5. No rate limit on the API: accepted until abuse shows? Recommended:
   yes.

**Decided** (2026-12-17, the user): questions 1–3 and 5 as recommended;
of 4, filters by assignee leave integrations out, since nothing can be
assigned to them (the activity's person filter keeps them: there it
filters by who did something); the rest of 4 accepted (an integration
under "People who left" is fine).

**Built (2026-12-17, `fix52-integrations`):** to fix 1, `shows_email()`
answers no for a missing address and the People page's invited,
inactive and left lists print an address only when there is one, so no
"None" for an integration (its page, the People page's and a project's
people page's groups, the inactive and left lists; tested as an admin,
staff and an external); to fix 2, "[Biwak] %(count)d tokens of
integrations weren't used for 30 days" (the German stays "Tokens von
Integrationen"); question 4, `assignee_choices()` leaves integrations
out of "Assigned to" (the to-dos page, a list's filter), the activity's
person filter keeps them; questions 1–3 and 5 and the API's language
(`Accept-Language`) written into `integrations.md` ("Verification
round 35"). No help changed: nothing it says changed.

### Round 36 (2026-12-18): after the notification code's simplification

Four agents, read-only in the `biwak-verify-*` worktrees at `7b6ebb2a`
(`main`, deployed): who is told after the simplification; mails,
digests and pushes after it; docs and files over time; visibility
through every entry point. Every bug shown with a throwaway test by the
agents and run again in this session. Held: nothing reads the dropped
columns or event keys (code, templates, admin, API, CLI, skills);
restoring is silent; visibility checked in `notify()`,
`_deliverable()` and `notifications_for()`; integrations never told;
pushes at most once; mails' 10 and 30 minutes, digests and per-change
mails never sharing a notification, two `send_mails` at once, midnight
and DST; retries checking only decision 3's list; public links ended
by every move, trash, archive and merge; the API's `read_only` with a
stale `base_version`; deleted text not kept in the shared doc state;
drafts out of lists, search and the API; a crawl as a client, an
external and an integration's read token over pages, the lantern,
search, the palette, the API and mails after a scenario of switches,
renames, moves and merges: no leak, `check_visibility` empty.

**To fix**

1. Notifications: assigned and mentioned by one edit, Dan isn't told of
   the later edits merged into it (subscribed and assigned): the edit's
   `assigned` (`items/operations.py:1444-1447`) keeps him out of every
   later `notify()` of the merged event (`activity/notify.py:340-346`).
   Round 32's to fix 1 again: its repair (`_tell_instead()`) went with
   the review.
2. Notifications: a to-do added from text whose mention is edited out
   before the mail is no longer "mentioned": not pushed, the lantern and
   mail lose "You were mentioned", out of "Mentions only"
   (`mails.add_added_counts()` requires a current `Mention`,
   `activity/mails.py:376-435`, used by `push.wanted()` and
   `lantern.prepare()`); decision 2 of the review and
   `todos-from-text.md`: once told, it stays told.
3. Pushes: a mention at 17:55 for somebody with quiet hours (working
   until 18:00) is never pushed: due at 18:05, held, and given up at
   05:55: `push.expired()` (`activity/push.py:115`) counts from
   `next_release(user, made)`, which is `made` when they weren't held
   then. Also any mention whose 10 or 30 minutes run past the working
   time's end.
4. Feed (a leak): an internal to-do moved to another project's internal
   list and within the hour into a visible list there reads "Ada moved
   Hidden point from Website to Shared" for a client (the activity, the
   project's, its page, Home): the first move is internal, among
   `_others()`, and `netted()` names it with `add_projects()`, which
   checks only the project (`activity/feed.py:907-916, 1662-1677`).
   `access.md`: arriving internal takes its past out of clients' sight.
   See question 6.
5. Stale text: `lantern.md` ("A mention removed before its mail takes
   its notification out…", the badge's loaded kinds), the docstrings of
   `_comment_mentions`, `edit_comment` and `delete_comment` ("sends
   none"), `activity/lantern.py`'s "net change", "cancelled out",
   `bookmarked()`.

**Risks** (not shown): events written by the old pods during the deploy
of `50e066b9` may keep `unmentioned` (person IDs) and the others, which
the API no longer strips (checked 2026-12-18 in a copy of production:
no event has any of them); `save_left()`
waiting while somebody else keeps the editor open without typing (the
nightly `save_pending()` saves it); `restore_doc_version()`,
`save_version()` and uploading to a doc not checking again under the
doc's lock; `biwak files download` overwriting a file of the same name;
a long `send_mails` retrying a failed first attempt in the same run;
`feed._filled()` reading moves into a list regardless of visibility
(stops netting, names nothing); the calendar's `DTSTAMP` (accepted).

**Questions**

1. Check-ins: added to and removed from a question's people asked within
   one session deletes their unsent notifications (`notify.py:367-377`),
   netting that the review's decision 4 didn't remove: it goes, they're
   told as for any change? Recommended: yes.
2. Retries: a digest (or a mail about several items) built while the
   person was staff is retried after their organization became a client
   one and delivers internal items: decision 3's "items the person can't
   see any more" checked for every item of such a mail, given up if one
   isn't visible? Recommended: yes.
3. Pushes: a mention merged into an edit's notification marked pushed
   when the person's first device was turned on isn't pushed: accepted
   like decision 6, said in `web-push.md`? Recommended: yes.
4. Docs: a doc whose creator never clicked "Done" in a project archived
   meanwhile still tells its folder's subscribers an hour later
   (`files/operations.py:836-845`): stop asking without telling when the
   project is archived, as for trashed docs? Recommended: yes.
5. Docs: a mention saved into a doc trashed in the seconds before the
   save is never told (restoring tells nobody, the mention is stored):
   accepted as a rough edge, said in `notifications.md`? Recommended:
   yes.
6. Feed (to fix 4): a run's first project is named only to viewers who
   got its first move (a client reads "moved Hidden point to Shared", as
   when the moves are more than an hour apart)? Recommended: yes.

**Decided** (2026-12-18, the user): 1 as recommended (the netting
goes); 2 no new check, "super rare", and the one-item mail's check
goes too: retries send as built, checking only deactivated,
undeliverable and "No mails" (the person could see the item when it
was built; replaces that part of the review's decision 3); 3 as
recommended; 4, 5 and 6 only if simple ("worse is better"): 4 and 6
are built the simplest way, 5 accepted and said in `notifications.md`.

**Built (2026-12-18, `fix53-notify`):** to fix 1, the swap of "assigned
and mentioned" is the change's own: `record()` drops `assigned` when an
edit merges into the event, so the merged edit tells them as any
subscriber (the first change again with it, a rough edge written into
`lantern.md`), and `candidates()` subtracts `assigned` plainly; to fix
2, `mails.add_added_counts()` no longer asks for a current `Mention`: a
to-do of the adding with a mention then (`mentioning`) that the person
sees now keeps "mentioned" for everybody it told as mentioned (the
event doesn't say whom each to-do mentioned, so it counts for all of
them: a rough edge, in `todos-from-text.md`), one query less; to fix 5,
`lantern.md` (removed mentions, the badge's loaded kinds), the
docstrings of `_comment_mentions()`, `edit_comment()`,
`delete_comment()`, `lantern.py`'s and the API's "mark unread";
question 1, the people-asked netting in `notify()` went (`checkins.md`,
dated; the help says nothing of it); question 5 in `notifications.md`.

**Built (2026-12-18, `fix53-delivery`):** to fix 3, `push.expired()`
counts the 12 hours from the next start of the working time after the
push is due at the latest (`mails.WAIT_AT_MOST` after the notification),
so a mention at 17:55 for somebody working until 18:00 goes the next
working morning (`QuietTest.test_due_after_the_working_times_end`; one
line, the `max()` went, outside quiet hours it's given up 12½ hours
after it was made instead of 12); question 2, `_undeliverable()` no
longer checks the item (`_seeing()` went): a retry of a one-item mail or
a check-in mail goes as built to somebody who can't see the item any
more, trashed too (`AboutAnItemTest`, the check-in summary's retry
test turned around; `OutgoingMail.item` stays for the admin), said in
`mail-sending.md`, `notifications.md` and `checkins.md`; the "added
you" mail's projects and the stale to-dos mail's staff check stay;
question 3 said in `web-push.md`. The help says nothing that changed.

Built (2026-12-18, `fix53-feed`): to fix 4 with decision 6,
`netted()` drops, for a client, the runs whose first move the client
didn't get (`is_client_visible` false, among `_others()`): each move
reads as it is, "Ada moved Hidden point to Shared", on the activity,
the project's, its page and Home; staff still read "from Website"
(`FirstMoveInternalTest`, `feed.md`). Decision 4: `tell_unanswered()`
sets `tell_pending` false without telling for a doc whose project is
archived, under the locks it already takes, so bringing the project
back tells nobody either (`files.md`, the help's "Docs").

**Decided and built** (2026-12-18, the user, `fix53-retries`): retries
check only deactivated (or deleted), undeliverable and "No mails": the
stale to-dos mail to somebody made a client since and an "added you"
mail whose recipient left its projects go as built too
(`_undeliverable()`; `OutgoingMail.projects` went, migration `outbox`
0016); `mail-sending.md`, `notifications.md`, `stale-todos.md`. Round
36's risk of the dropped event keys checked in a copy of production:
none left.

### Round 37 (2026-12-20): round 36's fixes, people and to-dos over time

Four agents, read-only in the `biwak-verify-*` worktrees at `78a31508`
(`main`, deployed): notifications, mails, digests and pushes after round
36's fixes; the outbox's retries, the feed's first move and docs in
archived projects; people over time (new); to-dos and check-ins over
time. Every bug shown with a throwaway test by the agents; the lines
read again in this session. Held: `record()` dropping `assigned` on a
merge through every path to `update_todo()`; `add_added_counts()`
without a current mention (clients lose it once the to-do is hidden);
`push.expired()` with merges, revivals, people away and DST; check-ins'
people asked without netting; nothing reads `OutgoingMail.projects` or
`_seeing()`, migration `outbox` 0016 safe on existing rows, the decided
retries go; no internal project or list name reaches a client across
three projects on every page of the feed; deactivating and activating
(sessions, tokens, calendar links, devices, subscriptions), members
leaving, role changes, mentions; repeating to-dos (dates, clamps,
counts, carriers, trash and archive), check-ins across DST, pausing and
resuming, answers by mail, the purge's cascades, stale to-dos' days.

**To fix**

1. Previous to-do: a next to-do whose previous one was reopened and
   then marked obsolete reads "Previous: completed … by Biwak"
   (`items/todo.html:84-89` checks only `is_completed`);
   `stale-todos.md`: obsolete isn't done anywhere.
2. People who left not marked "(inactive)" (`handover.md`: "everywhere
   people show… one rule"): the People page's teams
   (`teams/_teams.html:27`), reactions' "Who?" and their titles
   (`reactions/_reactions.html:20,45,98`), the CLI's `biwak members`
   (`with_away()`, `core.py:476-483`), `biwak teams`
   (`people.py:563-570`) and `biwak orgs show` (`people.py:365-367`).
   The handover skill proposes assignees from `biwak members` and
   doesn't say to leave inactive members out.
3. To-dos page: across projects, "Assigned to" offers only members of
   active projects (`items/by_due.py:91-93`), so somebody who left,
   still assigned in another all-access project (a copied list keeps
   them assigned without making them a member) or in a template, can't
   be filtered for after their own projects are archived ("not one of
   the available choices"); `handover.md`: the filter offers inactive
   people so their open to-dos can be handed over. The API's
   `--assignee` works.
4. Stale text: `tell_added()`'s docstring (`projects/operations.py:186-189`,
   "unless the person is in none of its projects any more"),
   `stale-todos.md:207-208` ("and for somebody made a client since"),
   `activity/push.py`'s module docstring, `TTL` comment and `send_due()`
   ("12 hours after it was made").

**Risks** (not shown): `purge_trash()` counting items skipped because
their project was busy (`items/operations.py:3154-3175`, the number
only); a to-do trashed on its own before its list is purged 30 days
after its own trashing, gone if the list is restored later (unwritten);
a repeating to-do completed in an archived list keeps its rule.

**Questions**

1. Pushes: a mention read in the lantern before its push, then an edit
   merged in within the session, makes it unread again
   (`notify.py:457`) and pushes "You were mentioned" 10 minutes later.
   Reading sets `pushed_at` too ("at most once"; a new mention merged in
   after reading isn't pushed then, as after a push)? Recommended: yes.
2. Feed: staff's "Visible to clients" filter (`?clients=on`) nets runs
   whose first move was internal ("from Website to Garden") where the
   client reads "from Shop to Garden" (`feed.py:1667` checks
   `user.is_client` only; `HiddenChainTest` says the filter nets as a
   client's view): drop those runs for the filter too? Recommended: yes.
3. Feed: an internal to-do moved Website → Shop (internal) → Shop's
   visible list → back to Website's visible list within the hour: staff
   read "moved Secret to Shared" (within Website), the client "from Shop
   to Website", more than staff (round 33's question 12: never more
   than staff's). Accepted as a consequence of decision 6? Recommended:
   yes.
4. Docs: the creator's own "Done" (page or `POST docs/<id>/tell/`) in a
   project archived meanwhile still tells (`files/operations.py:776`);
   a doc trashed when the project was archived is told an hour after
   being restored in the project brought back; archived and brought back
   within the hour tells. Accepted: an explicit "Done" tells, restoring
   counts as a change, the check reads the project when the hour is up?
   Recommended: yes, said in `files.md`.
5. Home's "Waiting on others" keeps to-dos assigned to people who left
   (`projects/home.py:42-49`): keep them as a reminder to hand them
   over? Recommended: yes, said in `dashboard.md`.
6. Stale to-dos: trashing and restoring a to-do on its own restarts its
   stale clock (its events count as activity), trashing and restoring
   its list doesn't: accepted and said in `stale-todos.md`?
   Recommended: yes.
7. API: a check-in's `time_of_day` with a UTC offset (`"09:00+05:00"`)
   is stored as 09:00 in the installation's time zone
   (`checkins/schedule.py:46`): refuse it with a 400? Recommended: yes.

**Decided** (2026-12-20, the user, "worse is better"): 1 no change,
the merged edit may be relevant and is pushed again (less code), said
in `web-push.md`; 2 as recommended; 3 fixed only if simple, otherwise
accepted and said in `feed.md`; 4, 5 and 6 accepted, said in
`files.md`, `dashboard.md` and `stale-todos.md`; 7 strict like the
dates (round 12): a `Time` type in `api_conventions.py` taking only
"HH:MM" or "HH:MM:SS", no offset, ninja's 422 like every other wrong
type, for every time the API takes (a check-in's `time_of_day`, the
settings' working times).

Built (2026-12-20, `fix54-feed`): question 2, `merge()` and `netted()`
take `as_client`, which the feed's filter "Visible to clients" sets:
the runs whose first move clients didn't get are dropped as for a
client (`FirstMoveInternalTest.test_the_filter_reads_as_the_client`,
`feed.md`). Question 3 fixed, one condition: a client's
run whose first move was internal keeps its span when it ends in the
project it began in (its line names no project), so the client reads
the move within Website as staff do
(`FirstMoveInternalTest.test_back_in_the_first_project`, `feed.md`).

**Built (2026-12-20, `fix54-todos`):** to fix 1, an obsolete previous
to-do reads by its title (`stale-todos.md`); decision 7, `Time` in
`api_conventions.py` for a check-in's `time_of_day` and the settings'
working times (an offset there was a 500 before), `api-cli.md`; to fix
4's stale text; decisions 1, 4, 5 and 6 said in `web-push.md`,
`files.md`, `dashboard.md` and `stale-todos.md`. The help says nothing
that changed.

**Built (2026-12-20, `fix54-people`):** to fix 2, "(inactive)" in the
People page's teams, reactions (`{% short_name … inactive=True %}`),
`biwak members`, `biwak people`, `biwak teams` and `biwak orgs show`
(CLI 0.103.2), the handover skill proposing only active members; to fix
3, "Assigned to" across projects also offers people assigned to open
to-dos the person sees (`handover.md`, `todos.md`). The help already
said both.

### Round 38 (2026-12-21): round 37's fixes, docs, the API and CLI, who did what

Four agents, read-only in the `biwak-verify-*` worktrees at `0b1b6f53`
(`main`, deployed): round 37's fixes over time; docs and files over
time; the API and CLI against the pages; who did what and the admin
(new). Every bug shown with a throwaway test by the agents; the lines
read again in this session. Held: `as_client` passed only where the
filter is, chains across three projects, renames and the trash read
alike for staff, clients and the filter; the `Time` type (24:00, other
digits, newlines refused); the API's operations, permissions,
validation, archive and trash checks against the pages; every path and
key the CLI sends exists, `MINIMUM` (0.94.0) holds; audit names for
pages, tokens, replies by mail, the webhook, `send_mails`,
`fairy_tasks`, the importer, live saves and migrations, none leaking
between requests (`CONN_MAX_AGE=0`, nothing in threads); jobs' events
named "Biwak"; only active admins reach the admin, editable exactly
people, organizations and message categories, through the operations;
restoring versions and read-only docs, public links, attachments,
older versions staff only, the docs' websockets' access.

**To fix**

1. To-dos page (round 37's fix 3): "Assigned to" across projects offers
   people assigned in templates and archived projects or lists, whose
   to-dos the page then doesn't list (`items/by_due.py:98-104` against
   `due.todos()`, `items/due.py:135,161`): everybody who left with open
   to-dos in an archived project stays under "Inactive" for good. The
   same scope as `due.todos()`; `handover.md` and `todos.md` (templates
   are the per-project page's).
2. CLI: `biwak subscriptions --item` shows subscribers who left (and
   "Added by") without "(inactive)" (`notifications.py:31-36`), a list
   of people round 37 missed. See question 5 for the other names.
3. Docs: restoring a version (and saving one) of a doc trashed between
   the page's `item_for()` and the lock goes through in the trash, an
   `edited` event on the trashed item (`files/operations.py:724-755`
   without `_refuse_unwritable()`, which `update_doc()` and `tick_doc()`
   have; round 36's risk): `Gone`, 410.
4. CLI: `biwak reactions create ITEM "nice  work"` (two spaces) never
   removes the reaction: the API stores it with the spaces collapsed
   (`clean_content()`), the CLI compares the raw argument
   (`todos.py:1046`).
5. `auditing.md`: the tables left out of the audit log aren't all named
   (doc versions and their co-authors, stale warnings, mentions,
   `items_editing`, held summaries, `importer_importedobject`, sessions,
   `django_admin_log`): one sentence, no new triggers.
6. OpenAPI: `Time` is documented as `format: time`, which RFC 3339
   reads with an offset, the one thing it refuses: a `pattern` for
   "HH:MM[:SS]".

**Risks** (not shown): a client's message edit (`update_message()`)
and `update_upload()` not checking visibility again under the lock (the
API rolls back on its final `item_for()`, the page's edit commits; its
event is internal); a live upload into a doc trashed meanwhile (round
36); `POST checkins/{id}/answer/` and `PATCH comments/{id}/` without a
`base`, undoing a box ticked meanwhile; `lantern --read ITEM
--mentions` ignoring `--mentions`; a forwarded mail's subject over 500
characters as the title; `PUT me/notifications/ {"working_from": null}`
a 200 where a check-in's `time_of_day: null` is a 400; "Assigned to"
across projects without `known_to()` (holds while open assignees are
the projects' people); "Logged actions" counting the whole table on
every load; no test of the audit name per entry point.

**Questions**

1. Admin: the Django admin shows limited projects' content to admins
   who aren't members ("Logged actions"' row data, "Outgoing mails",
   "Reply tokens"), where `access.md` says admins don't see it without
   joining: accepted (round 1: admins get what they need to protect the
   data), said in `access.md` and `auditing.md`? Recommended: yes.
2. Admin: "mail undeliverable" is an editable date in the person's
   form, a date in the future is never cleared by a delivery
   (`accounts/admin.py:132`, `outbox/events.py:160`): read only, cleared
   with the existing action? Recommended: yes.
3. Feed: a client's run split by somebody else's netted round trip
   still reads "from Shop to Website" where staff read the move within
   Website (`final_state()` joining runs, `feed.py:885-912`; round 37's
   question 3 across runs): accepted, said in `feed.md`? Recommended:
   yes.
4. Docs: restoring a version brings its mentions back, told as the
   restorer's: accepted ("mentioning them again tells them again"),
   said in `files.md`? Recommended: yes.
5. CLI and pages: people who left unmarked where they acted: the CLI's
   comment authors, the feed's and the lantern's actors, a message's
   "By", check-in answers, the trash's and versions' creators; the
   to-do peek's comment authors, the project page's "· creator ·", doc
   versions. Marked everywhere, or `handover.md` says lists of people
   only? Recommended: the CLI everywhere through one helper
   (`actor()`, `echo_comments()`), the three pages with the existing
   mark.
6. CLI: no command comments on messages, docs, files or check-in
   answers (`biwak todos comment` reads the to-do first, a 404), though
   `POST items/{id}/comments/` takes them; the from-mail skill proposes
   it for messages: `biwak comments create --item ITEM TEXT
   [--attach]`, the skill updated? Recommended: yes.

**Decided** (2026-12-21, the user): all as recommended: 1 accepted,
said in `access.md` and `auditing.md`; 2 the date read only, cleared
with the existing action; 3 and 4 accepted, said in `feed.md` and
`files.md`; 5 marked everywhere, the CLI through one helper, the
three pages with the existing mark; 6 `biwak comments create --item
ITEM TEXT [--attach]`, the from-mail skill updated.

**Built (2026-12-21, `fix55-docs`):** to fix 3, `save_version()` and
`restore_doc_version()` refuse under the doc's lock (`Gone`, 410,
`TrashedMeanwhileVersionsTest`, `files.md`); to fix 1, `due.py`'s
`across_projects()` scopes "Assigned to" as the page lists
(`handover.md`, `todos.md`); decisions 3 and 4 in `feed.md` and
`files.md`.

**Built (2026-12-21, `fix55-admin`):** decision 2, `mail_undeliverable_at`
read only (`mail-sending.md`); to fix 5, `auditing.md` names every table
without a trigger (also Django's and allauth's tables nobody changes,
the outbox and inbound mails); decision 1 in `access.md` and
`auditing.md`; to fix 6, `Time` documented with a pattern
(`api-cli.md`).

**Built (2026-12-21, `fix55-cli`):** to fix 2 and decision 5, the CLI's
`name()` marks people who left wherever it names them (also public
links, invitations, tokens' makers, `docs tell`), the peek, the project
page's docs and files and a doc's versions with `{% short_name …
inactive=True %}` (`handover.md`, the help's orientation chapter); to
fix 4, the CLI collapses a reaction's spaces; decision 6, `biwak
comments create --item ITEM TEXT [--attach]` with a new `GET
items/{id}/` (`item_for()`, `api-cli.md`), the from-mail skill and the
help's CLI chapter; CLI 0.104.0, `MINIMUM` unchanged. Asked by the user
the same day: blank lines above `biwak todos`' headings and between
`biwak items history`'s changes.

**Risks addressed (2026-12-21, asked by the user; `fix56-locks`,
`fix56-cli`):** round 38's message and file edits checked under the
lock (`refuse_unseen()`, for everybody, as `_replace_upload()`), round
36's live upload into a doc trashed meanwhile refused (`Gone`); a
forwarded mail's subject was already cut to 500 when parsed (tests
added, `forwarding.md`); `null` in `PUT me/notifications/` a 400 as in
the other updates; `base_version` on comment edits and answers (409,
`version` in their outputs, the CLI's `--version`, `editor.md`: to-dos',
messages' and files' API saves still have none); `biwak files download`
keeps an existing file unless `--force`; `biwak lantern` refuses
`--mentions` with one ITEM; CLI 0.105.0, `MINIMUM` unchanged. Still
open, accepted as harmless: the purge's count, a to-do trashed before
its list purged on its own 30 days, a repeat completed in an archived
list keeping its rule, "Logged actions" counting the whole table, no
test of the audit name per entry point, `known_to()` across projects.

### Round 39 (2026-12-22): visibility, round 38's fixes, the import, the pages listing items

Four agents, read-only in the `biwak-verify-*` worktrees at `a7302dc8`
(`main`, not deployed yet): visibility through every entry point; round
38's fixes over time; the Basecamp import (its first area of its own
since round 15); search, Home, the to-dos page, the palette, bookmarks
and the trash (new). Every bug shown with a throwaway test by the agents
and shown again in this session, questions 1 to 5 too. Held: `GET
items/{id}/` and `comments create --item`, comment edits and answers
with `base_version` checking access before the conflict, integrations'
reach, attachments, moves, live updates, the calendar feed; round 38's
refusals for docs, messages and files, the CLI's 0.104.0 and 0.105.0
changes; an import telling and mailing nobody, its exemption from every
refusal under the locks, integrations in imported projects, who and when
events name; the palette's other actions against the buttons, the to-dos
page across projects, the trash, every text searchable.

**To fix**

1. Ticking a box of a check-in answer hidden or trashed meanwhile goes
   through, with an `edited` event: a client changes what they don't see
   anymore (`items/operations.py`, `tick()`; `checkins/operations.py`,
   `update_answer()` without `refuse_unseen()`): `Gone`, 410.
2. `tick()` raises its conflicts (409, "Changed by Ada a moment ago.",
   and who is editing) before checking that the person still sees the
   item: a client learns of an internal edit, who and when, not what.
   `refuse_unseen()` after locking, for every kind, as for comments.
3. Staff editing a to-do, a folder or a check-in question trashed
   meanwhile: saved in the trash, an `edited` event (`_locked_todo()`
   refuses clients only; `update_folder()`, `update_question()` not at
   all); round 38 fixed messages and files. The to-do through its page,
   the other two through their operations.
4. Renaming a check-in question makes every open edit of an answer stale
   ("You changed this a moment ago", 409 in the API): `editing.version()`
   and `answer_version()` hash the title, which is the question's. The
   text alone, so it's also the version ticking uses.
5. A project's to-dos page offers people in "Assigned to" whose only
   to-dos are in archived lists, which it doesn't list
   (`items/by_due.py`; round 38's fix 1 per project).
6. Home's bookmarks leave out an archived list but show the to-dos in it
   (`projects/home.py`, `bookmarked_items()`).
7. The palette offers "Edit" (**e**) on a read-only doc, where the page
   has "Watch live" (`palette/actions.py`).
8. Import: a completion without its person in Basecamp isn't noted as
   the import's (`importer.py`, `_from_basecamp()` for the archived ones
   only; `import-basecamp.md` says it is). Unknown whether Basecamp ever
   leaves the person out.

**Questions**

1. Import: a message, doc, file or forward staff made internal in Biwak
   is visible to clients again after any change in Basecamp (a new
   comment), with the internal comments written meanwhile. The rule was
   decided on 2026-11-29 ("the importer should follow Basecamp", against
   following only a changed switch); the internal comments weren't
   mentioned then. Keep it, the report naming what clients see again and
   how many of Biwak's comments with it? Recommended: yes.
2. Import: a to-do staff moved from a visible into an internal list goes
   back, visible, after any change in Basecamp ("Moves are followed").
   Only when its place in Basecamp changed since the last run?
   Recommended: yes.
3. Import: a to-do handed over in Biwak from somebody deactivated here
   goes back to them after any change in Basecamp, the new assignee
   taken off. Leave out people deactivated in Biwak when assigning and
   subscribing, keep who took over, say it in the report? Recommended:
   yes.
4. Search and public links: `updated_at` moves with a title, a doc's
   text or a file's new version, not with a message's text, a to-do's
   notes or a file's description, so those stay down in search and show
   the old date, on public pages too. Every edit of the item's own title
   or text moves it, comments and other fields don't, said in
   `search.md` and `public-links.md`? Recommended: yes.
5. A client trashing their own to-do hidden meanwhile goes through, the
   one change `access.md`'s "Decided under the locks" doesn't name:
   `Gone` too? Recommended: yes.
6. Repeating to-dos: the next one takes over the subscribers, not the
   bookmarks, which stay on the completed one. Carried over?
   Recommended: yes.
7. CLI: `biwak todos`, `bookmarks` and `trash` print titles with the
   mentions' syntax (`[@Bob](person:12)`), only `biwak search` as shown:
   `shown_title` in `ItemOut`, printed everywhere? Recommended: yes.
8. API: `base_version` for an answer that isn't there anymore (trashed,
   an older occurrence's) creates a new one, as the page does: accepted,
   said in the field's description? Recommended: yes.

**Risks** (not shown): the live editor's upload refused with 410 shows
its generic error (the answer is HTML, the script reads JSON); pinning
and unpinning a message trashed meanwhile; staff or an integration
removed from a limited project meanwhile still editing a to-do (fix 3
would cover it); the 409's "Changed by" naming an edit made while the
item was internal, without a race; `comments create --item` warning by
what it read before posting; the palette's actions after a live update
("Complete" on a completed to-do, harmless); the search page's project
filter offering archived projects, which find nothing without "Include
archived"; import: subscribers replaced after a stopped first run,
subscribing people deactivated in Biwak (question 3), a second account
for somebody back with a new ID after their address changed here,
mention syntax typed in Basecamp becoming a mention.

**Decided** (2026-12-22, the user): all as recommended: 1 the rule
stays, the report names what clients see again and how many of Biwak's
comments with it; 2 a to-do's place followed only where it changed in
Basecamp since the last run; 3 people deactivated in Biwak left out when
assigning and subscribing, who took over stays, the report says it; 4
every edit of an item's own title or text moves `updated_at`, comments
and other fields don't; 5 `Gone` too; 6 bookmarks carried over; 7
`shown_title` in `ItemOut`, printed everywhere; 8 accepted, said in the
field's description.

**Built (2026-12-22, `fix57-locks`):** to fix 1 to 4, decisions 5 and 8
(`access.md`, `checkins.md`); also pinning and unpinning a message
(`Gone`), "Assign…" on several to-dos, and `answer()` checking access
before its "answered elsewhere" conflict. Completing, reopening and
marking obsolete a to-do trashed meanwhile still go through for staff
(decided for completing on 2026-11-29, round 7). An answer's form open
during the deploy is refused as stale once.

**Built (2026-12-22, `fix57-lists`):** to fix 5 to 7 ("Watch live" in the
palette without a shortcut, also for who can't change the doc, as the
page's button); decision 4 (`text_changed()`, `search.md`,
`public-links.md`, also a list's description); decision 6: moved, with
their dates, for who sees the next to-do, not back when the completed one
is reopened (`todos.md`); decision 7, also for the titles outside
`ItemOut` the CLI prints (`api-cli.md`), CLI 0.106.0, `MINIMUM`
unchanged.

**Built (2026-12-22, `fix57-import`):** to fix 8, decisions 1 to 3
(`import-basecamp.md`). Chosen while building: what's internal in Basecamp
never stays in a place clients see, wherever staff put it; to-dos from
before their place was noted follow Basecamp only when their last move
wasn't made in Biwak (a move in Basecamp of one last moved in Biwak is
missed once).

**Found while building, decided 2026-12-22 by the user:**

- Import: docs, files and folders had decision 2's problem: a doc staff
  moved from a visible into an internal folder went back, visible, after
  any change in Basecamp, not named in the report (shown with a
  throwaway test). The same rule for them: a place is followed only where
  it changed in Basecamp since the last run.
- The same gap as to fix 3, read only: pausing and resuming a check-in
  question, a folder's order, "Keep open", and reopening or marking
  obsolete a to-do, trashed meanwhile: refused too (`Gone`); completing
  stays as decided on 2026-11-29 (round 7).

**Built (2026-12-22, `fix58-locks`, `fix58-import`):** both. `reopen()`,
`mark_obsolete()`, `stale.keep()`, `pause()`, `resume()` and
`set_ordering()` refuse under the lock (`access.md`). Docs, files and
folders keep staff's place through the to-dos' `_follows_place()`
(`import-basecamp.md`); chosen while building: one staff moved to the top
level stays internal, or as they switched it, one staff moved from there
into a folder gets no switch from Basecamp; the report also names a doc
or file staff put away by moving it that clients see again. Two leaks
found and closed on the way: something new and internal in Basecamp in a
folder staff had moved into a visible one was created visible, and a
subfolder made visible (or a folder moved into a visible one) showed its
unchanged internal children; both go into the twin now.

**Solved:** `LiveConsumerTest.test_made_a_client_without_a_message` and other
tests of `biwak/live/` and `biwak/collab/` failed on the user's machine when
it's loaded, also before these changes, not in CI. Not a bug in Biwak: the
Podman machine (2 CPUs, a load of 15, several projects' databases) takes
0.3 to 1.4 seconds for a new PostgreSQL connection, the tests wait 0.1 to 1
second. Five seconds for connecting alone didn't help (tried 2026-12-22):
an `rspack build` of an image, running since 2026-12-19, took 1.7 of the 2
CPUs, and PostgreSQL's image is x86, emulated on the Mac's ARM processor.
With the build stopped and Podman restarted (the same day) a connection
takes 0.1 seconds and 77 of the 79 tests passed; the other two (a row left
by a stopped run, and `test_follows_its_item_into_another_project`, whose
half second of waiting was too short once) passed three times of three
after that. If they fail again: look for what loads the Podman machine,
then try an ARM image of PostgreSQL.
