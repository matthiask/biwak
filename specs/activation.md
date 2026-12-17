# People: inviting, activating, deactivating, resets

Who gets into Biwak and who leaves: inviting people (several at once),
the invitations still waiting, activating people the importer created
inactive, deactivating people who left, and resetting someone's
sign-in. Organizations, the People page and externals are in
`organizations.md`; sign-in in `access.md`.

**Status:** built (2026-11-21; people who left 2026-11-22; the personal
message 2026-11-29; staff managing externals 2026-12-02, CLI 0.101.0).

## Who may (decided 2026-11-21)

Integrations, the accounts of tools, are admins' alone: deactivating
and activating them, on `/integrations/<id>/` or through the API's
`integrations/` endpoints, revokes their tokens (`integrations.md`,
decided 2026-12-17 by the user, issue #15). They have no sign-in to
reset and aren't in `what_is_left()`. The People pages' and `people/`
endpoints' activating and deactivating refuse them ("Newsletter
outreach is an integration: manage it on its page.", decided
2026-12-17 by the user, verification round 34).

**Admins manage staff, staff manages externals, and staff manages
clients** (decided 2026-12-02 by the user, verification round 12;
`access.md`, "Who manages people"). One split for inviting, activating,
deactivating, renaming, resets and invitations
(`activation.can_change()`): own staff for clients and externals
(staff of external organizations or of none); admins also for own staff
and admins; clients and externals never (`can_manage_members()`: the
forms offer everybody, whom externals mustn't learn about). Until
2026-12-02 admins alone changed externals. Putting
people into the own organization is for admins too (an external one
was too until 2026-12-02, `organizations.md`, "Managing"), and
only who fits an organization's kind goes into it: clients into client
organizations, staff into external ones (`organizations.md`, decided
2026-11-28). Several people at once with someone the actor may
not change is refused as a whole. Pages answer 404 to clients and
externals and 403 to staff for somebody they may not change; the API 403
to both. The operations decide again on the people read under their
locks: made own staff or admin meanwhile, activating, deactivating and
resetting the sign-in show "You may not change …: only admins change
your own staff." on the page (found 2026-12-02, the risks of
verification rounds 12 and 13: a 500), the API's 403. An account
deleted meanwhile (its invitation withdrawn) is refused with "The
account of Dora Example was deleted meanwhile." (`DeletedMeanwhile`, as
moving them): activating's form says so, deactivating and resetting
the sign-in go to `/people/` with it as the error message (their page is
gone), the API answers 400, several people at once too (found
2026-12-03, verification round 14: a 500, or "has been deactivated");
so is adding them to a project (`add_member()`, found 2026-12-03, the
risks of verification round 14: it said "has been deactivated").

## Inviting

The form is `biwak/projects/invitations.py` with `frontend/invite.js`;
`invite_people()`, `invite()`, `resend_invitation()` and
`withdraw_invitation()` are in `biwak/projects/operations.py`.

- **One flow, two entry points** (decided 2026-11-21): "Invite people"
  on `/people/` (staff choose the projects; also in the palette there)
  and "Invite by email" on a project's people page (that project chosen),
  the same form.
- **A row per person:** address, name (required, decided 2026-11-29 by
  the user, verification round 9: two nameless people of one
  organization read the same "Someone at …"; also in the new project's
  rows, `POST invitations/`, `members/invite/` and the CLI; "Enter
  their name." in the API and the new project's rows), organization (suggested from the
  domain by `for_new_person()`, empty means the domain's; a name that
  doesn't exist asks "Create …?", created only when the round is saved,
  `organizations.md`; rows naming the same new one go into it together,
  verification round 4, 2026-11-29: the second row was a 500; rows
  giving one new organization both a client and staff disagree: "Brand
  New Ltd can't have both clients and staff." on each, nothing saved,
  decided 2026-11-29 by the user, verification round 5,
  `invitations.BaseInviteRows.clean()`) and staff or client (for
  everybody inviting since 2026-12-02, decided by the user, verification
  round 12: own staff invite staff as externals, into an external
  organization or none; staff at the own organization's domain or into
  it are admins', "Only admins invite your own staff." and "Only admins
  add people to your own organization."; staff at the own
  organization's domain also when naming another organization, decided
  2026-12-02 by the user, verification round 13; before, the choice was
  admins'). **Filled in
  from the address** (decided 2026-11-22): on leaving the address field
  the row shows the domain's organization (`for_new_person()`, free-mail
  domains fill nothing, an unknown domain leaves it empty), and sets the
  role, which follows the organization's kind (stored,
  decided 2026-11-28): the own organization's domain staff, an external
  organization's staff (external, also while nobody belongs to it yet),
  a client organization's client. A domain's organization the person
  wouldn't fit in their role isn't taken when the field is left empty. Only
  while the inviter hasn't changed those fields in that row; without
  JavaScript the server still takes the domain's organization when the
  field is empty. `invite_address()` (`/people/invite/address/?email=`,
  JSON `{organization: {id, name} | null, role: "staff" | "client" |
  null}`, 403 like the form, the organization only where `can_touch()`:
  the own organization's domain answers neither to others than admins;
  the role for everybody inviting since 2026-12-02, an external
  organization's suggested to own staff again); `invite.js` remembers the
  fields changed by hand per row, and rows without the role (the new
  project's, which invite clients) take no organization the lookup
  answers with "staff". Three rows
  without JavaScript, the first required, at most 50; an address twice is
  an error of the second row.
- **Filled in from a person** (decided 2026-11-29 by the user: names
  stay required, but the inviter shouldn't have to type one the system
  knows): an address that is somebody's account (exact, ignoring case)
  fills in their name, organization and role instead of the domain's,
  when the inviter may know them: in
  `known_people()` (`organizations.md`, `access.md`) and seeing their
  address (`shows_email()`), `invitations.known_person()`. Only own staff
  invite, who know everybody and see every address on the People page,
  so for them that's every account: members of all-access projects,
  invitations waiting, people waiting to be activated, people who left
  (whose row then says "activate them first"); clients and externals,
  who could know fewer, can't invite. Somebody the inviter may not know
  is answered exactly like an unknown address (the domain's
  organization), so the lookup can't probe addresses; it answers one
  address, never a list, and isn't rate-limited: it tells the inviter
  nothing the People page doesn't. `invite_address()` answers `name`
  too (null for an unknown address or a person without a name, whose
  name the row has to give) and `staff_label`, the staff choice's label
  for them: "Staff" for own staff, whose role it is, also where the
  form says "Staff (external)" (staff who aren't admins), null
  otherwise; the row sent back with an error in another row says it too
  (`invitations.staff_label()`; decided 2026-12-02 by the user,
  verification round 13: a colleague's row said "Staff (external)").
  The name is filled in only into an empty
  field or one the script filled, so a typed name stays and another
  address takes the filled one away again; filled fields are ordinary
  fields, changed like typed ones. The account keeps its name and
  organization either way ("Their name" below). On the invitation page's
  rows, "Invite by email" and the new project's rows (`invite.js`). The
  API (`POST invitations/`, `members/invite/`) and the CLI fill in
  nothing: they keep requiring the name.
- **The projects:** one set for all rows, those the inviter can open and
  not archived, with one "Only what concerns me / Everything" choice
  for the round, stored per project. The API's
  `projects/{id}/members/invite/` refuses an archived project too (400,
  verification round 2, 2026-11-28: it invited and mailed). The
  projects are read again under their locks (`ops.lock_projects()`,
  one lock per project, `access.md`):
  one archived after the form or the API read it refuses the round,
  "Website was archived meanwhile." on every row, a 400 (found
  2026-11-29, verification round 9: they were invited into it).
- **All or nothing:** errors per row (the address of somebody who left,
  "activate them first", staff invited by a non-admin, an organization
  the inviter may not touch, a name over 200 or an address over 254
  characters: found 2026-11-29, verification round 7, a 500 in the API
  and for addresses on the pages). Own staff invited by a non-admin are
  refused with "Only admins invite your own staff." (2026-12-02).
- **People waiting to be activated** (imported, inactive, no `left_at`;
  decided by the user 2026-11-28, verification round 1) are activated
  by inviting them, by whoever may activate them (waiting own staff by
  admins only, waiting externals by staff too since 2026-12-02), added to the projects and sent the invitation like
  activating with the mail (`activation.mail_invitation()`: naming all
  the projects they're in, not to bounced addresses). People who left
  still need "Activate…" first. Somebody who started waiting after the
  round chose its locks (an import bringing them back meanwhile) is
  refused on their row with "Somebody else is changing this right now.
  Please try again in a moment.": their projects aren't locked (found
  2026-12-03, the risks of verification round 14: a `LockOrderError`).
- **The mail:** one per person after the commit, naming the one project
  ("Ada invited you to Website") or, with several, "Ada invited you to
  Biwak" with a line per project. People who already have an account are
  added and get the "added to" mail (`notifications.md`, "Who gets
  told", built 2026-11-29, verification round 9), no invitation; their
  organization doesn't change. **Their row creates no organization**
  (decided 2026-11-29 by the user, verification: a new one typed in it
  was created, empty): only rows creating a person create theirs, and
  the page says "Cleo Example has an account already and stays with
  Example Client Ltd." (or "stays without an organization") for a row
  naming another one. **Their name** (decided 2026-11-29 by the user,
  verification round 7: the name was dropped silently): a row's name
  fills in an account without a full name, when the inviter may change
  it (`activation.can_change()`, the split of "Edit the name…"); else
  the account keeps its own and the page says "Kept Cleo Example's
  name." An account without a name the inviter may not name stays
  without and the page says why: "Only admins name your own staff:
  sam@example.org stays without a name." (decided 2026-11-29 by the
  user, verification round 8: "Kept …'s name." for no name; staff
  name clients and externals, admins everybody, so only own staff named
  by staff; the words since 2026-12-02). The
  API's `invitations/` answers `name_given` (`set`, `kept`, `refused`
  or null), `biwak invitations create --name` says "Kept …'s name."
  (CLI 0.91.0) or the same why (CLI 0.93.0); `members/invite/` fills it
  in the same way and answers `name_given` too, `biwak projects members
  invite` saying the same (verification round 9). `biwak invitations
  create` takes a `--name` per address, in the same order (CLI 0.95.0).
  Decided on the person read again under their row's lock, as "Edit the
  name…": named or made own staff meanwhile, kept or refused; an
  account deleted meanwhile refuses its row with "The account of … was
  deleted meanwhile." (found 2026-12-03, verification round 14). Every
  person with an account is read again so and checked again as before
  the locks: deactivated meanwhile, the row is refused with "This person
  has been deactivated: activate them first." instead of being taken for
  somebody waiting and activated again (found 2026-12-04, the risks of
  verification round 15). Their rows are locked before any new person's
  organization (`lock_access()`'s order, people before organizations:
  found 2026-12-04, verification round 16, a deadlock with a merge of
  that organization).
- **Meanwhile:** a new person's organization merged or deleted after the
  form read it refuses their row with "Example Ltd was merged into
  another one or deleted meanwhile." (found 2026-12-04, verification
  round 16: a 500 on the invitation page and "New project"). The same
  new address invited twice at once (any case): the second invitation
  adds the person the first one made, as somebody who has an account
  (the "added to" mail, no invitation; decided 2026-12-04 by the user,
  verification round 16: a 500 before). An invitation locks all its
  addresses (`accounts.operations.lock_addresses()`: advisory locks,
  ignoring case, sorted, `locks.lock_values()`) before anything else,
  on the invitation page before the new organizations' names, in "New
  project" before the project; whoever comes second finds the account
  (decided 2026-12-04 by the user, verification round 17: two
  invitations of the same two new addresses in opposite orders
  deadlocked at the email index, a 500). On the invitation page the
  people with an account are read under them: invited by somebody else
  meanwhile, their row creates no organization and the page says
  "… has an account already and stays with …" as for anybody with one
  (found 2026-12-04, the risks of verification round 17: it said
  nothing). Withdrawing an invitation takes the address's lock first
  too: it waits for such an invitation and withdraws what it made, or
  goes first and the row invites somebody new, into the organization
  it names (found 2026-12-05, the risks of verification round 18:
  withdrawn in between, the person was created anew without it). A new
  organization the page saw free and somebody created
  meanwhile refuses its row with "Beta Ltd was created meanwhile: pick
  it." (decided 2026-12-04 by the user, verification round 17: a 500).
- The new-project modal invites from its rows the same way, filled in
  from the address too, without a role (`organizations.md`, decided
  2026-11-22).

### Personal message

Decided 2026-11-29 by the user (GitHub issue #5: "For example to
explain that we're moving away from some other to-do management
project"); built the same day.

- **One per round:** an optional "Personal message" on every invitation
  form (the invitation page and a project's "Invite…", below the rows;
  the new project's invite rows, below them), for all the rows of the
  round; `message` in `POST invitations/` and `POST
  projects/{id}/members/invite/`; `--message` in `biwak invitations
  create` and `biwak members invite` (CLI 0.96.0). In the new project
  the invite rows get it, and the people and staff ticked there in
  their "added you" mail (decided 2026-11-29 by the user, verification
  round 10; before, building it, only the rows did); its help says so
  there.
- **Plain text**, its line breaks kept, no Markdown: a plain textarea
  without the Markdown toolbar and mentions; the HTML mail escapes it.
  Blank space around it is dropped, a blank message is none. At most
  **2,000 characters** (`operations.MESSAGE_MAX_LENGTH`): longer is the
  form's error, the API's 400 "The personal message has at most 2000
  characters.", nobody invited.
- **In the mail,** quoted above the usual text: "Ada Example wrote:",
  then the message, each line after "> " (plain-text mails), the
  surrounding words in the mail's language, the message as written
  (`operations.quoted()`). Named as the invited person may
  see names (`reading_as()`, like the rest of the mail).
- **Stored with the invitation** (decided building it):
  `User.invitation_message`, next to `invited_by` and `invited_at`, set
  for the people a round creates and for people waiting to be activated
  whom it activates and mails. "Resend" sends it again, still "Ada
  Example wrote:" naming who invited them (`invited_by`), also when
  somebody else resends. Audited like the other columns of
  `accounts_user` (the trigger takes the whole row; not a secret).
- **Cleared when the invitation ends:** at the first sign-in
  (`accounts/signals.py`), activating (with `invited_by` and
  `invited_at`: "Activate with the mail" sends the invitation without a
  message, as the old invitation is forgotten), deactivating (which
  withdrawing does when the account stays) and with the account when
  withdrawing deletes it.
- **People with an account** (decided building it, as recommended):
  the "added you" mail of the round quotes the message the same way
  (escaped in its HTML part); it isn't stored for them. Somebody still
  invited from an earlier round (never signed in) gets this round's
  message stored instead, with this round's inviter and time as
  `invited_by` and `invited_at`, so that "Resend" quotes it with its
  author's name (decided 2026-11-29 by the user, verification round 10:
  a new round's message replaces a stored one; the inviter and time
  follow, decided building it, as activating with the mail sets them);
  a round without a message keeps the stored one. The label stays
  "Persönliche Notiz", and the message isn't shown in the lists of
  invitations (decided 2026-11-29 by the user).

## Invitations

- **An invitation** is a person who was invited (`User.invited_by`,
  `invited_at`, set by `invite()`) and has never signed in
  (`User.objects.invited()`). Marked "Invited, not signed in yet" with
  who and when on the project's people page, `/people/` and the person's
  page; `/people/?invited=1` lists them oldest first. The mark is for own
  staff only (clients and externals don't learn who invited whom); Resend
  and Withdraw follow the split above (`can_manage_invitation()`: staff
  for clients and externals, admins for everybody, decided 2026-11-21,
  externals 2026-12-02),
  on the pages, the API and the CLI. Both decide on the person read
  again under their locks (`_invitation_again()`; found 2026-12-02,
  verification round 13: an account whose owner signed in meanwhile was
  deleted): signed in or withdrawn meanwhile, "Dora Example isn't
  invited anymore: they signed in, or the invitation was withdrawn,
  meanwhile." (the page's error message, the API's 400), made own staff
  meanwhile "Only admins manage invitations of your own staff.".
- **Resend** sends the mail again from the person resending, naming the
  projects they're in now (not archived); "Sent again."; no limit
  (decided 2026-11-21); `invited_by` and `invited_at` stay. **Not to
  somebody in no project** (none that isn't archived; decided 2026-11-28
  by the user, verification round 2), like activating with the mail:
  `resend_invitation()` refuses (`InvitationError`: the page's error
  message, the API's 400, the CLI's message) "Dora Example isn't in any
  project, so the invitation mail would name none: add them to a project
  first.", and the pages don't offer "Resend" then
  (`can_resend_invitation()`). **Not to an address that bounced**
  (`mail_undeliverable_at`; decided 2026-11-28 by the user, verification
  round 3: it said "Sent again." and the mail went to the outbox):
  refused the same way, "Mail to dora@example.net bounced: no invitation
  mail was sent.", as activating with the mail says; "Resend" stays
  offered.
- **Withdraw only what inviting created** (decided 2026-11-28 by the
  user, verification round 2): `User.created_by_invitation`, set by
  `invite_people()` when it creates the account. People activated with
  the mail (imported, or waiting and invited) count as invited until they
  sign in too, but get "Deactivate…" instead of "Withdraw…" on the
  invitation's row (their page has its own); withdrawing them is a 404 on
  the page and a 400 in the API ("deactivate them instead"), and
  `invitations/` says `withdrawable`, for who asks, as the pages
  (`can_withdraw_invitation()`: staff clients' and externals', admins
  everybody's;
  decided 2026-11-28 by the user, verification round 3: it was
  `created_by_invitation` alone). The migration's backfill marks an
  account the invitation's when the audit log's insert of it has
  `invited_at` (only inviting creates accounts with it), and, for rows
  older than the audit log, when it's invited and the import didn't
  create it (no `Person` mapping).
- **Withdraw** (staff, only before they signed in, asking first):
  removes them from all their projects, also those the withdrawing
  person can't open (decided 2026-11-21: "withdrawing is
  withdrawing"), recorded as
  "removed", the "added" events stay. The account goes when nothing
  refers to it (comments, items, events, files, links, assignments,
  check-ins asking them, mentions, reactions; not their teams, which
  the deleted account leaves, round 2), decided after removing
  them from the projects, which unassigns them from the open to-dos
  there (consistent, verification round 1, 2026-11-28: open assignments
  alone don't keep the account; `_referred_to(leaving=)` for the
  question); when something does, it
  stays deactivated (decided 2026-11-21: through
  `activation.deactivate()`, so sessions, API tokens and calendar links
  go too). A deleted account's invitation waiting in the outbox for a
  retry is given up (fixed 2026-11-28, verification). The question says which happens and names the projects the
  withdrawing person can open, counting the others ("2 projects you
  can't open"; confirmed 2026-11-21: admins see every project anyway);
  the API answers `removed_from` (those IDs),
  `removed_from_others` (the count), `deleted` and `deactivated`.

## Activating

The importer creates clients and externals inactive on purpose, so
nobody gets mail or a sign-in before someone decides; own staff active
in Basecamp are created active (decided 2026-11-22,
`import-basecamp.md`).

- Sets `is_active`; memberships, subscriptions and assignments made by
  the import stay. **Subscribes them to the open to-dos assigned to
  them** that they see (`subscribe_assigned()`, decided 2026-11-29 by
  the user, verification round 4: "if they are assigned they have to
  receive updates"; the import brings Basecamp's subscribers, often not
  the assignees), explicitly, like assigning; trashed ones too, so
  restoring one finds them subscribed (decided 2026-11-29 by the user,
  verification: restoring subscribes nobody). "Activate…" said so (decided
  2026-11-29 by the user, verification round 5); since 2026-12-13 (decided
  by the user, `ui.md`, "Copy") it says only "They can sign in again.". Completed to-dos stay as
  they are. The questions they're asked stay as they were
  (`checkins.md`). Already active people are skipped quietly.
- **The mail is optional** (decided 2026-11-21, a checkbox, off by
  default): the invitation mail above, naming the projects they're in,
  through the outbox; `invited_by` and `invited_at` are set then, so they
  show as invited until they sign in. Not to addresses that bounced
  (`mail_undeliverable_at`): they can be activated, the page says the
  mail wasn't sent, and they aren't marked as invited. Activated
  without the mail (or with it to a bounced address), `invited_by` and
  `invited_at` are cleared: an earlier invitation, withdrawn by
  deactivating, doesn't come back under "Invited" with "Resend" (decided
  2026-11-29 by the user, verification round 6).
- **Not with the mail for somebody in no project** (none that isn't
  archived; decided by the user 2026-11-28, verification round 1): the
  mail would name none, so `activate()` refuses (`ActivationError`, all
  or nothing: the page's form error, the API's 400, the CLI's message)
  "Dora Example isn't in any project, so the invitation mail would name
  none: invite them to a project instead, or activate them without the
  mail." Inactive people can't be added to a project, inviting them to
  one activates them and sends the mail naming it (decided 2026-11-28 by
  the user, verification round 3: it said "add them to a project first").
  Without the mail it works; bounced addresses get no mail, so they
  aren't refused.
- No event in the feed (it isn't about a project); the audit log records
  the change.

## People who left

Decided 2026-11-22: "inactive" meant two things, people waiting to be
activated after an import and people who left, and the People page
couldn't hide one without the other.

- **`User.left_at`**, a date: set by deactivating (below), cleared by
  activating again. The importer sets it (`_people_who_left()`,
  `activation.mark_left()`) for people Basecamp no longer has: it reads the account's people once per run (`/people.json`,
  paginated; only its `User` entries count: it also lists removed people as
`Tombstone`, people from outside as `Outsider` and placeholders, checked
against a real account 2026-11-22) and whoever was imported from it
  (creators, commenters, assignees, subscribers, in this run or an
  earlier one) but isn't among them has left (the date: the run's).
  Everybody imported counts, not only the people met in this run
  (decided 2026-11-28 by the user, after an interrupted run's restart
  skipped the message somebody had commented on, so she stayed
  "Inactive": later runs don't read the comments of unchanged
  recordings). This assumes one Basecamp account per installation. People still in the account who are inactive in Biwak aren't
  touched (they wait to be activated).
- **The People page** shows the active people by default ("Active",
  invited people included; decided 2026-11-23 by the user, before
  that everybody who hadn't left), imported people waiting to be
  activated under "Inactive". A filter "People who left" (a query parameter like
  the page's other filters) lists the others, marked "left on 3 Mar
  2025"; their pages stay reachable.
- **Activating** doesn't offer people who left among the imported
  ones waiting; they can still be activated from their own page (which
  clears `left_at`).
- **Everywhere else:** names, marks and assignments on old
  to-dos, messages and comments stay, shown as inactive.
- API: `left_at` on people, the people list's `left` filter; CLI
  `biwak people --left`.
- **Decided 2026-11-22** (confirmed by the user): the importer marks
  only people inactive in Biwak without `left_at` (active people and the day already set stay;
  a dry run reports who would be marked, people it would create too);
  "Inactive" (`?inactive=1`, the API's `inactive`, `biwak people
  --inactive`) lists only people waiting, not those who left; the
  "People who left" list has no "Activate…", by organization and name
  like "Inactive" (all the People page's filters group like "Active",
  decided 2026-11-28, GitHub issue #3);
  `left_at` is on the people list's answers (`AccessOut`, own staff), not
  on every person in the API. The filter isn't remembered: the page's
  other filters aren't either (`data-remember` is for to-dos, the feed
  and the lantern).
- **Back in Basecamp** (decided 2026-11-22 by the user): people with
  `left_at` who are among the account's people again get it cleared by
  the importer (`activation.clear_left()`, inactive people only), and
  the report lists them ("Back in Basecamp: …", a dry run too without
  writing). They wait to be activated then. Only a date the importer
  set (decided 2026-11-22 by the user): `User.left_in_basecamp`, set
  with it by `mark_left()` and cleared with it; deactivating in Biwak
  sets the date without it, and that date stays whatever Basecamp lists.
- **Their own page** says "left on 3 Mar 2025" (instead of "inactive")
  to own staff, not to clients or externals (decided 2026-11-22 by the
  user; `decorate()`'s `show_left`, the same check as the filter).

## Deactivating

- Clears `is_active`; refused for oneself (not offered) and for the last
  active admin (an error on the page, 400 in the API). The rows of the
  people and of every active admin are locked first, in the order of
  their IDs (`lock_with_admins()`), so two requests can't each deactivate
  an admin the other counted on. People who left already are skipped
  quietly.
- **People waiting to be activated** (inactive, no `left_at`) can be
  deactivated too (decided 2026-11-28 by the user, verification round
  2): they get `left_at` and move to "People who left" without ever
  being activated (`activation.deactivatable()`). "Deactivate…" is on
  their page, their row under "Inactive" and in the palette; the API and
  the CLI take them too. The question says they move to the people who
  left. That's enough: the Django admin offers nothing for them, since
  "is active" is unticked already (decided 2026-11-28 by the user,
  verification round 3).
- **Ends access at once:** sessions (`UserSession.end()`), API tokens,
  calendar links and push devices (decided 2026-11-28) are deleted; open websockets close through
  `sso.session_alive()` after `live.check_access(user=…)` told them to
  check. Again after the commit (`end_access_now_and_after_commit()`, as
  `sso.enforce_required_now_and_after_commit()`), so what other requests
  made meanwhile goes too. What it deletes is locked before anything
  else (`locks.lock_sign_in()`, decided 2026-12-08 by the user,
  verification round 20; resetting the sign-in too): a request of
  theirs with an API token finishes first, one waiting for the
  deactivation is refused (401) (`access.md`, "People's access"). What
  their own requests make of their sign-in (an API token, a calendar
  link, a push device) locks the same rows and then their row, and is
  refused when they're inactive (`accounts.models.lock_active()`,
  `PermissionDenied`; decided 2026-12-08 by the user, verification round
  21: a calendar link made by a request that waited for the
  deactivation survived its after-commit run and worked again once they
  came back).
- Keeps everything they did and what points at them: memberships,
  subscriptions (no mail goes to inactive people), comments and
  assignments, open to-dos' too (decided 2026-11-22, `handover.md`):
  they show as inactive and are handed over with "Assign…".
- **The question says what's left** (`handover.md`): their open to-dos
  and the projects they're the only active staff member of, in projects
  the deactivating person can open; it never blocks.
- No mail to the person. Reactivating is "Activate" again.
- **The Django admin** follows the same rules: unticking "is active" deactivates through `deactivate()`
  (sessions, tokens, calendar links end), ticking it again activates
  through `activate()` (`left_at` and `left_in_basecamp` cleared, no
  mail; decided 2026-11-28), not oneself, and neither
  "is active" nor "is admin" can be taken from the last active admin
  (the form says so; `UserAdmin.save_model()` locks the admins first).
  What changed meanwhile and is checked again under the locks (the
  person deleted, the last active admin, their organization merged) is
  an error message above the form, nothing saved (found 2026-12-03, the
  risks of verification round 14: a 500). So is a person changed
  meanwhile in any field the form shows, compared under the locks with
  what the form was built from: "The account of Cleo Example was changed
  meanwhile: nothing was saved.", as the other forms do (decided
  2026-12-04 by the user, verification round 15: the save decided on and
  wrote back the form as read before the locks, so a rename made a
  person converted to a client meanwhile staff again, one deactivated
  meanwhile active again). It writes only the fields the form shows,
  next to what `deactivate()` and `activate()` save; the others
  (`last_login`, `invited_at`, `left_at`, preferences) stay as stored
  (found 2026-12-04, the risks of verification round 15: the whole
  person read before the locks was written back, undoing a first
  sign-in meanwhile). Adding a person, or changing an address, takes the
  address's lock first, as an invitation does, and checks it again
  under it: created meanwhile, "Another account has this address
  already (capitals don't count)." (found 2026-12-04, verification
  round 17: a 500).

## Resetting someone's sign-in

"Reset sign-in…" on the person's page, with the split above:
`two-factor.md` says what it does.

## Pages, API, CLI

Activating and deactivating are `biwak/organizations/activation.py`, the
pages `biwak/organizations/people.py`, the API
`biwak/organizations/api.py`.

- **Pages:** `/people/` has the "Invited", "Inactive" and "People who
  left" filters (`?invited=1`, `?inactive=1`, "Activate…" per row there,
  `?left=1`); a person's
  page has "Activate…" or "Deactivate…" for whoever may, each a modal,
  also in the palette. Invitations: `/people/invite/`,
  `/projects/<id>/people/invite/`, `/people/<id>/invitation/resend/` and
  `…/withdraw/`.
- **API:** `GET|POST /api/v1/invitations/` (per-row errors as `{"detail",
  "errors": [{"index", "detail"}]}`, 400), `POST
  /api/v1/invitations/{id}/resend/`, `DELETE /api/v1/invitations/{id}/`
  (403 for clients and externals, 404 for people who aren't invitations;
  `project_ids` only of projects the reader can open, verification round
  2, 2026-11-28);
  `GET /api/v1/people/` (active people, `?inactive=true` the inactive
  ones waiting, `?left=true` those who left, with `left_at`; own staff),
  `POST /api/v1/people/{id}/activate/` and
  `…/deactivate/`, and in bulk `POST /api/v1/people/activate/` (`ids`,
  `mail`) and `/people/deactivate/` (`ids`), all or nothing.
- **CLI:** `biwak invitations create EMAIL… --project ID…
  [--notify-about-everything] [--message TEXT]`, `biwak invitations [resend|withdraw]`, `biwak people [--inactive|--left]`,
  `biwak people activate ID… [--mail]`, `biwak people deactivate ID…`.
