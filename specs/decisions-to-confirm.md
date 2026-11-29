# Decisions to confirm

Decisions made without asking first, for the user to go through. Each is
built and written into its spec; once confirmed (or changed), delete the
entry; git keeps it.

## The list filter's people (2026-11-24, `todos.md`)

- The people offered are those assigned to an open or a completed to-do
  in the list (Completed is filtered too), not to trashed ones only.

## Merging projects (2026-11-29, `merging-projects.md`)

- What's on the project rather than in it stays with the archived
  source: its links, bookmarks of the project, notification choices.
- `Project.merged_into` instead of a line in the description; the page
  and the archive say "Merged into Website".
- Each moved item records its `moved` event in the target (the restore
  question needs it); the source gets no trace per item, only the
  `merged` event.
