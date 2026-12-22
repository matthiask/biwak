# Home: what needs me, and where things are going on

`/` is "Home" (decided 2026-11-21; "Dashboard" sounds like charts), the
projects page is `/projects/`. Home answers "what needs me today, and
where is something going on" on one page and leads to the pages that
have the rest.

**Status:** built (2026-11-21).

## Principles

- **Only what's for this person, and only when there is some.** An
  empty section is left out, except the to-dos ("Nothing due this
  week." is good news worth saying).
- **Short:** a few rows each, always linking to the full page. Nothing
  is only on Home.
- **The same rows as elsewhere:** the to-do row (completing works in
  place), the projects page's cards, the feed's entries.
- **Everything through `Item.objects.visible_to(user)` and
  `Project.objects.accessible_to(user)`;** archived projects and lists
  left out, as on the to-dos page.
- **A fixed, small number of queries** whatever the number of projects.
- **Not live:** the lantern tells what's new; reloading shows it.

## Where

`biwak/projects/home.py` (URL name `dashboard`),
`templates/projects/home.html`. The brand ("Biwak") in the top bar
links Home; the top bar's entries
stay "Projects", "To-dos", "Activity", "People", "Bookmarks". `g h` and
the palette's "Go home". Old links to `/?archived=1` redirect to
`/projects/?archived=1`.

## The sections

One column on phones; on wide screens a main column (1–4) and a narrow
one (5–7).

**Three levels at a glance** (decided 2026-12-13 by the user: the
groups by date didn't read as parts of their section, nor the sections
as sections): a section's heading has a hairline under it and room
above (`.wb-section-title`); the groups by date (Overdue, Next week …)
and the activity's days are the small semibold headings
(`.wb-subheading`, `ui.md`); the due rows sit in a card per group, as
on the to-dos page by due date. Recent updates are the feed's entries
in its layout (`feed.md`, "How it looks"); its first day, right under
the section's hairline, has no hairline of its own (decided 2026-12-13
by the user: two rules on top of each other), like the groups by date
above it, the later days keep theirs.

1. **Due** (everyone): my open to-dos overdue or due within the next 7
   days (decided 2026-11-21: 7 days, so a Friday still shows next
   week's), in the sections of `items.due.sections()`, up to 10, most
   urgent first; "All my to-dos" with the number when there are more.
   No to-dos without a date. Mine which haven't started are in a
   collapsed "Starting later (N)" at its end (`start-dates.md`);
   "Waiting on others" has its own.
2. **Check-ins waiting for my answer** (`checkins_due`, across
   projects).
3. **Waiting on others** (staff): to-dos I assigned to somebody else,
   in the same window, up to 10, with their assignees; "All to-dos I
   assigned". Unlike the to-dos page's "assigned by me" without those
   I'm assigned to as well: they're in the first section already
   (decided 2026-11-22). To-dos assigned to people who left stay, as a
   reminder to hand them over (decided 2026-12-20 by the user,
   verification round 37).
4. **Recent updates** (everyone): up to 10 feed entries
   (`activity/_entries.html`, conversations included) of the last 7
   days from two sources (decided 2026-11-21): everything in my
   bookmarked projects, and events that mention or assign me in any
   project, assigned by somebody else (decided 2026-12-13 by the user, UI
   review: "Ada assigned 4 to-dos" of my own taking them on was noise),
   and not those taking me off again within the creation's minute
   (`taken_off`), which the lantern, mails and pushes drop too; a
   mention still shows them (decided 2026-12-14 by the user, verification
   round 31). Taken off later, after the creation's minute, the
   assignment stays: "Ada assigned Bob to X" on Bob's Home, as the
   lantern keeps the notification (decided 2026-12-16 by the user,
   verification round 33). Shown alone, an assignment doesn't name those taken off
   ("Ada assigned Dan to Asked" on everybody's Home, `feed.md`; decided
   2026-12-14 by the user, verification round 32).
   My own actions show too (context I contributed to). Clients
   by the feed's rules. Taken from the newest 100 events in one query,
   joined and netted as the feed does, so an assignment among the 10
   entries shows with its creation (decided 2026-12-14 by the user,
   verification round 31: cut at 50 events before joining, "Ada assigned
   Bob" stood alone): `feed.latest(events, 50)`, whose first read, twice
   the 50 lines and the minute below them, is already the most it reads
   (`feed.LATEST_AT_MOST`), so it never reads on; a creation beyond those
   100 events leaves its assignment alone (found 2026-12-14 in
   verification round 32: this said "the newest 50 lines after
   joining").
5. **Projects:** my bookmarked projects as rows of one list, the name
   (with the lock and the clients' eye, which leaves out clients who
   left, as the projects page's badge, decided 2026-12-13 by the user,
   verification round 27), "Not a member" for one I bookmarked
   without joining, and my open and overdue to-dos,
   not the projects page's cards (decided 2026-12-13 by the user, UI
   review: variant B of three); without bookmarks the
   6 most recently active I'm a member of, with "Bookmark projects to
   keep them here."; nobody in a project: "You're not in a project
   yet." with "New project" for those who may. Clients get Home too,
   also with a single project.
6. **Bookmarks:** up to 5 bookmarked items, newest first; not archived
   lists nor the to-dos in them (found 2026-12-22, verification round
   39), nor what's in archived projects and templates. The bookmarks page
   has them all.
7. **Useful links**, one quiet line at the page's foot below both columns
   (decided 2026-12-13 by the user, UI review: variant B, not a box of its
   own), each only for who can use it: to-dos I assigned (staff, only
   without "Waiting on others", which links there), the calendar
   subscription, notification settings, API tokens and the CLI (staff),
   keyboard shortcuts (opens the `?` dialog, `data-shortcuts-open`;
   keyboards only), help. No search: the bar has it. No "New project" here
   (decided 2026-11-21: people should check the existing projects
   first).

## Shared with the lantern

**Nothing has to be dealt with twice** (decided 2026-11-21). Home has
nothing of its own to tick off or mark as seen: its rows go when what
they show is done (completed, answered, bookmark removed, aged out),
never by being looked at. Notifications show only as the lantern's
unread mark on rows, without a section of their own (decided
2026-11-21: "Mentioning you" would copy the lantern).

- **One state:** `Notification.read_at` (and `marked_unread_at`) and
  `Bookmark`; no "seen on Home".
- **Opening reads, as in the lantern:** a row whose item has unread
  notifications for me carries the unread mark and
  `data-lantern-read` (`/lantern/<notification>/item/`, POST only), which
  `frontend/lantern.js` posts when the link is followed
  (`lantern.unread_by_item()`). It reads only the row's item, never the
  rest of a batch its newest notification is in (one "Assign…" of two
  to-dos; decided 2026-12-11 by the user, verification round 25: it read
  the whole batch); the same for a to-do's title
  (`items/_todo_title.html`), a due check-in (`checkins/_due.html`) and
  a bookmark's row. The feed, lists and mails still read nothing.
- **Acting reads, looking doesn't** ("Reading by acting", `lantern.md`):
  completing a to-do on Home reads its notifications; loading Home or
  bookmarking reads nothing.

## API and CLI

Nothing of its own: to-dos by due date, the feed, bookmarks, projects
and `GET /api/v1/me/checkins/due/` (`biwak checkins due`) have it all.
