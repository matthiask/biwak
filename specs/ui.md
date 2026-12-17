# UI rules

The rules every page follows. Part-specific details (the to-do's page,
folders as tiles, the lantern) stay in the parts' specs; `AGENTS.md`
has the how-to ("Modals", checklist step 5). Most came from the user's
feedback rounds (`ui-feedback.md`).

**Status:** built (2026-11-21).

## Quiet pages and modals

- **Pages show content, not forms** (2026-11-21: forms everywhere lost
  the context). "New list", "New group", renaming, members, editing a
  project or a list, moving and trashing are buttons or "More" entries.
- **Forms open in modals, and every modal form is also a page**
  (2026-11-21, copied from Governance; `AGENTS.md`, "Modals"). Without
  JavaScript, or with a modifier key, the link goes to the page.
  `form_response(help_page=…)` adds a quiet "More in the help" link.
  Modals are 36rem wide; forms with long texts are wider, 52rem
  (`form_response(wide=True)`: a new project or list and editing one,
  with their descriptions;
  decided 2026-11-29 by the user).
- **Trashing asks:** "Move to the trash? It can be restored for 30
  days."
- **Items' "More" menu** (`items/_more.html`, on every item's page,
  check-ins too, in the order of "Menus" below): "Move to…", "Move to
  trash", "Notifications…" on lists only
  (`notifications.md`), and for staff the visibility switch on items
  that have one and History (decided 2026-11-22: neither is a button of
  its own on the page, `access.md`, `feed.md`). Check-ins have it too,
  with Subscribers… and "Move to trash" like every item (confirmed by
  the user 2026-11-22). Its entries
  (`items/_more_entries.html`) are also the "…" menu of the folders'
  tiles (`files.md`, "Folders"), without History.
- **Click to edit** (2026-11-21: the to-do's page was an edit form, not
  a page to read): the pages of to-dos, messages, files and check-in
  answers show the item; clicking its title, text or facts (or "Edit",
  or `e`) swaps in the edit form in place (`frontend/view-edit.js`:
  `data-edit-url`, `data-edit-focus`, region `#live-text`), Save and
  Cancel swap back. No special views: htmx takes the region out of the
  item's edit page (`hx-select`); without JavaScript "Edit" is that
  page. Escape cancels an unchanged form, a changed one needs it twice
  within 1.5 seconds. When the form goes (Save, Cancel, Escape) the
  focus returns to what opened it, else to "Edit" (decided 2026-11-22).
  **A double click opens the form and nothing else** (decided
  2026-11-22: its second click landed on "Complete", which had moved
  where the title was, and completed the to-do): the hidden title keeps
  its place while the form is shown, and the further clicks of a double
  click on buttons, links and boxes within 400 ms of opening do nothing
  (`event.detail`, one place in the script for every form). Docs have
  the live editor instead.
- **Showing more without crowding:** small signals on many rows, short
  excerpts on few, full content on demand (`glance.md`).

## Copy

Decided 2026-12-13 by the user (a UI review: help texts and modal
intros read like spec excerpts): **say what the person needs to act,
never how the app works.** Plain short sentences; no mechanism, edge
cases or design reasoning (those stay in the specs).

- **Keep facts people decide by:** what can be undone and for how long,
  who will be told, counts in confirmations.
- **A modal's intro** stays only if it says what happens that the title
  and the button don't, or whether it can be undone; otherwise none.
- **A help text** doesn't repeat its control's label; none is better
  than one that does.
- **A concept is explained once,** where it's managed (teams on the
  teams list, organization kinds in the form's choices), not on every
  page showing it.
- **No permanent status text:** say something when it's worth acting
  on (connecting, offline), nothing while all is well.
- **One name per thing,** the same on every page and in the help ("Only
  what concerns me", "sign in", "Symbol"); badges with `capfirst`.
- **The help** (`docs/`) says what people do; the rules are in the
  specs.

## Menus

Decided 2026-11-29 by the user (GitHub issue #7: the project's and the
list's "More" menus named and ordered things differently, and "Trash"
read as a verb, binning the project).

- **One order in every menu**, grouped: about me (Notifications…,
  Subscribers…), changing it (Edit…, Order…, Add from text…, Copy…,
  Share…, the visibility switch), where it lives (Move to…, Merge
  into…), looking back (History), removing it (archiving, Mark as
  obsolete, Move to trash). The menus have no dividers; the order is the
  grouping.
- **An entry that opens a dialog ends in "…"**; one that acts at once
  (Archive, Hide from clients, Mark as obsolete) or opens a page
  (History) doesn't.
- **Entries say what they act on** where the menu alone doesn't make it
  clear: "Edit project…" ("Edit template…"), "Archive project"
  ("Archive template"), "Edit list…", "Edit folder…". "Move to another
  project…" where that's the only way it moves (lists, messages,
  check-ins); "Move to…" where it also moves within the project (to-dos,
  folders, docs, files).
- **A dialog's title is its entry without the "…"**: "Edit project"
  ("Edit template"), "Edit list", "Move to another project", "Merge into
  another project" (decided 2026-11-29 by the user).
- **Nouns for pages, verbs for actions:** the project's trash is
  "Deleted items" (its page's title too); "Move to trash" and the trash
  elsewhere stay.
- **The project's menu:** Notifications…, Edit project…, Merge into
  another project…, Archive project (or "Bring back from the archive"),
  Deleted items; on phones "Check-ins" first ("Phones" below).
- **An item's menu** (`items/_more_entries.html`, every kind):
  Notifications… (lists), Subscribers…, Edit list… / Edit folder…,
  Order… (folders), Add from text…, Copy… (lists), Share…, Show to
  clients… / Hide from clients, Move to… / Move to another project…,
  History, Archive (lists), Mark as obsolete (to-dos), Move to trash.
  A list's "Edit list…" is there, not a button next to "More": the
  list's header has only the view switch, the filters and "More".
- **The palette names them the same** (`biwak/palette/actions.py`).

## Layout

- **Page headers:** all actions in one row at the `btn-sm` height.
- **The type scale** (decided 2026-12-13 by the user, UI review, of
  three variants: "clearer scale"; a compact one was too cramped, a
  roomier one wasteful): the page's title (`h1`) leads at 1.75rem,
  sections (`.h5`) are quieter at 1.05rem, and the sections by date under
  them (Home's Overdue, Today, Next week, the to-dos by due date, the
  activity's days: `.wb-subheading`) small in the secondary color,
  Overdue in danger ink. Rows keep their spacing. The sections by date
  are semibold in the body's color, no longer grey (decided 2026-12-13
  by the user, the feed's layout: days have to separate clearly, but
  quietly); the activity's days with a hairline after them
  (`feed.md`). Home's sections have a hairline under their heading
  (`.wb-section-title`, `dashboard.md`).
- **One primary button:** the button creating what a page is about is
  primary when it's the page's one such action (new project, message,
  check-in); elsewhere it's quiet (`btn-quiet`). The chosen part of a
  switch (a list's List/Board, the message board's order, the people
  page's filter) is a quiet button in the accent's tint with
  `aria-current="page"` or `aria-pressed="true"`, never primary (decided
  2026-12-13 by the user, UI review).
- **Cards** (2026-11-21: pages looked unstructured): an item's page
  shows its content in one card (the to-do's facts and notes, the doc's
  and the message's text, a check-in answer, `todos.md`, `files.md`); collections are cards or tiles in a
  grid (the projects page, folders), not a list in a card. The to-dos
  page puts each list in a card under its project's heading, and each
  section by due date (decided 2026-11-28, the user: "The overall list
  with many projects gets hard to parse visually"). A to-do
  list's groups are cards, in the list as on the board (decided
  2026-11-23, the user: "the to do list view doesn't use any cards at
  all"; `todos.md`). **An item's comments are one surface**, not a card
  each (decided 2026-12-13 by the user, UI review: cards alternating
  with unboxed timeline lines): one card under the item's with a
  divider between the comments, like the lantern's entries (the card's
  hairline across its whole width, decided 2026-12-13 by the user: the
  fields' darker border, inset, didn't look nice), the
  timeline's lines quiet rows inside it, consecutive ones without a
  divider (`items/_comments.html`, `.wb-thread`; hidden while empty, a
  live update adds to it); on every page with comments (to-dos,
  messages, docs, files). A check-in answer's comments were already
  inside its card, below a divider. **No card inside a card** (decided
  2026-12-13 by the user, UI review): what sits in a card (the add-to-do
  form in a group) has no border or shadow of its own; spacing sets it
  apart. **Cards stay where they show the structure** (decided
  2026-12-13 by the user, UI review: "it's really important that the
  structure is obvious. I'd rather have cards than a confusing
  interface"): typography and spacing may do it instead only where the
  structure stays as obvious. Tried and kept as cards: a list's groups
  on one surface, the settings' sections without cards (their sections
  and the parts in them looked alike).
- **Page width:** pages keep the container's width, except a list's
  board (decided 2026-11-23 by the user: "the project board should use
  the full width of the browser window, at least when the columns do
  not fit"): as wide as its columns, at least the page's width, at most
  the window's less the usual gutter on both sides (and the clients'
  tab), centered on the page; beyond that its columns scroll inside it,
  never the page (`.wb-board-frame`). It's the only page with columns.
- **Empty lists say so** (2026-11-21): a `list-group-item` in a list
  group, else a `text-body-secondary` paragraph.
- **Phones** (under 576 px, 2026-11-21: header buttons of varying
  heights): page headers show icons only (`.wb-label` hidden, the label
  as `title`) and what isn't needed often moves into "More"
  (`.wb-phone-hide`, `.wb-phone-only`); on lists the bookmark, Edit and
  List/Board stay, on to-dos Complete, Edit and the bookmark, on
  projects "All to-dos" and the bookmark (decided 2026-12-13 by the
  user, UI review). Every
  item's page does this (`wb-page-actions is-compact`, `.wb-label` and a
  `title` on every button with an icon; 2026-11-22), except a to-do's
  "Complete", which keeps its label (`.wb-label-kept`; decided
  2026-12-13 by the user, UI review: its check alone read as an empty
  square next to the pencil; it's the page's action). Drag handles stay
  on phones and touch screens: dragging rows, groups and lists works
  only by the handle there (Sortable's `handle`, `frontend/todos.js`,
  `sortable-order.js`; checked 2026-12-13, UI review). Grids go to one
  column.
- **Floating disclosures** (menus, the reaction picker, the people
  picker's list) close on a click elsewhere and Escape (`data-dismiss`;
  elements other than `<details>` get a `dismiss` event). A menu stays
  on the screen (`frontend/menus.js`); inside something scrolling, which
  cuts off what sticks out (the board's columns), it's placed on the
  screen below its button and closes when anything scrolls (2026-11-23:
  the group menu of a board column was cut off); above it when the
  button is at the screen's bottom (2026-11-29: the push devices' menu
  opened off the screen, where nothing could be clicked).
- **Shared pieces come from an include** (comments, subscribers, the
  "More" menu's entries, breadcrumbs, the to-do row), not a copy.

## Filters and view choices

- **Filter forms** (GET) **apply themselves** (2026-11-21, like
  Governance; `data-autosubmit`, `frontend/autosubmit.js`): selects,
  checkboxes and radios at once, text after 400 ms and on Enter; the
  button is hidden with JavaScript; the changed field keeps the focus.
  Forms that change things never autosubmit, except a single choice in
  a row saving itself (the people page's notification choice,
  decided 2026-11-22, `organizations.md`). Filter buttons sit at the
  height of the fields (`wb-filters`, `_filter_buttons.html`).
- **One line on wide screens** (decided 2026-12-14 by the user: a long
  project title, a long name or "Visible to clients" made a select as
  wide as its longest choice and wrapped the row): from 992px the fields
  of a filter row share its width, a long choice or label is cut;
  checkboxes and buttons keep their width. Narrower screens wrap as
  before; a list's filter menu stacks its fields.
- **"Reset filters"** is a small link at the end of the row, centred
  on the fields (decided 2026-12-14 by the user, as in Workbench), not a
  button. It keeps the view choices, which aren't filters: a list's
  `?view=` (both its links, the menu's and the line's), the to-dos
  page's `?grouping=` (decided 2026-12-14 by the user, verification
  round 31; the page stores the grouping again when it loads), also
  after another filter was refused (verification round 32).
- **On phones** (2026-11-22: the feed's filters took five rows before
  the first entry) a filter form with several fields sits behind a
  "Filters" button saying how many are set (`.wb-filter-disclosure`,
  open while one is set); wider screens show it as it is.
- **Filters are remembered** per path in the browser (2026-11-21,
  adapted from Workbench; `frontend/filters.js`, `data-remember`; for
  to-dos, the feed and the lantern's page, not search): the page stores
  its query whenever it loads, so going back to the defaults (an empty
  query) is remembered too (decided 2026-11-22); links marked
  `data-restore-filters` (the top bar, the project's "All to-dos") go to
  the stored query; "Reset filters" clears it and shows only when a
  filter is set. Other links keep their own query: arriving at a filter
  page by a plain link stores that query, so a plain link without one
  clears the stored filters ("All projects" shows all projects, decided
  2026-11-22 by the user). Filters the page refused (their fields
  `aria-invalid`: a project gone, a person no longer to choose) aren't
  stored, the valid ones are (decided 2026-11-29 by the user,
  verification round 4: the restoring link showed an empty page for
  good), nor are parameters the page has no field for, which it ignored
  (a client's `?team=`, decided 2026-12-02 by the user, verification
  round 12), nor values their select has no option for, which it
  ignored too (the to-dos page's unknown `?grouping=`, dropped before
  the form, so not `aria-invalid`; decided 2026-12-17 by the user,
  verification round 34).
- **View choices** (groupings, orderings) are query parameters
  remembered like filters, never fields on `User` (2026-11-21: no row,
  no audit entry per click).
- **Empty values stay out of the URL, and every default is the empty
  choice.**

## Forms

- **Dates and times are the browser's inputs with ISO values**
  (found 2026-11-30: in German the to-do's dates rendered as
  "07.02.2020", which `<input type="date">` doesn't read, so the fields
  showed empty): `biwak.forms.DateInput` and `TimeInput`, never Django's
  own; `biwak/test_date_inputs.py` checks every form.
- **Long selects get a search field** (2026-11-21, from Workbench's):
  `data-combobox` (`ComboboxSelect`, `frontend/combobox.js`): "Add
  someone" (also finding the address), the feed's person filter; a
  new long select gets it too. A text field with suggestions (the
  organization field) gets the same list from its `<datalist>`
  (`input[data-combobox]`), keeping what's typed (decided 2026-11-28).
  In a modal the list takes its place in the form, pushing what follows
  down (a dialog would cut a list laid over it). Options say who
  someone is ("Ada Example · Example Client Ltd", "staff" for staff
  without an organization). Without JavaScript the plain select. Choosing
  several people (assignees, subscribers, whom to notify) is the people
  picker, its own widget (`todos.md`, "Assignees").
- **Form labels show with `capfirst`** in the templates, whatever case
  they're written in (2026-11-21: model `verbose_name`s are lowercase;
  one translation serves both).
- **A field right under a heading saying the same** keeps its label for
  screen readers, visually hidden: the comment field's "Comment" under
  "Comments".
- **Every `Textarea` is a Markdown field** with the toolbar
  (`data-toolbar`, `editor.md`).
- **Ctrl+Enter submits** the form the focus is in, every form (decided
  2026-11-22, `keyboard.md`).
- **Saving on change** (decided 2026-11-23 by the user: the settings page
  had six Save buttons): a `<form data-save-on-change>`
  (`frontend/save-on-change.js`) saves a choice (select, radio button,
  checkbox) when it changes and a text field (text, date, time) when it's
  left changed, and on Enter; its Save button (`data-save-button`) is for
  people without JavaScript. The view answers the script's request
  (`X-Biwak-Fragment`) with 204 and no message for the next page, or 400
  with `{"errors": {field: [messages]}}`, shown below the fields as Django
  shows them until the next save. A required field still empty waits
  (the away note before its day), unless it's the one just left. Failing
  otherwise, the field shakes; a choice goes back to the stored value, a
  text keeps what was typed and is saved when it's left again. A select
  is disabled while it saves; other fields stay usable and a change
  meanwhile is saved afterwards. Where the page has a `[data-save-status]`
  live region (the settings page; not the project's people page, which
  says nothing, decided 2026-11-22), "Saved" is announced there and shown
  for two seconds in the top right corner of the field's group, over a
  long label rather than taking space (decided 2026-11-23: no layout
  shift, no extra room). `data-save-reload` reloads once saved (the
  language, the keyboard shortcuts, which the page read when it loaded).
  The profile photo uploads once it's chosen (`data-upload-on-choose`).
- **Destructive or revealing actions ask first:** trashing, and showing
  something to clients (`access.md`, "Making it obvious"); hiding is one
  click.
- **Refusals** (decided 2026-11-29, verification round 11: an in-place
  edit answered "busy" (503), gone (410) or not found (404) lost the form
  and what was typed without a word, htmx 4 swaps error responses): an
  error answer to an htmx request is never swapped in
  (`frontend/refusals.js`). What was there stays and the refusal's text
  (the error page's `[data-refusal]`: `refused.html`, `404.html`, …;
  else `base.html`'s `data-refused`) shows as an `alert-danger`: at the
  top of the form when it has a text (the edit forms of to-dos,
  messages and files, check-in answers), else at the bottom of the
  screen until clicked or the next request (`.wb-refusal`: reactions,
  the bookmark button, "Stop" on public links). An open modal answered
  503 or 410 keeps its fields and shows it at the top of the form
  (`modal.js`; other errors still open the form's page); a checklist
  tick answered so goes back and says it next to the box
  (`checklist.js`).

## Links

- **Links inside sentences are underlined** (decided 2026-11-22): in
  rendered Markdown (notes, comments, the help) and in the lines of the
  feed and Home (`.wb-event`). Links that are a row, a title or
  navigation (breadcrumbs, the bar, lists of links) are not; people's
  names (`.wb-person-link`) neither, they underline on hover.

## Clients, icons, colors

- **Visible to clients** (2026-11-21: a banner on pages was too
  imposing): the switch only in the "More" menu (decided 2026-11-22:
  less visible than a button below the content; creating something
  visible, like "New folder" with its checkbox, stays), the badge on rows (`{% client_badge item %}`, not in the
  feed and the lantern, which tell what happened; where to-dos are grouped
  by their list, the list's heading has it and its to-dos don't, sharing
  its visibility: decided 2026-11-28 by the user, "This could be
  calmer"), the tab at the
  window's edge on pages (`items/_client_tab.html`; their headings have
  no badge, decided 2026-12-13 by the user), the banner
  (`items/_client_banner.html`) only above forms in modals (`access.md`,
  "Making it obvious"). Badge and banner a pale yellow tint with a dark
  yellow border, the badge with the eye; the tab the bright yellow;
  none of them for clients (decided 2026-12-13 by the user).
- **Icons** with `{% icon %}`; a new one goes into
  `frontend/styles/icons.css` (`biwak/test_icons.py` checks).
- **The bar in the accent** (decided 2026-12-13 by the user: the
  neutral bar of the UI review that morning was too plain, "looks like
  GitHub"; the accent bar has the best personality): the navigation bar
  is the person's accent's `bar` shade (`--wb-accent-bar`), with white
  text: the brand and the active link white, the active one with a
  white 2px underline, the other links white at 78% (AA on every
  accent's bar in both themes, `test_palette`). No amber rule under it,
  and the page stays untinted ("Cool neutrals"). The bar's buttons
  (search, theme, lantern, account) don't look like buttons: no border,
  no background at rest, white icons and text, a translucent white fill
  on hover, the same touch targets; the shortcut hint beside the search
  is plain white text at 78%, no key cap. The lantern's unread dot is
  white on the bar, ringed in the bar's color (the accent's fill would
  vanish there); in the lantern's menu and on the tab's icon it stays
  the accent's fill.
- **Cool neutrals** (decided 2026-12-13 by the user, UI review: the warm
  stone `#eeebe4` came from Basecamp, tinted with the accent): the page
  is one token, `--bs-body-bg`, a light cool grey `#f3f4f6` with white
  cards; ink `#1f2328`, the secondary text the ink at 68%, borders
  `#e2e5e9`, fields' borders `#868c96` (3:1 on page and cards), neutral
  shadows. Dark: the page a neutral near-black `#111113`, cards a step
  lighter `#1c1c1f`, fields `#151518`, borders `#2f2f34`, fields'
  borders `#6b6c74`, ink `#e4e5e8`; no violet, nothing warm.
  `biwak/accounts/test_palette.py` checks text AA and the fields'
  borders 3:1 on page and cards.
- **Two shadows, a few radii** (decided 2026-12-13 by the user, UI
  review): `--wb-shadow` for resting cards, `--wb-shadow-float` for all
  that floats (menus, the reaction picker, the people picker's and the
  combobox's lists, the editor's link field and table bar, dialogs, the
  palette, the modal, the connection and refusal banners, the selection
  bar, the client tab, the skip link), neutral black, stronger in dark
  mode. Radii are `--bs-border-radius`, `-sm`, `-lg`, `-pill` or 50%;
  the project color's small square (`0.15em`, it scales with the text)
  and the project page's thin line stay as they are.
- **Colors are palette tokens** (`--wb-palette-*`, `--wb-accent-*`),
  never hard-coded violet; the clients' amber stays out of the palette
  (`keyboard.md`, "The palette of colors").
- **Danger ink** (`--wb-danger-ink`, also `.text-danger` and invalid
  fields) instead of Bootstrap's red, which is below AA on the page
  (2026-11-22).
- **Dark mode** (2026-11-22): fields a little darker than cards, not
  black (`--wb-field-bg`); dialogs dim the page more
  (`--wb-backdrop`).
- **One rule for moments** (decided 2026-11-22): every past moment on a
  page (created, commented, uploaded, completed, trashed, archived,
  last used, invited, the lantern, the timeline) goes through the
  `moment` filter: relative within seven days ("just now" under a
  minute, one unit only: "13 hours ago", not "13 hours, 37 minutes
  ago"), then the date ("12 Nov 2026"), the exact time on hover
  (`<time title=…>`). In sentences `moment:"on"`: "completed on 12 Nov
  2026", "completed 3 days ago". Not for: dates without a time (due,
  start, left on), future moments (expiry, the next check-in), the
  activity feed's entries under their day's heading (the time of day),
  mails and the API (exact). The "Changed by … ago" of conflicts stays
  relative (`editing.ago()`).
- **Overdue and today** are badges (`todos.md`, "The to-do's page"),
  except under a heading saying the same (decided 2026-12-13 by the
  user, UI review).
- **A state is said once** (decided 2026-12-13 by the user, UI review):
  no badge for what's normal (a staff member's role, your own
  organization, a team on its own page, a to-do that doesn't repeat, a
  list with nothing open), no badge repeating a heading, no excerpt
  repeated under every reaction to a message.

## Motion

- **Short and quiet** (`celebrations.md`): 150 to 600 ms, never
  blocking, nothing on page load, CSS first, one celebration per action,
  one effect per change (decided 2026-12-13 by the user, UI review: no
  burst of dots, no slide-in beside the highlight, scaling to 1.15 at
  most). Group headings in the palette are in normal case, not
  capitals.
- **Waiting shows a turning ring** for as long as it waits, the one
  animation outside 150 to 600 ms (the feed's "Older" loading in place,
  decided 2026-12-14 by the user).
- **`prefers-reduced-motion: reduce` turns every animation off;** the
  scripts then don't intercept at all.
- **A save that failed shakes** what was changed, side to side for 0.4 s
  (`.wb-shake`, decided 2026-11-22: the people page's notification
  choice, `organizations.md`); a changed modal asked to close pulses
  (`.wb-modal-shake`).

## Keyboard and accessibility

- **Focus is always visible** (decided 2026-11-22): every button gets a
  2px outline in the accent's ring color when focused by keyboard
  (white on the bar), whatever its variant.
- **"Skip to content"** is the first link of every page, shown when
  focused; `<main id="main">` is its target. Every `<nav>` has a label
  ("Main", "Breadcrumbs", …) and error pages (403, 404, 500) put their
  text in `<main>` with an `<h1>`.
- **Every control has a name:** task list checkboxes are named by their
  line, the combobox's hidden select is hidden from screen readers too.
- **Touch targets** (2026-11-22): on coarse pointers small controls
  (the to-do's check, row signals, breadcrumbs, names, the feed's
  links) keep their look and get an invisible larger area taking the
  tap, which never covers a neighbouring target (decided 2026-11-22: in
  dense lines a name took the taps meant for the title above): links in
  lines of text grow sideways and fill their own line's height, each line
  of a wrapped one; signals and the check grow into their row's spacing
  only; checkboxes grow a little (and stay centered on their label's
  first line, 0.625rem from it, everywhere: decided 2026-11-29, GitHub
  issue #8, the larger ones sat low and touched their labels); the tiles' "…" is 36 px. What needs a
  keyboard (Home's "Keyboard shortcuts") is not shown
  on phones (`.wb-keyboard-only`).
- **Rows people move through with j/k** (to-dos, messages, feed
  entries, search results) carry `data-kb-row`, `data-kb-open` and, for
  to-dos, `data-kb-complete` (`keyboard.md`).
- **What a page offers** in the command palette and as shortcuts is
  decided on the server in `biwak/palette/actions.py`, with the same
  permission checks as the buttons. Shortcuts are listed once, in
  `palette/_shortcuts.html`.

## Testing

- **No browser tests of plain CSS layout** (sizes, positions,
  alignment, wrapping, fitting the screen; 2026-11-21: slow, broken by
  font differences, testing the browser): look at screenshots instead.
  Positions that JavaScript computes and computed colors stay testable
  (`AGENTS.md`).
