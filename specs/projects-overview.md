# The projects page: favorites, activity, cards

`/projects/` (Home is `/`, `dashboard.md`): which projects matter to the
person and where something is going on.

**Status:** built (2026-11-20); one's own projects and "Discover
projects" built 2026-11-29.

## One's own projects, and the others to discover

Decided 2026-11-29 by the user: own staff open every all-access project
without being a member, and the page listed them all as cards, members
or not, with nothing showing who is a member.

- **The page lists the projects you're a member of plus the ones you
  bookmarked without joining** (a bookmark is explicit interest;
  `overview()` in `biwak/projects/overview.py`). The other active
  all-access projects are to discover. Clients and externals are
  members of every project they open, so nothing changes for them.
- **"Discover projects"** (German "Projekte entdecken"),
  `?discover=1`, switched to like the archive (the same htmx switch of
  `projects/_page.html`, a link next to "Archive", back with "Active
  projects"): the active all-access projects you aren't a member of and
  haven't bookmarked (`discover()`), alphabetical, each with "Join",
  which opens the project as the join button always did (and as "All
  projects" does). Only for people who see all-access projects
  (`User.sees_all_access`: own staff, admins too); clients and externals
  get neither the link nor the list (`?discover=1` is the usual page for
  them). Admins' "All projects" stays as it is, and stays off the
  discover list.
- **A plain list, like the archive, not cards:** the cards are for the
  projects one works in (one's to-dos, the bookmark, the whole card a
  link), and none of that fits a project one isn't in yet; a row with
  the name, the description's first line and "Join" is a list to pick
  from, as the archive is.
- **Empty:** "No projects to discover." in the list (`ui.md`); the
  projects page without a project says "You're not in a project yet."
  (Home's words) with a link to discover for those who can, "No
  projects yet." otherwise.
- The command palette has "Discover projects" for them, like "All
  projects" and "Go to templates".
- **A marker on every page of a project you're not a member of**: "You're
  not a member of this project." with "Join", a quiet line above the
  page's header (`projects/_join_marker.html` through `{% join_marker
  project %}`: on the project's page, and in `_breadcrumbs.html`, so
  every page in the project has it, items and deep links included).
  Joining goes back to the same page (`next`, `next_url()`; elsewhere,
  as from the discover list and "All projects", to the project). Who
  gets it is who the join button was for (`offers_joining()` in
  `biwak/projects/operations.py`, matching `projects_to_join()`): own
  staff not in the project; not on templates (no members), never for
  clients and externals (members of all they open); on archived
  all-access projects too, which one can join as before (limited ones
  one isn't in don't open at all).
- **The header's "Join" is gone** (decided on the way, 2026-11-29): the
  marker says the same on the project's page and on phones, and one
  "Join" per page is calmer than two.
- **Then, decided 2026-11-29 by the user:** a bookmarked project one
  isn't a member of says "Not a member" on its card (the projects page
  and Home, `projects/_card.html`); Home's "You're not in a project
  yet." links to discover for those who can; joining says "You joined
  Website." (a message, besides the marker going away; "You're already
  a member of Website." when one is, a second tab, decided 2026-11-29 by
  the user, verification round 7); and the archive
  is split the same way: it lists the archived projects one is a member
  of or bookmarked (`archived()`, bookmarked ones first), the archived
  all-access projects one isn't in are to discover, below the active
  ones under "Archived" (`discover(user, archived=True)`; one row,
  `projects/_discover_row.html`).
- Home otherwise stays as it was (`dashboard.md`): its cards are the
  bookmarked projects, else the recent ones one is a member of, both on
  the page.

## Favorites are bookmarked projects

Decided 2026-11-20: no separate favorite. Bookmarked projects
(`Bookmark(user, project)`, `feed.md`) come first, with the filled
bookmark icon, in the chosen order among themselves. The bookmark button
is on each card (htmx).

## Ordering: by activity or by name

Decided 2026-11-20: by activity by default, or alphabetical.

- **Stored activity times**, because computing them from the events per
  request is too slow: `Project.last_activity_at` and
  `last_client_activity_at`, indexed, ignored by the audit trigger (they
  change with every event).
- `record()` (`biwak/activity/operations.py`) updates them in the same
  transaction with `GREATEST(column, event time)`: `last_activity_at`
  for every event of the project, `last_client_activity_at` only for
  events of items visible to clients at that moment, not for project
  events (joining, members) or internal items. Reactions don't count,
  nor changes by nobody (no actor: marked obsolete, the nightly jobs,
  the import's changes of somebody unknown; decided 2026-11-29 by the
  user, verification round 4), here and in the recomputation below.
- **Clients** are sorted and shown by the client column, so internal
  work doesn't reorder or date their projects.
- **Drift:** an item switched to internal later has counted for clients
  already. `fairy_tasks` recomputes both columns from the events every
  night (`RECOMPUTE_ACTIVITY_SQL` in `biwak/projects/operations.py`;
  reactions, events of trashed items and, for clients, of items not
  visible now and events recorded as internal, a public link or "Keep
  open" on a visible to-do, don't count, as in `record()`: found
  2026-12-04, verification round 16; the data migration keeps the
  statement as it was then). Projects without events sort last, by name.
- **The switch:** "Activity" and "A–Z", `?order=activity|name`, a small
  filter form remembered in the browser (`ui.md`; decided 2026-11-21,
  not a field on `User`).

## Cards

A grid of cards (one column on phones, two on tablets, three on wide
screens), favorites first. **The whole card is the link** to the
project (decided 2026-11-22, the user: not just the title): the name's
link covers the card (`.wb-card-link`, its `::after`), the bookmark
button sits above it (`.wb-above-card-link`) and stays a button; Tab
reaches the link, then the bookmark, and the focus outlines the whole
card; hovering colors the card's border in the accent's ring color. The
lock's and the "Clients" badge's titles don't show on hover (under the
link; all confirmed by the user 2026-11-22). The bookmarks page's cards
(decided 2026-11-30, `feed.md`) are the same include; Home has rows
(`dashboard.md`). Each card, and nothing more:

- in a head of the project color's tint (`project-colors.md`, neutral
  without a color): the name, the lock icon for limited projects, the
  bookmark button;
- the description's first line (`|excerpt`, cut at 160 characters and by
  CSS);
- the active members' marks by name, up to 8 and "+N" (decided
  2026-12-13 by the user, UI review: so a card has a body without a
  description; not the next due to-do, "doesn't seem appropriate here"),
  prefetched in one query (`overview.with_members()`); everybody who may
  open the project may know its members;
- a "Clients" badge if the project has client members (staff only),
  not counting clients who left, as `client_members()` (decided
  2026-12-13 by the user, verification round 27);
- the last activity ("3 hours ago") from the column matching the person;
- open to-dos assigned to the person and the overdue ones among them
  (danger color), each only when not zero, counted with
  `biwak.items.due.todos(user, assignee="me")` in one query for all
  cards (the page in a fixed number of queries with 200 projects);
  like "My to-dos", not those starting later (`due.started()`, decided
  2026-11-29 by the user, verification round 4).

## Archived projects

- "Archive" and "Active projects" switch with htmx (the page's content,
  `projects/_page.html`); the archived list (`?archived=1`) is a plain
  alphabetical list without cards, of one's own and bookmarked archived
  projects (above).
- **No archiving from this page** (decided 2026-11-21): archiving and
  bringing back are in the project's own "More" menu. After archiving
  the projects page says "Archived Website." with an Undo.
- **Twice changes nothing**, as for lists: archiving an archived
  project (a double submit, the API) keeps its `archived_at` and
  records no second event, bringing back one that isn't archived
  records nothing; both read the project again under its lock
  (`archive_project()`, `unarchive_project()`; found 2026-12-14 in
  verification round 31: a second archiving made questions asked
  before the first due again when it came back). Archiving one archived
  already (a stale page) says nothing, no "Archived Website." and no
  Undo, which would bring back the earlier archiving; the CLI's
  `projects archive` says "#4 Website is archived already." (exit 0,
  from the project read before the change, as `todos obsolete` does;
  decided 2026-12-14 by the user, verification round 32). Bringing back
  one that isn't archived goes to the project saying nothing, as
  bringing back always does, and `projects unarchive` says "#4 Website
  isn't archived." (exit 0; decided 2026-12-14 by the user, verification
  round 32).
- Admins get a link "All projects" below the cards (decided
  2026-11-22, `handover.md`): `/projects/all/` lists every project,
  with "Join" for limited projects they're not a member of.

## API and CLI

`GET /api/v1/projects/` takes `order` (`activity` or `name`) and
`archived=true` (alphabetical), favorites first; every project carries
`is_bookmarked` and `last_activity_at` (the person's column). `biwak
projects [--order activity|name]` marks favorites with `*`. Like the
page (decided 2026-11-29), the active projects are those one is a
member of or bookmarked; `discover=true` lists the ones to discover
instead, like `archived=true` (alphabetical; empty for clients and
externals, as `joinable/` is for everybody but admins; `templates`
wins; with `archived=true` the archived ones to discover, and
`archived=true` alone one's own archived projects, as on the page), and
`biwak projects --discover [--archived]` shows them (CLI 0.87.0;
`MINIMUM` 0.87.0 since 2026-11-29, decided by the user, verification
round 7: older skills didn't find them); with `--templates` or
`--order` it's a usage error (CLI 0.91.0, found 2026-11-29,
verification round 7: one was ignored). The agent skills
finding a project by name (`biwak-weekly-summary`, `biwak-from-mail`)
look there too.
