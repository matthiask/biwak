# Decisions to confirm

Decisions made without asking first, for the user to go through. Each is
built and written into its spec; once confirmed (or changed), delete the
entry; git keeps it.

## The list filter's people (2026-11-24, `todos.md`)

- The people offered are those assigned to an open or a completed to-do
  in the list (Completed is filtered too), not to trashed ones only.

## Moving check-ins (2026-11-29, `lists-across-projects.md`)

- The people asked on a check-in count as its assignees when it moves to
  another project: staff who wouldn't see it there are added as members;
  clients who won't see it are unsubscribed but stay in "People asked"
  (not asked there, marked as `checkins.md` marks people who left).

## Merging projects (2026-11-29, `merging-projects.md`)

- Own staff only (`sees_all_access`): externals move items to other
  projects but don't merge, since merging adds all the project's people
  like managing members does.
- Inactive members of the merged project (waiting to be activated or
  deactivated) join the target too, so they're members there once
  active.
- What's on the project rather than in it stays with the archived
  source: its links, bookmarks of the project, notification choices.
- `Project.merged_into` instead of a line in the description; the page
  and the archive say "Merged into Website".
- The API takes `into_id` (like `organizations/{id}/merge/`), not
  `into`.
- Each moved item records its `moved` event in the target (the restore
  question needs it); the source gets no trace per item, only the
  `merged` event.
