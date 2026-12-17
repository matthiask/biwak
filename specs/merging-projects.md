# Merging projects

Merging one project into another: everything in it moves there, its
people join, and it's archived, empty. For two projects which turned
out to be one (an imported Basecamp project next to the one people
started in Biwak, a pitch that became the website). Decided by the user
2026-11-29.

**Status:** built (2026-11-29).

**Depends on:** `lists-across-projects.md` ("Moving to another
project": `move_to_project()`, `ops.staying()`, `people_plan()`),
`archiving.md`, `access.md` ("Decided under the locks"),
`import-basecamp.md`.

## What it does

- **"Merge into another project…"** (German "Mit einem anderen Projekt
  zusammenführen…"; "Merge into…" until 2026-11-29, `ui.md`, "Menus") in a project's "More"
  menu and the palette, for the own staff (decided 2026-11-29 by the
  user: the people who move things to another project, not clients and
  not externals; `project_ops.can_merge()`, `sees_all_access` like
  managing members, since a merge adds all the source's people to the
  target). Not on templates, not on archived projects. A modal like
  the other forms (`form_response`) with the target project: the
  combobox of the projects the person can open, active, no templates,
  not the project itself (`merge_targets()`). Offered only where there
  is one.
- **The modal says first what it does** (decided 2026-11-29 by the
  user), before anything happens, as "Move to…" asks: what moves,
  counted ("Moves 2 lists, 5 messages, 1 folder, 3 docs, 4 files and 1
  check-in to Website, and 2 items in the trash."), who joins the
  target ("Ada Example and Bob Example will be added to Website."),
  clients named on their own ("Cleo Example (client) will see
  Website's visible items."), the target's clients who will see the
  source's visible items ("Dora Example (client) will see Pitch's
  visible items."), externals likewise, joining or the target's ("Pia
  Example (external) will see Website's items.", internal ones too;
  decided 2026-11-29 by the user, verification round 9: they were
  among the staff added), integrations likewise, named as such
  ("Newsletter outreach (integration) will see Shop's items.", both
  ways; decided 2026-12-17 by the user, verification round 34: the
  source's weren't named, the target's were "(external)"), who loses what (`people_plan()`'s dropped, as for
  moves: "Eve Example won't see Pitch's items in Website: they'll be
  unassigned and unsubscribed."; and, from an all-access project into a
  limited one, "Website is limited: staff who aren't members won't see
  Pitch's items anymore."; from a limited project into an all-access
  one, "Pitch is limited: all staff will see its items in Website.",
  decided 2026-11-29 by the user, verification round 9), and "Pitch will be archived, marked as
  merged into Website." The first submit shows them with `confirmed`
  set (`Confirming`), the second merges; the button is "Merge",
  destructive (`btn-destructive`, `ui.md`: it can't be undone in one
  step). People are named only where the reader may know them
  (`people_known_to()`); the merge being for the own staff, that's
  everybody.
- **Everything moves** (decided 2026-11-29 by the user): every
  top-level item of the source, lists, messages, folders with their
  contents, docs, files and check-ins (with their occurrences and
  answers: check-ins are movable since, `lists-across-projects.md`),
  archived lists and **what's in the trash** too (it stays in the trash,
  restorable in the target; restoring asks about the clients who saw it
  before, as for moves, `visibility.clients_then()`). Through
  `move_to_project()`, one item after the other in their kind's order,
  so its rules apply: visibility (the switch kept, internal items' past
  events out of clients' sight), people, events, public links ending,
  bookmarks, attachments. Nothing is left in the source.
- **Same-named lists stay side by side** (decided 2026-11-29 by the
  user): nothing is combined, renamed or deduplicated.
- **All members of the source join the target** (decided 2026-11-29 by
  the user): staff, externals and clients, with their notification
  choice for the source (decided 2026-11-29 by the user, verification
  round 9, replacing the default "only when tagged": the lists they
  watched through "Everything new" stopped telling them about new
  to-dos), recorded as "added", before
  the items move, so the moves keep them. Also inactive ones (decided on
  the way, 2026-11-29: people waiting to be activated or deactivated
  are members of the source, and would otherwise lose the project once
  activated; `add_member(inactive=True)`, as the importer adds them).
  People who were members of both stay as they are, their notification
  choice for the target too.
- **The source is archived afterwards**, empty (`archive_project()`:
  its own "archived" event), and remembers where it went:
  `Project.merged_into` (decided on the way, 2026-11-29: a link, not a
  line in the description, which is stored in one language and goes
  stale when the target is renamed). Its page says "Merged into
  Website on 29 November 2026." instead of "Archived …", the target
  linked and named only for readers who may open it ("Merged into
  another project …" else); the archive on the projects page says
  "merged into Website" in the row. Its own history (joined, added,
  archived, the merge) stays readable there. Bringing it back from the
  archive is possible, as for any archived project; it stays marked as
  merged, with the merge's date (`Project.merged_at`, decided on the
  way 2026-11-29, verification round 9: the page took it from
  `archived_at`, empty once brought back). **Merging into a project
  ends its own merge** (decided on the way 2026-11-29, verification
  round 9: one brought back and merged into from its target made the
  two point at each other, and the importer imported into the archived,
  empty one): it holds everything again, so its `merged_into` and
  `merged_at` are cleared and it's the end the importer follows. Of
  the rules offered (clearing it when merging into, when bringing back
  from the archive), the one which changes nothing for a project
  brought back and not merged into. `merged_end()` follows to the first
  active project of a loop made before. A project merged into isn't
  deleted (`on_delete=PROTECT`, verification round 9's risk: deleting
  the target emptied `merged_into`, and the merged project's Basecamp
  runs imported into it, archived): nothing in Biwak deletes projects;
  in the shell, the merged ones go first.
- **A `merged` event in both projects** (project events, no item: own
  staff and externals with access see them, clients don't, like
  "joined"): "merged Pitch into Website", each project named only to
  readers who may open it now ("merged another project into Website",
  `feed.add_projects()`), notifying nobody (`SILENT`). The items' own
  `moved` events are recorded in the target as for every move (the
  restore question needs them); the trace of each in the source isn't
  (`move_to_project(trace=False)`): the merge's event says it.
- **What stays with the source** (decided on the way, 2026-11-29, for
  the user to confirm: `decisions-to-confirm.md`): what's on the
  project rather than in it: its links (`bookmarks.Link`), people's
  bookmarks of the project, notification choices for it, its color
  and description. The archived source shows them as before.

## Under the locks

One transaction (`project_ops.merge_project()`, `@transaction.atomic`)
taking both projects' locks first, in id order (`ops.lock_projects()`,
one lock per project, `access.md`, decided 2026-11-29: it replaced
locking everything in the source first, then the projects' rows), the
projects read again under them; each move then finds its locks held. Refused under them, rolling back whole with the form's error (a
400 in the API): the source or the target archived meanwhile ("Nothing
moves into or out of an archived project."), and **the plan changed**:
what the person confirmed (counts, people joining, clients seeing,
people dropped, and which items clients see: the IDs of the visible
items whose parent isn't) is compared with the plan computed under the
locks (`merge_plan()`'s `key()`), "Pitch or Website changed meanwhile:
nothing was merged." Sending it again shows the new plan. An item
shown to clients after confirming changes the key (decided 2026-11-29,
verification round 9: the key covered no visibility, and each move
compared the row read under the locks with itself, so the target's
clients saw what the plan didn't say). Each item's move takes its own
locks as before (`lock_lists()` after the projects').

What moves is what's at the top of the source as read under the
projects' locks, drafts included (verification round 9, 2026-11-29: a
"New doc" made at the same moment, which doesn't change the counts,
stayed in the archived source). Known, not solved here: a list,
folder, doc, file or check-in created at the top of the source in the
same moment (they don't lock the project) and committed after the
merge read the source can end up in the archived source; it can be
moved by hand. One committed before the merge locked the projects
changes the plan, so the merge is refused.

## Basecamp

Decided 2026-11-29 (the user: "later import runs of either Basecamp
project follow the merge"). The importer's mappings
(`ImportedObject`) point at items wherever they are, so the recordings
of the source's Basecamp project are updated in the target, like items
moved in Biwak. **A run for the source's Basecamp project runs against
the target** (`Importer._merged()`, following `merged_into` to the end):
its mapping stays on the source (archived, nothing un-archives it:
archiving follows Basecamp only at the first import), but new people
of the Basecamp project join the target and new recordings are created
there, as new to-dos of a list moved in Biwak are created in its new
project. The report says "merged into Website in Biwak: imported
there". The project's own fields (name, description, all-access)
still go to the source, never to the target. People join the target
as people new in Basecamp do, by nobody, now, also those a first
import stopped before it got through them (decided on the way
2026-11-29, verification round 9's risk: the target's history said who
imports added them at Basecamp's creation; `Importer._members()`).
Merged while a run goes on, the run follows from then on: what it
creates at the top of the project and the people it adds read the
project again under its lock (`Importer._follow_merge()`), "merged into
Website in Biwak meanwhile: imported there" (found 2026-11-29,
verification round 11: new recordings went into the archived source).
A run for the target's own Basecamp project is unchanged.

## API and CLI

- `POST /api/v1/projects/{id}/merge/ {"into_id": TARGET, "confirm":
  KEY}` (`into_id` like `organizations/{id}/merge/`): own staff; 400
  with the plan's sentences (`Refused`, `send` naming `confirm` with
  the plan's key as its `value`) unless `confirm` is the plan's key,
  since a merge always moves and adds; returns the target. Refused like
  the page when the plan changed since (decided 2026-11-29 by the user,
  verification round 9: `confirm: true` merged whatever the plan was
  by then, a client joining between the two requests seeing the source's
  items unannounced): the same 400 with the new plan and its key,
  starting "Pitch or Website changed meanwhile: nothing was merged.",
  also when it changed under the locks (verification round 11,
  2026-11-29: a plain 400 without the new plan and key before).
  The projects' `merged_into_id` (null, or the target's ID for readers
  who may open it).
- `biwak projects merge PROJECT --into TARGET [--confirm KEY]` (CLI
  0.92.0; the key 0.94.0, `MINIMUM` 0.94.0: older CLIs send no key and
  can't merge): without `--confirm` it prints what the merge would do
  and "Add --confirm KEY to merge."; with it, refused when the plan
  changed since, saying the new one.
