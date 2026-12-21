# Activity feed, item history, bookmarks, links

**Status:** built (2026-11-20; links on projects only since 2026-11-21; the bookmarks page with cards and Home's rows since 2026-11-30; conversations of a whole day, complete across pages, since 2026-12-08; older pages appended as you scroll since 2026-12-14).
The project page keeps its short list of the latest 8 events
(`activity/_events.html`, `FRONT_EVENTS`; 20 until decided 2026-12-13
by the user, UI review, `core.md`) with a link to the feed.

## Activity feed

From the events (`biwak/activity/`, `notifications.md`);
`biwak/activity/feed.py`, `views.py`.

- **Pages:** `/feed/` (everything the person can see, in the
  navigation), `/projects/<pk>/feed/`. What someone did is the activity
  with the person filter (`/feed/?person=<pk>`); their last 5 entries are
  on their page (`people.md`). There is no person feed page anymore
  (decided 2026-11-22: `/people/<pk>/feed/` is a 404, no redirect).
- **Grouped by day** (in `TIME_ZONE`), newest first. Consecutive events
  by the same person with the same action in the same list or project
  merge into one entry ("Ada completed 5 to-dos in Website relaunch",
  "items" for mixed kinds), the single items below it at the entry's
  edge, a little room between them so their marks don't touch
  (`.wb-feed-rows`, decided 2026-11-22; conversations' comments too). "Within
  an hour" means each event at most an hour after the next older one of
  the entry (chains merge), never across midnight. A page ends between
  entries (decided 2026-11-22): after 50 events or later, looking ahead up to another 50 for
  a place where no entry or pair cancelling out is split
  (`feed._edge()`); only a merge reaching further is still split.
  Conversations don't count there: the page completes them (below).
  Biwak's jobs and the import, both without a person, are different
  "people" here and in what cancels out (`timeline.who()`, as in the
  history; decided 2026-11-29 by the user, verification: the import
  reopening what the stale job marked obsolete showed neither).
- **Created and assigned in one line** (decided 2026-11-27): a to-do
  its creator assigns when creating it (the assignments by the same
  person within a minute, `WITH_CREATION`: all of them, decided
  2026-12-13 by the user, verification round 27, the first only before)
  is one event in the feed, "Ada created Pack and took it on" (the
  creator alone) or "Ada created Pack and assigned it to Bob, Cleo"
  (`feed.with_assignments()`, everybody they assigned named once). The
  joining stops at the first removal from the to-do within the minute,
  and the line doesn't name people taken off again within the minute
  (`feed.joined_with()`, decided 2026-12-13 by the user, verification
  round 28: taken on, given up and taken on again read as unassigned,
  the last taking on hidden in the creation's line below the removal):
  what comes after a removal is its own line, and nobody left to name
  reads "Ada created Pack". Merged, it's one of the
  created ones ("Ada created 5 to-dos"). The person filter and the
  action filter work on the events as before: filtered by "assigned",
  the assignment shows alone, and alone (there and on Home) it doesn't
  name those taken off again within the minute either ("Ada assigned Dan
  to Asked", `feed.assigned_ids()` reading the assignment's `taken_off`,
  which `feed.mark_taken_off()` writes; also for "took on"; decided
  2026-12-14 by the user, verification round 32: "Ada assigned Bob, Dan
  to Asked"). Everybody taken off, shown for a mention, it reads as the
  creation, "Ada created Asked", which the mention would have been on
  without the assignment (decided 2026-12-14 by the user, verification
  round 32: "assigned someone" was wrong); not shown for a mention of
  the reader (Home brings those in), it's left out, also under
  `?action=assigned`, and isn't counted in a merged "assigned 2 to-dos"
  (`attach()`'s `left_out`, `merge()`; decided 2026-12-16 by the user,
  verification round 33: "Ada created Pack" under the filter, a row
  "Pack" with nobody). The project page's latest events do the
  same (decided 2026-12-13 by the user, UI review: "Ada assigned Ada to
  …" under "Ada created …"), its 8 lines cut after joining: it reads on
  until 8 are left and down to the minute below the last, so no
  assignment among them misses its creation (`feed.latest()`, decided
  2026-12-13 by the user, verification round 29: cut before joining,
  "Ada assigned Bob" stood alone and fewer lines were left), checking
  again after reading on, since a creation read joins its assignment and
  the next line moves up (decided 2026-12-14 by the user, verification
  round 31: it read on once and stopped), counting the lines as the
  page shows them, netted with the others' events (`feed._others()`,
  which may join a run) and without round trips' lines (found 2026-12-14
  in verification round 32: a client got 7 lines where there were
  more), and down to the older half of a completion or a move undone
  (the same item and person within the hour, read by `feed._others()`),
  as a page of the feed keeps them together (`_edge()`; found 2026-12-14
  in verification round 32: "Ada reopened Open point", the activity
  nothing), following such a chain on through the changes the viewer
  doesn't get, so a client's first move is reached through the move into
  an internal list (found 2026-12-16 in verification round 33: "Ada
  moved Open point to Shared" for a round trip), the rest of the day
  read once and the chain followed in memory (`feed._paired_below()`:
  the page's queries don't grow with a chain's steps), reading at
  most 100 events (`feed.LATEST_AT_MOST`): past that, in a busy minute
  (an "Assign…" of 150 to-dos), an assignment may show without its
  creation (decided 2026-12-14 by the user, verification round 30).
- **Taking it on** (decided 2026-12-13 by the user, UI review): an
  assignment of its actor alone reads "Ada took on Sitemap", merged
  "Ada took on 4 to-dos", the wording of "created … and took it on";
  removing oneself alone "Ada gave up Sitemap", merged "Ada gave up 4
  to-dos" (a row of a merged entry not all given up "Sitemap – given
  up"; `feed.is_self_removal()`, decided 2026-12-14 by the user,
  verification round 32: "Ada removed Ada from Pack", the timeline's
  "Ada gave this up");
  the mails and the lantern "Ada took it on." It stays in the feed: it
  tells the others who's doing it. Home's "assign me" source leaves out
  my own assigning (`dashboard.md`).
- **A merged entry's rows** (decided 2026-12-13 by the user, UI review)
  don't repeat its actor, and show their time only where it differs
  from the entry's (to the minute shown); a conversation's comments
  their time the same way. A row is the linked title alone (decided
  2026-12-13 by the user, second pass: "hat Pack erledigt" on every row
  under "Ada hat 3 To-dos erledigt" read badly in German), for every
  action, in both languages; after it, muted, only what the line above
  doesn't say (`activity/_row.html`): "Ship – assigned to Bob", "Pack –
  taken on" (created and assigned with it, or assigned in an entry not
  all taken on), "removed Bob" (or "someone"), "with Bob" (shared), "to
  Done" (moved: the target where the viewer may see it, as the line's),
  "3 to-dos" (added to-dos), a reaction's emoji.
- **The final state, counted by items** (decided 2026-12-14 by the
  user: one to-do moved twice read "Ada moved 2 to-dos" with a row per
  move): a merged entry has a row per item (`Entry.rows`; a project's
  member, a move to another project, or the project itself, for events
  without an item), at the
  place of its newest event, saying what the item's events did
  together (`feed.final_state()`): a move its last target (its
  source project the first move to another project's: moved to another
  project and on into a column or list there within the hour reads "Ada
  moved Open point from Website to Doing", also when `moved_back()`
  hides the move to the other project, `timeline.run_spans()`; each
  named only where the viewer may see it, so a client never reads more
  than staff; decided 2026-12-14 by the user, verification round 31: it
  read "from Website", the column lost; out and back into another list
  of the same project within the hour reads as the move within it, "Ada
  moved Open point to Plans", decided 2026-12-14 by
  the user, verification round 32: it read "from Website to Website");
  across two runs of `moved_back()` (another person's move between them
  left out: filtered by the person, a client who doesn't see it) from
  where the first began to where the last ended, the move within it when
  that's the same project (`timeline.run_spans()`; found 2026-12-16 in
  verification round 33: "Ada moved Open point from Website to Website",
  and a round trip followed by a move to a third project read without a
  project), a list, message, doc … back in its project that way no row
  at all, a round trip as within one run (decided 2026-12-17 by the
  user, verification round 34: "Ada moved Plans", naming nowhere); the
  first move named too where it's beyond the events read
  (`feed._others()`: a page's edge, a person's page, Home; found
  2026-12-17 in verification round 34: "from Website" lost, the viewer
  passed to `netted()` for it), but only to viewers who got that first
  move: a client, for whom it was internal, reads each move of the run
  as it is, "Ada moved Hidden point to Shared", as when the moves are
  more than an hour apart (decided 2026-12-18 by the user, verification
  round 36: a client read "from Website" of an internal to-do's move to
  another project's internal list), and so does staff's filter "Visible
  to clients" (decided 2026-12-20 by the user, verification round 37: it
  read "from Website to Garden" where the client read "from Shop to
  Garden"); a run back in the project it began in reads as the move
  within it for clients too, "Ada moved Secret to Shared", naming no
  project (decided 2026-12-20 by the user, verification round 37: an
  internal to-do through Shop's lists back into Website's visible list
  read "from Shop to Website" for the client, a move within Website for
  staff; a client's run split by somebody else's netted round trip in
  between still reads "from Shop to Website" where staff read the move
  within Website, accepted, decided 2026-12-21 by the user, verification
  round 38); assignments, removals and shares everybody
  once, oldest first ("Pack – assigned to Bob, Dan", "taken on" only
  where its actor alone is assigned; merged removals of assignees
  "Ada removed people from 2 to-dos", decided 2026-12-14 by the user,
  verification round 31: "removed 2 to-dos" read as if the to-dos
  went), a check-in's people asked from
  before the first change to after the last, to-dos added summed up,
  everything else the newest event. The line counts items ("Ada moved
  2 to-dos"), and an entry left with one item is no merged entry: its
  one line in the final state, "Ada moved Pack to Shared". Events
  without an item (decided 2026-12-14 by the user, verification round
  30: their rows read "Untitled", bulk moves lost their counts) count
  what they're about: "Ada added 2 people", "removed 2 people", the rows
  naming each ("Someone" to readers who may not know them, as the single
  line); a move's one line for all to-dos moved to another project
  counts them, "Ada moved 3 to-dos", its rows "2 to-dos – to Inbox in
  Shop" (the target only where the viewer may open it, else "to another
  project"; to-dos moved back within the hour, their moves hidden, are
  out of it too, the line gone when none is left,
  `feed.without_round_trips()`, decided 2026-12-14 by the user,
  verification round 31; only those back in that project: moved on
  there, to another list or a third project, the line stays, and the
  project a to-do only passed through keeps none,
  `timeline.passed_through()`, decided 2026-12-14 by the user,
  verification round 32: moving on there counted as coming back; lists,
  messages, docs, folders, files and check-in questions moved to another
  project the same, their moves netted like a to-do's into another list
  and the lines both projects keep left out, decided 2026-12-16 by the
  user, verification round 33: moved there and back read as four lines;
  shown after all, each move and line, when something was moved into it
  in between, `feed._filled()`, decided 2026-12-17 by the user,
  verification round 34: "moved Open point from Website to Shop" left
  standing alone, untrue);
  projects merged into this one "merged 2 projects", each
  row the project they came from. The project's own events (edited,
  archived, created from a template …) are one row, the project's: no
  merged entry. The rows say what the single line says beyond the item
  (`_row.html` follows `_event.html`'s branches, `EveryActionRowTest`
  renders a merged entry of every action): a visibility change
  "visible to clients" or "hidden from clients", a check-in's people
  asked added and removed, a public link's end date, a list merged
  "into Shared" or "from Internal" (each merge a row of its own: two
  lists merged into the same one within the hour read "Ada merged 2
  lists", "Shared – from Plans", "Shared – from Drafts"; found
  2026-12-14, verification round 31: the later merge alone showed; a
  row per pair of lists, so a list merged and restored within the hour,
  its event in both lists shown, is one line, "Ada merged Plans into
  Shared", decided 2026-12-14 by the user, verification round 32), a
  column move "to another group" or
  "out of its group". What the
  viewer may see is decided per event as before (`attach()`): a target
  they don't see stays unnamed, an earlier one they would see isn't
  shown instead. Moves ending where they started are still hidden
  (`timeline.moved_back()`). The lantern, the mails and the digests
  already count items (`lantern.Batch` by distinct items, mails per
  item).
- **Conversations, nothing collapses** (decided 2026-11-21): comments
  on the same item, by anyone, on the same day (in `TIME_ZONE`; decided
  2026-12-08 by the user, comparing with Basecamp: a comment hours before
  the latest one belongs in that thread's context, so no more "each
  within an hour of the one before"), become one entry, "Bob and Cleo
  on Order the tent" (who took part besides the viewer, see "How it
  looks"; decided 2026-12-14 by the user), with each comment indented below it (who, the excerpt, the time),
  oldest first. Other events in between don't break it up: it sits at the
  place of its newest comment (`feed.conversations()`). One comment alone
  stays an ordinary event. The feed has no `<details>`. Grouping works on
  the events the viewer may see (filters applied), so a client's
  conversation only has the comments they may see. Merging the same
  person's same action keeps its one-hour chains (only conversations
  changed, 2026-12-08). The person and team filters (decided 2026-12-08
  by the user) show only the filtered people's events, their comments
  grouped over the whole day the same way, without the others' comments
  as context ("For a team, the context might be there").
- **A conversation is complete on the page with its newest comment**
  (decided 2026-12-08): a day's conversation can reach past a page's
  end, so `feed.page()` fetches its older comments of that day (of the
  same filtered, visible events) beyond the page's end, one query for
  all conversations of the page, only when there is a next page. A
  following page leaves out the comments on items which have a comment
  of the same day above its cursor, because those were shown with that
  conversation. "Above the cursor" is as of the first page: the cursor
  carries the ID of the newest event recorded when the first page was
  read (`?before=<microseconds>,<id>,<id>`), and comments recorded after
  it don't count, so a comment arriving between loading the pages
  doesn't hide a conversation the first pages didn't show (it shows
  there on reload). An ID, not a time (decided 2026-12-08, verification
  round 20): the importer records comments at Basecamp's time, which can
  be above the cursor though recorded later; IDs grow with every event
  recorded. The ID is read before the page, so an event recorded in
  between at worst shows a comment twice. What remains: an event whose
  ID was taken before the first page was read but whose transaction
  committed after it (the operations' and the importer's transactions
  are short) counts as shown, so its item's older comments of that day
  can be on no page of that pass (back on reload). Cursors without the
  third part get the ID when they are read, and pass it on; cursors from
  before 2026-12-08 have a time there, larger than any ID, so they count
  every comment above them, as before. Home, the project page's latest
  events and a person's page merge what they fetched and don't fetch
  more.
- **Visibility changing between pages** (decided 2026-12-08 by the
  user, verification round 20): an item restored, moved in or out, or
  a filter's kind changing between loading two pages can leave a
  conversation's older comments of that day on no page of that pass;
  accepted, right again on reload.
- **No cap on a conversation's length** (decided 2026-12-08 by the
  user, verification round 20): a whole day's conversation comes
  complete on its page, however long.
- **A page has 50 events of its own** (decided 2026-12-08 by the user,
  verification round 20: "Older" never leads to an empty page): its own
  events are those which aren't older comments of a conversation
  further up (on the same item, the same day), so a page with long
  conversations reads on. `feed.page()` reads up to another page beyond
  for where to end (as before), and again while the older comments
  leave it fewer than 50 of its own, four reads at most (`READS`).
  The look ahead is another page beyond its 50th own event, read once
  more where it falls short (decided 2026-12-08, verification round 21:
  past a long conversation an "edited 8 to-dos" was split across
  pages), counted in own events too: older comments of a conversation
  further up don't fill it, they're read past, without the four reads'
  cap (decided 2026-12-09 by the user, verification round 22: an
  "edited 6 to-dos" around a conversation's older comments was split;
  conversations come whole on their pages anyway). It
  links to an older page only when an event of its own is left below
  its end: seen in what it read, or, past four reads of conversations,
  with one more query asking the next page whether it has any. A page
  whose conversations take all that's left is the last one.
- **How it looks** (decided 2026-12-13 by the user, comparing with
  Basecamp's "Latest Activity": build it and iterate, not loud;
  `activity/_entries.html`, `.wb-feed-*`), on the feed, Home and a
  person's page:
  - Fixed columns: a gutter with the entry's time and a small icon of
    what happened (`activity/_action_icon.html`: created, completed,
    commented, edited, assigned, moved …), the actor's avatar (2rem;
    Biwak itself, its jobs and the import, with its logo, decided
    2026-12-17 by the user), then the body. A conversation's mark (decided 2026-12-14 by the
    user, comparing with Basecamp: the viewer's own face as the latest
    commenter told them nothing): the first other person to comment in
    front, the next others and then the viewer, if they commented too,
    behind it (they took part), at rest two at most, each peeking out
    as a crescent a little further to the left (each ringed in the
    page's background; the gutter keeps room for them, on phones one
    crescent: a second one reached past the page's edge); the viewer's
    own in front only when nobody else
    commented. Pointed at (not on touch screens), the faces open up
    around the front one like a petal (decided 2026-12-14 by the user):
    up to eight in all, clockwise from the left 45 degrees apart, then
    "+N" as the last petal, each with the person's name as its title,
    "+N" with the names of those it stands for (decided 2026-12-14 by
    the user, verification round 31), people who left marked
    "(inactive)" as in their avatars' titles; the viewer's own face is
    always among the eight, behind the others, "+N" never stands for
    them (both decided 2026-12-14 by the user, verification round 32),
    and names them to screen readers too, "3 more: …" as its
    `aria-label` (decided 2026-12-16 by the user, verification round 33:
    on hover only), above the text around it, in 200 ms (without motion they just
    appear); pure CSS. One face doesn't open. The headline is "Conversation on …" again
    (decided 2026-12-14 by the user: naming the others left the viewer
    out, which didn't make sense, and the faces show who took part;
    named for a few hours that day). `feed.Conversation.faces()`, from
    the comments the viewer may see: nobody whose comments are all
    hidden from a client is shown to them; outside a request nobody is left out. The time stays the
    latest comment's, the comment icon in its gutter (decided
    2026-12-13 by the user, second pass: a face, not a speech bubble
    where the others have the actor's avatar).
  - The body in a fixed order: the project (small, muted, its color's
    dot, linked to the project, quiet until hovered, for every kind of
    entry: decided 2026-12-14 by the user; not in a project's activity), the line "Ada completed Pack"
    as one unit, then the excerpt, a merged entry's rows or a
    conversation's comments, all at the body's left edge. The line is
    the entry's strongest (decided 2026-12-13 by the user, second pass:
    it barely stood out from the content): medium weight in the emphasis
    color, the actor semibold, the title linked; the excerpts and the
    comments' text muted, the comments' names medium weight in the body
    color.
  - A readable measure: the body at most about 70ch, the day's rule as
    wide.
  - A conversation's comments compact: "Name 14:46 – text" (the time
    where it differs from the entry's), two lines at most.
  - Days: the date in the section-by-date heading's weight
    (`.wb-subheading`) with a hairline after it; more room between
    entries than within one.
  - Phones: the gutter moves to the end of the project's line (of the
    line itself in a project's activity), the body under the line's
    start; nothing scrolls sideways.
  The project page's latest events (`activity/_events.html`) keep their
  variant: the small avatar beside the line and its time below.
- **Filters** as query parameters: kind of item, person (a combobox),
  team (staff only, what its members did: `teams.md`, "Filtering by a
  team", decided 2026-12-02), action, visible to clients.
- **No client badge on entries** (decided 2026-11-21): calmer; the item's
  page shows it, and the filter finds what clients see.
- **Visibility:** every entry through `Event.objects.visible_to()`: a
  client sees only events of the time the item was visible to them, of
  items they see now (`access.md`), not the creation, renaming or
  assigning of a to-do while it was in an internal list. Events of
  trashed items are hidden; of items deleted for good, gone.
- **Paginated** by time with a cursor (`?before=<microseconds since the
  epoch>,<id>` of a page's last event, then the newest event's ID when
  the first page was read, see above; 400 if malformed or out of range:
  a time closer than two days to `datetime`'s limits, an ID beyond the
  database's, decided 2026-12-08, verification round 20), 50 events of
  its own a page (see above), on the index `(-created_at, -id)` (about 1 ms per page on 240,000
  events, checked with `EXPLAIN` for staff, clients and per project).
  Measured again with the conversations' exclusion (2026-12-08,
  verification round 20; `EXPLAIN ANALYZE` on 206,000 made-up events in
  6 projects, for a client, a team filter and staff, 100, 2,000 and
  20,000 events deep): the next page's query runs on the index, the
  exclusion's comments of the cursor's day on the same index (a bitmap
  scan of that one day), the projects and items for visibility on small
  hashed subqueries; 8 to 15 ms with `ANALYZE`'s overhead, the same at
  every depth, the next page's `EXISTS` 1.5 to 5.5 ms. It found that the
  cursor's `created_at < t OR (created_at = t AND id < i)` alone didn't
  start the index scan at the cursor: the scan read every event above it
  (20,000 deep: 85 to 210 ms); `feed._below()` adds `created_at <= t`,
  which does.
- **Older pages load in place as you scroll** (decided 2026-12-14 by the
  user): "Older" stays, the trigger and the way without JavaScript (or
  with a modifier key, the middle button: the next page, as before). With
  JavaScript (`frontend/feed.js`, an `IntersectionObserver` 600 px ahead,
  not htmx: the seam needs a script anyway, and htmx's events fire on the
  replaced link), when it comes into view or is activated (a click,
  Enter), the page fetches its address with the `HX-Feed-Page` header,
  which answers the entries and that page's "Older" only
  (`activity/_feed_page.html`; `Vary: HX-Feed-Page`, also on the 400
  for an invalid cursor: found 2026-12-16 in verification round 33),
  and puts them in
  the link's place. An appended page without entries (trashed in
  between) shows nothing, not "Nothing yet." under the entries. At the
  seam a day already shown goes on in its section (`data-feed-day`), no
  second heading; merged lines a page's edge split stay two, as across
  pages. While it loads, "Older" shows a small turning ring before its
  label (`aria-busy`, CSS only; still under reduced motion; decided
  2026-12-14 by the user). Activated, the focus goes to the first new
  entry; activated while scrolling's fetch of the same page runs, it
  applies when that ends; an activated page coming back empty puts it on
  the new "Older" or else the last entry (found 2026-12-16 in
  verification round 33: nothing happened, the focus was lost); a
  failed fetch leaves "Older" (activated: it opens the page), a redirect
  too: signed out (or sent to set up a second factor) between
  two pages, the sign-in page isn't appended (`response.redirected`, as
  `live.js`; found 2026-12-16 in verification round 33).
  A filter refused on an appended page (the filtered person or team
  removed from the project between two pages) refuses the page (400),
  not everybody's entries under the filtered ones: "Older" stays and,
  activated, opens the page with the form's error (decided 2026-12-16 by
  the user, verification round 33; the page alone ignores invalid
  filters, as before: a refused filter only itself, the valid ones
  apply, decided 2026-12-17 by the user, verification round 34, they
  were all dropped). A filter already refused on the opened page (a
  person removed, a team deleted, `?kind=foo`, a staff-only `?action=`
  for a client, also from remembered filters) is left out of its "Older"
  and "Newest", so scrolling goes on (found 2026-12-17 in verification
  round 34: every appended page was refused). The error is shown as
  a short text by the field, "Not a choice here,
  ignored." (every field's `invalid_choice`), not only `aria-invalid`,
  as the to-dos page shows its fields' errors (decided 2026-12-16 by the
  user, verification round 33). The address follows the page whose entries are
  in view (`history.replaceState`): an appended page's once its first
  entry reaches the top of the window, the earlier page's again when
  scrolling up past it, only as the reader scrolls (decided 2026-12-16 by
  the user, verification round 33: it followed the page fetched, 600 px
  ahead, so a short first page changed it before any scrolling, and
  reloading or Back after opening an entry near a page's end skipped
  what was read). The filters are in it as in the cursor's URL, so
  reloading and Back land on that page, at its top
  (`history.scrollRestoration = "manual"` at an appended page's address:
  the browser's position on the longer page would land below it; back at
  the address the page was opened at, the browser's way again). A page
  opened at `?before=` offers a quiet "Newest" at its top, the same
  filters without the cursor (there was no way back but the navigation).
  Only the activity and a project's activity page this way; Home, a
  person's page and the project page show their latest entries without
  "Older", the lantern's page and search have their own "Older" and stay
  pages.
- **Rendering** per action in one template (`activity/_event.html`) with
  the event's `data` (title at the time, assignees, where it moved);
  later parts add their actions there. The subject is the title at the
  time with its mentions as the reader reads them in its item (the
  current name for those who may know the person, else the label;
  `activity/_subject.html`, `title_for`), as the moves' lines (decided
  2026-12-13 by the user, verification round 27); without its item the
  labels, and the project's name for the project's own events ("Ada
  archived Website"; found 2026-12-14, verification round 30: "Ada
  brought Untitled back from the archive").

Decisions (2026-11-20 unless dated):

- **The person filter** (decided 2026-11-22, one rule with the person's
  page) takes anybody whose
  page the viewer may open (`known_people()`, `feed.filter_people()`;
  in a project's activity the members the viewer shares it with) and
  ignores anybody else, so it doesn't tell whether a person exists; the
  entries stay only those the viewer sees. The API's `person_id` and
  `people/{id}/feed/` the same. "My activity" in the "Me" menu, always
  there, is the activity filtered by oneself (`/feed/?person=<me>`).
- **Remembered filters** (decided 2026-11-22): a link with `?person=`
  ("My activity", "All activity") applies its own filter and is then
  remembered like any other; the navigation's "Activity" restores the
  last filters, as everywhere (`ui.md`).
- **Names link to the person's page** (decided 2026-11-22): the actor of every entry and the people an event
  names ("assigned Bob to …", "shared … with Bob, Cleo"), in the feed,
  Home and the project page, the to-do's timeline and the history, where
  the viewer may open that page (`known_people()`), else plain text
  (`{% person_link %}`, `people.linked_name()`; `feed.attach()` links
  the named people as `event.assignee_links`).
- **Nobody left to name** (found 2026-11-28, verification round 2:
  "assigned it to ·" after a withdrawn invitation's account was
  deleted): assigned and unassigned events store IDs only, so when none
  of their people is there for the viewer (deleted, or one they may not
  know) the feed and the mails say "someone" ("assigned someone to
  Copy", "created Pack and assigned it to someone"), like the history;
  old events read the same. Names aren't stored: they'd be named to
  readers who may not know them, and deleted accounts are gone on
  purpose.
- **Moves between lists** (decided 2026-11-21): a client sees the target
  list ("moved … to Plans") when that list is visible to them now,
  checked when the feed, a mail or the API is shown, not when recorded,
  so a list made internal later disappears from the event. The event
  stores the list's ID (`to_id`) next to its title;
  `feed.add_target_lists()` resolves a page of events in one query and
  shows the list's current title. Events without the ID stay staff-only
  (staff see the title at the time; not that of a list in a project
  they can't open, a limited one: verification round 2, 2026-11-28, the
  API named it). The source list is visible anyway,
  since the to-do is. In the API a client's `data` has `to` and `to_id`
  only for a visible list. The current title is shown as the reader
  reads it (`feed.shown_titles()`, `Item.shown_title`): its mentions with
  the current name for those who may know the person, else the label,
  in the feed, the timeline and mails, and so are a list merge's lists
  (found 2026-12-11, verification round 26: the stored labels showed);
  the API's `to`, `from_list` and `to_list` stay the stored titles.
- **Moves between groups** (a board column) are a `moved` event with the
  group and the list ("Ada moved 'Order the tent' to Done"), for
  everybody who sees the to-do, in mails too. The same person moving the
  same to-do within 10 minutes updates that event, like edits, so
  dragging back and forth is one event with the last group; only into
  the person's newest move of the to-do, and only when that one is a
  column move too (fixed 2026-11-28, verification: moves before and
  after a move to another list were one event, saying it came from a
  column of the old list). Reordering
  within a group is no event; moving it out of every group reads "moved …
  out of its group" (decided 2026-11-21). **The group's title only where
  its list is seen** (verification round 2, 2026-11-28: a to-do moved in
  from another project showed that project's columns to everybody in
  the new one, clients too): `feed.add_target_groups()` (called by
  `add_target_lists()`) checks the group's list now (`group_id`, or
  `group_was` for "out of its group"); otherwise the feed, the timeline
  and mails read "moved … to another group", and the API's `data` has
  `group: null` and no `list`. A group deleted since counts as unseen.
- **Completing and reopening back and forth** (decided 2026-11-21): every
  completing and reopening is recorded. Where it's shown it makes sense
  of it (`timeline.cancelled()`): a person's consecutive completing and
  reopening of an item (other events in between don't break it up,
  another person's completing or reopening does) is its net change, the
  last one, or nothing when the to-do is back where it started. Moves
  too (decided 2026-11-22): a person's consecutive moves of
  a to-do into other columns or lists are the last one, or nothing when
  it's back where it was, in its list and its column
  (`timeline.moved_back()`, from the moves' `group_was` and `to_was`; a
  move into another list ends the column moves before it, see
  `timeline.md`; older moves without them show as they are;
  the feed and the timeline only, not the lantern and mails). Switching
  the visibility too (decided 2026-12-14 by the user, verification round
  31): a person's consecutive switches of an item are the last one, or
  nothing when it's back as it was (visible, internal and visible again;
  `timeline.NET_TOGGLES`). Trashing and
  restoring too (decided 2026-12-16 by the user, verification round 33:
  an Undo showed both, the timeline's `TOGGLES` combining them): trashed
  and restored is nothing, trashed, restored and trashed again the last.
  The feed and the timeline only: the lantern, mails and pushes net
  nothing, and neither trashing nor restoring tells anybody (decided
  2026-12-17 by the user, review of the notification code,
  `notifications.md`). What a client
  doesn't see still counts (found 2026-12-14, verification round 31: a
  to-do moved into an internal list and back showed the client "moved …
  to Shared", staff nothing): the same person's moves and switches out
  of clients' sight are part of their run (`timeline._runs()`, read by
  `feed._others()` from an hour before the page's first one and on back
  along a run reaching below that, an hour at a time, not across
  midnight, an hour of real time also the night the clocks change
  (decided 2026-12-17 by the user, verification round 34), following
  only the moves the runs take, folder moves left out as by the
  timeline (`timeline._move_kind()`, decided 2026-12-17 by the user,
  verification round 34: another person's broke up the run read); found 2026-12-16 in verification round 33: a client saw
  "moved … to Shared" after moves through two internal lists begun more
  than an hour before, staff nothing), so a
  client never sees one staff see cancelled out. So are the same
  person's a filter leaves out, or another page shows (decided
  2026-12-16 by the user, verification round 33: filtered by
  "completed", a completion reopened within the hour showed for a
  visible to-do, not for an internal one, and only with something newer
  on the page): `_others()` reads up to an hour after the page's newest
  too, on along a run, and `timeline._runs()` takes every event left out
  as its person's. A page's edge doesn't
  split them either, `feed._edge()` linking a person's moves and
  switches of an item through those the viewer doesn't get (found
  2026-12-14, verification round 32: "moved … to Shared" on one page,
  "to Plans" on the next, staff nothing). Where a list is cut instead
  of paged (a person's page, Home, the project page), the client's cut,
  of fewer events, is never newer than staff's: the newest part shows as
  for staff, its other half beyond the cut for both. Another
  person's completing, reopening or move breaks it up in the activity
  filtered by a person (and their page's entries) too, where that
  person's events are left out (`feed._others()`, 2026-11-22): it shows
  the person's events as the whole feed does. In the feed (and the
  project page's latest events, `feed.netted()`, decided 2026-12-14 by
  the user, verification round 31: they showed every one; also without
  the lines of round trips to another project and with "from Website"
  for a move on there, `final_state()` of each, found 2026-12-14 in
  verification round 32) each within an
  hour of the one before and on the same day, like merging; the to-do's timeline
  does the same within its lines (`combine()`, `timeline.md`); the
  lantern and the mails: `notifications.md`. The API lists single
  events, all of them.

**API** (`biwak/activity/api.py`): single events, not merged entries.
`GET /api/v1/feed/` with `project_id`, `person_id`, `team_id` (staff, 2026-12-02), `kind`, `action`,
`visible_to_clients`, `since` (a date) and ninja's cursor (`next` is the
URL of the next page); `projects/{id}/feed/` and `people/{id}/feed/`
with the same filters (the project's takes `person_id`, the person's
`project_id`; a person outside the project is a 404). **CLI:** `biwak
feed [--project] [--person] [--team] [--kind] [--action] [--since] [--limit]` (50
by default, follows the cursor).

## Item history

The audit log (`biwak/audit/`) records every change with who made it; a
page per item condenses it (`biwak/activity/history.py`, like
Governance's history): `/items/<pk>/history/`, `GET
/api/v1/items/{id}/history/` and `biwak items history ITEM` (decided
2026-11-28 by the user, verification round 3), newest first, complete, for every kind of
item; every item's page links to it in its "More" menu, for staff
(decided 2026-11-22, not a button of its own), and the palette offers it.

- Read from `LoggedAction` rows of the item's tables (`items_item`, its
  detail table, `items_todo_assignees`) by primary key; the person from
  the audit's user name (`audit_user_id()`), otherwise that name (a job).
- Tracked: the title, the list or folder ("another folder" when the
  viewer can't see it), the effective visibility, the status; notes,
  group, start and due dates, completing and reopening and the assignees
  of to-dos; descriptions of lists, content of messages and docs; the
  content of check-in answers, and the schedule, first date, time of day,
  pausing and people asked of questions. Texts as a line diff
  (`difflib`) with one line of context. Positions and timestamps are
  ignored.
- **Staff only** (decided 2026-11-20; 403 for clients, 404 for what they
  can't see): old versions of texts can hold what was internal at the
  time, also on items clients see now.
- The effective visibility is shown, not the switch: a to-do moved into
  a visible list shows "Visible to clients: no, yes". Lists the viewer
  can't see read "another list", their groups "another group"
  (verification round 2, 2026-11-28: a to-do moved in from a project the
  viewer can't open showed that project's column titles). Lists and
  folders in the trash keep their titles: staff see the trash (fixed
  2026-11-28, verification).
- Assignees and people asked whom the viewer may not know (externals:
  `Project.people_known_to()`, `access.md`) or whose account is gone
  read "someone", as in the feed, the timeline and mails (decided
  2026-11-28, verification round 3: the history said "somebody";
  "someone" everywhere). Who made a change is named to every viewer,
  externals too (acting counts, decided 2026-11-28 by the user,
  `access.md`).
- Only the item's own rows: comments have their place on the page,
  files' versions are `files.md`'s, the timeline (`timeline.md`)
  shows the events between comments. Events say what happened, the
  history the details: on messages, docs and files the timeline's
  "edited this" links here for staff (decided 2026-11-23).

## Bookmarks

`biwak/bookmarks/` (shared with links; both audited).

- `Bookmark(user, item null, project null, created_at)`, one of the two
  set, unique per person and target; private.
- A bookmark button (`{% bookmark_button obj %}`, `{% load bookmarks %}`;
  icons `bookmark` and `bookmark-fill`) on every item's and project's
  page; pages of new kinds add it themselves. `POST
  /items/<pk>/bookmark/` and `/projects/<pk>/bookmark/` (`bookmark=1`
  adds, otherwise removes).
- `/bookmarks/` (in the navigation): bookmarked projects first, then the
  items grouped by project, the project with the newest bookmark first,
  each item with its current title and kind (decided 2026-11-21: by
  project, not by kind: one looks for "that thing in project X").
  Bookmarks of what the person can't see anymore are hidden, not deleted, and come back when they see it
  again.
- **How it looks** (decided 2026-11-30 by the user: the page was "a bit
  vanilla" next to Home and the projects page): the bookmarked projects
  are the projects page's cards (`projects/_card.html`, `overview()`'s
  annotations, in its grid, newest bookmark first: `bookmarked()` in
  `biwak/projects/overview.py`); archived ones and templates, which have
  no cards on the projects page either, are rows below them like the
  archive's (`projects/_project_row.html`) saying "Archived" or
  "Template". The items are Home's bookmark rows
  (`bookmarks/_item_row.html`, one include for both): the kind's icon,
  the title, the client badge, the lantern's unread mark, the kind; the
  project's heading has its color's dot (`project-colors.md`). Every
  card and row has the filled bookmark button removing it: the cards'
  swaps itself as on the projects page, the rows' posts and comes back
  to `/bookmarks/`, where the row is gone. Without JavaScript the cards'
  comes back to the page it's on too (Home, the bookmarks page, the
  projects page).
- API: `GET /bookmarks/`, `PUT`/`DELETE` `items/{id}/bookmark/` and
  `projects/{id}/bookmark/`; CLI `biwak bookmarks`, `biwak bookmarks
  create|delete [--project] ID`.

## Links

Links to outside tools on a project: Figma files, repositories and
issues, Google Drive documents, staging and production sites, a project
in a time tracking tool. **On projects only** (decided 2026-11-21): items
have Markdown texts where a link is clickable in context, so a link block
there only duplicated it.

- **Adding** from the project page's section and from the palette on
  project pages ("Add a link", a modal; confirmed 2026-11-21); not in
  archived projects (decided 2026-11-29, `archiving.md`).
- `Link(project, url, title, kind, position, visible_to_clients,
  created_by, created_at)`. Only `http` and `https`; the title defaults
  to the host.
- **Kind** from the URL's host by a small table in `biwak/bookmarks/links.py`
  (figma.com, github.com, gitlab.com, docs.google.com and
  drive.google.com, everything else a plain link), each with an icon
  (Figma has none in Bootstrap Icons: the palette stands in; Google
  Drive uses the Google icon). No tool is hard-coded into the core;
  integrations fetching live data (oEmbed, an issue's state) only later
  and where useful.
- **On the project page** a section "Links" after "Docs and files" in
  the left column (`bookmarks/_links.html`, `{% show_links project %}`):
  an `h2.h5` with a quiet "Add a link" button (a modal,
  `project_link_new`), the links as a list group (handle for staff, kind
  icon, client badge, edit as a modal, delete), "No links yet." when
  empty. Dragging: `frontend/sortable-order.js`, `…/links/order/`.
- **Who:** any staff member sees and changes the links of the projects
  they see; clients see those switched visible (internal by default,
  decided 2026-11-20; `Link.objects.visible_to()`).
- Links and bookmarks record no events and don't appear in the feed.
- API: `GET`/`POST projects/{id}/links/` (in order), `PATCH`/`DELETE
  links/{id}/`, `PUT projects/{id}/links/order/` (all IDs);
  `visible_to_clients` is the link's own switch. Editing a link deleted
  after the request read it is refused (`Gone`, a 410; verification
  round 11, 2026-11-29: it was inserted again). CLI: `biwak links
  --project PROJECT`, `biwak links create PROJECT URL [--title]
  [--clients]`, `biwak links delete LINK`.
