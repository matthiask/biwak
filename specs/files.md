# Messages, docs and files

**Status:** built (2026-11-22).

`biwak/files/`: attachments (`attachments.py`), the board (`board.py`),
folders and files (`library.py`, previews in `previews.py`), docs (`docs.py`, titles in
`titles.py`), the operations in `operations.py` (creating in
`biwak/items/operations.py`), `queries.py`, `api.py`. The live editor:
`collaboration.md`. Whom to notify: `notifications.md`. Reactions:
`reactions.md`.

Decided 2026-11-20 ("consistent with the rest"): older doc and file
versions are for staff only (like the item history); moving to the top
level makes the item internal (like new top-level items).

## Storage

Django's storage API (`django-storages`), chosen by `STORAGE_URL`
(speckenv's `django_storage_url`, which configures django-storages since
speckenv 7; `biwak/storage_url.py` adds Biwak's defaults; decided
2026-11-20):

- `file:./media/` (the default): `BASE_DIR / "media"`, gitignored,
  served at `MEDIA_URL` (`/media/`) only with `DEBUG`
  (`files.views.media`, with the downloads' headers), as a bucket's
  presigned URLs are when deployed.
- `s3://KEY:SECRET@host/bucket/[prefix/]`: an S3-compatible bucket,
  private, presigned URLs always, files never overwritten. The first
  deployment uses this. Options in the query string are django-storages'
  (django-s3-storage's are translated by speckenv; one without a
  counterpart is an error at startup). No ACLs are set on objects (some
  providers refuse them): the bucket itself must be private. Uploads send
  checksums only where an operation requires one (speckenv 7, decided
  2026-11-22): botocore 1.36 and later add a CRC32 checksum to every
  upload, sent chunked, and S3-compatible stores like Nine's answer
  InvalidArgument.
- Paths: `files/<project id>/<random 16 characters>/<file name>`, so
  names never collide and URLs can't be guessed.
- **Files are deleted** with their rows (`post_delete`, after the commit):
  purging the trash, unlinked attachments and deleting a project remove
  the files. An attachment's file only with its last row: the next to-do
  of a repeating one shares the files its notes show (decided
  2026-11-28, verification round 1): rows of its own (new keys, the notes
  rewritten to them, the same uploader) with the same stored file, so
  deleting the old to-do for good leaves it. So does the Basecamp import
  for a file in texts of several items (`import-basecamp.md`). Moves never rename stored
  files (a path keeps its first project's ID); copies (`copy_list()`,
  templates) store copies of the files.
- **Limit:** 100 MB per file (`MAX_SIZE`, decided 2026-11-20; the
  ingress needs the same limit).

## Attachments in texts

Files in to-dos' notes, comments, messages, docs and check-in answers;
they belong to their item and aren't shown in folders.
`Attachment(project, item null, key unique, file, name, size,
content_type, uploaded_by, created_at)`, not an item: its visibility is
its item's.

- **Uploading:** dropping, pasting or "Attach" in a text field
  (`frontend/attachments.js`) posts to `POST /projects/<pk>/attachments/`
  and inserts `![name](attachment:KEY)` (images) or `[name](attachment:KEY)`.
- **Linking:** the operation saving a text links the attachments its
  Markdown references (`attachments.link()`): only those without an item
  yet, in the item's project, uploaded by the person saving. Also those
  in a project the item (or what it's in) moved from, which come along:
  a form left open across a move uploads into the old project (decided
  2026-11-28, the moved items' events say where from). **The live
  editor's uploads are linked at once** (decided 2026-11-29 by the user,
  verification round 5: the other open editors couldn't load an image
  until the save linked it): its `data-attachments` carries `?item=`
  (`attachments_attrs project item`), the upload view links them to the
  doc if the person may write in it (`live.access()`, 404 else), in
  the doc's project whatever the URL's (found 2026-11-29, verification
  round 6: an editor left open across a move to another project got a
  404); trashed or out of the person's reach while the file was stored,
  it's refused under the lock as the doc's other writes (`Gone`, 410,
  the file deleted again; found 2026-12-18, verification round 36: linked
  to the trashed doc);
  `Attachment.objects.visible_to()` lets a draft's creator see its
  attachments. Once linked
  an attachment stays with its item. Unlinked ones are visible only to
  their uploader; `fairy_tasks` deletes them after a day, also while
  the form or offline editor they were uploaded from is still open
  (accepted 2026-11-28); one a save links at that moment stays (their
  rows locked, skipping those being linked; found 2026-11-29 after
  verification round 10: deleted by its id, linked or not). Lists' and
  projects' descriptions offer no files on the pages; lists' descriptions
  link what's in them anyway (the import brings Basecamp's, found
  2026-11-28).
- **Rendering:** `attachment:KEY` becomes the download URL only for the
  rendered item's own attachments; a reference to another item's (or a
  missing) attachment renders as a plain "attachment", without link or
  name, on pages, in mails and in `*_html`: the name may be internal
  (decided 2026-11-20 after the visibility review). **Not in code**
  (decided 2026-12-04 by the user, verification round 16: one in a code
  span was shared and rewritten while the page showed it as code):
  `attachment:KEY` in code spans and code blocks shows as written and
  isn't a reference, neither shared, rewritten, linked, nor counted as
  used (marked unused, a public link's check, mails' plain text, copies
  of lists and repeating to-dos); `files/references.py` finds the code as
  the pages' Markdown does, and everything reading references goes
  through it (`REFERENCE` alone matches code too); its `sub()` leaves a
  match starting or ending in code as written, so mails' plain text
  doesn't replace `[name](attachment:KEY)` whose key is in code (found
  2026-12-05, verification round 18's risks). Mails' plain text finds
  the references before it shows mentions as the current names, which
  may have backticks (2026-12-07, verification round 19's risks);
  mention labels have none (`specs/notifications.md`). It parses with the
  pages' own parser (`markdown_parser()`, linkify included) and takes
  the code spans where its backticks rule made them (decided 2026-12-04
  by the user, verification round 17: a scanner of its own took
  backticks in a link's title or destination, an autolink or a
  linkified URL for code, so a file still shown counted as unused and
  was deleted); where a span can't be placed in the text it counts as
  no code, which keeps files. Names in
  `Attachment.markdown` escape backticks, so two of them make no code
  span between them; forwarded files' (`ForwardedFile.markdown`) and the
  "too large" lines of forwarded mails and replies the same way, one
  function (`files.models.markdown_name()`; found 2026-12-05,
  verification round 18: forwarded files' names didn't, the first of two
  shown as code). **Pasted into a
  text, they get the text's item's own row on save** (decided
  2026-11-29 by the user, verification round 5): a row pointing at the
  same stored file with a new key, the stored text changed to it
  (`attachments.share_seen()`), so pages, mails and public links render
  them. **The rule** (decided 2026-12-04 by the user, verification
  round 15's risks: checking every reference in the whole text against
  whoever saved it shared a client's reference to an internal file as
  soon as staff saved the text for any reason): only references new in
  a save (not in the text before it) are shared, and only when the
  person who typed them can see the file: whoever pastes it shares it,
  also from an internal item into a text clients see (confirmed by the
  user 2026-11-29). **The row names who shared it** as its uploader
  (the last of several who typed it in a doc), not who uploaded the file
  (decided 2026-12-07 by the user, verification round 19: everybody
  seeing the item learned the original uploader, a client the name,
  organization and away note of another client organization's
  person). Rows from before keep the original uploader: who shared them
  isn't known, and the API names nobody the reader may not know (below).
  One mechanism: `attachments.link()` does it for
  every text it links (to-dos' notes, also those added from text since
  2026-12-07, messages, comments, answers,
  lists' and files' descriptions, docs made through the API and the
  CLI, through the pages, the API and mail replies), given the text
  before the save (`before`, empty for a new one); docs typed live, and
  changed through the API (an edit of the live text), per author:
  `live.merge()` credits each new reference to the author whose typing
  completed it, as it credits mentions, and the open editors get the
  new keys (`live.rewrite()` in `_store()`). Within one save a key taken
  out and typed again is credited to whoever typed it again, and one
  typed by several (a copy next to it) is shared only when all of them
  can see the file, as which copy stays isn't known; a mention typed
  again likewise to whoever typed it last (found 2026-12-04,
  verification round 16: the first to type it was credited, also when
  the one that stayed was typed by somebody who can't see the file). A reference nobody who
  could see it typed stays a plain "attachment" for good, whoever saves
  the text later; pasting the same reference again doesn't share it
  either (it isn't new), only taking it out and pasting it in a later
  save. A reference leaving code by an edit that doesn't type it
  (closing a fence, deleting a backtick) is credited to nobody, so it
  isn't shared (decided 2026-12-04 by the user, verification round 17:
  staff closing a client's fence shared the client's reference to an
  internal file): what was in the text before, in code or not
  (`references.all_keys()`), isn't new in a save, and `live.merge()`
  counts the copies in code too, sharing only those outside it.
  Restoring a version shares nothing: what it brings back was
  typed by whoever typed it then (decided 2026-12-04 by the user). A
  forwarded mail filed shares nothing its sender referenced: nobody
  typed it here (found 2026-12-04, verification round 16,
  `specs/forwarding.md`). Files the system puts below a text (a
  forwarded mail's, a reply's by mail) are linked by their rows
  (`attachments.attach()`), whatever the text around them does, a fence
  the text leaves open closed above them (`references.closed()`; decided
  2026-12-04 by the user, verification round 17: in code they were
  never linked and deleted the next day). Those linked in code
  (`Attachment.linked_in_code`) go once their key is in no text of the
  item at all, in code or not, and stay while it's still in code
  (decided 2026-12-05 by the user, verification round 18: never marked
  unused, they stayed for good; `attachments.used()`, which
  `mark_unused()`, `note_unused()` and `delete_unused()` ask, so every
  text's save, docs' versions and the nightly job alike). Copies (of
  lists, templates, repeating to-dos, messages, docs) don't carry them:
  code is no reference there either, so the copy shows the reference as
  written and has no row for it (decided 2026-12-07 by the user,
  verification round 19). The import makes its own rows (`specs/import-basecamp.md`) and
  shares nothing.
  Images inline, scaled to the text's width.
- **Edited out:** a file edited out of a text goes, unless another text
  of its item still uses it (decided 2026-12-02 by the user, after
  verification round 13: it stayed linked, and a public link served it):
  the item's own text (to-dos' notes, messages, files' and lists'
  descriptions, answers, through the pages, the API and the import), a
  comment edited or deleted (`specs/core.md`). Its texts are the own
  one, its comments and a doc's versions and the typing not saved yet
  (`items.operations.texts_of()`). **Not at once, a day later**
  (decided 2026-12-03 by the user, verification round 14: deleted at
  once, a form open meanwhile saved a dead reference, saving again
  after "changed meanwhile" or a comment quoting the file): the
  operation changing the text calls `mark_unused()` once it stored it,
  which sets `Attachment.unused_since` on those no text uses now
  (`attachments.note_unused()`, an earlier time kept); a text saved
  meanwhile that references one clears it (`attachments.link()`, every
  text's save). `fairy_tasks` deletes those unused for a day
  (`items.operations.delete_unused()`, `UNUSED_DAYS`), the file with its
  last row after the commit: item by item under its project's lock
  (skipped while somebody holds it, the next night then), the texts read
  again (a doc's with its row locked, after saving the typing left
  over), so one a text uses again stays, its mark cleared. Copying one
  into another item's text meanwhile (`share_seen()`) locks its row
  (`FOR KEY SHARE`): the deleting skips it, or it's gone before the copy
  reads it; the copy's own row keeps the file. Meanwhile the item's
  people still download it; a public link serves only what the item's
  own text references, so not an unused one (`specs/public-links.md`).
  **Docs** typed live keep their files while any version, the typing
  or a comment uses them: marked unused when a save starts a new
  version (`files.operations._mark_unused()`), and only those older
  than a version's window (10 minutes); deleted a day later like the
  others. Not at every save: the window's version is replaced while it
  lasts, and undo or moving an image (cut, a pause, paste) brings it
  back; a younger one may be an upload whose typing isn't stored yet.
  What a version holds stays as long as the version, so restoring it
  shows it. A doc nobody edits again starts no version, so `fairy_tasks`
  marks them too once its newest version's window is over
  (`files.operations.mark_unused_docs()`, before `delete_unused()`;
  decided 2026-12-03 by the user, the risks after verification round
  14: a file added and taken out within the last window stayed for
  good). Read once after each change: versions whose window is over are
  checked (`DocVersion.files_checked`), not every doc every night;
  under the project's lock without waiting and with the doc's row
  locked, like the deleting; not while a file younger than the window
  is there (the next night then). A file joining a doc (an upload in
  the live editor, a comment's, one pasted from another item, the
  import) marks its newest version unchecked again
  (`attachments.added()`): one never typed into it, or typed and undone,
  leaves the content as it was and starts no version (found 2026-12-04,
  verification round 15: a doc whose versions were all checked kept it
  for good). A day is enough for docs too
  (decided 2026-12-03 by the user): an editor offline or left open
  longer, whose typing still shows a file taken out meanwhile, may
  bring back a reference to a deleted file, shown as "attachment".
  **Before 2026-12-03** files edited out weren't marked: a data
  migration (`files/migrations/0008_unused_marked.py`) marks every
  attachment no text of its item uses (decided 2026-12-03 by the user,
  the risks after verification round 14), its own logic kept in the
  migration, since app code changes later. Docs aren't its: their
  typing not saved yet only the app reads; their versions from before
  are unchecked, so the nightly job reads each doc once.
- **Trash:** attachments of trashed items can't be downloaded until the
  item is restored (they follow `visible_to()`).

## Downloads

- **Pages use the files' storage URLs** (decided 2026-11-22: streaming
  everything through the app would be slow with the bucket;
  `biwak/files/file_urls.py`): a page which checked access to the item
  links and embeds its files directly: downloads, images in texts,
  previews, tiles, file versions, forwarded mails' files, the public
  page. With the bucket a presigned URL valid an hour
  (`PRESIGNED_SECONDS`) with the content type and disposition below,
  kept in Django's cache (`CACHE_URL`'s Redis, in memory without) per
  file and disposition for 50 minutes, so a file's URL stays the same
  and browsers cache it; on disk `MEDIA_URL`. Previews once made (the
  preview view makes them on the first request and hands out the URL);
  until then, or once the cache forgot, the preview view. **Accepted
  risk:** losing access (deactivated, removed, hidden from clients, a
  public link stopped) leaves a URL already handed out usable for up to
  an hour. Profile images stay with `person_image`: cached for a year
  under a versioned URL, which beats an hourly one.
- **The checking downloads stay where an address must stay valid**:
  mails, the API (`*_html`, download fields), the editor's previews of
  new attachments, links people copy to share. A copied attachment link
  ends with its file: a day after it's edited out of every text of its
  item (above; decided 2026-12-04 by the user, verification round 15:
  editing a file out ends links to it copied elsewhere too).
  `GET /attachments/<key>/<name>` and `GET /files/<pk>/download/` check
  visibility first (`Item.objects.visible_to()`; an unlinked attachment
  only for its uploader), then redirect to the same presigned URL
  (bucket) or stream the file (disk).
- The content type comes from the file name, never from the browser.
  Inline: PNG, JPEG, GIF, WebP, AVIF and PDF; everything else is a
  download, SVG and HTML always (they can carry scripts).
  `X-Content-Type-Options: nosniff` always.
- `GET /api/v1/attachments/{key}/download/` serves API tokens (the web
  download needs a session).

## The message board

One per project, `/projects/<pk>/messages/`: pinned ones on top (the
latest pinned first), then in the board's order, 50 per page by cursor (the
feed's page size), with category, author, date, comment count and the
first two lines (`|excerpt`, `glance.md`). The project page shows the
pinned messages and then the latest, five in all unless more are pinned,
with an "All messages" link (`queries.front_messages()`).

- **The order** (decided 2026-11-22, like Basecamp's): "Latest update"
  (the default: the later of posting and the latest comment; editing
  doesn't count, nor do deleted comments, decided 2026-12-02,
  verification round 12) or "Newest posts". A setting of the project's message
  board, for everybody, changed by staff with a small choice on the
  board (like a list's view, `todos.md`), `?order=` to look the other
  way for a moment; pinned messages stay on top either way. The project
  page's messages follow the board's order. API: `order` on the board
  and as a parameter of its list; CLI `biwak messages --order`.
  `Message.last_activity_at` and `last_commenter`, set by
  `create_message()` and `add_comment()` (`refresh_message_activity()`,
  also the importer's after setting the original times), left out of the
  audit log; `Project.messages_order` (`MessagesOrder`) set by
  `set_messages_order()`. On the board staff get the two orders as
  buttons saving the setting for everybody at once, clients the same two
  as `?order=` links (looking only); staff look the other way only
  through `?order=` or the palette, which offers the other order as a
  link for everybody ("Newest posts first", "Latest update first");
  changing the order records no event and notifies nobody (like the
  files' order); the API's board is `GET`/`PATCH
  projects/{id}/message-board/` with `{"order"}`, messages carry
  `last_activity_at` (confirmed 2026-11-22). The board's "Older
  messages" link and the API list's `next` and `previous` always carry
  the order the page was read in (`?order=`, `paginated(params=)`), so
  staff changing the order between two pages repeats or skips nothing
  (decided 2026-12-09 by the user, verification round 22); the CLI
  follows `next` with all its parameters (CLI 0.101.4).
- **Who commented last** (decided 2026-11-22): in "Latest update" order
  a row (board and project page) whose latest comment is newer than its
  posting says "Bob commented 2 hours ago" with Bob's avatar, in place of
  the author and the posting's time (decided 2026-12-13 by the user, UI
  review: it added "Last comment 2 hours ago · Bob" to them, crowding the
  row; `glance.md`; the moment's one unit, the short name as plain text:
  the row is one link). In German
  the order is "Letzte Aktivität", so nobody thinks edits count.
- A message: title, Markdown, optional category, comments, attachments,
  the visibility switch. Categories (`MessageCategory(name, emoji,
  position)`) are one list for the installation, edited by admins in the
  Django admin (decided 2026-11-20).
- **Pinning** (decided 2026-11-20): for everybody, by staff only (the
  operations refuse clients too), any number. `pin_message()` and
  `unpin_message()` set `Message.pinned_at` and record `pinned` and
  `unpinned`, shown in the feed and history, notifying nobody. Trashing
  keeps `pinned_at`.

## Folders

`/projects/<pk>/files/` (the project's "Docs and files") and
`/folders/<pk>/`, with breadcrumbs. The project page lists the five
latest changed docs and files at any depth (`queries.front_files()`) and
the counts of the top level's folders, docs and files, when there are
any (decided 2026-12-13 by the user, UI review; an empty project shows
one empty state, `core.md`).

- **Tiles** (decided 2026-11-21: a grid, not a list in a card,
  `files/_tiles.html`, `.wb-tiles`): an icon by kind or file type, an
  image's preview, the title, the size (files), the checklist signal
  (docs) or what a folder holds directly (decided 2026-11-22: "2
  folders · 1 doc · 3 files", zeros left out, "Empty"; counted for the
  viewer, `queries.folder_counts()`), the client badge; two to five columns by width, compact cards
  in one column on a phone. Empty: "Nothing here yet." **Only images
  get a big tile** with their preview; folders, "..", docs and other
  files are compact, a small icon (a folder's in its color's tint)
  beside the name, as short as their contents (`is-compact`; decided
  2026-12-13 by the user, UI review: big grey placeholders with a
  generic icon in a white card).
- **A "…" menu on every tile** (decided 2026-11-21: "Folders should
  have a '...' menu for renaming and editing etc.", docs and files too
  for consistency; `files/_tile_menu.html`): a small button in the
  tile's top-right corner, shown on hover and focus, always on touch
  screens, beside the tile's link (not in it), so clicking it doesn't
  open, select or drag the tile, and Tab reaches it after the tile. It
  offers what the item's own "More" menu does, with the same checks
  (the shared `items/_more_entries.html`): Subscribers…, for folders
  Edit… and Order…, for staff on top-level items the visibility switch
  ("Show to clients…", a modal, or "Hide from clients", the same as the
  item's page), Move to… and "Move to trash" for who may
  change it; a client without changes gets Subscribers… only. Its
  modals and the switch come back to the grid (`?next=`,
  `forms.next_url()`, in `folder_edit`, `folder_order`, `switch`,
  `item_move`, `item_subscribers`, `item_trash`). ".." has none.
- **".."** (decided 2026-11-21): inside a folder the first tile leads to
  the parent (the top level from a first-level folder), also a drop
  target.
- **Modals:** "New folder" in the header (title, color, visible to
  clients for staff), "Edit folder…" in a folder's "More" menu (title and color;
  `library.folder_new`, `folder_edit`, `operations.update_folder()`;
  renaming records `edited`, a color alone no event). A folder's title
  stores its mentions and tells those it newly mentions on create and
  rename, as other items' titles; a template's copy stores them
  silently (decided 2026-12-13 by the user, verification round 28:
  search found them by the stored labels only; those made before got
  their rows silently, `activity/migrations/0038_title_mentions_stored.py`).
- **Colors** (decided 2026-11-21, as for projects,
  `project-colors.md`): `Folder.color`, a name of the palette or empty,
  chosen with `ColorSwatches` in both modals by whoever may rename. The
  tile's icon area takes the color's tint (`--wb-palette-*-tint-bg`) and
  the folder icon its ink; the folder page's header icon the text color
  (`data-folder-color`, `main.css`). **No color is neutral grey**
  (decided 2026-11-21): the tile, ".." and the header icon take
  `--wb-neutral-bg` and `--wb-neutral-ink`, not the accent, so "no color"
  reads as no color next to colored folders. Not in
  breadcrumbs, mails or the feed. **No suggestion** (decided 2026-11-21):
  new folders start without a color, unlike projects, which are told
  apart by default; the conservative choice, folders are many and a
  color is a choice. API: `color` on `POST projects/{id}/folders/` and
  `PATCH folders/{id}/`; `color` and `color_name` on the folder, `color`
  on folder entries. CLI: `biwak folders create --color`, `biwak folders
  update FOLDER --color NAME|none`.
- **Ordering per folder** (decided 2026-11-21: stored on the folder):
  alphabetical (the default), reverse alphabetical, newest or oldest
  first, by creation (the last change would reorder while people work).
  Folders always come first, in the same order. Staff set it with
  "Order…" (a modal) in the folder's "More" menu, the top level's in the
  header's menu (`Folder.ordering`, `Project.files_ordering`,
  `FilesOrdering`, `operations.set_ordering()`). Everybody sees that
  order. No event (decided 2026-11-21: just a setting); the audit log
  records the column like any other. No manual order.

### Moving and selecting (decided 2026-11-21)

- **Drag and drop** (`frontend/files.js`): a tile onto a folder tile,
  ".." or a breadcrumb moves it, the same operation as "Move to…"
  (`move_item()`, visibility recomputed; a folder never into itself or
  below). Only tiles the person may move (`can_change()`) are draggable
  and selectable; a refused or failed drop reloads the page. A drop
  that would show clients something internal opens the selection's
  "Move to…" asking first instead (decided 2026-11-28, `access.md`).
- **Into a folder trashed meanwhile** nothing goes (verification round
  6, 2026-11-29: moved in, a doc was active inside the trashed folder
  and purged with it): moving and creating folders, docs (drafts too)
  and files read the folder again under its lock (`ops.locked_folder()`,
  after its root's) and refuse with "This isn’t here anymore: it was
  trashed, or you can’t see it anymore." (the form's error, a 400 in the
  API, a 404 for "New doc" as before; the import is exempt). The
  folder's project is taken from there too, and a move into a folder
  moved to another project meanwhile is refused the same way, as is
  creating in one moved to a project the creator can't open (decided
  2026-11-29 by the user, verification round 7; where they can, it's
  created there). The check
  that a folder doesn't go into itself or below runs under the same
  locks: two folders moved into each other at once, the second is
  refused with "A folder can't be moved into itself." (decided
  2026-11-29, after verification round 6: the tree refused it, with its
  own message). The moved item is read again under the same locks with
  its status: trashed meanwhile (with its folder), it's refused like a
  trashed folder (verification round 7, 2026-11-29: moved out into an
  active folder, it stayed trashed and didn't come back with its
  folder). A move that would show clients something the request didn't
  ask about (the folder shown, or the item hidden, meanwhile) is
  refused: "It was shown to clients or hidden from them meanwhile:
  nothing was moved." (`access.md`, "Decided under the locks").
- **Selecting several** (decided 2026-11-21: no checkboxes, it looks
  nicer, at the price of being less discoverable): Ctrl-click (Cmd on a
  Mac) adds or removes a tile, Shift-click a range, a plain click opens.
  x and Shift+arrows on the focused tile do the same
  (`palette/_shortcuts.html`; decided 2026-11-22: x, not Ctrl+Space,
  which switches input sources on Macs with several layouts; it works
  only on a focused tile, so it stays on with shortcuts off). A bar offers "Move to…", "Move to trash"
  and "Deselect" (Escape too); dragging a selected tile drags them all
  (`library.files_move`, `files_trash` taking `items`;
  `operations.move_items()`, `trash_items()`). A folder trashed with
  something in it goes as one `trashed`, restored together. What's
  inside a selected folder and selected too (the API can) is dropped
  from the selection: it goes with its folder, moved or trashed
  (decided 2026-11-28 by the user, verification round 3: trashed on its
  own first, it stayed in the trash when the folder was restored).
  All or none: a refused move of a selection (a folder into itself,
  e.g. into a folder somebody else moved into a selected one meanwhile)
  moves nothing (`move_items()` in one transaction; verification round
  4, 2026-11-29).
- Without JavaScript: "Move to…" per item.
- **The API and the CLI** (decided 2026-11-28 by the user, verification
  round 2): `POST projects/{id}/files/move/` with `ids`, `parent_id`
  (null: the top) and `show_to_clients` (asked like the page),
  `POST projects/{id}/files/trash/` with `ids`, the same checks as the
  selection (404 for what isn't seen or in the project, 403 for what the
  person may not change, all or nothing); `biwak files move|trash
  ITEM... --project P [--folder F] [--show-to-clients]`.

### Uploading files (decided 2026-11-21)

- **"Upload files"** (`library.file_new`) opens a modal with a multiple
  file input; dropping files from the computer anywhere into a folder's
  window opens it for that folder, onto a folder tile, ".." or a
  breadcrumb for that one (`frontend/upload.js`, the drop zone in
  `frontend/files.js`). It lists the files, each with an editable title
  (the extension kept), its size, removable; below, once for all:
  visible to clients (staff, at the top level only) and "Subscribers"
  (as for one file, `notifications.md`). No description (set on the
  file's page).
- **Uploading:** one after another (`library.file_upload`, one file as
  JSON), a progress row each; an error stays on its row, the others go
  on. Then the page reloads (dropped onto a folder tile: you stay).
  Without JavaScript it's a page (`files/upload_form.html`): the files go
  up at once, a too big one is a message.
- **Stored before the project's lock** (decided 2026-11-29 by the user):
  a new file, a new version of one, the files of a forwarded mail filed,
  the editor's attachments and a reply by mail's attachments are stored
  first, outside the project's lock (`access.md`, "One lock per
  project"), which is taken only to
  create the item, the version or the attachment's row: storing a large
  file doesn't hold up everybody else's changes in the project. A file
  stored for an upload that's refused then (a folder trashed meanwhile,
  a file moved out of sight) is deleted again
  (`attachments.cleans_up_files`). Several files on the upload page
  (without JavaScript) are all stored before the first one's item takes
  the lock, which the request holds until its end (verification round
  11, 2026-11-29: the second and later were stored holding it).
- **One notification for the batch** (decided 2026-11-21): "Ada uploaded
  5 files to Minutes", one lantern entry and one mail listing the files,
  not one per file. The batch is a random ID made with the form, stored
  as `batch` in the files' `created` events (`create_upload(batch=)`);
  the lantern and the mails merge it (`lantern.md`, `notifications.md`).
  One person's batches into the same folder (or the top level), each
  within 10 minutes of the one before, merge into one entry and one
  mail too (decided 2026-11-21, like the feed); the files of one batch
  stay together however long one takes and whatever came in between
  (another tab's batch; a batch belongs to the chain it started in,
  `lantern.chain()`, one rule for the lantern and the mails, decided
  2026-11-22).
- **A batch's mail waits until it's complete** (decided 2026-11-21,
  the simplest robust way): the modal sends `more` with every file but
  the last it will send (`UploadOneForm`, `create_upload(more=)`,
  stored in the event); `send_mails` holds a group whose newest file
  says `more` until the rest arrived, else for `BATCH_WAIT` (an hour:
  the last file failed or the tab was closed). Without the flag (the
  page without JavaScript sends all files at once) the 10 minutes
  after the newest apply as everywhere. No "done" request: the flag
  rides on the uploads.

## Docs

`/docs/<pk>/`, edited live by anyone who can see them (clients only
docs they created, `can_change()`; `collaboration.md`). The page shows
the content in a card (`card`, `card-body`, like the to-do's page, its
`#live-text` inside), reactions and comments below.

- **The title is the text's first line** (decided 2026-11-21: like a
  blog entry's H1; `titles.doc_title()`): a heading without its `#`s,
  else the line as plain text; cut at a word boundary below the field's
  length with "…"; empty when there's none, shown as "Untitled" in the
  reader's language (`Item.shown_title`, `mentions.title()`, the
  `item_title` and `title_text` filters; the API returns it empty;
  decided 2026-11-22). Stored as `Item.title`, set in
  `operations._save()`, which every change of the text goes through (the
  live editor, the API, ticks, restoring a version, the importer), so
  lists, the feed, search and mails use it. A changed title is an edit
  like any other. The page header shows the title as its `<h1>`, like
  other items' pages, and the text's first line, when it's a heading, is
  not shown again below it (decided 2026-11-22: screen readers need a
  heading, phones a title; left out when rendering,
  `checklist_markdown … without_title=True`, not hidden with CSS, which
  missed texts whose task list can be ticked).
  **Mentions in the title:** a real mention keeps its syntax in the
  stored title, so each reader sees their own label, as in other
  titles (read with `markdown=False`, `notifications.md`); the syntax
  that isn't a mention (escaped, also the editor's `\[@Bob\](person:12)`
  for typed syntax, or in code) is escaped there (`\[@Bob](person:12)`),
  as "Add from text" does (`from_text._plain()`, `_literal()`); images
  are left out, links are their text, a long title is cut before a
  mention (decided 2026-12-10 by the user, verification round 24:
  `doc_title()` rendered the line with the saver's names and stripped
  the tags, so an escaped mention or one in code became a mention and
  told, and a real one was stored as the saver read the name, "@quin"
  for clients, a renamed person's old name). Titles stored before were
  made again in a migration (`items/0038_doc_titles_with_mentions`:
  docs with the syntax in their text, the newest version with them).
  A first line that isn't a heading still shows below the title. The
  live editor's heading is there for screen readers only (the editor shows the first line, which changes as
  people type). Messages keep their subject field. `create_doc()` (the API,
  the importer) puts `# <title>` and an empty line in front
  (`with_heading()`); the importer's second run doesn't add it twice.
- **Versions:** `DocVersion(doc, title, content, created_by,
  created_at)`; the newest always equals the doc. **One version per 10
  minutes, whoever types** (decided 2026-11-28 by the user, verification
  round 2; before, somebody else's save started a new one): any save
  within 10 minutes of the newest version's start updates it, else a new
  one starts; who started it stays its `created_by`, everybody else
  whose typing it holds is one of its `coauthors`. "Save as a version"
  always starts one (decided 2026-11-20), and that version is kept
  (`DocVersion.kept`): the next save starts another one
  (verification round 2, 2026-11-28: it replaced the one asked for).
  With nothing typed since the newest version (the same text and title:
  "Save as a version", the API's `new_version` alone, restoring the
  newest text) it marks the newest one kept instead: no identical copy,
  the doc not changed (`updated_at` stays), no event, and nobody's
  whole-text save a conflict (decided 2026-11-28 by the user,
  verification round 3: the copy was the saver's, so others' saves
  based on the version before were refused). On a draft with nothing
  typed it saves nothing and says "Nothing to save yet." (decided
  2026-11-29 by the user, verification round 4: it said "Saved as a
  version.").
  `biwak docs update DOC --new-version` quitting the editor without
  changes sends `new_version` alone, so it keeps the newest one too
  ("Kept the newest version of #12."; decided 2026-11-29 by the user,
  verification round 5: it said "No changes." and kept none). It
  sends no `base_version` then, and the API checks one only with
  `content`, for a whole-text save (found 2026-11-29, verification round
  6: refused with a 409 when somebody typed meanwhile, older CLIs too).
  Its `edited` events go only to who changed something (decided
  2026-11-28 by the user, verification round 2: the saver got one, and
  was a co-author, for others' typing merged): with others' typing
  pending they're its authors and get the events, with nothing pending
  the version is the saver's and records no event. Unchanged saves do
  nothing. Restoring saves the old title and content as a new version,
  exactly; typing not saved yet is saved first, into the version before
  (decided 2026-11-29 by the user, `collaboration.md`); the current
  version not at all, a 400 in the API (decided 2026-11-29 by the user,
  verification round 6). The mentions it brings back are told as the
  restorer's, as if they had mentioned them: mentioning them again tells
  them again (decided 2026-12-21 by the user, verification round 38).
  The versions' titles are read with the doc as item, as the heading
  beside them: mentions with the current names (decided 2026-12-11 by
  the user, verification round 25: stored labels, `notifications.md`).
  A version that doesn't exist (anymore: the newest is made again with
  a new ID within its window) leads to the doc's versions, its page and
  its restore button alike; the API answers 404 (decided 2026-11-28).
  A whole-text save is refused when somebody else typed since the text
  was read (`base_version`, 409 in the API), also within the same
  version and merged into the saver's own typing, and not when only the
  saver changed anything since (found 2026-11-28, verification round 2:
  a co-author who did nothing since was named): `DocVersion.saves`
  notes for everybody who typed in a version the version their last save
  made (`_typed_since()`); versions from before it count their creator
  and co-authors. A `base_version` that is another doc's version or
  newer than the doc's newest is a 400 ("base_version isn't a version of
  this doc."; found 2026-11-29, verification round 6: it skipped the
  check); an older ID that exists nowhere counts, since the newest
  version is made again with a new ID within its window (`_is_base()`).
- **New docs are drafts** (decided 2026-11-21): "New doc" is a link
  making a draft and opening the editor with the cursor in its empty
  heading (`# `), which says "Title" in grey: a placeholder, not text,
  shown in the empty first line of any doc (decided 2026-11-23,
  `frontend/editor/live.js`; real text would make the draft a doc at
  once) (`items.operations.create_draft()`: no title yet, no event, no
  version, its creator subscribed). A draft (`Item.is_draft`) is
  nobody's business until written: `visible_to()` leaves it out, and
  `drafts=True` lets its creator's own in for the editor's pages and its
  websocket only. Nobody but its creator is notified about a draft or
  pinged (`notify.who_can_see()` knows drafts like `visible_to()`,
  `test_notify.WhoCanSeeTest` compares them; decided 2026-11-29 by the
  user, verification round 5). The first text beyond `#`s and blanks (`is_blank()`)
  makes it a doc in `_save()`: `created_at` then, a quiet `created`
  event (the folder's subscribers aren't told, people mentioned in it
  are), and the browser replaces the address (`data-collab-draft`).
  Its history starts there (decided 2026-11-29 by the user,
  verification round 5: the draft's empty title and `# ` showed):
  "Created" with the title it got, the draft's audit rows before and
  its first text left out (`history._published()`).
  Empty drafts are deleted after a day (`delete_drafts` in
  `fairy_tasks`), each checked again with its rows locked (decided
  2026-11-21; the `Doc` row before the item's, as a save locks them,
  verification round 6, 2026-11-29): one published meanwhile stays, so does one with typing
  not merged yet (`LiveUpdate` rows; the next run tries again), and an
  open editor of a deleted draft is told (`live.check_access()`). Nothing reuses drafts (two tabs could share one);
  "Done" on an empty draft goes back to its folder. A draft in a folder
  visible to clients is visible to them once written, as the folder
  says.
- **Telling people once** (decided 2026-11-21): the creator's first
  "Done" saves and asks "Tell people about it?" (`Doc.tell_pending`,
  `docs.doc_tell`): "Subscribers" (who is told by default as pills
  with a lock, adding others) with a
  note (additive, `notifications.md`, decided 2026-11-21); "Tell them
  too" records `shared` to both, "No one else" to those told by default
  only (the buttons say that the others are told anyway, decided
  2026-11-21)
  (nothing when there's nobody), and either way it's never asked again
  (`operations.tell()`, the doc's row locked and checked). Whoever
  still sees the doc is told, decided under its root's lock after the
  doc's row; those who can't see it anymore (its folder hidden
  meanwhile) are skipped like for a new post (`notify_people()`), the
  page saying "Not told, they can’t see it anymore: …" (decided
  2026-11-29 by the user, verification round 8: `share()` refused them,
  a 500 on the page and `tell_unanswered()` aborted every minute). Escape or
  Cancel doesn't answer, the next "Done" asks again. Only the creator is
  asked. An internal doc at the top level in a project with clients
  (staff asked) adds "Clients can’t see it yet: to tell them, choose
  “Show to clients…” in “More” on its page, then add them with
  “Subscribers…”." as the intro, which has nothing else since
  2026-12-13 (decided by the user, `ui.md`, "Copy") (decided 2026-11-23 with the user,
  instead of a switch in the dialog or a form before writing: the doc
  exists from its first text, and telling waits for "Done" so the mail
  carries what was written).
- **No "Done" still tells** (decided 2026-11-21): a doc begun as a
  draft whose creator never answered tells those who want to hear once
  it had no change for an hour (`TELL_AFTER`), as "No one else" would
  (`shared`, the creator as the actor), and then isn't asked any more.
  The creator stays the actor also when they were deactivated or
  removed from the project meanwhile (decided 2026-11-28: name the
  author; someone removed on purpose makes clear the doc may go too):
  `tell(…, unattended=True)` doesn't refuse them (found 2026-11-29,
  verification round 9: it told nobody and the question was gone);
  answering on the page still needs to see the doc.
  `send_mails` runs `tell_unanswered()` every minute (`fairy_tasks` is
  daily, too slow); each doc's project locked without waiting (held by
  somebody else, an import or a merge, the doc waits for the next run:
  decided 2026-11-29 by the user, verification round 10, `access.md`),
  the doc locked with `skip_locked` and checked again, so two runs or
  the creator's answer can't tell twice; typing
  not merged yet (`LiveUpdate` rows) waits for the next run; drafts and
  trashed docs are left alone. In a project archived meanwhile the
  question goes and nobody is told, also once it's brought back (decided
  2026-12-18 by the user, verification round 36: the folder's
  subscribers were told an hour later). Restoring one from the trash counts as a
  change, so it's told an hour later (decided 2026-11-21: trash is
  trash, but not a way around telling), also when it comes back with its
  folder (`restore()` sets `updated_at` on everything it brings back,
  decided 2026-11-22). Accepted (decided 2026-12-20 by the user,
  verification round 37): the creator's own "Done" (the page or `POST
  docs/<id>/tell/`) in a project archived meanwhile still tells, being
  asked on purpose; a doc that was in the trash when its project was
  archived is told an hour after being restored in the project brought
  back (restoring counts as a change); a project archived and brought
  back within the hour still tells, as the project is read when the hour
  is up.
- The API and CLI create docs with title and text, not as drafts.

## Files

`Upload(Detail)` with a description, `FileVersion(upload, file, name,
size, content_type, uploaded_by, uploaded_at)`, the newest current.
Parents: the top level or a folder; switchable at the top level;
commentable. `/files/<pk>/`: name, preview, description, comments,
versions.

- The title is the file's name when uploaded and stays when a version
  is replaced; each version has its own name. "Replace" uploads a new
  version (URL, comments and earlier versions stay) and records
  `edited`. It decides on the file's row locked and read again: trashed
  meanwhile (or moved to a project the uploader can't open) it's
  refused, "This isn't here anymore…" (the page's message, a 410 in
  the API; verification round 8, 2026-11-29: a new version on a
  trashed file).
- **Previews:** a WebP thumbnail 400 pixels wide (smaller images aren't
  enlarged) of images (Pillow) and PDFs' first page (pypdfium2, no
  system packages), made on the first request and stored as
  `preview/preview.webp` in the file's directory (decided 2026-11-20).
  Broken files have none (404, logged, remembered: not parsed again).
  A storage error while reading the file is an error (500), not
  remembered (found 2026-11-28, verification of the risks: it was "no
  preview" for good). Only the current version's. Bounded (found
  2026-11-29, verification round 6: a tiny PDF with a tall, thin page
  rendered a bitmap of gigabytes): at most 4000 pixels high too (a PDF
  page rendered at that scale, a tall image scaled to it); images with
  more than 50 million pixels have none (checked before decoding, a
  JPEG's after the smaller scale it's decoded at, below; the
  limit confirmed by the user 2026-11-29: "50 megapixels is a lot"; in
  `biwak/images.py`, shared with profile images, `people.md`), JPEGs decoded at
  the smallest scale still 400 pixels wide (Pillow's `draft()`).
  **A PDF's first page is rendered in a child process** with a time
  limit (decided 2026-11-29 by the user, after verification round 6:
  pdfium isn't thread safe, so a process rendered one PDF at a time, and
  one slow first page held up every other PDF preview of the process,
  without a limit): `python -m biwak.files.pdf_page` (only pypdfium2 and
  Pillow, its own pdfium, started with exec rather than a fork of the
  server's threads), killed after **10 seconds** on a request
  (`PDF_TIMEOUT`). Too long, the file has no preview (404, remembered
  like a broken file, on the file's page and through a public link
  alike) and is **tried again at night** by `fairy_tasks`
  (`previews.retry()`): one try a night, each within **60 seconds**
  (`NIGHT_TIMEOUT`), up to **three nights** (`NIGHT_TRIES`,
  `FileVersion.preview_tries`), then none for good. At night, reading
  the file failing (the storage, the network) uses up a try like a
  timeout; a file pdfium or Pillow refuses has none for good at once, on
  a request or at night, and isn't tried at night. Only pdfium's own
  refusal is a broken file (the child exits with `pdf_page.REFUSED`): a
  child killed (for memory, by a signal), crashing or not starting is
  tried again at night like a timeout (`ChildFailed`; found 2026-11-29,
  verification round 7: counted as broken). On a request, a
  storage error stays an error (500), not remembered: the next request
  tries again. Only current versions are tried; a new version starts
  over, as any new file. The preview views aren't in a transaction
  (`non_atomic_requests`): a 404 rolled back that it took too long, and
  a render of seconds held one open. Requests for a preview being made
  wait for it instead of making it again (decided 2026-11-29, after
  verification round 6: a slow PDF's requests rendered it once each, one
  after the other).

## Who may change what

- Staff create folders, docs and files; clients don't (decided
  2026-11-20 after the visibility review, `access.md`).
- Clients edit only docs they created (decided 2026-11-20: a client
  could otherwise rewrite an agreed brief), replace or rename only files
  they or clients of the same organization uploaded (`User.organization`
  set and equal, decided 2026-11-21), and move only what they may change.
  The top level is internal: clients aren't offered it as a place to
  move to, nor as a drop target; a post or the API moving there is
  refused, 403 (`ops.can_move_to_top()`; decided 2026-11-28 by the
  user, verification: a client moving their own file out of a visible
  folder lost it).
- Older versions of docs and files (pages, API, downloads) are staff
  only: they can hold what was internal before the item was shown.
- Mentions in messages, docs and files: the forms offer `@` (new ones
  ask the project who will see them, `notifications.md`); the API
  resolves `@ada@example.org` and an unambiguous `@Ada`, in folders'
  titles too (decided 2026-12-13 by the user, verification round 29).

## API and CLI

`POST /api/v1/projects/{id}/attachments/` (multipart `file`, answering
the key and the Markdown), `GET /api/v1/attachments/{key}/`, whose
`uploaded_by` is "Someone" for a reader who may not know them
(`Project.known_ids()`, like who assigned a to-do; decided 2026-12-07 by
the user, verification round 19); the pages and the CLI don't show an
attachment's uploader; messages
(list with `order`, create with `also`, update, pin), the board
(`GET`/`PATCH projects/{id}/message-board/` with `order`), folders (contents, create,
move, `PATCH folders/{id}/` with `title` and `ordering`), the top level
(`GET`/`PATCH projects/{id}/files/` with `ordering`), docs (get, update
with `base_version`, versions; a `title` alone is a 400, the title is the
text's first line), files (upload, replace, versions, download URL).
"Tell people about it?" is `POST docs/{id}/tell/` with `also` and
`note` (`DocOut.ask_to_tell` says it's asked; the creator only, 403 for
others, a draft still empty a 400, answered a 409), `biwak docs tell
DOC [--also IDS] [--note TEXT]`; `docs show` says when it's asked
(decided 2026-11-28 by the user, verification round 2). Its answer's
`left_out` names those not told because they can't see the doc anymore,
as the page says it, and `docs tell` prints them (CLI 0.93.1); answered meanwhile
(the page, or an hour without an answer) it's a 409 too (verification
round 9, 2026-11-29: a 200 telling nobody, the left out unsaid). A
doc's `PATCH` (and a tick) by somebody who can't see or change it
anymore is refused under the doc's lock: 410 (verification round 9:
the save went through, then a 404 rolled it back); so are restoring a
version and "Save as a version" of a doc trashed meanwhile, the page's
"This isn't here anymore…" (found 2026-12-21, verification round 38:
saved in the trash, an `edited` event on the trashed doc).
Empty uploads (files, versions, attachments) are a 400 ("The submitted
file is empty."), as the pages' forms refuse them (decided 2026-11-28 by
the user, verification round 2: the API stored them); the pages'
attachment upload too (`frontend/attachments.js` shows the message;
found 2026-11-28, verification round 3: it stored them).

CLI: `--attach FILE` on commands writing texts (appended at the end,
after closing a code fence the text leaves open, as below a mail's text:
`core.closed()`, the server's `references.closed()`; decided 2026-12-08 by
the user, verification round 20: the reference was code, the file
deleted the next day),
`biwak messages --project ID [--order latest|newest]`, `biwak messages show|create`,
`biwak files --project ID [--folder FOLDER]` (with "Order:"), `biwak folders
create|update|move|order`, `biwak files upload|replace|download`
(`download` keeps a file of the same name, the file's or `--output`'s,
unless `--force`; decided 2026-12-21, verification round 38: it was
overwritten silently), `biwak docs
show|create|update` (`update` in `$EDITOR`), `biwak docs versions DOC`
and `biwak docs restore-version DOC VERSION` (staff; decided 2026-11-29 by
the user, verification round 6, `api-cli.md`; nested in `docs`, the user,
the same day: only docs have them in the CLI).
