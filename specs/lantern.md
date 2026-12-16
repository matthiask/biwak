# The lantern and live updates

An in-app inbox for notifications, the **lantern** (named 2026-11-21,
after Biwak's camp theme; avoiding "Hey!", the name of Basecamp's mail
product; its icon is a torch with its light, `frontend/styles/icons.css`),
and pages that update while they're open.

**Status:** built (2026-11-21).

## Decided (2026-11-21)

- The lantern shows the same notifications as the mails, with the same
  levels: whatever you'd be told about. Mail is a delivery choice:
  **each**, **digest** or **none** ("No mails", `MailDelivery.NONE`).
- **Read in the lantern, not mailed:** a notification read before its
  mail goes (the 10-minute merge window, or before the digest) is left
  out of it; a mail or digest with nothing left isn't sent.
- **Live** on item pages (to-dos, messages, docs, files, check-in
  questions), lists and the board, reactions included. Not the feed or
  the project page. What's new is highlighted quietly; nothing moves what
  you're reading or typing in.
- **Browser notifications** (Web Push): mentions and assignments only,
  `web-push.md` (built 2026-11-22).

## The lantern

`biwak/activity/lantern.py`, the views in `biwak/activity/views.py`
(`/lantern/`, `/lantern/menu/`, `/lantern/count/`), `frontend/lantern.js`,
`GET /api/v1/lantern/`, `POST /api/v1/lantern/read/`, `biwak lantern`.
"Mark all as read" reads up to the newest notification when the menu
or the page was shown (`lantern.newest()`, posted as `until`), not
what arrived since; on the page with "Mentions only" the mentions
(`mentions`), on "Older" pages all up to then; offered on the page, as
in the menu, only when something is unread (`lantern.any_unread()`).
The API's `all` takes `until` (the `created_at` of the newest listed,
to the millisecond) and `mentions`, `biwak lantern --all --until TIME
[--mentions]` (CLI 0.102.0; decided 2026-12-10 by the user,
verification round 24). The triage skill names the notification's
top-level `created_at` for `--until`, not its event's (decided
2026-12-11 by the user, verification round 25; CLI 0.102.1).
`POST /api/v1/lantern/unread/` with `item_id` marks an item's entry
unread as the menu does (`lantern.unread()`, never mailed), `biwak
lantern --mark-unread ITEM` (decided 2026-11-28 by the user,
verification round 2).

- **The menu** (`base.html`, fetched from `/lantern/menu/` when opened;
  `frontend/lantern.js` fetches the count on every page and when told):
  bookmarked items first, then the unread entries (at most 100, the page
  has all; read on past what `wanted()` leaves out until there are 100,
  as the page, so a cancelled pair or an emptied adding at the top
  doesn't empty the unread part or drop "More unread", decided
  2026-12-09 by the user, verification round 22), then the latest 30 read ones, newest first, grouped by item
  ("Mark all as read" whenever the badge counts something, also only
  bookmarked items unread: decided 2026-12-09 by the user, verification
  round 23; a link to the page). **One entry per item**
  (decided 2026-11-23: an item read once and told about again showed
  twice): an item with unread notifications has its read ones among
  those 30 in its entry among the unread, quiet, not a second entry
  among the read. No "Read" and "Unread"
  headings; one divider between groups (the items' borders, no `<hr>`).
  `min(34rem, 100vw - 2rem)` wide, placed by `menus.js`; on a phone it
  spans the screen below the bar. Without JavaScript the button links to
  `/lantern/`.
- **An entry:** the item's title, kind icon and project (no client badge:
  calmer, and the item's page shows it, decided 2026-11-21); what
  happened, in the mails' words (`mails.describe()`), with the excerpt
  where there is one (not on reactions: `glance.md`); when. A to-do
  assigned as it was created (the feed's minute) is one line, "Dan added
  it and assigned you." ("… and took it on." for themselves), not "Dan
  added it." and "Dan assigned you." (`mails.created_and_assigned()`,
  decided 2026-12-13 by the user, UI review); every assignment of the
  creator's within the minute joins it, everybody named once in the
  assignment lines' way ("Dan added it and assigned you, Cleo.", not a
  line per assignment; `mails.join_creations()`, decided 2026-12-13 by
  the user, verification round 27), in the order they were assigned, as
  every assignment line in the lantern and the mails (`mails._names()`;
  by the people's IDs before, found 2026-12-13, verification round 28). The line sits at the creation's
  place, below what happened between the creation and a later
  assignment; the joining stops at the first removal from the to-do
  within the minute (what's assigned after it is its own line), and
  people taken off again within the minute aren't named ("Dan added
  it." when nobody's left; `feed.joined_with()`, as the feed, decided
  2026-12-13 by the user, verification round 28). Somebody taken off
  again within the minute isn't told of the assignment at all: the
  assignment's and, when only the assignment's subscription told them of
  it (not mentioned by it, not subscribed to the to-do no later than its
  creation: its list's watchers then, a repeating one's subscribers
  copied to the next to-do; decided 2026-12-14 by the user, verification
  round 31: a subscription older than the assignment counts, its
  `created_at` deciding, whatever they watch now; any
  subscriber of the list counted until found 2026-12-14 in verification
  round 30: one on "only what concerns me" kept "Dan added it."), the
  creation's notification go as they're taken off
  (`notify.forget_taken_off()`; the
  subscription stays, as a removed mention's), unless read, marked
  unread or pushed already: then it stays and nothing is told in its
  place, in either order with a mention edited out (decided 2026-12-14
  by the user, verification round 32). Nor are they told of the change
  taking them off (an edit replacing them, "Assign…" with "Instead
  of") or of the assignment replacing them in it ("Ada assigned Dan.",
  `notify.keep_out()`, decided 2026-12-14 by the user, verification
  round 32), nor, unless seen, of what only the assignment's
  subscription told them meanwhile (a comment, an edit; not for those
  mentioned by the to-do or subscribed before its creation; decided
  2026-12-16 by the user, verification round 33). Assigned and mentioned
  by the same change, the assignment had told them in its place: told
  of the assignment no more, that change tells them as without it, the
  creation those it tells otherwise ("Dan added it." for a watcher), an
  edit through the subscription kept ("Dan changed it."; found
  2026-12-14 in verification round 31: nothing was left); mentioned by the to-do,
  the assignment's notification stays and says "Dan added it (and
  mentioned you)." until the mention is edited out (found 2026-12-14
  in verification round 30, `notifications.md`; decided 2026-12-13 by
  the user, verification round 29: it read "Dan assigned you (and mentioned you).", and those told
  only by the assignment kept "Dan added it."). "You were mentioned." follows it
  when the to-do or one of the assignments mentions the person; the
  API's `mentioned` stays each notification's own, as `?mentions=true`
  finds them (decided the same day: joining is the menu's). An item with unread
  notifications has a dot in the accent's fill before its title
  (`--wb-lantern-dot`, `.wb-lantern-unread`; red before, decided
  2026-12-13 by the user, UI review: red means overdue and danger only); read
  ones are quiet (secondary color, not bold), in the menu and on the
  page.
- **The count is the number of items** with unread notifications, not
  of notifications (decided 2026-11-21: the menu groups by item): the
  button shows a small dot in the accent's fill without a number, the number is in its
  tooltip and screen-reader text and `/lantern/count/`
  (`unread_count()`; `unread_counts()` gives both, counted in the
  database since 2026-11-28: only what needs the order of events, the
  items with completing, reopening, visibility switches (verification
  round 32) or moves and batches, is loaded; also
  the to-dos added from text, whose "added N to-dos" with nothing left
  the menu hides: found 2026-12-08, verification round 21, the badge
  counted it; emptied by trashing or moving its to-dos away, the
  notification goes unless it told already, so a restore doesn't bring
  it back unread: `todos-from-text.md`). The API answers
  `unread` (notifications) and `unread_items` next to `results`;
  `biwak lantern` prints one row per item ("(+N)" for more), `--json`
  the entries. Digests are unaffected.
- **A batch of uploaded files is one entry** (`entry_key()`, `Batch`;
  `files.md`, "Uploading files"), and so are one person's batches into
  the same folder (or the top level) each within 10 minutes
  (`MERGE_AFTER`) of the one before (`group_batches()`, decided
  2026-11-21), and a batch's files however far apart (decided
  2026-11-22; `chain()`, the mails' rule too): its folder, "Ada uploaded 5 files to
  Minutes.", the files linked; counted once; following it, "Mark as
  read" and "Mark as unread" act on all its files. No bookmark button:
  bookmarks are per item. The to-dos of one "Assign…", "Due date…" or
  "Move…" into a list are one entry the same way (`handover.md`,
  `notifications.md`). A bookmarked file (or to-do) of a batch is an
  entry of its own under "Bookmarked": following either reads only its
  own (`entry_items()`; found 2026-12-10, verification round 24:
  following one read the other). Following an entry reads the entry as
  the menu (and the page) chains it: among the unread notifications (with the read ones
  of items still unread), not with batches read alone in between (found
  2026-12-11, verification round 25: three batches A, B, C, B read
  alone, following A read C too).
- **Completing and reopening back and forth** (decided 2026-11-21): of
  the unread notifications, those of a person's consecutive completing
  and reopening of an item don't show when they cancel out; otherwise
  only the last shows (`mails._deliverable()`, `notifications.md`).
  Read ones show as they were. The item's other unread completing and
  reopening count too (`mails.done_neighbours()`, decided 2026-11-22), so
  the page's edges and the menu's limit don't split a pair. The same
  for switching the visibility and back (`timeline.NET_TOGGLES`,
  `mails.NETTED`; found 2026-12-14, verification round 32: the
  neighbours were only completing and reopening); a client's "made it
  visible to clients" after the same person's switch to internal within
  the hour, which they weren't told of, doesn't show either
  (`notifications.md`, decided 2026-12-14 by the user, verification
  round 32), nor "restored it from the trash" after the same person's
  trashing within the hour, which tells nobody (decided 2026-12-16 by
  the user, verification round 33). They cancel
  out also when one was mailed already: someone may have got both mails
  while the lantern shows neither, by design (`notifications.md`).
- **The page** `/lantern/`: the same, paginated like the feed, filters
  "unread" and "mentions only". Grouped as the menu, also without
  "Unread" and on "Older" pages (`lantern.entries()`, decided 2026-12-11
  by the user, verification round 25: the page chained read and unread
  notifications into one entry, which following didn't read): an item
  with unread notifications (anywhere, `unread_items()`) has its read
  ones in its entry, the others are read entries, batches chain on their
  side only; in one list, newest entry first, no headings. "Older" never leads to an empty page,
  as the feed's (decided 2026-12-08 by the user, verification round
  21): `lantern.page()` reads on (`read_on()`, the menu's too) past what `wanted()` leaves out until
  it has its 50 entries and one more, or nothing is left, and links on
  only when there is that one more. A page doesn't split a creation's
  one line from its assignments: an assignment's creation beyond the
  edge is looked up and the page ends below it, with what came in
  between (`lantern._to_creations()`, decided 2026-12-13 by the user,
  verification round 28: "assigned you." on one page, "added it." on
  the next), and so are the creations the assignments among what it
  added join, to-dos added and assigned interleaved (found 2026-12-13,
  verification round 29: only the page's own rows were looked up). The menu's cuts stay: its 30 read ones (`MENU_READ`) and
  its 100 unread ones may still split them (both accepted by the user
  the same day).
- **Bookmarking** (decided 2026-11-21; "Bookmark", not "Pin", which
  stays the board's): an entry's item can be bookmarked (the existing
  bookmarks, `lantern.bookmark()`, `unbookmark()`); bookmarked items with
  notifications are in "Bookmarked" at the top of the menu and the page,
  with their latest notification read or not, and not in the other
  sections. The latest is the latest left after completing and
  reopening cancelled out among the unread ones; a creation's or an
  assignment's says the one line of both ("Ada added it and assigned
  you.", `prepare_joined()`, decided 2026-12-13 by the user,
  verification round 27). A bookmark made on the item's page counts
  too. The API's entries say `bookmarked`.
- **The favicon** (decided 2026-11-21): with `User.lantern_in_favicon`
  (on by default, in the settings' notifications section) the tab's icon
  shows a dot while something is unread, updated live, drawn on a
  canvas in the same color.
- **Visibility:** listing applies the mails' rules
  (`notifications_for()`, `wanted()`, `mails._deliverable()`): only items
  the person sees now, for clients only events of the time clients saw
  the item (the level doesn't hide anything: subscribing is the switch,
  `notifications.md`). Others stay in the database, unseen. The API's
  pages may hold fewer entries than asked for (visibility and the net
  change of completing and reopening are checked after loading); the
  page reads on (above). Reading and marking unread touch only items
  the person sees now; of those, "Mark all as read" reads all (up to
  the newest when shown, above), also
  completing and reopening that cancelled out (shown as read then, as
  they were; decided 2026-12-10 by the user, verification round 24:
  all is all, not only what's listed).

### Reading

- **What reads** (decided 2026-11-21: only the lantern; mails' and pushes' links too since 2026-12-11): following an entry, "Mark as read", "Mark all as
  read", acting on the item (below), and following a mail's or a push's
  link (below). Opening the item some other way (the feed, a list, a
  live update) reads nothing.
- **Following a mail's or a push's link reads** (decided 2026-12-11 by
  the user; it read nothing): the links to items in notification mails
  (a mail per change and digests, HTML and text) and a push's `data.url`
  carry `?read=<token>` (`biwak/activity/reading.py`), signed
  (`django.core.signing`, salted) with the notification's and its
  person's IDs, no expiry (all it can do is read, for the person it
  names, what they were told about; a mail read weeks later reads
  then). A GET of any page (not the API) with it, by the person signed
  in that the token names, reads that notification's item as
  `lantern_open_item` does (its notifications only, never a batch), then
  redirects to the same URL without the parameter, so reloads,
  bookmarks and shared links don't carry it (`reading.middleware`); the
  path as requested (`%3F` and `%23` stay in it), a leading `//`
  escaped so it never leads to another host (found 2026-12-11,
  verification round 26: an open redirect).
  Signed out (a mail scanner, another browser) nothing is read and the
  sign-in's `next` keeps the parameter, so signing in reads then.
  Another person's token, an invalid or tampered one, or a notification
  gone or no longer visible: nothing is read, only the redirect. Each
  link carries the token of the newest notification about its item: a
  digest's items each their own; a batch's to-dos or files each their
  own, reading only their item; the batch's own link (the folder, the
  list, the to-dos page) reads the batch (decided 2026-12-11 by the
  user: the batch is one lantern entry): what the mail or push told
  about that's still unread, also when its newest was read alone first
  (its link, Home, its title), and nothing chained into the lantern's
  entry after the mail (decided 2026-12-11 by the user, verification
  round 26: it read the lantern's entry as it was when followed, nothing
  once the newest was read). Its token names the newest notification
  told, an `"entry"` flag and the batches' IDs (`data["batch"]`, one
  per "Assign…", upload and so on): it reads the person's notifications
  of those batches up to the newest (`reading.read()`), a bookmarked
  item not (an entry of its own, as in the lantern). The token
  still reads after its person lost access and got it back (decided
  2026-12-11 by the user, verification round 26): only what they see
  again, as always. Settings and
  unsubscribe links carry none; mail replies and the API are unchanged.
- **Entries are links** (decided 2026-11-21: the address shows on
  hovering and opens in a new tab) to the item, at the comment where it
  applies. A click or middle click posts `/lantern/<id>/`
  (`views.lantern_open`) in the background (`keepalive`), which reads
  the whole item's notifications (its comments' too) and answers 204. The
  view only takes POST with the CSRF token, so another site can't read
  somebody's notifications. Without JavaScript, or "Open in new tab"
  from the context menu, nothing is read: "Mark as read" covers that.
- **Home's rows** with unread notifications (`dashboard.md`) are the
  lantern's entries on another page and read the same way, but only
  their own item (`/lantern/<id>/item/`, `lantern_open_item`): a row is
  an item, never a batch (decided 2026-12-11 by the user, verification
  round 25); the lantern's entries read their entry.
- **Mark as unread** per item brings back the notifications read
  together with its latest one, so the entry is unread as a whole. The
  latest the lantern shows unread then: not a completing and reopening
  (or a move and back) read together that would cancel out once unread,
  an older one instead, or nothing to mark unread (decided 2026-12-10
  by the user, verification round 24: it changed nothing visible while
  the API said `unread: true`).
  **Marked unread means no mail** (decided 2026-11-21): such a
  notification is never mailed afterwards
  (`Notification.marked_unread_at`); an edit merged into it stays
  unmailed, a new event is mailed as usual. An edit merged into it that
  mentions them for the first time since is mailed and pushed (decided
  2026-11-28: a first mention tells, `notify._tell()`). Reading clears
  the mark: an edit merged in after reading is mailed and pushed as
  usual (decided 2026-11-29 by the user, verification round 4: it stayed
  unmailed for good).
- **A mention removed before its mail** takes its notification out of
  the lantern, unless it was read, pushed or marked unread since the
  mention: those stay (decided 2026-12-02 by the user, verification
  round 12; `notifications.md`, "Removed mentions").
- **Switching mail back from "none":** whatever is unread and wasn't
  marked unread by hand goes with the next mail or digest. To a mail
  per change (decided 2026-11-28, it was a mail per item): what piled
  up is held (`held_at`, `set_notification_settings()`) and goes at
  once as one mail in the digest's form, or the usual mail when it's
  one mail's worth, like what waited for quiet hours
  (`mails._send_held()`, `quiet-hours.md`); mails per change from then
  on.
- **Switching from the daily digest to a mail per change** (decided
  2026-11-28, it was a mail per item): what waited for the next digest
  is held the same way and goes at once as one mail in the digest's
  form (or the usual mail when it's one mail's worth). Switching away
  from a mail per change again before it went (a misclick) lets it wait
  for the next digest (verification round 2, 2026-11-28: the digest
  went at once).
- A merged edit moving an unsent notification forward makes it unread
  again: the change is new.

### Reading by acting (decided 2026-11-21)

Acting on an item reads its notifications for the person acting:
having done something with it means having dealt with it, so nobody
ticks the same thing off twice. **When in reasonable doubt, it stays
unread.**

- **Reads:** completing or reopening a to-do; editing any kind of item
  (only when something actually changed: the to-do's fields, also
  several at once with "Due date…" and "Assign…", each to-do it
  changed, `assign_todos()` since 2026-11-28,
  `update_message()`, `update_upload()`, `replace_upload()`,
  `update_list()`, `update_answer()`, `update_question()`; a doc's saved
  change reads for each of its authors in `_save()`); ticking a
  checklist item; commenting (pages, API, mail replies); adding a
  reaction to the item, one of its comments or its completing; answering a check-in
  question (the question's and the person's own answer's notifications,
  not other people's answers). A direct mention among them is read too.
- **Doesn't read:** having the item open, scrolling, a live update,
  opening it from anywhere but the lantern or a mail's or push's link
  (above, decided 2026-12-11 by the user), bookmarking ("later", the
  opposite of dealt with), subscribing, moving, reacting with a reaction
  that's there already, removing one, pausing a question, pinning,
  changing a project, anything done to the list or project around it.
- Only that item's notifications (with its comments'); the others'
  stay as they are. `read_by_acting(actor, *items)` in
  `biwak/activity/operations.py`, called by the operations, so pages,
  the API, the CLI and mail replies behave alike; it does nothing inside
  `importing()` (the importer, `fairy_tasks` and the next recurring
  to-do aren't the person acting).

### Assigned and mentioned in one change (decided 2026-11-21)

One notification, the assignment: "Ada assigned you (and mentioned
you)." The mention adds nothing on top (Basecamp sends two, which is
annoying). `items.operations.assign(mentioned=…)`, called by
`create_todo()` and `update_todo()`, moves those both assigned and
mentioned from the event's `mentioned` to `assigned`, which
`notify.candidates()` leaves out. Mentions in a later edit or a comment
notify as usual; assigned-only people get `created` and `assigned` as
before.

## Live updates

One websocket per browser tab, `/ws/live/?item=ID` (Channels, the same
ASGI setup as `collaboration.md`; `biwak/live/consumers.py`,
`frontend/live.js`). The doc's editor page has none (one
socket per tab: the editor's); its lantern count is fetched on load.

- **Never content through the websocket.** Messages carry IDs and the
  kind of change, never text or names. The page fetches itself through
  its normal view and takes over its regions (`[data-live]` replaced,
  children of `[data-live-list]` added, removed, reordered), so every
  fragment goes through the page's permission checks and a client gets
  404 for anything internal.
- **Access:** joining checks `visible_to()` (4404 like the pages' 404,
  4401 without a login). The item's group is the staff one or the
  clients' one (`announce.item_group()`); an announcement goes to the
  clients' group only if it happened while clients saw the item. The
  socket checks access again before passing on every announcement and
  ping (decided 2026-11-21: no window at all if an `access.check`
  message is lost), on `access.check` and every 60
  seconds; made a client meanwhile, it switches groups; its item moved
  to another project, it joins that project's group and leaves the old
  one, as the live editor does (found 2026-11-29, verification round
  11: removed from the new project, the page wasn't told until the
  60-second check). One check at a time per socket. Logging out
  closes the session's sockets at once (4401), logging out everywhere
  those of the others.
- **Announcements** (`biwak/live/announce.py`), after the commit only:
  every event of an item (`record()`) tells the pages of the item and
  its parent; reordering, the lists a to-do left, groups changed and
  reactions removed are told explicitly. The lists a to-do left are told
  by their own visibility: a client's page of a list whose to-do moved
  into an internal one hears "reordered" (of its own list, never naming
  the other) and loses the row (fixed 2026-11-28, verification round 1). The person's own group gets
  lantern pings (`lantern_changed()`), only for events about items they
  see then, for clients only of the time clients saw the item (the same
  filter as `notify()`'s). An item with unread notifications trashed or
  taken from someone's sight (made internal for a client, moved to
  another project, the person removed from the project or it limited)
  pings the tabs of those who had it unread in their lantern, without
  the item (`announce.lantern_lost()`, before the change, compared after
  the commit), and a person whose organization or role changed gets a
  ping too (`access_changed()`): the badge and the favicon update live
  (decided 2026-12-10 by the user, verification round 24: they kept the
  dot until the next page). The mirror: an unread item coming back into
  sight (restored, made visible to clients again, moved back into a
  project or into a list they see, the person added back to the project
  or it open to all staff again) pings the tabs of those whose lantern
  lists it again, without the item (`announce.lantern_found()`; a move
  both ways, `lantern_moved()`; decided 2026-12-11 by the user,
  verification round 25: it pinged nobody). The actor's own pages
  aren't told.
- **What changes:** on item pages comments, reactions, completing and
  reopening, the title and text (when not editing them oneself),
  assignees, the due date, trashing ("This isn’t here anymore: it was
  trashed, or you can’t see it anymore.", with a link back); on lists
  and the board to-dos added, completed, reopened, renamed, moved,
  reordered, trashed, and reactions on rows.
- **Not disturbing:** new things get a short highlight
  (`.wb-live-new`, fading from the accent's tint; one effect, no
  slide-in, and not the clients' yellow: decided 2026-12-13 by the user,
  UI review); the scroll stays; a region with focus in a field, a
  changed field, an open `<details>` or an open peek waits with "Changed
  meanwhile: shown once you save or close this." and takes over once
  left; several changes within 300 ms are fetched once.
- **Only real changes are marked** (decided 2026-11-28, GitHub issue
  #2): a region counts as changed when the server renders it
  differently from before (`frontend/live-rendered.js` keeps what it
  rendered, before any script adds its toolbar, mentions or editor to
  the forms); one the page changed itself (a form submitted, a field
  changed, an htmx request) is compared with what it shows. **Back in
  the history** (a page restored from the back/forward cache) the page
  fetches itself and takes over what changed meanwhile without marking
  anything, as a reload would show it.
- **Reconnecting** fetches the page once. Without JavaScript or
  websockets everything works as before. No polling.
- **Limits:** `?item=` longer than 18 digits closes with 4404; at most 50
  websockets per person and process (`MAX_PER_PERSON`, confirmed
  2026-11-21, to be tuned after real use), more close with 4429 and the
  page reconnects later, backing off. The live editor's limits are in
  `collaboration.md`.
