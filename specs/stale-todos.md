# Stale to-dos: warned, then marked obsolete

**Status:** built (2026-11-26): `Todo.obsolete` and `mark_obsolete()`,
`Event.actor` nullable ("Biwak"), `Group.stale_after`,
`biwak/items/stale.py` (the query, the daily run, the mail, keeping),
`./manage.py stale_todos`; the weekly to-dos removed. Off until
`STALE_TODOS=True`.

**Depends on:** `notifications.md` (events, who gets told, mails, the
weekly to-dos this replaces), `todos.md` (completing, recurrence),
`start-dates.md`, `quiet-hours.md`, `mail-sending.md`.

**Touches:** `biwak/items/` (marking obsolete, the completed rows, the
to-do's page, groups' form), `biwak/activity/` (`Event.actor`, the
warning mail, removing `weekly.py`), `biwak/palette/actions.py`,
`fairy_tasks`, the API and CLI, `docs/todos*.md` and
`docs/notifications*.md`, `notifications.md`.

## Why

Old to-dos pile up and get discovered by accident months later. Nobody
scrolls through their lists, and the weekly to-dos mail repeats the
to-dos page, so it doesn't help either. Instead, to-dos nobody touches
are marked obsolete, after a warning to the staff following them.
Whoever still wants one says so with a click or any comment ("I still
want to do this").

## Obsolete

A to-do is completed as **done** (as now) or marked **obsolete**
(decided 2026-11-26 with the user: "Obsolete", German "Hinfällig"; a
mark that's useful by hand too, not only for the automatic closing,
like GitHub's "Close as not planned").

- `Todo.obsolete` (a boolean next to `completed_at` and
  `completed_by`, which are set as when completing), an event
  `marked_obsolete` (`Action.MARKED_OBSOLETE`, instead of `completed`),
  telling as completing does. Reopening clears it (`reopen()`, the
  usual `reopened` event).
- **Whoever may complete it** may mark it obsolete: "Mark as
  obsolete" in the to-do's "More" menu (`items/_more.html`, no
  question: reopening undoes it) and in the palette, the API
  (`POST /api/v1/todos/{id}/obsolete/`, like `complete/`), the CLI
  (`biwak todos obsolete ID…`). The rows' checkbox stays "done".
  Several at once go through `POST /api/v1/todos/obsolete/` (`ids`), all
  or nothing like `todos/assign/`, and `biwak todos obsolete A B` uses it
  (decided 2026-11-28 by the user, verification round 3: a request per
  to-do stopped halfway). A completed to-do stays as it is; the CLI
  says "#12 Tent was completed already." for it, not "Marked …"
  (verification round 4, 2026-11-29), and "#12 Tent was obsolete
  already." for an obsolete one (round 5, the CLI asks first).
- **Completing an obsolete to-do makes it done**, everywhere: the page's
  toggle (`done=1`), the API's `complete/`, `biwak todos complete`
  (decided 2026-11-29 by the user, verification round 5: it stayed
  obsolete and the CLI said "Completed"). `complete()` clears
  `obsolete`, records `completed`, and a recurring one creates its next
  one, as after reopening it.
- **Shown:** completed rows and the to-do's page show "Obsolete" (muted
  and struck through like done ones, with the word as a badge) and
  "Marked as obsolete by Ada on 3 March", or "Marked as obsolete after
  90 days without activity" when it happened automatically. The
  feed and the history: "Ada marked it as obsolete." No celebration
  (`celebrations.md`), not counted as done anywhere: Home, the feeds'
  filters, the agent skills' "done this week"
  (`cli/biwak_cli/skills/`), what the API's `completed` lists say
  (`obsolete: true` on every to-do).
- **Recurring** to-dos marked obsolete create no next one: the series
  ends (decided 2026-11-26). A next one whose previous was reopened and
  marked obsolete since names it by its title on "Previous:", as when
  the previous is open, not "completed … by" (decided 2026-12-20 by the
  user, verification round 37).

## What is stale

An open to-do (not trashed, not a template, not in an archived list or
project) is stale when the latest of these is more than its group's
`stale_after` days ago (**90** by default, decided 2026-11-26):

- its **last activity**: its latest event except reactions, or its
  creation. Reactions don't count, as they don't for a project's
  activity (`_touch_project()` in `activity/operations.py`), so it's
  one rule for both;
- its **due date**: overdue to-dos count too (decided 2026-11-26: a
  comment is enough to keep one), from their due date;
- its **start date**: one starting later was put aside on purpose.

Dates count from the start of their day in the installation's time zone
(`TIME_ZONE`), like every other date (fixed 2026-11-28, verification:
they were compared at midnight UTC, an hour or two late), and the 90
(or 180) days are local days (`stale.LocalDaysLater`, decided
2026-11-29 by the user, verification round 4: added in UTC, they were an
hour off local midnight across a clock change).

What that makes count, with the code as it is (decided 2026-11-26:
whatever needs no special cases): editing, ticking a box in its notes
(an edit, `tick()`), commenting (also by mail), assigning and
unassigning, moving to another group or list, completing and reopening,
"Keep open". Not counting: reactions, reordering within its group, and
ticking a box in a comment (neither records an event). To-dos added
from a text (`add_from_text()`) have no `created` event of their own:
their creation counts. Imported to-dos count from their imported
events, which have the original times.

**Not activity either** (written down 2026-11-29 by the user,
verification round 5): deleting a group kept for a year (its to-dos
are ungrouped, 90 days from their last activity, so some are warned at
the next daily run) and moving a list to another project (an event on
the list, none on its to-dos). Neither is an event of the to-dos, so
their clock goes on as before. Nor is **merging a list** into another
one (decided 2026-12-02 by the user, verification round 12): its
to-dos' `moved` events, marked `merged` (`merging-lists.md`), don't
count (`stale._activity()`), so a merge doesn't start their clock
again. Neither do the `unassigned` events of clients a merge into an
internal list takes off its to-dos, marked `merged` too: the merge wins
(decided 2026-12-02 by the user, verification round 13: they made the
to-dos active again).
Nor are **unassignments a change of the list or project or of the
person's membership makes** (decided 2026-12-03 by the user,
verification round 14: moving a list unassigned clients who aren't
members of the new project and restarted the to-dos' clock): moving the
list to another project, hiding it, merging it, removing somebody from
the project or making it limited, a person losing access (made a
client, moved to another organization, left the own staff). Their
`unassigned` events are marked `incidental` (`unassign(incidental=True)`;
a merge's before 2026-12-03 are marked `merged`, still left out). The
rule (decided by the building agent 2026-12-03): incidental when the
cause isn't a change of the to-do. Taking somebody off the to-do,
reopening it, moving it to another list or project and the import's
changes of its assignees stay activity (the reopening and the move are
activity anyway).
**Trashing and restoring** a to-do on its own starts its clock again
(its `trashed` and `restored` events are activity); trashing and
restoring its list doesn't (the events are the list's). Accepted
(decided 2026-12-20 by the user, verification round 37).

One query a day (`fairy_tasks`), events by item and time: an index on
`Event(item, created_at)` if the plan needs one.

## Backlog groups

Some to-dos are kept on purpose: a board's "Backlog" or "Later" column,
a list of ideas. They shouldn't stay forever either (decided
2026-11-26: that's dead data too). A **group** keeps its to-dos longer:
`Group.stale_after`, days (`PositiveSmallIntegerField`, default 90),
set only to 90 or 365 (decided 2026-11-26: the model stores days, the
interface offers a switch, not arbitrary values). The group's form has
a checkbox "Keep untouched to-dos for a year" (`update_group()`,
`create_group()`), staff only; the API and CLI take the same two
values (`stale_after`, 400 for others, 403 for clients; `biwak groups
create|update … --keep-for-a-year/--no-keep-for-a-year`, the existing
commands, decided by the building agent 2026-11-26).
Copying a list and a new project from a template keep it (decided
2026-11-28, verification round 1). Ungrouped to-dos: 90 days. Not on lists (a list of ideas gets a group),
no "never". The board's column header and the list's group heading show
nothing.

## Warning

`STALE_WARNING` days (**14**, decided 2026-11-26) before marking it
obsolete:

- **Staff only** (decided 2026-11-26: it's not the clients'
  responsibility): the to-do's subscribers who are own staff or
  externals and see it. Clients are neither warned nor told when it's
  marked obsolete. Checked again when the mail goes and at its retries
  (decided 2026-12-04 by the user, verification round 17: somebody
  made a client after the run got it, with "Keep open" links): made a
  client meanwhile, they get none (`stale._deliverable()`,
  `still_warned()`; a retry goes as built, decided 2026-12-18 by the user, verification round 36),
  and the mail's "Keep open" link is a 404 for a
  client, like one for a to-do they don't see.
- **Without such a subscriber** (decided 2026-12-03 by the user,
  verification round 14: a to-do followed only by clients warned
  nobody), in this order: the list's watchers ("Watching a list" in
  `notifications.md`) who are staff, active and see the to-do; else the
  list's creator, if active staff who sees it; else the project's
  members who are such staff (`stale.recipients()`). Never clients. They
  are warned only, not subscribed; being marked obsolete later tells
  them too (below). This replaces the same day's first decision
  (who moved a list or to-dos, hid a list or removed somebody from a
  project followed the to-dos left without assignees): the fallback
  covers every way to such a to-do and subscribes nobody. **Who
  unsubscribed from the to-do** before the warning isn't warned by the
  fallback either (decided 2026-12-07 by the user, verification round
  19: they were): each step leaves them out, and when nobody is left
  the next step comes in their place (decided by the building agent
  2026-12-07, as for people not seeing it). **A watcher who stops
  watching the list** after the warning (unsubscribed from the list, its
  level lowered) isn't named in the mail, first or at a retry, unless
  subscribed to the to-do by then (decided 2026-12-07 by the user,
  verification round 19): `StaleWarning.watching` records who was
  warned as a watcher, `stale.stopped_watching()` leaves them out of
  `still_warned()` and, decided by the building agent the same day, of
  `warned()`: they aren't told when it's marked obsolete either (a
  retry goes as built: reversed 2026-12-17 by the user, review of the notification code). **The
  list they were warned for counts** (`StaleWarning.todolist`), not the
  one the to-do is in by then (decided 2026-12-08 by the building agent
  as the brief suggested, a risk of verification round 20): a move is
  activity, which ends the warning anyway, but a list merge isn't, and
  moved the to-do into a list the watcher may not watch, who was then
  neither named nor told. Warnings from before have no list: the
  to-do's list then.
- **A mail of its own** (decided 2026-11-26, not a section of the
  digest), whatever the delivery (each change or the daily digest);
  "No mails", inactive people and bounced addresses
  (`mail_undeliverable_at`) get none, as the weekly to-dos did. Not a
  notification in the lantern. Kind `stale` in the outbox, sent by
  `send_mails` from `DIGEST_AT` (07:00) or, with quiet hours, in the
  working time; skipped while away (the to-dos are marked obsolete all
  the same, the colleagues following them are told). Two runs at once:
  each marks sent only the warnings it claimed (locked, skipping those
  another run holds), so one failing leaves its warnings for the next
  (verification, 2026-11-29: the waiting run marked them sent too). A
  retry of the mail (the outbox) goes as it was built, given up only
  for the outbox's reasons, also to somebody made a client since
  (decided 2026-12-18 by the user, verification round 36;
  `mail-sending.md`; building it again without the to-dos the person
  can't see or that aren't stale any more, and holding it for the
  working time, decided 2026-12-04, were reversed 2026-12-17 by the user, review of the notification code). To-dos the person
  unsubscribed from since the warning are left out of the mail when
  it's sent (`still_warned()`; decided 2026-12-05 by the user,
  verification round 18: they were still named).
- **One mail per person and day**, plain text and HTML, in
  `language_for(recipient)`: subject "[Biwak] 12 to-dos will be marked
  as obsolete" (`ngettext`; decided 2026-11-26), heading the same with
  the date ("on 10 December"), by project and list, one row each (title
  linked, "Nothing since 3 May" or "Due 3 May", "Keep open" as a
  button), then "Comment on one or change it to keep it too." The
  settings link at the end, also as `List-Unsubscribe` (no one-click),
  like the digest.
- **Keeping:** "Keep open" in the mail (a signed link per to-do and
  person: `GET` asks, `POST` keeps, like `/unsubscribe/<token>/`), a
  banner on the to-do's page for staff while warned ("Nothing happened
  since 3 May. It will be marked as obsolete on 10 December." and
  "Keep open"), the palette, the API (`POST
  /api/v1/todos/{id}/keep/`) and the CLI (`biwak todos keep ID…`);
  several at once through `POST /api/v1/todos/keep/` (`ids`), all or
  nothing: a completed one among them keeps none (decided 2026-11-28 by
  the user, verification round 3).
  **Staff only**, like the warning (decided 2026-12-04 by the user:
  clients who saw a warned to-do could keep it through the page's
  `keep/`, the API and the CLI): `stale.keep()` and `keep_todos()` raise
  `PermissionError` for a client actor, the page's `keep/` answers 403
  (`PermissionDenied`, like the visibility switch), the API's `keep/`
  and `todos/keep/` 403 "Only staff keep to-dos open.", so `biwak todos
  keep` (marked "(staff)" in its help) fails; the banner and the
  palette weren't offered to clients already, the mail's link is a 404
  for them (round 17). Clients keep a to-do open by commenting on it or
  changing it, as anybody can.
  Keeping records an event `kept` (`Action.KEPT`, in the feed and
  history, internal, telling nobody, in `notify.SILENT`) and starts the
  clock again; any other activity does too.
- `Todo.stale_warned_at`: set with the warning; activity after it
  clears it (the daily run). A to-do with nobody to warn (not even the
  fallback) is marked obsolete all the same, 14 days later. The API's
  `stale_warned_at` follows the banner: staff only, and only while
  `stale.is_warned()` (null for clients and once something happened);
  a group's `stale_after` is null for clients (verification round 4,
  2026-11-29: both went to clients).
- **At most 20 warnings per project and day**, the oldest first
  (decided 2026-11-26): the first run would warn about every old to-do
  at once. The steady state stays below it, so it's one rule rather
  than a mode for the first weeks; a project with 300 old to-dos drains
  in 15 days.

## Marking it obsolete automatically

`STALE_WARNING` days after the warning, still untouched, `fairy_tasks`
marks it obsolete: on the date the mail and the banner promise (the
local date of the warning plus 14 days), also when that day's run starts
a little earlier than the warning's or the clocks changed meanwhile
(fixed 2026-11-28, verification round 1: it compared timestamps and
came a day late). Each to-do selected is checked again under its lock
(`_locked_todo()`, which editing, completing and moving take) before
it's marked: touched since the run selected it (commented on, edited,
completed, moved), it stays (decided 2026-11-29, after verification
round 6: it was marked all the same). A comment still being saved at
that moment isn't seen (comments don't lock the to-do). The event has
**no actor**: `Event.actor` becomes
nullable, and every place reading it (the feed, the history, the
lantern, mails' `From`, the API's events) says "Biwak" for none — the
bigger change of this part. The same for a to-do's `completed_by`
(empty after this or the import): `{% short_name %}` says "Biwak" for
none (found 2026-11-28, verification round 3: the next to-do's
"Previous:" line was a 500). Its subscribers who are staff are told as
for any marking (mail per change, the digest, the lantern); the event
is internal (`record(internal=True)`), so clients see the to-do as
obsolete but aren't told. **Those warned are told too** (decided
2026-12-03 by the user, verification round 14: the fallback's people
were warned, then not told), the same way, without being subscribed:
the people of the warning's `StaleWarning` rows (kept once mailed or
dropped, `sent_at` set; those of the warning now, `created_at` equal to
`stale_warned_at`) go into the event's `data["warned"]`, which
`notify()` treats like subscribers; the API leaves it out for clients,
like "Tell them now"'s note (decided 2026-12-04 by the user,
verification round 15). Still only who is active staff and
sees the to-do when it's marked, once for someone also subscribed. Who
unsubscribed from the to-do since isn't told, as a list's watchers who
unsubscribed from one of its to-dos aren't (decided by the building
agent, 2026-12-03). Also those whose mail was dropped (no mails, away)
are told: the lantern has it.

`STALE_TODOS = True` in settings turns it on (off by default, also in
tests but those of this part). Turned off, the daily run withdraws the
warnings (clears `stale_warned_at`, so their unsent mails are dropped):
turned on again, they're warned again before anything is marked
obsolete (decided 2026-11-28 by the user, verification). `./manage.py stale_todos` lists what is
stale now, changing nothing; run it in production before turning it on.
Per project the counts (stale, warned, to warn), then each stale to-do,
the oldest first: its ID, title, list and group, why ("Nothing since 3
May 2026", "Due 9 August 2026") and what happens to it: "warned, marked
obsolete on …", "to warn" (by the next run) or "later (over 20 a day)".
`--project ID` for one project, `--summary` for the counts only (decided
2026-11-26 with the user: counts alone gave no insight).

## The weekly to-dos go

Removed (decided 2026-11-26): it repeated the to-dos page.
`User.weekly_todos` and `weekly_todos_on` dropped (a migration),
`biwak/activity/weekly.py`, `templates/mails/weekly.*`, the outbox kind
(old rows keep theirs), the setting, the help; the API's `weekly_todos`
accepted and ignored on `PUT`, not returned; `biwak notifications
--weekly` removed (CLI version bump, `MINIMUM` unchanged: an older CLI
sending it still works). `notifications.md` loses its section and
gets a pointer here.

## Decided while building (2026-11-26, by the building agent)

- **Who keeps:** staff only (decided 2026-12-04 by the user, above;
  until then the API's `keep/`, `biwak todos keep` and the page's
  `keep/` worked for whoever saw the to-do, since a comment would keep
  it all the same). The link acts as the mail's recipient, without
  logging in (`/keep/<token>/`, signed like the unsubscribe link); 404
  for a bad token or a to-do they don't see. A completed (or obsolete)
  to-do isn't kept anywhere: the link says it's completed, the page's
  `keep/` answers 404, the API 400 "Completed to-dos can't be kept open."
  and so the CLI fails (verification round 1, 2026-11-28, consistent).
- **Who gets the mail** is decided at the warning: `StaleWarning` rows
  (`biwak/items/stale.py`) for the subscribers then (or the fallback's
  people, decided 2026-12-03). When sending, rows
  of people without mail (none, inactive, bounced, away) and of to-dos
  not warned any more are dropped, not kept for later; so are to-dos
  that aren't stale any more since the run (commented on, edited, their
  list or project archived), checked with the run's rule when the mail
  is built (verification round 1, 2026-11-28, consistent).
  **A warning whose mail is dropped because of the to-do is cleared**
  (decided 2026-12-07 by the user, verification round 19: a to-do
  whose list was archived at mail time and unarchived before the next
  run was marked obsolete without its warning ever mailed): a warned
  to-do not stale when a mail about it is built, first or at a retry
  (archived, trashed, its list or project too; commented on, completed),
  has its warning cleared at once (`stale.clear_unstale()`, from
  `still_warned()`), as the next daily run would; stale again by then,
  that run warns about it anew, with a new date. The rule (decided by
  the building agent 2026-12-07): the warning is the to-do's, so it's
  cleared for everybody warned, also who was mailed earlier that day
  (their mail's date only moves later); rows dropped because of the
  person (no mails, inactive, bounced, away, made a client,
  unsubscribed, not seeing it) clear nothing, the to-do is marked
  obsolete on the day promised, as before.
- **Clearing:** the daily run clears the warning of every warned to-do
  which isn't stale any more (touched, its dates moved, its group kept
  for a year now) or isn't open; keeping clears it at once. Until the
  run, the banner and the palette's "Keep open" are gone already
  (`stale.is_warned()` asks whether the to-do is still stale, and
  whether `STALE_TODOS` is on; verification round 2, 2026-11-28: the
  banner promised a day for a to-do commented on since).
- **Net changes:** completing (or marking obsolete) and reopening by the
  same person cancel out as before; completed, reopened and marked
  obsolete leaves "marked as obsolete" (`timeline.cancelled()`).
  Reactions only go to completing, not to marking obsolete.
- **Shown:** a `slash-circle` icon in the timeline's line when Biwak
  marked it (a person's line has their avatar, `timeline.md`);
  on the page the struck title and the badge alone, no icon (decided
  2026-12-13 by the user, UI review: three signs for one state); the timeline's "kept this open" with a
  `clock-history` icon. "Obsolete." instead of "Completed." in mails.
- The help's chapter is "Old to-dos" in `docs/todos*.md`.

## Not in this part

Decided 2026-11-26 with the user: no "by last activity" view on the
to-dos page, no cleanup skill (people ask their agent to clean up
already), projects and lists are never archived or suggested for
archiving automatically.

## Done when

- Tests of the operations: marking obsolete (completed fields, the
  event, no next one of a recurring to-do, reopening clears it), as
  staff and as a client who may complete it; keeping.
- Tests of being stale: no activity, overdue, starting later, a
  reaction not counting, an edit, a comment and a move counting, a
  to-do added from text, a group kept for a year, archived lists and
  projects, templates and trashed ones left out.
- Tests of the daily run: warning once, at most 20 per project and day
  the oldest first, activity after the warning clearing it, marking
  obsolete after 14 days, nothing with `STALE_TODOS` off.
- Tests of the warning mail: one per person and day, staff and
  externals only, never clients, not for "No mails", inactive people,
  bounced addresses or people away, quiet hours, both languages; "Keep
  open" asking on `GET` and keeping on `POST`, a bad or foreign token.
- The event without an actor rendered in the feed, the history, the
  lantern, the digest and a mail per change; not told to clients.
- Pages: the "More" menu's item and the palette's action (rendered
  JSON), the banner, the completed rows; a client getting 404 for an
  internal to-do's keep link and API.
- The API (`obsolete/`, `keep/`, `obsolete` on to-dos, groups'
  `stale_after`) and the CLI commands (`biwak/test_cli.py`); the skills
  not counting obsolete to-dos as done (`biwak/test_skills.py`).
- The weekly to-dos gone: the API ignoring `weekly_todos`, the tests of
  `weekly.py` removed.
- The help (`docs/todos*.md`, `docs/notifications*.md`) and the German
  catalog.
