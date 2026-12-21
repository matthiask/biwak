# Core: projects, items, lists, groups, to-dos

**Status:** built (2026-11-20).

Everything else builds on this. See `SPEC.md` for the model overview.

## Projects

- Name, description, color (`project-colors.md`), archived, all-access
  or limited (`access.md`). Members: staff and clients who joined or
  were invited. In all-access projects, staff who aren't members can
  still read and write; being a member means being listed, mentionable
  by default and included when someone notifies "everybody in the
  project".
- A project has one message board, one root folder and any number of
  lists. Project page: the lists, the latest messages, docs and files,
  links, and the project's latest activity. **The project page's
  layout** (decided 2026-12-13 by the user, UI review): the activity
  beside the lists shows the latest 8 events, then "All activity" (20
  ran about 1500 pixels and outweighed the lists), and nothing of it
  without events; the lists' rows have no icon each (the section says
  they're to-do lists; docs and files keep theirs by kind); messages
  stay below the lists. **An empty project** (no lists, archived ones
  included, no messages, docs, files, folders or check-ins the person
  sees, check-ins since 2026-12-13, decided by the user, verification
  round 27; a template too) shows one empty state, "No to-do lists, messages, docs
  or files yet.", with "New list" (who may create lists, not in an
  archived project) and "New message" (anybody, clients too, not in an
  archived project), instead of a "No … yet" per section, the counts of
  folders, docs and files and the activity's "Nothing yet."; the
  folders, docs and files' counts show only when there's something to
  count.
- Archiving a project hides it from lists and the feed across projects
  (web and API); everything stays readable, including the project's own
  activity (`archiving.md`).

## Items

Delegated types, like Basecamp's recordings and recordables (decided
2026-11-20):

- **`Item`** holds what every item has: project, parent, kind, position
  (within the parent), title, creator, created/updated, status (active,
  archived for lists only, trashed), the visibility switch where
  `access.md` allows one, and the stored effective visibility.
- **One detail model per kind**, one-to-one with its item (primary key =
  the item's): `List`, `Todo`, `Message`, `Folder`, `Doc`, `Upload`,
  `Question`, `Answer`. Creating and deleting go through one function
  per kind that writes both rows.
- Comments, events, subscriptions, bookmarks and links have a foreign key
  to `Item` (or `Project`). They aren't items: comments are the largest
  table and need neither children nor visibility of their own.
- Lists over many kinds (feed, search, trash) query `Item` alone; pages
  of one kind join their detail model.

### Tree

Allowed parents per kind are enforced in the model, not only in forms:

| Kind | Parent |
| --- | --- |
| list | none (top level of the project) |
| to-do | list |
| message | none (the project's message board) |
| folder | none (root folder) or folder |
| doc, file | none (root folder) or folder |
| check-in question | none |
| check-in answer | check-in question |

Only folders nest without limit. `Item` uses django-tree-queries for
operations on whole subtrees (moving, trashing and restoring a folder,
breadcrumbs, recomputing visibility). Ordinary pages and the visibility
check don't need recursive queries; keep `with_tree_fields()` off by
default.

**Trash:** soft and recoverable for 30 days; children follow their
parent; an archived list comes back archived. Items registered in
`items.operations.FOLLOWERS` follow another one the same way though
they aren't in it: an imported list's or folder's "(internal)" twin
(decided 2026-11-28, `import-basecamp.md`). Staff see a project's
trash and restore from it; clients rename, archive and trash only what
they created. Restoring into a place clients see asks first, like
moving (`access.md`). Restoring decides on the item read again under its
lock: of two restores at once (a double submit), the second is refused
("The item isn't in the trash."), one "restored" event (decided
2026-11-29, after verification round 6). It locks the parent's row
first, as trashing locks it before what's in it, and reads its status
then: restored while its parent is being trashed, it's refused
("Restore what it's in first."; 2026-11-29, verification round 7: an
answer came back active inside its trashed question). Trashing ends
public links after its updates locked the rows (`public-links.md`).
`fairy_tasks` deletes what has been in the trash for 30
days.

## Text

Stored as **Markdown** (decided 2026-11-20): the same text in the app,
in mails, in the API and for agents. Rendered with markdown-it
(CommonMark, HTML in the source disabled, links made clickable, links to
other sites open in a new tab). Mentions have a Markdown syntax of their
own (`notifications.md`); checklists, the toolbar and pasting are
`editor.md`.

## Comments

On to-dos, messages, docs, files and check-in answers (`SPEC.md`), a
`Comment` row each (item, author, Markdown `content`, `created_at`),
visible wherever its item is (`access.md`).

**Editing and deleting** (decided 2026-12-02 with the user, GitHub
issue #12). **Status:** built (2026-12-02); mentions added and removed
by editing built 2026-12-02.

- **Only the author** edits or deletes a comment, with no time limit;
  clients their own too. Staff can't change others' comments (403 on
  the pages and in the API, 404 for a comment whose item the person
  can't see). `ops.can_change_comment()`, `ops.edit_comment()`,
  `ops.delete_comment()`, under the item's root's lock and the
  comment's.
- **Editing** stores `edited_at`; the comment shows a quiet, muted
  "edited" after its date, the time of the last edit on hover
  (`{% edited comment %}`). Ticking a box of a comment isn't editing
  (it changes `updated_at` only). Saving the same text changes nothing.
  A file edited out of the comment is dropped unless another text of
  the item uses it, the rule deleting uses (`ops.mark_unused()`;
  decided 2026-12-02, verification round 12: it survived deleting the
  comment, its URL still serving it), once no text has used it for a
  day (decided 2026-12-03 by the user, verification round 14;
  `specs/files.md`, "Edited out").
- **Deleting** doesn't remove the row, which would be confusing: the
  text is emptied, `deleted_at` stored, its reactions deleted (their
  `reacted` events too, as removing a reaction does) and its
  attachments (those no other text of the item references,
  `ops.mark_unused()`, a day later as edited out ones). A doc's other texts include what's typed in it
  and not saved yet: editing and deleting lock the doc's row first, so
  the typing waits and what it uses stays (found 2026-12-02,
  verification of the risks: a file copied from a comment into the live
  editor was deleted with the comment, the doc saved with a dead
  reference). The row stays with its author and date and a
  muted "Deleted comment" instead of the text, everywhere comments show
  (pages, the peek, mails not yet sent, the feed's and pushes' excerpt).
  **Deleted comments don't count** (decided 2026-12-02, verification
  round 12): not in comment counts (to-dos' signals, message rows and
  the API's `comment_count`, the peek's "latest N of M", the switch's
  question), nor for a message's last activity and last commenter
  (`refresh_message_activity()`, again when one is deleted). No reactions, no editing and
  no deleting once deleted (410). Deleting asks first (a question
  modal, `destructive`, like the trash), saying "deleted", not "for
  good": the audit log keeps edited and deleted texts (decided
  2026-12-02, verification round 12).
- **Mentions** (decided 2026-12-02 by the user, it was "nothing
  changes"): editing records no event and the comment's subscribers
  aren't told, but a mention it adds tells and subscribes the person,
  like an edit of an item's text: through the comment's own
  `commented` event (`data["comment"]`, `ops.comment_event()`),
  `mentions.update(previous=)` adding them to its `mentioned`, then
  `notify(event, only=)` after the commit for them alone. Someone mailed
  about the comment already gets a new notification ("mentioned since",
  `notify.event_mentions()`: the comment's mentions, also for pushes and
  "marked unread"). A mention removed stays told, as for items' texts
  (decided 2026-12-17 by the user, review of the notification code,
  `notifications.md`); deleting a comment removes all its mentions' rows,
  not what told of them. The subscription a mention made stays. Notifications and mails already
  sent, the comment's other subscribers' notifications, mail replies
  and subscriptions stay as they were. The open pages of the item
  update (`announce.changed()`).
- **A client mentioned by an edit is told when they see the item now**
  (decided 2026-12-02, verification round 12): a comment posted while
  its item was internal has an internal `commented` event, which never
  tells clients; a client newly mentioned once the item is visible makes
  it visible (with the item's title of now: the comment is theirs to see
  already), so `notify(only=)` tells them. Mentions on items clients
  don't see never tell them (they aren't mentions), and every other
  event internal at the time still never tells clients (`access.md`).
- **Pages:** the author's "…" menu on each comment (`items/_comment_menu.html`;
  with a mouse shown while pointing at the comment, decided 2026-12-13 by
  the user, UI review):
  "Edit comment…" (modal with the Markdown field and attachments,
  `comment_edit`) and "Delete comment…" (`comment_delete`). The palette
  offers "Edit my latest comment…" on the item's page. Posting, editing
  and deleting go back to the item's page at the comment
  (`Comment.get_absolute_url()`, `#comment-<id>`); a modal's redirect to
  the page it's on, at an anchor, reloads it there (`frontend/modal.js`:
  setting the address would only scroll).
- **Search** finds edited comments by their new text, deleted ones not
  at all (the expression index on `content`).
- **API:** `PATCH comments/{id}/` (`content`) and `DELETE comments/{id}/`
  (answering the comment, `deleted: true`); comments carry `edited_at`,
  `deleted`, `deleted_at` and `version`, which `base_version` sends back
  (changed since, a 409; `specs/editor.md`, "Stale saves").
  **CLI** (0.100.0): `biwak comments --item
  ITEM`, `comments update COMMENT [TEXT] [--version V]`, `comments delete COMMENT`;
  `show --comments` prints each comment's ID, "edited" and "(deleted)".

## Lists, groups and ordering

- **Groups** are a small model of their own (list, title, position), not
  items (decided 2026-11-20): no comments, no visibility, no events of
  their own. A to-do has a nullable group and a position within it;
  ungrouped to-dos come first, then each group's heading with its
  to-dos. In the board view the groups are columns (`todos.md`).
- Dragging a group moves it with its to-dos as a block. Clicking several
  to-dos' grips selects them, dragging one moves them together
  (`move_todos()`). Dragging across a heading sets the group; dragging to
  another list moves it there, ungrouped unless dropped into a group.
  Lists of other projects are refused (web and API answer 400); a
  repeated to-do counts once (`/lists/ID/todos/move/` and its API, as
  `todos/move/`; decided 2026-11-23). "Move to…" in the "More" menu is
  the keyboard's way, for open to-dos (404 for completed ones); the
  API's `todos/{id}/move/` refuses completed ones too (400, verification
  round 1, 2026-11-28, consistent), and so do the dragging endpoints
  and the API's `lists/{id}/todos/move/` (400, round 2: completed rows
  have no grip), the selection's "Move…" and its
  `todos/move/` move them on purpose (`handover.md`).
- Moves are one request and safe against concurrent moves (the list's
  row is locked).
- **Moving a group without dragging** (decided 2026-11-23 by the user):
  "Move up" and "Move down" in the group's menu ("…", "Edit, move or
  remove the group"), plain forms posting to `group_move`, so the
  keyboard and pages without JavaScript reorder groups; no arrow
  buttons on the heading.
- Deleting a group keeps its to-dos, ungrouped at the end.
- Groups are changed like their list (`can_change()`): clients add,
  rename, move and remove groups only in lists they created, 403
  otherwise, and don't get the controls (decided 2026-11-20).
- **Group colors** (decided 2026-11-23 by the user: "same as folders",
  `files.md`, "Folders"): `Group.color`, a name of the palette or empty
  (`Color`, never the clients' amber), none unless chosen, never
  suggested. Set by whoever may change the group (`can_change()` on the
  list: clients in lists they created) with `ColorSwatches` in "New
  group" and "Edit the group" (the group's modal, title and color,
  `group_edit`). Shown as the group's heading in a head of the color's
  tint across the card's top, the name in the tint's ink, neutral grey
  without a color, in the list and on the board (decided 2026-12-13 by
  the user, UI review: one rule with the project cards and the folders'
  tiles, "the color tints the head of its container"; it was a small
  square before the name); the square, `{% project_dot %}`, stays for
  screen readers with the color's name (`data-group-color`, also updated
  live); clients see it. **In the list a
  group's heading sticks** to the top of the window while its to-dos
  scroll by (with or without a color), so its name and color stay in
  view; on the board it doesn't (the columns scroll inside their frame,
  which doesn't scroll vertically, so sticking does nothing there). Not on to-do rows, Home, the to-dos page,
  mails or the feed. A color alone records no event (groups have none).
  Copying lists and templates keeps it. API: `color` (a name or `""`)
  on `POST lists/{id}/groups/` and `PATCH groups/{id}/`, `color` and
  `color_name` on every group (`GroupOut`: lists, to-dos). CLI (0.64.0):
  `biwak groups --list LIST`, `groups create LIST TITLE [--color NAME]`,
  `groups update GROUP [--title] [--color NAME|none] [--index N]`,
  `groups delete GROUP`. The importer maps Basecamp's colors
  (`import-basecamp.md`).
- Completed to-dos leave the sequence and show below the list, newest
  first, collapsed (`todos.md`).
- A list has a description but no comments; lists are ordered on the
  project page and can be archived (`archiving.md`).

## Pages

The rules every page follows (modals, quiet pages, click to edit,
filters, the combobox, phones and more) are in `ui.md`.
