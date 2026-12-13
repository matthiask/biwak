# Teams: picking several people at once

Named sets of people ("Design team") for assigning, adding subscribers
and mentioning several people in one go, like Basecamp's groups. A team
is a shortcut, not a thing items point at: picking it **expands at once
into its members**, and only the people are stored. Changing or
deleting a team later changes nothing that was picked with it. Decided
with the user 2026-11-22.

Named "team" because "group" is a list's heading (`core.md`).

**Status:** built (2026-11-22).

## Managing teams

- **Any own staff** creates, renames, changes and deletes teams.
  **Where:** "New team" in the "Teams" section at the end of the People
  page (`/people/`, also in the palette) creates one; a team's page
  (`/teams/<id>/`, linked from that section) has Edit (a modal: the name
  and the members with the people picker) and Delete (a question), also
  in the palette. Nowhere else: not in the Django admin, not on a
  person's page. Externals and clients don't.
- **A team** has a name (unique, ignoring case; checked under the
  name's lock, `team_ops.lock_name()`: two at the same moment with one
  name, the second gets the form's error, decided 2026-12-04, the risks
  of verification round 16: it was a 500) and members: any active
  or inactive person, staff, externals and clients alike ("Client X's
  people").
- **Only staff see teams** (own staff and externals): their names and
  members never show to clients, in pages, the API or mails.
- Deactivating someone keeps them in their teams (they're skipped when
  expanding, below); deleting a person's account removes them, and so
  does making staff a client in the Django admin (decided 2026-11-28,
  `organizations.md`).
- **Saving the members locks their rows** (`FOR NO KEY UPDATE`, in id
  order, as `lock_access()`): somebody deleted meanwhile (an invitation
  withdrawn) is the form's error on the members ("The account of … was
  deleted meanwhile.") or the API's 400 ("Nobody with the ID …"), not a
  500 at the commit (found 2026-12-04, the risks of verification round
  15).
- **Changing a team locks its row** (`FOR NO KEY UPDATE`, after the
  name's lock): deleted meanwhile, renaming or changing the members is
  "Design was deleted meanwhile." (`Gone`, a 410 on the page and in the
  API; found 2026-12-04, verification round 17: a rename was a 500,
  `NotUpdated`, members alone a 500 at the commit). **Deleting one
  locks its row too** (`_lock()`): deleted meanwhile, the same 410 on
  the page and in the API, so the second of two deletes at once is
  refused, and a delete while its members are saved waits for them
  (found 2026-12-05, verification round 18: a 500 at the commit; two
  deletes both "succeeded", the API's DELETE read the team twice, a 500
  in between).
- `Team(name)`, `TeamMember(team, user)` (`biwak/teams/`), through
  operations (`operations.py`), audited
  (`audit_tables()`). Names up to 100 characters (confirmed by the user
  2026-11-22). Changing teams records no event: the audit log has it,
  nobody is told.
- **Pages** (confirmed by the user 2026-11-22): "Teams" at the end of
  the People page ("Active" only, `teams/_teams.html`), each team
  with its members; "New team" for own staff (also in the palette). A
  team's page (`/teams/<id>/`, `teams/team_detail.html`, for staff)
  lists its members (its heading the name alone, no "Team" badge:
  decided 2026-12-13 by the user, UI review); own staff get Edit (name and the people picker offering everybody,
  inactive people too) and Delete (a question), also in the palette.
- **Externals see teams with only the members they may know**
  (`known_people()`, as on the People page), everywhere: pages, picker,
  `@` list, API; the counts ("3 of 5") count only those, so a team
  doesn't tell an external about clients of other projects (confirmed by
  the user 2026-11-22).

## Using a team

Wherever several people are picked, staff find teams among the people,
marked as a team with its number of members (`biwak/teams/picking.py`
for the picker's `data-teams` and the `@` list's entries;
`PeopleField.offer_teams()` and `PeopleSelect.team_attrs()` in
`biwak/forms.py`):

- **The people picker** (`frontend/people-picker.js`, `PeopleField`):
  assignees, subscribers, whom to notify, the people a check-in asks.
  Picking a team adds a pill per member, as if each had been picked; removing one afterwards is
  removing a pill.
- **Typing `@`** in Markdown fields (`frontend/mentions.js`): choosing a
  team inserts a mention per member (`[@Ada](person:12)
  [@Bob](person:15)`); the stored text has only people.
- **Who's added:** only the members who'd be offered and available
  there, as if picked one by one: active, able to see the item, in the
  project. The others are left out, and the entry says so before
  picking ("3 of 5: 2 can't see internal items"; the same reasons as
  greyed-out people). A team never adds anyone to a project.
- Members already picked or mentioned aren't added twice.
- **How it shows** (confirmed by the user 2026-11-22): **teams come
  last** in both lists, after the people (decided by the user
  2026-11-22: "Teams are a special case"), and don't count towards the
  `@` list's 10 people. A people mark (`teamMark()` in
  `frontend/avatar.js`),
  "team · 5 members" or "team · 3 of 5: 1 not a member of this project,
  1 inactive" (the reasons: "can't see internal items", "not a member of
  this project", "inactive"; across projects in "Assign…": "can't be
  assigned to all of them"). Those subscribed or told already and oneself
  count as in, not as left out. In the picker a team with nobody left to
  add isn't offered (like people picked already); in the `@` list a
  team nobody of which can see the item is greyed out, like people.
  "Subscribers" when posting at the top leaves out clients while "Visible to clients"
  is unticked, as the picker does for them one by one.
- **Check-ins' "People asked"** is the picker too (decided 2026-11-22,
  `checkins.md`), its clients following "Visible to clients" like "Also
  tell…".
- **Not in:** the API's mentionable list.

## Filtering by a team

Decided with the user 2026-12-02 (GitHub issue #13): staff follow a
subteam instead of everybody. **Status:** built (2026-12-02).

- **The activity** (`/feed/`, a project's activity): "Team" among the
  filters, after the person (`?team=<id>`, a plain select, "All teams"
  the empty default), showing the events whose **actor** is a member:
  what the members did. It combines with the other filters (with the
  person: that person's events if they're a member, else none),
  is remembered and counted like them (`feed.md`, `ui.md`).
- **Only staff**, and only while there are teams (no teams, no field).
  Clients don't get the field: a `?team=` in their address is ignored
  like the other fields they don't have (the feed's "Visible to
  clients"); nothing on the page names a team, and the browser doesn't
  remember it (decided 2026-12-02 by the user, verification round 12:
  `frontend/filters.js` stores only parameters the page has a field
  for). An unknown team shows the field's error and is ignored, like the
  feed's other invalid values; **also after the last team was deleted**
  (found 2026-12-02, verification round 12): staff's `?team=` brings the
  field back (only "All teams" to choose, `team_choices(chosen=)`) with
  its error, so the remembered filter is dropped like other refused
  ones.
- **The members the viewer may know** (`biwak/teams/filtering.py`,
  `team_members()`): everybody for own staff, `known_people()` for
  externals, as wherever teams show; active or not. Not narrowed to the
  project's members in a project's activity: former members' events
  there are the members' too. The entries stay those the viewer sees.
- **API:** `team_id` on `feed/`, `projects/{id}/feed/` and
  `people/{id}/feed/`; an unknown team, and any for clients, is a 400
  as on the to-dos (decided by the user 2026-12-02: a well-formed ID
  naming no team, so not ninja's 422; teams' existence needn't be
  hidden). **CLI:** `biwak feed --team ID` (0.100.0).
- **To-dos** (the to-dos page across projects and a project's, a list
  and its board): "team" after "assigned to" (`?team=<id>`, "All teams"
  the empty default), the to-dos with **at least one assignee among the
  members**, open or completed (`due.in_team()`). It combines with the
  others: with an assignee, assigned to them and to one of the team;
  with "assigned by me", assigned by me to one of the team (as for one
  person, "One assignment both to the assignee and by the person");
  **with "assigned by me" and an assignee**, assigned by me to the
  assignee and one of the team assigned, by anybody (decided 2026-12-02
  by the user, verification round 12: one assignment by me to both
  found only an assignee who's in the team).
  **Across projects a team makes the empty assignee "Anybody"**, as
  "assigned by me" does (`todos.md`): else it would show only my to-dos
  shared with one of them. A list's line says "Team: Design team";
  every team is offered, not only those with members assigned there.
  Remembered where the to-dos page's filters are, not on a list (as
  the assignee).
- **Same rules:** staff only, only while there are teams; a client's
  `?team=` is ignored like the fields they don't have (the to-dos page's
  "visibility") and not remembered; an unknown team shows an error and
  no to-dos, like the to-dos' other unknown values, also when no teams
  are left (found 2026-12-02, verification round 12: a remembered team
  made the to-dos across projects everybody's, the field gone). The members the viewer may know, and
  for externals only where they may know them, per project (as
  `known_assignee()` for one person, `access.md`): a member who left
  the project an external is in doesn't find the to-dos still assigned
  to them there.
- **API:** `team_id` on `todos/`, `lists/{id}/todos/` and
  `…/completed/`; an unknown team, and any for clients, is a 400, like
  another list's group. **CLI:** `biwak todos --team ID`, with or
  without `--list` (0.100.0).
- **Confirmed by the user 2026-12-02:** the labels "Team" and "All
  teams"; a team's page links to no activity or to-dos of its own (the
  filters are enough); in a project's activity, former project members'
  events count too: what matters is that it stays scoped to the project.
- **Not in the palette** (no filter is: the palette offers pages, and
  the filters are on them), nor in mails or digests.

## API and CLI

- Staff list and show teams with their members, own staff create,
  change and delete them (`/api/v1/teams/`, `{name, members: [IDs]}`,
  PATCH replaces the members; externals 403), the CLI `biwak teams
  [show|create|update|delete]` with `--json` and `--members 3,4`. Clients get
  404.
- **`@Team` is only expanded on the web** (decided 2026-11-22): texts
  and assignees sent through the API, the CLI and mail replies don't
  expand it; agents read a team's members and send the people.

## Help

The People chapter: what teams are, that picking one picks its members
now and changing the team later doesn't change earlier picks, where
teams are created and changed; the activity's and the to-dos' filters
by a team in their chapters (Orientation's "Activity", To-dos), the CLI
chapter's `--team`.

## Tests

`biwak/teams/test_teams.py` (operations, pages, palette),
`test_picking.py` (the picker's `data-teams`, the `@` list's JSON, as
staff, external and client), `test_api.py` (API and CLI),
`test_filtering.py` (filtering by a team: pages, API and CLI as own
staff, external and client);
`TeamsTest` in `biwak/test_e2e_people.py` (the picker, "Subscribers" following
the checkbox, the `@` list).
