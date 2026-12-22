# Public links: sharing one item outside

A link that shows one item to people without an account, read only,
for a few days. Like Basecamp's public links, but the modal first offers
the item's own link, because people with an account never need a public
one. Decided with the user 2026-11-22.

**Status:** built (2026-11-22). The code: `biwak/public_links/` (model,
operations, views, API).

## What can be shared

- **Leaves only:** to-dos, messages, docs and files, not drafts
  (`Item.is_shareable`, `SHAREABLE` in `biwak/items/models.py`). Not lists or
  folders: a container would show whatever is added to it later. Not
  check-in answers either (decided 2026-11-22): they have no page and
  no "More" menu of their own. Nothing in templates (decided
  2026-11-22, `templates.md`): no "Share…", the API answers 400. Nor
  in archived projects (verification round 2, 2026-11-28: the link was
  made and listed, its page a 404 until the project was unarchived), nor
  for to-dos in archived lists (decided 2026-11-28 by the user,
  verification round 2). The API's 400 says why: "Nothing in an
  archived project or list can be shared." (decided 2026-11-29 by the
  user, verification: it said only to-dos, messages, docs and files can
  be shared); the pages don't offer "Share…" there. Drafts are a 404,
  like everywhere. `create_public_link()` decides on the item read again
  under its project's lock, which `archive_project()` takes first:
  archived (or the item trashed, its list archived) since the request
  read it, it's refused as an item read that way (decided 2026-11-29,
  after verification round 6: the link outlived the archiving and came
  back with the project): trashed (or moved meanwhile to a project the
  person can't open) it's `ops.Gone`, "This isn't here anymore…" (the
  modal's error, the API's **410 Gone**; decided 2026-11-29 by the
  user, verification round 8: a bare 403 before), archived the reason (`Archived`: the API's 400
  and the modal's error, "Nothing in an archived project or list can be
  shared.", not a bare 403 "You may not do this."; 2026-11-29,
  verification round 7). It takes the lock of the project the item is in now first
  (`lock_projects_of()`, as `archive_project()` and trashing take it;
  one lock per project, `access.md`, decided 2026-11-29 after the row
  locks of verification rounds 7 to 9 deadlocked) and decides on the
  item read again under it.
- **By staff, on any item they see** (internal or visible to clients):
  the second, destructive button is the safeguard. Clients can't create
  public links, like the visibility switches (`access.md`).

## The modal

"Share…" in the item's "More" menu (`items/_more_entries.html`), in the
palette (`biwak/palette/actions.py`) and as a page, like every modal form
(`form_response()`; `item_share`, `public_links/share.html`):

1. First the item's **own link** with "Copy" (`data-copy`, like the
   calendar feed), saying that people with an account open that one and
   don't need a public link: a public link is only for people outside.
2. Below, the **expiry** (1, 3, 7 or 30 days; default 7; nothing longer)
   and **"Create public link"** as the destructive button
   (`destructive=`). The own link stays the one primary thing.
3. **While a link is live** the modal shows it instead, with "Copy",
   when it expires and "Stop sharing". **One live link per item:**
   creating a new one (choosing an expiry again) replaces it.

- With a live link the expiry form stays below it, its button still "Create public link",
  with "A new public link replaces this one." (decided 2026-11-22).
- Creating or stopping in the modal answers with the modal again (the
  new link focused) instead of a redirect, so it can be copied (decided
  2026-11-22); the page redirects to itself. "Stop sharing" posts
  `stop` to the same URL. `modal.js` compares all of a dialog's forms
  for Escape.

## The badge

While a link is live, staff see a **"Public link"** badge on the item's
own page, next to its title and the client badge, opening the "Share…"
modal (`data-modal`); its title says until when. Only on the item's
page, not on rows or tiles; never for clients (decided 2026-11-22).
`{% public_link_badge item %}`, colored by `--wb-public-bg` and
`--wb-public-ink` (the lake palette's tint).

## All public links

A central page listing the live links, each with "Stop sharing" right
there (asked 2026-11-22), so nothing stays shared unnoticed.

- `/public-links/`: the item (linked, with its kind and project), who
  created the link, when it expires, "Copy" and "Stop sharing" (POST,
  no question: stopping is safe; the row goes away with htmx). Soonest
  expiry first; an empty state when nothing is shared.
- **Staff only** (decided 2026-11-22): staff see the links in the
  projects they can open (`Project.objects.accessible_to()`: all-access
  ones and those they're members of), admins see all of them. Clients
  get 404.
- Reached from the account menu and the palette ("Public links"),
  and from the "Share…" modal ("All public links").
- The API lists them too (`GET /public-links/`); the CLI
  `biwak public-links`.

## The public page

- `/p/<token>/`, no sign-in, read only, `noindex` and no referrer
  sent on.
- **Little context:** the title, the text (Markdown rendered, ticking
  off), its attachments, the file itself for files, the author's name
  and the date of the last change (`updated_at`, decided 2026-11-22: of
  its own title or text, or the file, not a comment, a date or another
  field, decided 2026-12-22 by the user, verification round 39,
  `search.md`). No
  comments, no project name, no other people, no navigation, no links
  into the app; links to other items in the text stay as they are (they
  need an account).
- `public_links/public.html`, not `base.html`: the same whether signed
  in or not, no scripts of the app's own beyond the bundle. It shows the
  title and mentions as written (nobody looked up), the creator's name
  and the date of the last change, the text with disabled checkboxes (a
  doc's without its title line), the file's preview, name, size and
  download for files (confirmed 2026-11-22). `noindex` and `no-referrer`
  as meta tags and headers (`X-Robots-Tag`, `Referrer-Policy`),
  `no-store`. `PublicLink.objects.open()` checks expiry, the item's
  status, drafts and the project's archive on every request.
- **Attachments and the file download** at their storage's URLs, like
  on the app's pages (decided 2026-11-22, `files.md`, "Downloads"): the
  page checked the token and isn't cached (`no-store`), so a presigned
  URL is handed out only while the link is open; one handed out stays
  usable up to an hour after the link ends (accepted, as in the app).
  The preview goes through the token (`/p/<token>/preview/`, which makes
  it) until it was made. The token's downloads (`/p/<token>/download/`,
  `/preview/`, `/attachments/<key>/<name>`) stay for addresses handed
  out before and serve the current version and the item's own
  attachments only: those the text the page shows references, not its
  comments' nor one edited out of the text (decided 2026-12-02 by the
  user, verification of the risks: every attachment of the item was
  served), also during the day it waits to be deleted (decided
  2026-12-03, `specs/files.md`, "Edited out"); never the app's
  protected URLs.
- **Gone is 404**, the same page whether the token never existed,
  expired or was stopped.

## When a link ends

- At its expiry; "Stop sharing"; replacing it.
- **Trashing the item** (or its container, or the project) or
  **archiving its project** ends it for good (decided 2026-11-22):
  those operations delete the item's links (`end_links()`, called by
  `items.operations.trash()` and `projects.operations.archive_project()`),
  so restoring or unarchiving doesn't bring them back. The page checks
  the item's status on every request too. `trash()` ends them after its
  updates locked the item and what's in it, so a link being made at the
  same moment is waited for and ended, or sees the trash (2026-11-29,
  verification round 7: one made while its item or folder was trashed
  came back alive with the restore). A to-do's link made at the moment
  its list is archived can still outlive the archiving (`archive()`
  doesn't lock the to-dos); the public page refuses it.
- **Archiving a list** ends its to-dos' links the same way, and none
  can be made there (`Item.is_shareable`, the page checks it too;
  decided 2026-11-28 by the user, verification round 2): `archive()`
  calls `end_links()`, unarchiving doesn't bring them back.
- **Moving the item (or its container) to another project** ends it the
  same way (decided 2026-11-28, verification round 1): `move_to_project()`
  and `move_todos_to()` call `end_links()`. Moves within the project
  keep it.
- `fairy_tasks` deletes expired links daily (`delete_expired()`).
- Ending a link by trashing, moving, archiving or expiring records no event of
  its own.
- **Deactivating** the person who created a link keeps it, unlike their
  calendar link: the link is the item's, it expires within 30 days and
  shows on the page of all public links with their name (decided
  2026-11-22). **Made a client** (the Django admin, an external
  organization converted into a client one) the same: their links stay
  (decided 2026-12-02 by the user, verification round 12; nothing in
  `made_client()` ends them).

## Model and rules

- `PublicLink(item, token, created_by, created_at, expires_at)`; one per
  item (unique). The token is secret, `secrets.token_urlsafe(32)`,
  stored as is (it's shown again in the modal, like the calendar
  feed's), not in the audit log.
- **Operations** `create_public_link(item, days, actor)` and
  `stop_public_link(item, actor)` in `biwak/public_links/operations.py`,
  recording an event (`shared_publicly` with `days` and `expires_at`,
  `stopped_sharing`) so the feed says who shared what until when
  ("shared … publicly until …", "stopped sharing … publicly"). They
  notify nobody: no mails, no lantern (decided 2026-11-22;
  `notify.SILENT`). **Staff only** (decided 2026-11-22): clients don't
  see them, also on items visible to them (`activity.operations.STAFF_ONLY`:
  recorded as internal, so the feeds, the API and live updates leave
  them out for clients, and the feed's action filter doesn't offer
  them). The item's History (the audit log) doesn't show sharing, the
  feed does (decided 2026-11-22).
- **Refusals:** clients get 403 for what they see and 404 for internal
  items (the pages and the API); containers 404 on the page, 400 in the
  API. Admins stop links in projects they can't open from the page of
  all public links (they see them there), not through the item (decided
  2026-11-22).
- **Visibility:** the public page shows exactly one item and what's
  inside its text; nothing pointing elsewhere is reachable through the
  token. Tests through every entry point (`AGENTS.md`).
- **API and CLI:** create, show and stop a public link (staff):
  `GET`, `POST` (`{"days": 7}`) and `DELETE` `items/{id}/public-link/`
  (404 without a live link); `biwak public-links create ITEM
  --days 7`, `biwak public-links delete ITEM`.
