# API, CLI and agent skills

**Status:** API and CLI built (2026-11-20), each part adds its endpoints
and commands; agent skills in `agent-skills.md` (2026-11-23).

API first: everything the web interface does is possible through the API
(decided 2026-11-20). Conventions copied from Governance and Workbench.

## API

- django-ninja under `/api/v1/`, OpenAPI schema published.
  The schemas' class names are unique across the apps: the OpenAPI
  components are named by them, and one of two `MoveIn` documented
  `todos/{id}/move/` with the files' fields (fixed 2026-11-28,
  verification round 3; `biwak/test_api.py` checks).
- Authentication: personal API tokens (created and revoked by the
  person, read-only or read-write; `biwak/accounts/models.py`, page at
  `/accounts/api-tokens/`), and a browser-based login for the CLI that
  creates one (`/accounts/cli-login/`). Tools running unattended use
  an integration account's tokens instead, made by admins, never
  expiring (`integrations.md`, decided 2026-12-16 by the user, issue
  #15; built 2026-12-17: `/integrations/`, `biwak integrations`, `biwak
  integration-tokens`). Their tokens refuse the personal settings'
  endpoints (403). Tokens count in days, in the
  installation's time zone (decided 2026-12-08 by the user, verification
  round 21): `last_used_on` and `expires_on` (they were `last_used_at`
  and `expires_at`, times; `accounts/0036` kept the data as their days),
  a token works until the end of its `expires_on`, and the day's first
  request writes `last_used_on` and `expires_on` (`last_used_on` plus 30
  days; `APIToken.objects.extend()`), the day's others write nothing,
  so most requests never lock the token's row. Tokens of people whose
  organization requires single sign-on work until the end of the third
  day after the day they were made (`sso.md`). The API's token list
  (`GET tokens/`) and the tokens page show both as days. A request that
  doesn't write its token doesn't wait for a deactivation there: it's
  judged again at its first project lock and its first lock of a
  person's or an organization's row (`locks.check_actor()`: the
  person inactive or the token gone, a 401; a page 403), as the
  operations judge their actor before the locks (`access.md`). An expired token is renewed
  through the browser with the same access, in a terminal, and the
  request sent again; also the look before a change (`core.peek()`,
  found 2026-11-29, verification round 9: `biwak todos obsolete` read
  the 401 as a refusal and said the wrong thing).
- The same visibility rules as the web interface (`access.md`): a
  client's token sees what the client sees. Every item in a response
  carries `visible_to_clients`.
- Every item has its `title` as stored and `shown_title`, as the reader
  reads it: plain text, mentions as "@" and the current name of people
  they may know (`mentions.title()`), "Untitled" for a doc without one
  (decided 2026-12-22 by the user, verification round 39; before, only
  search's). So do the other places naming an item: the feed's and the
  lantern's, folders' breadcrumbs, a doc's versions, check-ins due, the
  to-dos added from text, and `list_shown_title` beside a to-do's
  `list_title`. In lists the people are looked up once per project, not
  per title (`mentions._kept_people()`). The CLI (0.106.0) prints it
  wherever it prints an item's title (`core.title_of()`), the stored one
  from servers without it.
- The conventions are in `biwak/api_conventions.py`: Markdown in, Markdown
  plus `*_html` out; cursor pagination for lists that grow, complete
  responses for short ones; absolute URLs.
- Writes go through the same operations as the pages, so they create the
  same events and notifications. Texts are stripped as the forms strip
  them (`Text` in `biwak/api_conventions.py`): comments, answers, notes,
  messages, docs, descriptions and invitations' messages, so only
  whitespace is empty, as on the pages (found 2026-12-02, verification
  round 12: `biwak comments update` from standard input sent a trailing
  newline, "edited" without a change; all texts decided by the user the
  same day). "Add from text" keeps its whitespace, as its form does.
- Errors (decided 2026-11-21): `{"detail": ...}`; what the schema
  refuses is ninja's 422 list (titles: `Title` in
  `biwak/api_conventions.py`, stripped, 1 to 500 characters; a to-do's
  title that resolving `@Ada` makes longer than 500 is a 400 saying
  "Too long: at most 500 characters. Mentions count with the full name.",
  as the pages' forms say when making labels safe lengthens a title,
  `forms.too_long()`; decided 2026-12-09 by the user, verification round
  23: the model's 400 named the resolved length, the forms a 500. The
  same for every title that's a mention text, creating and changing:
  lists, messages, files, check-in questions and folders resolve `@Ada`
  in their titles, labels made safe, with the same 400
  (`api_conventions.mention_title()`; questions' and folders' decided
  2026-12-13 by the user, verification round 29: questions' were stored
  as sent, folders' only had their labels made safe, `@Bob` staying
  text; a folder made inside a folder resolves them for its parent's
  visibility, which it takes, as docs and files do, `visible_in()`:
  found 2026-12-14 in verification round 30, it went by the request's
  `visible_to_clients`); a doc's title, the heading of its text, as Markdown, cut to
  the field's length as before (copied lists' had their labels made
  safe only until
  2026-12-11: since then they resolve `@Ada` for who sees the copy and
  tell the mentions the list's own title didn't have, decided by the
  user, verification round 25); decided
  2026-12-10 by the user, verification round 24: only to-dos' titles
  went through `resolve()`, the others kept backticks and addresses in
  labels as typed, clients read an address in a visible message's
  title; dates:
  `Date` there, for every date the API takes, in bodies and queries,
  only a string "2026-12-02", not a number, nor a time or an offset,
  which pydantic's lax mode took as a date, `0` as 1970-01-01, decided
  2026-12-02 by the user, verification round 12; times: `Time` there,
  for every time of day the API takes, a check-in's `time_of_day` and
  the settings' `working_from` and `working_until`, only a string
  "09:00" or "09:00:30", not an offset, which was dropped ("09:00+05:00"
  stored as 09:00 in the installation's time zone), nor a number, a 422
  like the dates, decided 2026-12-20 by the user, verification round
  37; documented in the OpenAPI schema with a `pattern`, not `format:
  time`, which RFC 3339 reads with an offset, found 2026-12-21,
  verification round 38), what the
  models refuse (`ValidationError`) a 400 from one handler in
  `biwak/api.py`, 404 where an object's existence mustn't leak.
  Something gone meanwhile (trashed, deleted, moved where the person
  can't see it after the request read it: `ops.Gone`, a group deleted
  meanwhile, a public link for an item trashed meanwhile) is **410
  Gone** with its message (decided 2026-11-29 by the user, verification
  round 8: "it's not really a bad request, just one we do not want to
  honor"; a 400 before, a bare 403 for the public link), **everywhere**
  (decided 2026-11-29 by the user, verification round 9): to-dos and
  lists trashed meanwhile (creating, moving, "Add from text": a 400
  before; archived stays a 400), comments on an item trashed or hidden
  from the person meanwhile, a move to another project of something
  trashed meanwhile (a 404 after rolling back), a client's check-in
  answer to a question made internal meanwhile (a 404), a doc's PATCH
  or a tick after losing access (a 404, or a 200 for a tick that was
  dropped): `refusal()` in
  `biwak/api_conventions.py`, and one handler in `biwak/api.py` for
  what no endpoint answers. What was never visible stays 404. The CLI
  prints it like every error ("410: …").
  A refused request changes nothing: every error answered rolls the
  request's transaction back (`API.on_exception()`; ninja answers inside
  the view, where `ATOMIC_REQUESTS` alone commits). A NUL character in a
  text is a 400, `"archived": null` too (verification round 2,
  2026-11-28: a 409 lifted a doc's read-only option, a 500, an
  "unarchived" event on a project never archived), and `null` for a
  text (`content` of messages and docs, `description` of files: "Leave
  out what doesn't change instead of sending null."; decided 2026-11-29
  by the user, verification round 5: it emptied the text). A check-in's
  `"paused": null` too (2026-11-29, verification round 6: ignored while
  the other fields' nulls were refused), and any field of `PUT
  me/notifications/` but the ignored `weekly_todos` (2026-12-21,
  verification round 38: taken as unchanged; the CLI never sends null
  there). The CLI repeating a
  request after logging in again sends its files from their start (they
  were uploaded empty).
  Empty uploads are a 400, as the pages' forms refuse them (decided
  2026-11-28 by the user, verification round 2).
  A refusal without a text of its own (an operation's bare
  `PermissionDenied`) says "You may not do this." (decided 2026-11-28 by
  the user, verification round 2: it answered `{"detail": ""}`).
  A refusal saying what to send to go ahead (`confirm`,
  `show_to_clients` of the moves and of the visibility switch,
  `visible_to_clients` in a project without clients) also answers
  `send`, a list of `field`, `value` and `reason` (`Refused` and `ask()` in `biwak/api_conventions.py`), so
  that the CLI names its own options instead of the fields ("Add
  --confirm to move anyway.", "Leave out --clients."; `request(options=)`
  in `cli/biwak_cli/core.py`; decided 2026-11-28 by the user,
  verification round 2).
  What the schema refuses (422) the CLI names by the command's options
  and arguments too (`--due: Input should be a valid date…`, not
  `due_on: …`; `NAME: …` for `people rename`): the running command's
  parameter of the field's name, also without `_id` or `_on`
  (`time_of_day` is `--time`, `due_on` `--due`), and `request(fields=)`
  where a command calls a field something else (`days` is `--shift`;
  `_names()` in `cli/biwak_cli/core.py`; decided 2026-11-28 by the user,
  verification round 3). A field no parameter names keeps the API's name.
- Projects and members as on the web (`create_project()`,
  `joinable_projects()` in `biwak/projects/operations.py`): staff create
  projects (the creator becomes a member, no event); admins list
  (`GET /api/v1/projects/joinable/`) and join limited projects they're
  not in (`joined` says whether it did: `biwak projects join` says
  "Already a member of Website." like the page, decided 2026-11-29 by
  the user, verification round 8; `projects --discover`, `--joinable`
  and `--all` are other lists, one at a time, a usage error instead of
  ignoring one, found then); own staff list the all-access projects to discover
  (`GET /api/v1/projects/?discover=true`, `projects-overview.md`); `DELETE /api/v1/projects/{id}/members/{person_id}/` removes a
  member, own staff only, themselves included (clients and externals get
  403, for themselves too: nobody leaves, decided 2026-11-22,
  `organizations.md`).
- Cursors (fixed 2026-11-28): the position of the last row in the
  list's whole ordering (`paginated()` in `biwak/api_conventions.py`),
  so rows leaving or joining earlier pages (a to-do completed, a message
  trashed while reading) neither skip nor repeat others; before, ninja's
  cursor took the first ordering field and an offset. The answers keep
  `next`, `previous` and `results`; cursors from before are refused
  with 400 ("Invalid cursor."), the next run starts again. Reordering
  (positions renumbered) can still repeat or skip the rows it moves.
  The ordering's fields are never null (coalesced annotations). The
  condition bounds the first field by the cursor's value too, where an
  index scan starts, as `cursors.older()` does for the pages (decided
  2026-12-08, verification round 21: the API's feeds and lantern read
  every row above the cursor). What a list was read with besides the
  request's parameters goes into its links (`paginated(params=)`: the
  message board's order, decided 2026-12-09, verification round 22).
- Events without an actor (`"actor": null`: Biwak itself, marking a
  stale to-do obsolete, the importer) are named "Biwak" in the CLI, as
  on the pages; the skills say so (fixed 2026-11-28, CLI 0.76.0; older
  CLIs crash on them in `feed` and `lantern`, `MINIMUM` stays: updating
  helps them as much). `todos show` too for a completion by nobody (it
  said "somebody"; decided 2026-11-28 by the user, verification round 2).
- No webhooks (decided 2026-11-22: no use case now; confirmed
  2026-12-16 by the user, issue #16): Workbench's newsletter outreach,
  which had Basecamp's `todo_completed` webhook, polls `GET todos/{id}/`
  for its open to-dos in its scheduled task instead, and a webhook would
  make nothing happen sooner. Specified before building when an
  integration needs events in real time: subscribing per project or
  list, the kinds of events (at least a to-do completed and reopened, a
  comment created), signing the payload, retries and a delivery log (as
  the outbox's), and visibility (only what the token's person sees).

## CLI

A Python package in `cli/` (`biwak_cli`), the command is `biwak`:

- Every part adds its commands to its area's module in `cli/biwak_cli/`
  (`todos.py`, `projects.py`, ...; a new one is imported in
  `__init__.py`), registered on `core.py`'s `cli`; what several areas
  share is in `core.py` (split by area like Workbench's `wb`, decided
  2026-11-23). Human-readable output by default, `--json` for scripts and agents, `[clients]`
  marking what clients can see, for staff only (decided 2026-12-13 by
  the user, verification round 27: a client's CLI leaves it out, as the
  pages do; `--json` keeps `visible_to_clients`). The API's answers to
  the CLI say whether the person is a client (`X-Biwak-Client: 1` or
  `0`, `biwak/cli_version.py`), which `core.clients()` follows. Nor does
  a client's CLI warn "Clients can see this …" on stderr (decided
  2026-12-13 by the user, verification round 28): `core.warn_clients()`
  after a request, so the header is known; `--visible`'s warnings come
  after the response (a refusal says nothing more).
- Lists with cursor pagination are read page by page (`paginate()` in
  `cli/biwak_cli/core.py`): complete, or up to `--limit` where a command
  has one; `--json` prints the list. `biwak messages --project` too
  (decided 2026-11-28 by the user, verification round 2: it read one
  page and printed the page object; the from-mail skill reads it so).
  It follows `next` with all its parameters, not only the cursor
  (decided 2026-12-09, verification round 22, CLI 0.101.4: the board's
  order changed between pages repeated messages).
- The server checks the CLI's version (`biwak/cli_version.py`, header
  `X-Biwak-CLI`) and refuses CLIs older than `MINIMUM`, except
  revoking the current token (`DELETE tokens/current/`, `biwak logout`;
  decided 2026-11-29 by the user, verification round 5: an old CLI got
  a 426 and the token stayed valid); bump `cli/pyproject.toml` with new
  commands. `MINIMUM` is 0.94.0 (2026-11-29, verification round 9):
  older CLIs merge projects without the plan's key and are refused over
  and over (`merging-projects.md`); 0.87.0 before (decided 2026-11-29
  by the user, verification round 7): older CLIs and the skills they
  install don't find the all-access projects one isn't in (`projects
  --discover`, `projects-overview.md`).
- Times are shown in the installation's time zone (`TIME_ZONE`), which
  the server names in `X-Biwak-Time-Zone` on its answers to the CLI;
  `when()` in `cli/biwak_cli/core.py` converts the API's UTC timestamps
  (the machine's zone where a server doesn't say). Decided 2026-11-28 by
  the user, verification round 2: the CLI cut the UTC timestamps
  (`[:16]`), so a check-in's "Next" was UTC beside its local time of
  day. The installation's, not the machine's: the pages, the check-ins'
  times of day, the working hours and the feed's days are all in it,
  and a CLI on a server or abroad shows the same times as the pages.
  `--json` keeps the API's timestamps.

### The rules

The same as the other apps' CLIs (`gov`, Governance; `wb`, Workbench),
decided 2026-11-22 (`cli-style.md`):

- **One group per thing, in the plural:** `biwak todos`, `biwak lists`,
  `biwak messages`, `biwak docs`, `biwak files`, `biwak folders`,
  `biwak checkins`, `biwak links`, `biwak members`, `biwak projects`,
  `biwak people`, `biwak teams`, `biwak bookmarks`, `biwak invitations`,
  `biwak checklists` (an item's boxes, `editor.md`), `biwak comments`
  (an item's; editing and deleting one's own, `core.md`; `comments
  create --item ITEM TEXT [--attach FILE]` on any item that has
  comments, through `GET items/{id}/` for its project and visibility,
  decided 2026-12-21 by the user, verification round 38: only `todos
  comment` commented, on to-dos alone, and the from-mail skill proposed
  it for messages),
  `biwak public-links`, `biwak forwarded`, `biwak orgs`, `biwak devices`
  (push notifications', `web-push.md`).
- **The group alone lists** (`invoke_without_command`, as `gov
  proposals`); what it lists by is an option, needed only for listing:
  `biwak todos --mine --due overdue`, `biwak todos --list LIST`, `biwak
  lists --project ID`, `biwak subscriptions --item ID`, `biwak comments
  --item ID`. Groups with
  nothing to list without an item (`docs`, `folders`, `reactions`,
  `items`) show their help.
- **Subcommands are verbs**, the same words across groups: `show`,
  `create` (not `add`, `new` or `post`), `update` (not `edit`), `delete`,
  and the group's own (`todos complete|reopen|assign|comment|move`,
  `lists copy|archive|unarchive|add-from-text`, `messages pin`, `files
  upload|replace|download|move|trash`, `folders move|order`, `docs read-only|tell|versions|restore-version` (a doc's versions, staff, CLI 0.90.0 (0.89.0's `biwak versions`); nested in `docs`, decided 2026-11-29 by the user),
  `checkins answer|due|pause|resume|mail`, `members add|invite|remove`,
  `projects join|archive|unarchive|merge`, `orgs merge|move`, `people
  activate|deactivate|reset-sign-in|rename`, `invitations resend|withdraw`,
  `forwarded file`, `devices test|delete`).
- **Actions on any item** go to the group of what they make:
  `subscriptions add|remove ITEM`, `public-links create|delete ITEM`,
  `reactions create ITEM`, `bookmarks create|delete`, `items move ITEM`.
  What any item has goes to `items` too: `items history ITEM` (staff,
  decided 2026-11-28 by the user, verification round 3) and
  `items show-to-clients|hide-from-clients ITEM` (the visibility switch,
  named as its entries in the "More" menu; showing an internal item asks
  first as the page does, `--show-to-clients` goes ahead, decided
  2026-11-28 by the user, verification round 3; `biwak lists create PROJECT
  TITLE [--description] [--visible]` too, decided 2026-11-28 by the user,
  verification round 3: the API had them, the CLI didn't). `items trash
  ITEM` and `items restore ITEM [--show-to-clients]` (restoring what
  clients didn't see into a place they see asks first, as the API does;
  decided 2026-11-29 by the user, verification round 5: the API had
  them, the CLI didn't). What's in a project's trash is `biwak trash
  --project ID` (staff, the API's `projects/{id}/trash/`: what was
  trashed by itself, not what went with its list or folder; decided
  2026-11-29 by the user, verification round 6, CLI 0.89.0): one command
  for the place, the items in it restored with `items restore`.
- **Top level** only what isn't a thing: `login`, `logout`, `me`,
  `search`, `feed`, `lantern`, `away`, `settings`, `notifications`.
- **No aliases** for old names: `MINIMUM` refuses older CLIs instead.

## Agent skills

In `agent-skills.md` (decided 2026-11-23, postponed before): triage,
a mail into a to-do or message, a project's weekly summary, handover.
One-off work like activating imported people stays a script on top of
the API and the CLI (`activation.md`); templates are in the app, not a
skill (`templates.md`).
