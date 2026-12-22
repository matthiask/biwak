# To-dos: assignees, recurrence, board view, by due date

**Status:** built (2026-11-20; the to-do's page, the picker, the
groupings and "assigned by" 2026-11-21; filters on a list 2026-11-24).

## Assignees

- **No "When done, notify…"** (decided 2026-11-22): the people who'd
  be named are subscribed anyway and hear about the completion with
  the rest of the thread.

- Any number, everybody who can see the to-do: staff (in all-access
  projects every staff member), clients only on visible to-dos.
  Assigning somebody who isn't a member makes them a member, recorded as
  added (`add_member()`, decided 2026-11-21). One rule in
  `ops.assignable_people()` for the forms (members first), the API and
  the next to-do of a recurring one (which leaves out people removed from
  the project or no longer seeing it; deactivated ones who'd still see
  it stay assigned, not subscribed, decided 2026-11-28, `handover.md`). Completing completes for
  everybody and records who did it; assigning subscribes the assignee
  (notifying them is `notifications.md`).
- **Removed people are dropped** (decided 2026-11-21: "the removal will
  be visible in the history"): removing somebody from a project
  (`remove_member()`, withdrawing an invitation too) takes them off its
  open to-dos, trashed ones included, through `unassign()`
  (`ops.unassign_dropped()`): an "unassigned" event per to-do by whoever
  removed them, nobody told. Completed to-dos keep them: they're history
  (confirmed by the user 2026-11-21: "historical information and
  accurate"), so a sweep doesn't fill the feed with old to-dos.
  **Deactivating keeps them** (decided 2026-11-22, `handover.md`): an
  assignment documents who did or was to do the work; inactive people
  show as such and their to-dos are handed over with "Assign…".
  **Losing sight unassigns too** (decided 2026-11-29 by the user,
  verification round 5): organization changes, a project made limited,
  a list hidden from clients or to-dos moved into an internal one take
  whoever can't open them any more off the open ones (`access.md`).
  **Reopening too** (decided 2026-12-02 by the user, the risks of
  verification rounds 12 and 13): a completed to-do kept them, and
  reopened it lost nobody, so somebody removed from the project or a
  client after its list went internal stayed assigned to an open to-do
  they couldn't open. `reopen()` takes them off (`ops.unassign_hidden()`:
  an "unassigned" event after the "reopened" one, by whoever reopened
  it, nobody told), on the page, the API, the CLI and the importer's
  reopening alike.
- **The edit form** offers who's still assigned but can't be assigned
  anymore, without dropping them automatically (confirmed 2026-11-21,
  `ops.assignable_or_assigned()`; a client on a to-do made internal was
  the example until hiding unassigned them, 2026-11-29: now e.g. one
  assigned before that),
  so saving never drops anybody silently; taking them out unassigns them.
  The API's `PATCH todos/{id}/` (and `biwak todos update --assign`) keeps
  them the same way: those assigned already may be sent back, not added
  elsewhere (decided 2026-11-28).
- **A form left open** (decided 2026-11-29 by the user, verification
  round 5: it undid "Assign…" and "Due date…" made meanwhile) applies
  only what changed from what it showed: `TodoDetailForm` carries its
  dates, assignees, repeat (rule, end, count each) and whether the to-do
  was open (`shown`, JSON), and saves the fields that differ from it;
  assignees as the ones it added and took out, the others as they are
  now. The title and notes have the version (`editor.md`). A form
  posted without `shown` saves everything, as before. "Repeats until"
  is checked where it's changed, as in the API.
- **Who assigned** (decided 2026-11-21): `Todo.assignees` goes through
  `Assignment` (todo, user, `assigned_by` nullable, `assigned_at`; the
  old table name `items_todo_assignees`, audited). `assign()` records its
  actor, or `assigned_by={user pk: assigner}`; the next recurring to-do
  keeps each assignment's assigner, so does a copied list (and a
  project or list made from a template; decided 2026-11-29 by the user,
  verification round 4), the importer leaves it empty
  (Basecamp doesn't say).
- **The picker** (`frontend/people-picker.js`, `PeopleField`, also for
  subscribers and whom to notify): pills with
  × in the accent's tint, as the assignee chips when checked (not a
  solid fill: decided 2026-12-13 by the user, UI review), a field that opens the list on a click, typing or Down (not on focus
  alone, decided 2026-11-21) and filters while typing
  (Up/Down, Enter, Escape, Backspace removes the last pill; decided
  2026-11-22: Left at the field's start or Home in an empty one reaches
  the pills, Left/Right/Home/End move between them, Delete and Backspace
  remove the focused one and focus a neighbour, Right past the last and
  typing return to the field; one Tab stop, × for the mouse; the order
  isn't kept); non-members
  say "not in the project yet". The list floats over what's below, so it
  closes after a pick (typing or Down opens it again), when nobody is
  left to pick, when the field loses the focus (Tab, a click elsewhere)
  and on a click elsewhere (`data-dismiss`; decided 2026-11-21: the
  empty list stayed over the button below). Without JavaScript the `<select
  multiple>`. Used in the inline form and the to-do's edit form. Staff
  find teams in it, which pick their members (`teams.md`).

## Lists and the board

- **Groups are cards** (decided 2026-11-23, `ui.md`, "Cards"): each
  group a card with its heading inside, below each other in the list
  view, side by side on the board; the to-dos outside groups a card
  first, shown without the card (only "Add a to-do") while there are
  none.
- **Board view:** a list's groups as columns, ungrouped to-dos in a
  first column shown only when there are any; a per-list setting (list
  or board) with `?view=` to switch; dragging between columns is
  `move_todos()`, telling the to-do's subscribers and the list's
  watchers (`notifications.md`, "Watching a list"). Columns that don't fit the page widen the board up
  to the window's width (`ui.md`, "Page width", decided 2026-11-23). The board never shows completed to-dos in its columns.
- **Filters on a list** (decided 2026-11-24 by the user: "filter by
  assignee", copied from the to-dos page): the list and the board filter
  by "assigned to" only (`?assignee=`: anybody, the default, me, nobody
  active and, for staff, the people with to-dos in the list, open or
  completed, not trashed, whom they may know (`mentions.known_to()`:
  externals don't learn the names of people removed since; decided
  2026-11-24 by the user: "only people which actually have
  assignments"; first the project's members),
  inactive people last; `ListFilterForm` and
  `assignee_choices()` in `biwak/items/filters.py`, the query through
  `due.assigned_to()`). Unknown values show an error and no to-dos. A
  "Filters" menu in the header, applying itself, with the count set
  (`items/_list_filters.html`). **It opens on hover** (decided 2026-11-24
  by the user, after trying a row always there for a few hours: "the
  additional click to open it is slightly annoying", the row "much
  uglier"): resting the mouse on the button 50 ms opens it, leaving
  closes it after 300 ms (confirmed 2026-11-24) unless the select has the focus, a click right
  after keeps it open; touch screens tap as before (`data-hover-open`,
  `frontend/menus.js`). A line below the header says what is set
  ("Assigned to: Ada") with "Reset filters", so to-dos left out aren't
  taken for gone; "No to-dos match the filter." when nothing does. Not
  remembered (confirmed by the user 2026-11-24: a plain link to a list
  shows all of it). **One group** (decided 2026-11-26 by the user, a
  filter rather than a page of its own): `?group=` a group's ID or
  `none` (the to-dos outside groups, "No group"), offered only in lists
  with groups, combinable with the assignee ("Group: Later" in the
  line); only that group's card shows, in the list and on the board, so
  its "Add a to-do" adds into it, and "New group" isn't offered (the new
  group wouldn't show). A group's heading links to it alone (keeping
  the view and the assignee). Another list's group is an unknown value.
  **Groups and columns stay** while filtered by the assignee (the board's column of
  to-dos outside groups too while the list has any, matching or not,
  else the board lost its window width, 2026-11-24) and **Completed
  is filtered too**, its count, "Show more" and its fragment (decided
  2026-11-24 by the user). The view links, "Show more" and completing a
  to-do (`next`) keep the view and the filter. **Dragging places by the
  neighbour shown** (decided 2026-11-24 by the user): `todos.js` sends
  the to-do shown above the dropped ones (`after`) or, at the top, the
  one below (`before`) besides the index, and `move_todos()` puts them
  right next to it when it's still there, else at the index; to-dos left
  out by the filter keep their places. Adding inline while filtered
  shows the new to-do even when it doesn't match, until the next reload
  (confirmed by the user 2026-11-24). API: `assignee` and `group` on
  `lists/{id}/todos/` and `…/completed/` (400 for another list's
  group); CLI: `--mine`, `--assignee` (0.73.0) and `--group ID|none`
  (0.74.0) with `--list`. **A team** too, for staff (decided
  2026-12-02, `teams.md`, "Filtering by a team"): `?team=`, the to-dos
  with one of its members assigned; API `team_id`, CLI `--team`.
- **Adding inline:** "Add a to-do" opens a form in place (title, notes,
  assignees, due date, repeat); Ctrl+Enter adds and starts the next one,
  Escape or a click elsewhere closes (`frontend/add-todo.js`). "Add a
  to-do" and "New group" sit side by side under the last group.
- **Rows** (`items/_todo.html`, the same everywhere): a grid of handle,
  checkbox and content; the title wraps in the content column, then a
  line with assignees, the due badge and the signals (`glance.md`,
  checklist counts from `editor.md`).
- **Completed to-dos** (decided 2026-11-20, for lists used for years;
  shown at once since 2026-11-23, the user: "Basecamp shows the last few
  completed to dos and allows loading more. That's more useful than the
  collapsible we have now."): below the list or board, under the heading
  "Completed (142)" (a `COUNT` query, trashed ones not counted), the
  latest few in a card, newest first, and "Show more" adding the next
  (`COMPLETED_FIRST` and `COMPLETED_MORE` in `biwak/items/views.py`,
  5 and 25, confirmed by the user 2026-11-23) until none
  are left. "Show more" is a link to the list's page showing that many
  (`?completed=30`, the view kept; nonsense or fewer is the default,
  more than the list's completed count is all of them, decided
  2026-12-08, verification round 21), the way without JavaScript; htmx
  loads only the next ones
  (`/lists/<pk>/completed/?before=<completed_at ISO>,<pk>&shown=N`, an
  HTML fragment; a malformed cursor is a 400 like the other pages',
  decided 2026-12-08, was a 404) and puts the page's
  address in the bar (`hx-replace-url`), so reloading and live updates
  (which fetch the page's address) keep what was loaded. The API
  (`lists/{id}/todos/completed/`) has its cursor.
- **Reopening puts it back where it was** (decided 2026-12-13 by the
  user, verification round 27: `reopen()` put it at the end of its group,
  so reopening a row "in place" moved it for others and after a reload):
  completing keeps the to-do's position, reopening keeps it too, among
  its group's open to-dos; from the completed section as in place. When
  an open to-do of its group has that position now (renumbered by a
  move since, its group removed and its to-dos ungrouped) it goes at the
  end of its group, as before; reopened in place, its own tab moves it
  there too once the server answered (decided 2026-12-13 by the user,
  verification round 28: it stayed where it was, a drop next to it then
  going to the end): the row's script asks with `X-Biwak-In-Place`, the
  toggle answers 204, with `X-Biwak-Moved: end` when it went there, and
  the page is fetched as for a live update (`biwak:live-refresh`). Pages
  without live updates (the to-dos page, Home) fetch themselves too and
  put the rows around it in the order the server has them (decided
  2026-12-13 by the user, verification round 29: it stayed there;
  `placeAsServed()` in `frontend/celebrate.js`, keyed by
  `data-select-row` and the groups' `data-group`, a row staying
  completed kept after the one before it).
- **Completed to-dos aren't dragged:** a row completed a moment ago has
  no grip and can't be selected for its 5 seconds (`celebrations.md`),
  and a drag of a completed one (a page from before) is refused like
  other refused drags, the page loaded again with the reason as a
  message (`refused_drag()`; decided 2026-12-13 by the user,
  verification round 27: a bare 400, the page reloaded without a word).
  Also one completed while the drag waited for the lock: read again
  under it, refused the same way (`move_todos(open_only=True)` from the
  page's and the API's drags; the risks of verification round 28: it was
  moved), and by the single moves too (the page's `todos/<pk>/move/`,
  "Move to…", the API's `todos/{id}/move/`: `move_todo(open_only=True)`;
  verification round 29: they moved it). Dropped next to a row completed a moment ago, a to-do is placed by the
  open row shown next to it (`frontend/todos.js` counts only rows with
  `data-todo`; round 27: the completed one was taken as the neighbour,
  one off).
- **Locks** for lists and to-dos (`ops.lock_lists()`): the project's
  lock first (one lock per project, `access.md`, decided 2026-11-29:
  the row locks' order deadlocked in every verification round), then
  the lists' items (a list is its own root, as a switch locks it), their
  `TodoList` rows, then `Todo` rows. "Due date…" and "Assign…" take all
  their projects' locks first and read the lists the to-dos are in now
  (`ops.lock_todo_lists()`). Creating, "Add from text", moving (the lists left too),
  completing and reopening (the list it's in now, read again under the
  lock; reopening a to-do moved meanwhile put it among the old list's,
  verification round 6) and moving or deleting a group take it. Whether
  the list takes to-dos (`refuse_closed()`) is checked on the locked row
  read again: a list trashed at the same moment takes none (it was
  checked on the request's instance), and the API's create answers 410
  "This isn’t here anymore: …" (round 6: a 500; a 400 "No to-dos can be
  added to this list." until round 9, decided 2026-11-29 by the user:
  gone meanwhile is 410 everywhere; an archived list stays a 400). New to-dos
  take the locked list's project (round 6, 2026-11-29: a list moved to
  another project meanwhile, `lists-across-projects.md`); moved to one
  the creator can't see it in (staff not in a limited project, a client
  not a member), creating is refused like moves, "This isn’t here
  anymore: …", the form keeping the text (decided 2026-11-29 by the
  user, verification round 7: created there, a client stayed subscribed
  in a project they aren't in). The group is read again under the same
  lock, as deleting one takes it: deleted meanwhile, creating and moving
  into it are refused with "This group was deleted meanwhile." (the
  form's error, the inline form's line, a 410 in the API since round 8;
  verification round 7: an `IntegrityError`, the inline form of a
  deleted column said "Not saved, please try again." for ever). Renaming
  and moving a group read it again under its list's lock too
  (`update_group()`, `move_group()`; verification round 8, 2026-11-29:
  a 500): the edit form's error, a dragged column's reload with the
  message, a 410 in the API.
- **Assigning under the locks** (verification round 8, 2026-11-29):
  `assign()` refuses with `AssignRefused` (the to-do's edit form shows
  it, the API's 400; a client assigned to a to-do whose list was hidden
  meanwhile was a 500 on the form), and "Assign…" judges the to-dos
  with the project they're in now (their list moved to another project
  meanwhile: a 500).
- **Moving reads the to-dos again** under the lists' locks
  (`_read_again()`, verification round 6, 2026-11-29): one in another
  list than the request read, or leaving its list after it was shown
  or hidden, refuses the whole move ("A to-do was moved or changed
  meanwhile: nothing was moved."; trashed meanwhile, wherever it goes,
  "This isn’t here anymore: …", a 410 in the API since verification
  round 9, 2026-11-29; so is a client's drag of a to-do hidden from
  them meanwhile, within its list too): what the request decided on
  (who may move it, whether to ask about showing it to clients) was the
  old list. A client's drag of a to-do staff had just moved into an
  internal list brought it back into a visible one. Its group is taken
  as it is now. The import takes it all over instead. The target list
  is compared too (verification round 7, 2026-11-29: `refuse_shown()`,
  the moves, "Move to…" and the selection's "Move…"): shown to clients
  after the request read it, the move is refused ("It was shown to
  clients or hidden from them meanwhile: nothing was moved."), the
  question having been decided on the internal list; hidden meanwhile,
  staff's move goes ahead and a client's is refused (it would hide
  their to-do from them, `access.md`). A to-do whose list moved to
  another project meanwhile is "moved meanwhile" too, and so is a move
  into a list moved to another project ("The list was moved to another
  project meanwhile: nothing was moved."; verification round 7: an
  untranslated refusal, the selection's "Move…" went across projects
  without the people question, a client got a 403). A refused drag's
  reason shows after the page reloads (a message, `views.refused_drag()`;
  it reloaded without one).

## The to-do's page

- **View mode** (decided 2026-11-21): the title as the heading, then one
  card with the facts (assigned to, due on, repeats: "Nobody" when
  empty; "No due date" alone, the label only for screen readers, decided
  2026-11-27; the repeat only when it repeats, no "Doesn't repeat",
  decided 2026-12-13 by the user, UI review; the overdue or "Today" badge next
  to the date; last "Created 3 Dec 2026 by Ada", the person through
  `{% person_page %}`, not editable, decided 2026-11-22; a moment, so
  "Created 2 hours ago by Ada" within seven days, `ui.md`). Start and
  due dates in the same short format as the created date ("3 Dec
  2026", the weekday on hover, decided 2026-11-22: one format in one
  card) and, below a divider, the notes ("Add notes…" when
  empty; checklists tickable). Reactions and the timeline (`timeline.md`)
  below the card. Clicking the facts or the notes edits in place
  (`ui.md`, "Click to edit"; `/todos/<id>/edit/`).
- **Overdue** (decided 2026-11-21): an open to-do due before today shows
  a danger badge "Overdue · 18. Nov", due today a neutral "Today"; later
  dates stay plain, completed to-dos are never overdue. `{% due_badge %}`
  (`items/_due_badge.html`, `items.due.badge_state()`) wherever a to-do
  shows its date: rows, the to-dos page, the to-do's page, bookmarks in
  the palette. `.wb-tone-danger` is a palette token checked for contrast.
  **Said once** (decided 2026-12-13 by the user, UI review: rows under
  the red "Overdue" heading also said "Overdue · 10 Dec"): under an
  "Overdue" or "Today" heading (Home, the to-dos page by due date) rows
  show the plain date with the calendar icon (`due_badge heading=`);
  lists, the board, the to-dos page by project and search keep the
  badge.

## Recurring to-dos

### Schedules

`biwak/schedules/__init__.py`, also used by check-ins:

- A rule is an RRULE string (`python-dateutil`), validated on save:
  `INTERVAL` 1 to 99, no day 0 in `BYMONTHDAY` or `BYSETPOS`, at least
  two dates, nothing shorter than daily, no `DTSTART`, `COUNT` or
  `UNTIL`. A stored rule which isn't valid gives no date, never an error
  or a hang (`INTERVAL=0` made dateutil loop forever). Only a changed
  rule is validated: saving the page, "Due date…" or the API's `PATCH`
  with something else keeps the stored one as it is (found 2026-11-28,
  verification round 3: they were a 500; as for check-ins).
- **Canonical form** (decided 2026-11-21): `validate()` normalizes what
  the API, the CLI or the importer send (`FREQ`, `INTERVAL`, `BYMONTH`,
  `BYDAY`, `BYMONTHDAY`, `BYSETPOS`, `WKST`; days in week order, numbers
  ascending, repeats dropped, `INTERVAL=1` and `WKST=MO` dropped;
  dateutil's `MO(+1)` refused), so equal schedules are equal strings.
- `next_date(rule, after, tz, anchor=)`: the next date after a date in
  the installation's time zone; `anchor` keeps the phase of "every two
  weeks". `describe(rule)`: "every Monday", "the last working day of
  every month".
- The 29th to 31st and 29 February fall on the last day of shorter
  months instead of skipping them (`BYMONTHDAY=28,29,30,31;BYSETPOS=-1`).
- Forms use the rule widget (`rule-widget.md`); the API and the CLI take
  an RRULE or a preset name (`PRESETS`, counted from the due date sent or
  stored, today without one; "every week" is that date's weekday).

### Completing

- `Todo.recurrence` (empty for none), `recurrence_ends_on`,
  `recurrence_count` (how many more after this one: 2 makes two more, the
  last has 0), `previous`. The last one's form shows the 0 and takes it
  back, and so does the API; elsewhere a count is 1 or more (found
  2026-11-28, verification round 2: the 0 was shown empty, so saving
  the form made the series endless).
- **Completing** a recurring to-do creates the next one in the same list
  and group, at the end, with the same title, notes, assignees and
  subscribers (only those who see it: decided 2026-11-29 by the user,
  verification round 5, a client subscribed to a to-do moved into an
  internal list was subscribed to its next one); the bookmarks of those
  who see it move to it, keeping their place in "newest first", and stay
  there when the completed one is reopened, as the rule does (decided
  2026-12-22 by the user, verification round 39: they stayed on the
  completed one; without a next one they still do); its checklist unticked (decided 2026-11-28 by the user,
  verification round 2: `checklists.untick()`, the stored counts
  follow); the list's watchers are subscribed as to any new to-do
  (decided 2026-11-28, verification round 1, `notifications.md`); its
  mentions are stored as a copy's, silently (`mentions.copied()` for
  the one completing: nobody told, search finds it by the current names,
  a mention typed again tells; decided 2026-12-13 by the user,
  verification round 29: it had no rows). **The rule moves** to it with its end date and count
  (decided 2026-11-23 by the user, as Basecamp does): the completed one
  keeps none, so changing an old to-do's due date never touches the
  schedule; a rule used up (no next one) stays where it is. Migration
  `items/0021_recurrence_moves` cleared the rule of completed to-dos
  which had a next one. The next one is due on the rule's next date after today, or
  after the due date when completed early (decided 2026-11-20: a weekly
  to-do due Friday and done on Wednesday is next due the Friday after),
  and after its own date in the series (its anchor) when that's later
  (decided 2026-11-28 by the user, verification round 3: a monthly
  to-do "on the 1st" due 1 December, moved to 25 November and completed
  then, is next due 1 January, not a second time on 1 December).
  Never a stack of open copies. A start date keeps its distance to the
  due date (`start-dates.md`).
- **The series keeps its rhythm** (decided 2026-11-28 by the user,
  verification round 2: postponing one to-do of "every 3 months on the
  1st" from 1 January to 2 February made the next one 1 May, and "every
  2 weeks" shifted by the week): `Todo.recurrence_anchor` is the date
  the rule counts from (`next_date(anchor=)`), the due date when the
  rule is set or changed (a rule without a due date: the first due date
  given, else the first next one's); the next one's is its own due date,
  a date of the rule, so the rhythm stays and a moved one still knows its
  place in the series (verification round 3; before, the series' first
  date was carried along, which gives the same dates); changing
  the due date alone or the end keeps it, removing the rule removes it
  (`ops._anchor()`). Shifting the dates ("Due date…" with "Move by",
  copying a list with shifted dates) shifts it with "repeats until",
  which isn't checked against the due date then (both move by the same
  days; decided 2026-11-29 by the user, verification round 5: a to-do
  postponed past its end refused the whole selection), but not beyond 20
  years from today (`start-dates.md`, "Reasonable dates", decided
  2026-12-02 by the user, verification round 12; "repeats until" as
  entered is held to the same range);
  copying without dates drops it. The importer goes through the same
  operations (the due date, not Basecamp's `start_date`). Migration
  `items/0027_recurrence_anchor` backfilled existing rules from their
  due date. In `complete()`'s transaction, created
  by the original creator with its own `created` event by whoever
  completed it.
- **One series:** the rule moved on, so reopening a completed to-do and
  completing it again creates no next one and never branches. Reopening
  doesn't remove the next one. Trashing the next one ends the series
  (decided 2026-11-28, verification round 1). A rule given again by
  hand to a completed to-do whose next one exists (in the trash too)
  starts a new series: completing it creates a next one (decided
  2026-11-28 by the user, verification round 3; it used to create none,
  silently). A form opened before the to-do was completed and saved
  afterwards doesn't give it the rule back (decided 2026-11-29 by the
  user, verification round 4: it did, two series once reopened and
  completed): the to-do's form carries what it showed (`shown`, below),
  and leaves the repeat alone when it's posted unchanged; the API and
  the CLI only change it when given. **Saved with a changed repeat**
  (decided 2026-11-29 by the user, verification round 5), its other
  edits go on the completed to-do and the repeat on the open one now
  carrying the series (the next ones followed, `ops.series_carrier()`),
  and the page says so ("This to-do was completed meanwhile: …"); one
  series. Also when it was reopened since (decided 2026-11-29 by the
  user, verification round 6: open again, the repeat on it made a second
  series): the form showed a repeat, the to-do has none now
  (`completed_meanwhile()`). Without such a one (the series ended) it goes on the to-do
  itself, as a repeat given by hand. The next ones are followed only as
  far as the editor sees them (accepted 2026-11-29, round 5's open
  point): a client, or staff outside a limited project, doesn't change a
  to-do they can't open (moved into an internal list, another project,
  the trash); their repeat goes on the to-do itself as when the series
  ended, and the series goes on unchanged.
- Comments and attachments stay with the completed to-do; the new one
  links to it ("Previous: completed on 3 March by Ada"). The new one's
  notes show the same files: attachments of its own (new keys, the notes
  rewritten to them) sharing the stored files, which are deleted with
  their last row (decided 2026-11-28, verification round 1,
  `files.md`).
- **Ending:** an end date, a count, or removing the rule (which removes
  both ends). An end date before the due date is refused where it's
  given (form, API: "The repeats can't end before the due date.",
  `ops.check_repeats_until()`; decided 2026-11-29 by the user,
  verification round 4); moving the due date past it later isn't, nor
  is the import (Basecamp lets a to-do be postponed past it: both dates
  come in and the series ends; decided 2026-11-29 by the user,
  verification round 5, the refusal aborted the run). The
  CLI can't set the end date (it shows it). No next one in an archived list or an archived project
  (`archiving.md`), nor for one in the trash: completed there (trashed
  after the page was shown), it's completed and keeps its rule, which
  goes on once it's restored and reopened (decided 2026-11-29 by the
  user, verification round 7: an active next one was started).
- **Restoring** a to-do from the trash into a list archived meanwhile
  is allowed, though nothing new goes into an archived list: it was
  there before (decided 2026-11-29 by the user, verification round 4,
  `archiving.md`).
- **API:** `recurrence` (preset or RRULE; `null` or `""` removes it),
  `recurrence_description`, `recurrence_ends_on`, `recurrence_count`,
  `previous_id` on `TodoOut`. `previous_id` only names a previous
  to-do the reader sees (`visible_to()`: not trashed, not internal for
  clients), like the page's link (verification round 1, 2026-11-28,
  consistent; it used to hide it for staff too when the to-do was
  visible and the previous one wasn't). The CLI has `--repeat RULE`
  only.

## The to-dos page

Instead of a calendar. `/todos/` across all projects the person can
see, `/projects/<pk>/todos/` per project; "To-dos" in the top bar.

- **The title follows the filters:** "My to-dos" (assigned to me),
  "To-dos I assigned" (by me, to anybody else), else "To-dos".
- **Filters** (GET, applying themselves and remembered, `ui.md`):
  project, assigned to (across projects the empty choice is "Me", since
  everybody's open to-dos get huge, and "Anybody" is
  `assignee=anybody`; in a project the default is anybody's, and its
  people are those assigned to its to-dos (trashed ones left out, and
  those in archived lists, which the page doesn't list, found 2026-12-22,
  verification round 39), like a list's filter, also in an archived project or a template, which have
  no members or aren't active (decided 2026-11-28 by the user,
  verification round 3; across projects the members of the active
  projects and those assigned to open to-dos the page lists, not in
  templates, archived projects or lists, verification round 38,
  `handover.md`); "Nobody
  active" is nobody or only deactivated people), assigned by (anybody or
  me: to anybody else, Basecamp's "assigned by me"; decided 2026-11-22: a
  to-do I assigned to myself and Bob counts, Bob being another, one only
  to myself doesn't; Home's "waiting on others" also leaves out to-dos
  I'm assigned to, so they aren't listed twice on Home; with an assignee
  chosen, to them, "Me" being those I gave myself; decided 2026-11-22:
  with "assigned by me" the empty assignee is "Anybody" across projects
  too, else it would show only those I gave myself), open or
  completed (latest first, 50 per page), visible to clients (staff
  only), team (staff only, one of its members assigned, which makes the
  empty assignee "Anybody" across projects; decided 2026-12-02,
  `teams.md`, "Filtering by a team"). Assignee choices list people only for staff; clients get
  anybody, me and nobody. Unknown values show an error and no to-dos,
  never a silent "everything". No list filter (decided 2026-11-21: a
  list's page shows one list). "Assigned to me" in the header when
  someone else is chosen.
- **Group by** (`?grouping=`, decided 2026-11-21):
  - **project** (the default): projects by name with their color, lists
    and groups in their own order, to-dos outside groups first, empty
    ones left out; on a project's page by list and group; a group's
    heading as in the list, on its color's tint (neutral without one)
    with its name in the ink (decided 2026-12-13 by the user: small and
    grey, groups were barely seen);
  - **due date:** overdue, today, this week (until Sunday, in the
    installation's time zone), next week (Monday to Sunday), one section
    per month ("December", "January 2027"), no date
    (`items.due.sections()`; Home uses the same).
  Completed to-dos are never grouped. An unknown grouping is by
  project, ignored like a parameter without a field, not one of the
  filters' errors (decided 2026-12-16 by the user, verification round
  33: "Nothing to do." with the error and no reset).
- **Left out:** trashed to-dos, archived projects and archived lists
  (also in the API and the calendar feed). **A project's own page
  shows them** (decided 2026-11-28 by the user, verification round 2):
  "All to-dos" of an archived project or a template, and the API's
  `todos/?project_id=` of one, list its to-dos (archived lists still
  left out); across projects they stay out (`due.todos()`).
- Rows complete in place (the list's toggle, `next` back to the page).
- **Completing says what it does** (decided 2026-11-22): the rows, the
  to-do's page, the palette and Shift+x post `done=1` (Complete) or `done=0`
  (Reopen) to `/todos/<id>/toggle/`; a to-do already so stays as it is,
  so a page from before someone else completed it never reopens it. The
  API has `complete/` and `reopen/`.
- **From the project page:** the header's "All to-dos" restores the
  remembered filters, on phones too (an icon with its title); the
  lists' heading leads to the to-dos by list. The line "All to-dos: by
  list · by due date" below the lists' heading is gone (decided
  2026-12-13 by the user, UI review: the page said "All to-dos" twice;
  the button stays because it's where a page's actions are and restores
  the filters, by due date is the to-dos page's own choice). "More"
  doesn't offer it (decided 2026-11-29 by the user, GitHub issue #10:
  "all to do items doesn't need to be in the drop-down too"); Check-ins
  stays in "More" on phones.
- **API:** `GET /api/v1/todos/` with `project_id`, `assignee` (`me`,
  `anybody`, `nobody`, an ID), `assigned_by=me` (else 400; to anybody
  else without an assignee, like the page), `team_id` (staff, else
  400), `completed`,
  `visible_to_clients` (ignored for clients), `due_group`, `grouping`
  and the cursor; each to-do carries `due_group` (`overdue`, `today`,
  `this_week`, `next_week`, `later`, `none`; months are only headings),
  its project, list and group with positions, and each assignee's
  `assigned_by` (`{"id": null, "name": "Someone"}` for somebody the
  reader may not know, `SomeoneOut`; decided 2026-11-29 by the user,
  verification round 4: it named people clients and externals may not
  know, also assigners while the to-do was internal). **CLI:** `biwak todos --mine|--assignee
  PERSON|--team TEAM|--assigned-by-me|--project ID|--due GROUP|--by-due|--completed`
  (`--assignee` since 0.63.0, for handing over, `agent-skills.md`), by project unless `--by-due`,
  the first 200.

## The calendar feed

- Per person, their assigned open to-dos with a due date as all-day
  events (from the start date, `start-dates.md`) at `/calendar/<token>.ics` (`icalendar`): title, link, "project
  / list" as the description, no notes (the URL travels through
  calendar servers), `UID` `todo-ID@biwak`, not busy. `DTSTAMP` is
  when the to-do last changed, its latest event (fixed 2026-11-28,
  verification: `updated_at` stayed when only its dates changed, RFC 5545
  wants the last revision). A to-do due 9999-12-31 (stored before dates
  were bounded) has no day after it to end on: its event has a
  `DURATION` instead of `DTEND` (fixed 2026-12-02, verification round
  13: the whole feed was a 500).
- The token is secret (`CalendarToken`, not in the audit log), shown on
  `/accounts/calendar/` with "Copy" and "Make a new link" (POST; the old
  one stops working). No login for the feed; it shows only what the
  person can see now; inactive people's feeds are empty. "Calendar" is in
  the person's menu.
