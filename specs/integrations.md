# Integrations: accounts for tools, and their API tokens

Tools working with Biwak unattended (Workbench's newsletter outreach
creating to-dos every day, reading their first comment and checking
whether they were completed) get an account of their own, an
**integration**, with API tokens that don't belong to a person. GitHub
issue #15.

**Status:** spec written (2026-12-16), its questions decided
(2026-12-17), built (2026-12-17, branch `integrations`): `User.is_integration`
with no address, tokens without an expiry (`APIToken.created_by`,
`unused_told_on`), `biwak/integrations/` (operations, the pages
`/integrations/` and `/integrations/<id>/`, the API, the mail about
unused tokens in `fairy_tasks`), the exclusions from pickers, `@`,
teams, check-ins, notifications and staff counts, the People pages'
"Integrations" groups, the palette, the read-only admin, `biwak
integrations` and `biwak integration-tokens` (CLI 0.103.0) and the
help's section. The choices made while building were confirmed by the
user (2026-12-17): "Chosen while building". Verification round 34's
findings fixed (2026-12-17, branch `fix51-integrations`): "Verification
round 34"; round 35's (2026-12-17, branch `fix52-integrations`):
"Verification round 35".

**Depends on:** `api-cli.md` (personal tokens, `extend()`,
`locks.check_actor()`), `access.md` (who sees what, externals, who
manages people), `activation.md` (deactivating), `organizations.md`
(the People page), `people.md` (marks, names, the person's page),
`notifications.md` (who gets told), `sso.md` (the tokens' three days),
`mail-sending.md` (the outbox), `auditing.md`.

**Touches:** `biwak/accounts/models.py` (`User`, `APIToken`,
`prune_api_tokens()`), `biwak/accounts/api_auth.py`,
`biwak/accounts/api.py` (`me/`, `tokens/`, the personal settings'
endpoints), `biwak/accounts/sso.py` (`token_counts()`,
`token_expiry()`), `biwak/accounts/admin.py`, a new app
`biwak/integrations/` (operations, pages, API, mail), the people
queries (`biwak/activity/notify.py`, `biwak/activity/mentions.py`,
`biwak/organizations/people.py`, `biwak/teams/picking.py`,
`biwak/forms.py`'s `PeopleField`, `biwak/palette/`),
`biwak/organizations/activation.py` (`can_change()`, `what_is_left()`),
`biwak/projects/all_projects.py`, `biwak/items/stale.py`
(`recipients()`), `biwak/api_conventions.py` (`PersonOut`),
`fairy_tasks`, `cli/biwak_cli/` (a new `integrations.py`),
`docs/cli.md` and `docs/cli.de.md`, `api-cli.md`.

## Why

The API had only personal tokens (`api-cli.md`), fragile for a server
task:

- The token belongs to a person: deactivating them when they leave
  breaks the integration without anybody noticing, and what it made
  shows as made by them.
- It expires 30 days after the day of its last use: a task stopped for
  a month needs a new token made by hand.
- Where the person's organization requires single sign-on, a token
  works only until the end of the third day after it was made
  (`sso.md`): an integration can't run there at all.

## Decided (2026-12-16 by the user, issue #15)

1. **An integration is an integration account:** a user of a new kind,
   "integration", named ("Newsletter outreach") with its own avatar,
   who can't sign in, created by an admin of the own organization and
   added to projects like staff. Its events, its assignments and its
   permissions work as for people: what it does shows as done by it
   (the feed, notifications, the API's `"actor"`), not by a person and
   not as "Biwak". Deactivating it revokes its tokens.
2. **It reaches its projects:** what the account may see and do as
   staff in the projects it's added to, nothing beyond them. Each token
   is read-only or read-write, like personal tokens.
3. **Its tokens never expire** and have no single sign-on limit. Admins
   see them listed with their last use and revoke them by hand. Admins
   get a mail when a token hasn't been used for 30 days, so a stopped
   task gets noticed.

## What follows

What the decisions settle without another question; the rest is under
"Decided too".

### The account

- **`User.is_integration`** (a boolean next to `is_client`, false for
  everybody until now), set when it's made and never changed. An
  integration is never a client and never an admin (`User.clean()` and
  a database constraint, like admins being own staff).
- **No address:** it can't sign in, and nothing mails it. `User.email`
  becomes nullable (still unique ignoring case among those set,
  `accounts_user_email_ci`), with a database constraint: a person has an
  address, an integration none. So nothing finds it by address: the
  code sign-in, passkeys, single sign-on's matching
  (`authenticate_by_email()`), invitations, forwarding's sender check,
  replies by mail and the importer's people mapping (by address) never
  meet it.
- **A name, required** (`full_name`, as invitations require one since
  2026-11-29): its short name is the full name (`short_name_for()`), a
  tool has no first name; names it shows by everywhere (the feed,
  histories, comments, `set_user_name()` for the audit log:
  `user-<id>-Newsletter outreach` cut as usual).
- **Can't sign in by any way:** no address for a code, no passkeys, no
  authenticator app, no connected account, no session; the admin's
  login refuses it like everybody without `is_admin`. So none of what
  belongs to a signed-in person applies: the settings page, the
  language chosen (the API's texts and errors follow the request's
  `Accept-Language`, else the installation's default language, as for a
  person without a language of their own; decided 2026-12-17 by the
  user, verification round 35), quiet hours, working time, out of office
  (never away, `away_until` stays empty), the passkey offer, sessions,
  the calendar link, push devices, the CLI's browser login
  (`/accounts/cli-login/` needs a session), Home, the lantern's page.
- **Its reach is an external's** (decided 2: its projects): it sees
  only the projects it's a member of, never all-access projects it
  isn't in, and in them everything staff see (internal items too).
  `User.sees_all_access` is false for integrations whatever their
  organization, and `own_staff()` leaves them out, so
  `Project.objects.accessible_to()`, `Item.objects.visible_to()` and
  `notify.people_who_see()` decide it for every entry point (pages it
  never opens, the feed, search, the API) without a branch of their
  own. It knows the people of its projects as externals do
  (`knows_people_of()`, `known_people()`), so its token reads their
  names and no one else's.
- **In its projects it does what staff do** (decided 2): creating and
  changing to-dos, lists, groups, messages, docs, files, comments,
  check-ins, completing and reopening, the visibility switch, public
  links; it changes what others made, as staff do. What happens is
  recorded with it as the actor, through the same operations, so the
  same events, histories and notifications follow ("Newsletter outreach
  added Call Example Ltd").
- **Outside its projects nothing**, as externals: it doesn't create
  projects, doesn't manage people, organizations or teams
  (`can_manage_members()` is false for it), isn't an admin and sees no
  "All projects". Whether it may add people to its own projects:
  "Decided too" 9.
- **Deactivating it** (decided 1) goes through `activation.deactivate()`:
  its tokens are deleted then, as a person's are, and a request of its
  waiting for that is refused (`locks.check_actor()`). Activating it
  again gives it no token back: an admin makes a new one. Who may:
  admins only, also for activating, renaming and its image
  (`activation.can_change()` says admins for integrations: as it stands
  it would let own staff, since `sees_all_access` is false).
- **Never removed by deleting:** an integration that did something
  stays (as people do), deactivated, shown as inactive where its name
  shows.

### Its tokens

- **The same table, `APIToken`**, with `user` the integration:
  - `expires_on` becomes nullable: empty means it never expires, only
    for integrations' tokens (`create_for()` decides it by the
    account's kind, and `for_secret()` takes `expires_on` empty or not
    past). People's tokens keep their 30 days and single sign-on's
    three (`sso.token_counts()` and `token_expiry()` answer "no limit"
    for an integration, whatever its organization, "Decided too" 1).
  - `created_by`, the admin who made it (nullable, `SET_NULL`), shown
    in the list.
  - `last_used_on` as for people: the day's first request writes it
    (`APIToken.objects.extend()`), and nothing else; the others write
    nothing, so most requests still don't lock the token's row.
  - `unused_told_on`, the day the admins were told it wasn't used
    (below); the day's first use clears it.
- **Read-only or read-write per token** (decided 2), chosen when it's
  made, as for personal tokens (no default: the admin decides).
- **Made by admins only** (decided 1 and 3), on the integration's page
  (below) and through the API ("Decided too" 10): a title ("Workbench
  production") and the access; the secret is shown once, as on the API
  tokens page. Made under the integration's lock
  (`accounts.models.lock_active()`), refused when it was deactivated
  meanwhile.
- **Revoked by hand** (decided 3): admins revoke any integration
  token (a question, then deleted); `DELETE tokens/current/` with the
  token itself revokes it too, as `biwak logout` does for people (a
  token may always end itself). A revoked token's requests are refused
  at once or at their first lock (`locks.check_actor()`), as now.
- **Pruning** (`prune_api_tokens()`) leaves tokens without
  `expires_on` alone.
- **The personal API tokens page** (`/accounts/api-tokens/`) and `GET
  tokens/` stay personal: an admin's list there has their own tokens,
  not the integrations'.

### The mail about an unused token (decided 3)

- **Daily, in `fairy_tasks`** (`integrations.tell_unused()`): the tokens
  of active integrations whose last use (or creation, never used) is
  30 days or more before today, in the installation's time zone as
  tokens count (`today()`), and whose admins weren't told since
  (`unused_told_on` empty). One mail per admin and run, listing every
  such token (integration, token title, last use or "never used", a
  link to the integration's page), then `unused_told_on` set, in one
  transaction, the mails through the outbox
  (`biwak.outbox.sending.send()`, a new kind `integration`), in each
  admin's language.
- Who gets it, how often and its wording: "Decided too" 7.

### What it is in the API and the CLI

- Every person in an answer (`PersonOut`: actors, creators, assignees,
  members) carries `is_integration`, false for people, next to
  `is_client`. `"actor"` of its events is the integration, not null:
  the CLI names it like a person, with "(integration)" where it lists
  people.
- `GET me/` with an integration's token answers it (with
  `is_integration`), so a script can check which account it runs as.
  What only a person has is refused for an integration's token with
  403 "Integrations have no personal settings." (the settings,
  `away`, the profile image, push devices, the calendar link, `GET
  tokens/`, quiet hours): they're managed by admins on its page.

### What else doesn't apply

- **Seats:** Biwak counts none, nothing to change.
- **`check_visibility`** compares the items' stored visibility with the
  tree; people don't come into it, nothing to change.
- **The importer** maps people by address and Basecamp's people list:
  integrations have no address and aren't in Basecamp, so it never
  matches, creates or marks one as left.
- **Two-factor and single sign-on** settings of organizations don't
  touch integrations, whatever their organization: they don't sign in.

## Where it lives

- **Pages** (admins; 404 for clients and externals, 403 for other staff,
  as "All projects"), `biwak/integrations/`:
  - `/integrations/`: each integration with its mark, name, projects
    (linked where the admin can open them), "inactive" for deactivated
    ones, and its tokens (title, access, made on and by, last used or
    "never used"); "New integration" (a modal: the name and the image);
    the empty state says what integrations are for.
  - `/integrations/<id>/`: the same for one, with "Edit" (name, image),
    "New token…" (title, access; the secret shown once, as
    `accounts/api_tokens.html` does), "Revoke…" per token (a question),
    "Deactivate…" or "Activate…" (the existing questions, `activation.md`).
  - In the palette: "Go to integrations", "New integration" there, and
    the actions of an integration's page (`biwak/palette/actions.py`).
  - How people find it (the People page, a person menu entry) and where
    integrations show among people: "Decided too" 6.
- **Adding to projects** through the existing members' pages, API and
  CLI (`add_member()`, `remove_member()`), with the rules of "Decided too" 3.
- **API** (`biwak/integrations/api.py`, registered in `biwak/api.py`),
  admins only, the pages' rules: `GET|POST /api/v1/integrations/`, `GET|PATCH
  /api/v1/integrations/{id}/` (name), `PUT|DELETE
  /api/v1/integrations/{id}/image/`, `POST
  /api/v1/integrations/{id}/deactivate/` and `…/activate/`, `GET|POST
  /api/v1/integrations/{id}/tokens/` (the secret only in the POST's
  answer), `DELETE /api/v1/integrations/{id}/tokens/{token_id}/`. Names
  per "Decided too" 10.
- **CLI:** "Decided too" 10; bump `cli/pyproject.toml`'s version.
- **Django admin** (`biwak.admin`): the user admin shows integrations
  read only ("Integrations are managed on the integrations page."), and
  its add form makes people only: making one there would skip the
  operations' rules. API tokens stay read only there.
- **Audit log:** `accounts_user` and `accounts_apitoken` are audited
  already; `is_integration` and `created_by` are recorded, `unused_told_on`
  left out like `last_used_on` (a migration updating `audit_tables()`'s
  exclusions). Managing integrations records no event, as managing
  teams and tokens doesn't: the audit log has it.
- **Help:** a section "Integrations" in `docs/cli.md` and
  `docs/cli.de.md` (what they're for, admins make them, tokens never
  expire, the mail after 30 days unused, revoking, adding one to a
  project); wherever "Decided too" 6 shows them, the chapter saying so.

## Decided too (2026-12-17 by the user, issue #15)

Everything the first decisions didn't settle, asked with a
recommendation each; the user took every recommendation (decided
2026-12-17 by the user, issue #15).

**The account**

1. **Its organization and how it shows.** None, shown by its name and
   a quiet "integration" mark (like "external" on the People page and a
   project's people page), the actor elsewhere (feed, comments,
   histories) by its name alone like anybody; not the own
   organization's. *Decided so (2026-12-17 by the user, issue #15):* an organization decides sign-in
   and who fits it (`organizations.md`); an integration signs in
   nowhere, and with none its reach is an external's without a special
   case.
2. **Its avatar.** An image admins upload (the profile images' rules,
   `people.md`), else a fixed icon (a plug) on the slate fill instead
   of a drawn mark. *Decided so (2026-12-17 by the user, issue #15):* the 35 drawn marks are for people
   (one per person in the settings), and a tool that looks like a
   person gets addressed like one.
3. **Who adds it to projects.** Admins only, on a project's people page
   and through `members add` (others don't see it offered); removing
   by own staff like anybody (it only narrows its reach); a project
   merged into another takes it along like its people
   (`merging-projects.md`), since its to-dos move there.
   *Decided so (2026-12-17 by the user, issue #15):* adding gives whoever holds its tokens a project's
   internal items, a decision like who may see limited projects; the
   user's "created by an admin" suggests admins decide its reach.

**Being picked and told**

4. **Being assigned, mentioned, subscribed by others, asked by a
   check-in, in a team.** No to all: not in the people picker, the `@`
   list, teams or check-ins' people, and the API refuses it ("Newsletter
   outreach is an integration: it can't be assigned."). It still
   assigns, mentions and subscribes people. *Decided so (2026-12-17 by the user, issue #15):* nobody reads
   what it's given; a to-do assigned to it would wait for nobody. If
   Workbench ever needs to be handed work, that's a later decision.
5. **Notifications for it.** None: it isn't subscribed to what it
   creates and is never told (no notification rows, no mail, no push,
   no digest; the API's lantern is empty). Subscribers of its items are
   told about its changes as about anybody's. *Decided so (2026-12-17 by the user, issue #15):* it polls
   what it made (`api-cli.md`, webhooks); notifications for it would
   pile up unread, and it has no address to mail.
6. **Where it's listed.** A project's people page lists it among the
   members with the mark (for everybody who sees the members, clients
   included: they see its name as the actor anyway, "who acted is
   always named", `access.md`); the People page lists integrations
   under their own heading at the end, for own staff, linking to their
   page (`/people/<id>/`, its projects and recent activity; its
   management on `/integrations/<id>/`, linked there for admins); the
   activity's person filter and the palette's people include it. It
   doesn't count as a staff member: not in "All projects"' active staff,
   "No active staff member" and the deactivation's "only active staff
   member" (`handover.md`), nor among the stale to-dos' recipients
   (`stale-todos.md`). *Decided so (2026-12-17 by the user, issue #15):* seen where its work shows,
   never mistaken for somebody looking after a project.

**Tokens and the mail**

7. **The mail about an unused token.** To the active admins
   (`is_admin`), not the server's `ADMINS` (those get errors), through
   the outbox in their language, held for their working time like
   other mails, also for those on "No mails" (it's about the
   installation, not notifications). Once per token on the 30th day
   without use; again only after it was used and stopped again.
   Subject: "[Biwak] An integration's token wasn't used for 30 days";
   text: "The token "Workbench production" of Newsletter outreach was
   last used on 16 Nov 2026 (or: was never used since it was made on
   16 Nov 2026). If its task stopped, it may need looking after;
   if it isn't needed any more, revoke it: <link>". *Decided so (2026-12-17 by the user, issue #15):*
   one mail that leads to the page where it's fixed, not one a day.
8. **An existing personal token turned into an integration's.** No:
   an admin makes a new token and Workbench's setting changes once; what
   the personal token made stays the person's. *Decided so (2026-12-17 by the user, issue #15):* a token's
   secret was handed out as a person's; carrying it over means a second
   way to make tokens for one migration.
9. **What its tokens may do beyond the content of its projects.**
   Nothing beyond what externals may: no adding or inviting people to
   its projects, no project settings that only own staff change
   (all-access or limited, removing members), no organizations or
   teams. *Decided so (2026-12-17 by the user, issue #15):* "as staff in its projects" read as its work in
   them; who works on a project stays a person's decision.
10. **The names in the CLI and the API, and tokens through the API.**
    `biwak integrations` (lists; `--inactive`), `integrations show|create
    NAME|update ID --name|image ID FILE --remove|deactivate|activate`,
    and the tokens as their own group by the rules of `api-cli.md`
    (a plural group per thing that lists alone): `biwak
    integration-tokens --integration ID`, `integration-tokens create
    INTEGRATION TITLE --access read|write` (prints the secret once),
    `integration-tokens delete ID`; adding to a project stays `biwak
    members add`. Admins may make tokens through the API too.
    *Decided so (2026-12-17 by the user, issue #15):* API first (`SPEC.md`); the single sign-on setting
    stays off the API because it loosens sign-in, while a token made
    here reaches only the integration's projects.

## Chosen while building (2026-12-17)

What the decisions didn't settle, chosen conservatively while building;
all confirmed by the user (decided 2026-12-17 by the user, issue #15).

1. **A project's people page** shows integrations in a group of their
   own, "Integrations", after the organizations' groups (not among an
   organization's people: they have none), with the mark, for
   everybody who sees the members.
2. **Its page and its rows** on the People pages offer nothing of a
   person's (no rename, away, invitation, activate or deactivate, no
   change of organization): admins get "Manage the integration",
   leading to `/integrations/<id>/`, the one place it's managed.
3. **Deactivating and activating** on `/integrations/<id>/` ask their
   own questions ("Its tokens are revoked and whatever uses them is
   refused. What it did stays.", "Its revoked tokens don't come back:
   make a new one.") instead of the person ones, through the same
   `activation.py` operations. Resetting the sign-in is refused ("An
   integration doesn't sign in: revoke its tokens on its page.").
4. **The personal settings' endpoints refused** to its tokens (403
   "Integrations have no personal settings."): `me/` (PUT), `me/image/`,
   `me/away/`, `me/notifications/`, `push-subscriptions/`, the token
   list `tokens/`, and `tokens/{id}/` (DELETE) except its own current
   token, so a tool may still revoke the token it holds (as `biwak
   logout` does). The notification levels of projects and items aren't
   refused: it's never told anyway.
5. **Assigning it through the API** names it ("Newsletter outreach is
   an integration: it can't be assigned.") only when it's a member of
   the to-do's project, so the answer tells nobody about integrations
   elsewhere; otherwise the usual "Only people who can see the to-do
   can be assigned."
6. **Its short name** is its full name (no first name to shorten to);
   its unused-token mail is a mail about the installation like the
   other admins' mails: the outbox holds it for working time but
   doesn't skip an admin on "No mails".
7. **`biwak integration-tokens delete ID`** finds the token's
   integration among the active ones (the API's path names both, as
   decided); deactivated integrations have no tokens to revoke.
8. **Teams** it sees as externals do (`teams.can_see()`: staff and
   externals see teams, clients don't), never changing them.

## Verification round 34 (2026-12-17)

1. **Managed only on its page** (decided 2026-12-17 by the user,
   verification round 34): the person paths refuse an integration with
   "Newsletter outreach is an integration: manage it on its page." (403):
   activating (with the invitation mail or without) and deactivating on
   the People pages, `people/<id>/activate/`, `…/deactivate/`,
   `people/activate/` and `people/deactivate/` (`biwak people activate`
   and `deactivate`); `activation.activate()` refuses the mail for one.
   It's activated and deactivated on `/integrations/<id>/` and through
   `integrations/<id>/activate/` and `…/deactivate/` only. Found
   2026-12-17 in verification round 34: activating one with the mail
   queued an invitation without recipients and marked it invited, and
   `GET invitations/` was a 500 then; `User.objects.invited()` and
   `is_invited` leave integrations out, so one invited before isn't
   listed.
2. **Renamed only on its page** (decided 1 of the same day):
   `accounts.operations.set_name()` refuses an integration, whoever asks,
   with the same text: `PUT people/<id>/name/` (`biwak people rename`),
   its own token too, and "Edit the name…". Found 2026-12-17 in
   verification round 34: its own token renamed it, to a person's name
   too (the check was skipped for oneself).
3. **Never away** (decided 1 of the same day): `can_set_away()` is false
   for an integration, and `set_away()` and `end_away()` refuse it with
   the same text: `PUT|DELETE people/<id>/away/` (`biwak away
   --person`), its own token too, as `me/away/` refused it already; "Set
   away…" is a 404 for it. Found 2026-12-17 in verification round 34:
   its own token and admins set it away.
4. **Doesn't join projects** (decided 2026-12-17 by the user,
   verification round 34): `POST projects/<id>/join/` (`biwak projects
   join`) with its token is a 403 "Only staff can join projects.", as
   for clients; admins add it. Found the same day: a 500
   (`add_member()`'s `PermissionError` uncaught).
5. **Isn't subscribed** (decided 2026-12-17 by the user, verification
   round 34): `PUT items/<id>/subscription/` with its token is a 400
   "Integrations aren't subscribed."; found the same day answering
   `"subscribed": true` and subscribing nothing.
6. **Named in a merge's plan** (decided 2026-12-17 by the user,
   verification round 34): "Newsletter outreach (integration) will see
   Shop's items.", the source's and the target's, like externals
   (`merging.merge_notes()`); no admin needed, the merge takes it along
   ("Decided too" 3). Found the same day: the source's wasn't named, the
   target's was "(external)".
7. **No all-access switch or archiving** (decided 2026-12-17 by the
   user, verification round 34): own staff only, externals and
   integrations not (`access.md`); `can_manage_project()` had let them.
8. **The unused-token mail goes on to admins whose address bounced**
   (decided 2026-12-17 by the user, verification round 34): it's about
   the installation, like going out to admins on "No mails"; the outbox
   sends and retries it as other mails (`Kind.INTEGRATION` isn't among
   the kinds an undeliverable address stops, `STOPPED_BY_UNDELIVERABLE`,
   `mail-sending.md`). No code changed.

## Verification round 35 (2026-12-17)

1. **No address shown** (found 2026-12-17 in verification round 35):
   staff and externals saw "None" as an integration's address on its
   page, the People page's and a project's people page's "Integrations"
   groups and the People page's inactive and left lists;
   `shows_email()` answers no for a missing address, and the People
   page's lists print an address only when there is one.
2. **The unused-token mail's subject for several** (found 2026-12-17 in
   verification round 35) counts tokens: "[Biwak] 2 tokens of
   integrations weren't used for 30 days", not "2 integrations' tokens".
3. **Not among the assignees to filter by** (decided 2026-12-17 by the
   user, verification round 35): nothing can be assigned to an
   integration, so "Assigned to" leaves it out (`assignee_choices()`: the
   to-dos page, which listed every member of the projects, and a list's
   filter). The activity's filter by person keeps it: it filters by who
   did something.
4. **Accepted as they are** (decided 2026-12-17 by the user,
   verification round 35):
   - Its write token copying or moving a list into a limited project
     it's in adds the list's assignees as members (the plan names them
     before the confirm), as for externals (`lists-across-projects.md`).
   - `PUT checkins/<id>/mail/` with its token answers the mode and
     subscribes nothing, like the notification levels ("Chosen while
     building" 4): it's never told anyway.
   - An admin may read a limited project they aren't in through a token
     they make for an integration that's in it; only the audit log
     records it (the token made, with the admin who made it, and what
     the token changes, as the integration).
   - No rate limit on the API, for its tokens as for people's: accepted
     until abuse shows.
   - Admins see "Remove image" on its person page (it's managed on its
     page anyway); a deactivated one shows under "People who left".

## Done when

1. **Models:** `User.is_integration`, `User.email` nullable with the
   constraint (a person has an address, an integration none, never a
   client or admin); `APIToken.expires_on` nullable, `created_by`,
   `unused_told_on`; migrations; `biwak/accounts/test_*` cover the
   constraints.
2. **Operations** (`biwak/integrations/operations.py`,
   `@transaction.atomic`, under the locks the people operations take):
   create, rename, image, token create and revoke, `tell_unused()`;
   deactivating and activating through `activation.py` with admins only
   for integrations; tested, including a token made while the
   integration is deactivated meanwhile (refused) and a request of a
   token revoked meanwhile (401 at its first lock).
3. **Tokens:** an integration's token works with no `expires_on`, its
   day's first use writes only `last_used_on` (and clears
   `unused_told_on`), read-only refuses changes, it's untouched by
   `prune_api_tokens()` and by single sign-on's limits; personal tokens
   unchanged (the existing token tests pass).
4. **Visibility** (`AGENTS.md`: every entry point): an integration's
   token sees its projects' items, internal ones too, and nothing of
   all-access or limited projects it isn't in, through the API's items,
   feed, search, lantern, people and members endpoints; it can't sign
   in by code, passkey, single sign-on or the admin's login; it gets no
   notification, mail, push or digest; tests as staff, client and the
   integration.
5. **Being picked and listed** as "Decided too" says: pickers, `@`
   list, teams, check-ins, the people pages, the palette, "All
   projects", the deactivation question and the stale to-dos'
   recipients, each tested.
6. **Pages** `/integrations/` and `/integrations/<id>/` with their
   modals, following `ui.md`, in the palette (a test on the rendered
   JSON), 404 for clients and externals, 403 for other staff.
7. **API** endpoints registered in `biwak/api.py`, following
   `biwak/api_conventions.py`; `is_integration` on `PersonOut`; the
   personal settings' endpoints refuse an integration's token; tested as
   admin, staff, client and the integration's own token.
8. **CLI** commands as "Decided too" 10 decides, with `--json`, tested
   through `biwak/test_cli.py`'s way; `cli/pyproject.toml` bumped; the
   CLI names an integration actor (no crash on `is_integration`).
9. **Admin:** the user admin read only for integrations, its add form
   for people only; `biwak/test_admin.py` updated.
10. **Audit log:** the migration updating the exclusions; a test that
    making a token and revoking it is in the audit log under the admin.
11. **Daily work:** `tell_unused()` in `fairy_tasks` (its help text
    too), tested on the 29th, 30th and 31st day, never used, used again
    and stopped again, deactivated integrations left out.
12. **Mails** through the outbox (kind `integration`), in each admin's
    language, tested.
13. **Help:** "Integrations" in `docs/cli.md` and `docs/cli.de.md`;
    translations in `conf/locale/de/LC_MESSAGES/django.po`
    (`biwak/test_catalog.py`).
14. **Specs:** this spec's Status line and its decisions; `api-cli.md`'s
    authentication bullet, `access.md` (integrations reach as externals),
    `activation.md` (admins manage integrations) and `organizations.md`
    (the People page) say what was built; `uvx prek run --all-files`
    clean.
