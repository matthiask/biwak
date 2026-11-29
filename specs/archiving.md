# Archiving

Putting finished things out of the way without deleting them. Decided
2026-11-21: **projects and lists** can be archived, nothing smaller.
To-dos are completed, not archived; long runs of completed to-dos are
collapsed (`todos.md`).

**Status:** built (2026-11-21).

## Projects

`Project.archived_at`. Archived projects are left out of the projects
page (its "Archive" lists them), Home, the feed across projects and the
to-dos page; the palette lists them last, marked; search leaves them out
unless "Include archived" (`search.md`). Archiving and bringing back are
in the project's "More" menu (`projects-overview.md`). API: `PATCH
projects/{id}/ {"archived": …}` (staff); CLI: `biwak projects
archive|unarchive ID` (decided 2026-11-28 by the user, verification
round 2: the CLI hadn't). Merging a project into another archives it, empty, marked
`merged_into` (`merging-projects.md`, 2026-11-29).

## Lists

- `Item.status` `archived`. "Archive" and "Unarchive" in the list's
  "More" menu and as a palette action (not on the project page's rows,
  decided 2026-11-21: the list itself is the place), with
  `ops.can_change()` (staff, and clients for lists they created). API:
  `PATCH lists/{id}/ {"archived": …}`, `GET
  projects/{id}/lists/?archived=true`; CLI: `biwak lists
  archive|unarchive LIST`, `biwak lists --project ID --archived`.
- **Never automatic:** a list isn't archived when it's empty or all done.
- **Archived lists** are at the end of the project's to-dos page, in a
  closed "Archived lists" section (open with `?archived=1`); the project
  page links there under its lists ("3 archived lists"; decided
  2026-11-28 by the user, before that the section was on the project
  page). They're left out of the project's lists, the to-dos across
  projects, Home and the calendar feed; last and marked in the palette, left out of search
  unless "Include archived". Their to-dos stay readable through the
  list. Recurring to-dos in them create no next one.
- **No new or moved to-dos** in archived lists and lists of archived
  projects (decided 2026-11-28, verification round 1; before, only
  "Add from text…" refused): `ops.takes_todos()`, refused in the
  operations (`refuse_closed()`: `create_todo()`, `move_todos()` for
  to-dos coming from another list, `move_todos_to()`) with "No to-dos
  can be added to this list.", so the inline form (not offered there,
  nor the palette's "New to-do"), the API's create and moves, dragging,
  "Move to…" and the selection's "Move…" say so. Reordering what's
  there stays, as does moving to-dos out of an archived list in an
  active project. Restoring a to-do from the trash into a list archived
  meanwhile is allowed: it was there before (decided 2026-11-29 by the
  user, verification round 4). The import is exempt. Recurring to-dos in archived
  projects create no next one either.
- **No new messages in archived projects** either (decided 2026-11-29
  by the user, after verification round 6: posting and filing a
  forwarded mail as a message weren't refused): `ops.takes_messages()`,
  refused in `create_message()` with the project read under its lock
  ("No messages can be posted in an archived project.", the form's
  error, a 400 in the API, also filing a forwarded mail as a message);
  "New message" isn't offered there (the project's page, the messages
  page, the palette). The import is exempt. **Answering check-ins
  stays allowed** in archived projects, like comments: the occurrence
  was asked (decided 2026-11-29 by the user, verification round 7); the
  page, the API, the CLI and replies by mail alike. Their questions
  aren't asked and aren't due there (`checkins.md`).
- **Nothing else new in archived projects** either (decided 2026-11-29
  by the user, verification round 10: a list, folder or doc created at
  the top of a project being merged waited for the merge's lock and
  landed in the archived source): lists, folders, docs (drafts too),
  files and check-ins are refused in `create_item()`, the project read
  again under its lock (`ops.refuse_archived()`, `ops.ArchivedProject`:
  "Nothing can be added to an archived project.", the form's error, a
  400 in the API; "New doc" goes back to the files page saying so; an
  upload's file is deleted again). Check-in answers and comments stay
  allowed. The project's page, the files and folder pages, the
  check-ins page and the palette don't offer "New list", "New folder",
  "New doc", "Upload files" or "New check-in" there (`ops.takes_new()`).
  The import is exempt. **No new project links** either (decided
  2026-11-29 by the user, verification round 11, "like everything
  else"; they weren't affected before): `add_link()` refuses with the
  same `ArchivedProject`, read under the project's lock (the form's
  error, a 400 in the API, which the CLI prints); "Add a link" isn't
  offered there (the project's page, the palette). Changing, ordering
  and deleting the links there stays, as for items.
- **A project archived meanwhile** takes nothing moved or copied into
  it: moving to another project, the selection's "Move…" and "Copy…"
  take the projects' locks (`ops.lock_projects()`, as archiving and
  posting take them; one lock per project, `access.md`) and read them
  again (verification
  round 7, 2026-11-29: they went through on the request's instance),
  refusing with "Nothing moves into or out of an archived project." or
  "Nothing can be added to an archived project.".
- **A list trashed meanwhile** stays in the trash: archiving and
  unarchiving read its status under its lock and refuse ("This isn’t
  here anymore: …", a 410 in the API since round 8; verification round 6,
  2026-11-29: it came out of the trash without its to-dos).
- `archived` and `unarchived` events, in the feed and the history,
  notifying nobody (`notify.SILENT`).
- Trashing an archived list and restoring it keeps it archived.

## Nothing smaller

`ops.archive()` refuses anything but lists (the one place; `Status`
keeps the value). Basecamp's archived recordings:
`import-basecamp.md`.
