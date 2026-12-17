# Organizations

The organizations people belong to: the clients' companies, the own
organization, and externals (freelancers, other agencies). Who sees what
because of them is in `access.md`; inviting, activating and
deactivating people in `activation.md`; how an organization's people
sign in in `sso.md` and `two-factor.md`.

**"External", not "partner"** (decided by the user 2026-11-22):
"partner" is overloaded (Holacracy, the company's co-owners) and German
already says "Externe", so English follows: "externals" for the people,
"Ada is external", the badge "external", "external organization", in
the code, API and CLI too.

**Status:** built (2026-11-21), `biwak/organizations/`; new domains
moving people without an organization along 2026-11-23; the kind stored
2026-11-28; external into client making its staff clients after asking
2026-11-30.

## The model (decided 2026-11-21)

- `Organization(name, domains, kind)` and `User.organization`, a
  foreign key, empty allowed, protected (an organization with people
  isn't deleted). Names are unique ignoring case (stored with single
  spaces); at most one is of the kind own. In the audit log.
  Creating or changing one checks its name and domains under their
  locks (`org_ops.lock_names()`: transaction-level advisory locks on
  the values, `locks.lock_values()`, the first lock the operation
  takes): two at the same moment with one name or domain, the second
  gets the form's or the API's error ("There is an organization called
  …", "… belongs to … already"), the Django admin's add form too
  (decided 2026-12-04, the risks of verification round 16: one name was
  a 500, one domain went to both organizations, after which every save
  of either sending its domains was refused).
- **The kind is stored** (decided by the user 2026-11-28; it was derived
  from the people, so an organization changed kind as a side effect of
  moving somebody): `kind` is `own`, `client` or `external` (`Kind`;
  `org.is_own`, `org.is_external`). **Who fits** (`org.fits()`,
  `org_ops.misfit_message()`): a client organization has only clients,
  an external one only staff (externals), the own one both. Moving
  somebody into an organization they don't fit, inviting into it with
  the other role, making a person client or staff while in an
  organization of the other kind and merging organizations of different
  kinds (but into the own one, where everybody fits: "merge others into
  it") are refused with a message saying why (`ValidationError`, 400 in
  the API) on the pages, the API, the CLI and the Django admin. "The
  kind is chosen, people follow it": staff and admins create client and
  external organizations (client by default, also in the API for older
  CLIs) and change an organization's kind (the edit modal, the API's
  `kind`, `biwak orgs update --kind`, the Django admin), refused for
  everybody while people in it (inactive people and people who left
  too) don't fit the new kind, naming them (`check_kind()`), except
  external into client (next). The own
  organization's kind isn't chosen: it's marked (below). The migration
  filled it from the old derivation: own where marked, external where
  staff belonged to it, client otherwise; people who didn't fit then
  (clients in an organization with staff) stay until somebody moves
  them.
- **External into client makes its staff clients, after asking**
  (decided by the user 2026-11-30: people who left were imported from
  Basecamp as externals instead of clients, and editing the organization
  should fix that; useful in general). Changing an external
  organization's kind to client while staff belong to it doesn't refuse:
  it names them and says what they lose (`org_ops.conversion()`,
  `Conversion.question()`: "Pia Example is staff, and a client
  organization has only clients. Changing the kind makes them a client:
  they no longer see the internal items of their projects, lose their
  assignments and subscriptions there and leave their teams."), and
  confirming changes the kind and makes all of them clients, active and
  inactive alike (people who left too), in one transaction under the
  locks of the projects they see and the organization's row
  (`locks.lock_access(organizations=)`, so nobody joins unseen). Each
  one goes through what the Django admin does for staff made a client
  (`org_ops.role_changed()`, shared with `UserAdmin.save_model()`:
  `access_changed()`, `made_client()`, `left_own_staff()`). The
  confirmation carries the plan's key (`Conversion.key()`: the
  organization and the people), like the merges' (`ListMergePlan.key()`);
  a key of other people (somebody moved in or out meanwhile) is refused
  with "The people of Example Agency changed meanwhile: its kind wasn't
  changed." and the question again. The edit modal (and its page) shows
  the question above the form, the Save button destructive, and saves
  on the second submit (`confirmed`); the API's PATCH answers a 400
  naming them with the key in `send` until `confirm` is that key; the
  CLI's `biwak orgs update ORG --kind client --confirm KEY` (CLI 0.99.0).
  Staff and admins may do it, like changing the kind otherwise. An
  admin left in an external organization from before is refused ("make
  them no admin first"), before asking, as `check_kind()` refuses
  (`check_conversion()`; found 2026-12-02, verification round 12: refused
  only after the destructive confirmation, the error under "Domains"):
  on the kind field in the edit modal, a 400 without `send` in the API.
  The edit modal's other errors from saving are the form's, not the
  domains'. **Client into external stays refused** with
  "… move them first": making clients staff stays a deliberate step in
  the Django admin. The Django admin's organization form refuses both
  directions as before (`check_kind()`, "move them first"): it doesn't
  convert anybody, so it's stricter, not a way around the question.
- **Domains** (`example.org`): zero or more per organization, stored
  lowercase, unique across organizations. Inviting `someone@example.org`
  suggests "Example Ltd" (`for_new_person()`). Free-mail domains
  (`FREE_MAIL_DOMAINS` in `biwak/organizations/models.py`: gmail.com,
  outlook.com, … a small list) can't be added and never match. With
  single sign-on the domains also decide whose sign-ins count, and only
  admins change them (`sso.md`); the own organization's are admins'
  either way (decided 2026-12-02).
- **New domains ask about people without an organization** (decided by
  the user 2026-11-23: after adding `feinheit.ch` to an organization,
  many people who left with such addresses stayed without one, so own
  staff showed as externals; domains were only used for invitations).
  When an organization is created or saved (also with domains it had
  before: decided 2026-11-28 by the user, verification round 2, since
  people imported or left before a domain was set stayed without an
  organization and nothing asked again; it was only new domains), the
  people **without an organization** whose address is at one of the new
  domains (`org_ops.newcomers()`: inactive people and people who left
  too; never people in another organization) are offered, once, before
  saving: the form shows "4 people with addresses at feinheit.ch have
  no organization. Move them to Feinheit too?" with each of them by
  name and address, all ticked; unticked, they stay without one. Moving
  is `set_organization()` with its checks: the people who don't fit its
  kind (staff into a client organization, clients into an external one,
  also people who left; a new organization's kind is the one chosen in
  the form: decided 2026-11-28 by the user, which replaced the exception
  that let a new organization without people take staff) and the people
  the actor may not move (anybody into the own organization for others
  than admins, an admin into another than the own) aren't offered, the question says so ("Left out:
  Finn Example." and the reason); with nobody to offer it saves without
  asking. The form remembers whom it asked (`offered`); when the domains
  change in between and others would be offered, it asks again, the new
  ones ticked, those unticked staying so. The operations take `move=`
  (`create_organization()`, `update_organization()`) and refuse anybody
  else (`ValidationError`) or anybody the actor may not move
  (`PermissionError`). The API asks with a 400 listing them with their
  IDs until `move_ids` says whom (`[]` for nobody), like merge's
  `confirm`; the CLI's `--move ID` and `--move-nobody`.
- **Everyone can belong to one:** clients, staff, externals; clients of
  any number of organizations per project.
- **No organization is an individual:** staff without one (freelancers)
  are externals, clients without one are fine.
- **Externals** are staff not in the own organization (`User.is_external`;
  own staff: `own_staff()`, not clients, `organization__kind="own"`). An
  external organization is one of the kind external
  (`Organization.objects.external()`). Externals see only the projects they're members of and know all
  of those projects' people (`access.md`); they edit and archive the
  projects they're in, and change only their own notification choices,
  like clients (`notifications.md`; this line said "members'" until
  2026-11-29, decided by the user).
- **The own organization always exists:** `Organization.objects.own()`
  creates "Our organization" if none is marked, for admins to rename;
  `createsuperuser` puts the admin there. It can't be deleted, merged into
  another one or unmarked; the mark only moves (in the Django admin, the
  kind own, `mark_own()`) while no admin would be left out. The one
  unmarked becomes an external organization when staff belong to it,
  else a client one; with staff and clients it's refused, naming the
  clients (`unmarked_kind()`, decided 2026-11-28). In practice: rename
  it, or merge others into it.
- **Admins are always own staff:** every change that would make an admin
  an external is refused with a message saying what to do first: ticking
  "is admin" on an external (`User.clean()`, the Django admin), moving an
  admin into another organization, merging an organization with admins
  into one that isn't the own, unmarking or moving the own mark
  (`_no_admin_externals()`, on the pages, the API and the Django admin).
  A client can't be an admin either, nor an admin made a client
  (`User.clean()`; verification round 2, 2026-11-28: the Django admin
  took both, and such a client saw "All projects"). The Django admin's
  save checks it again under the person's row lock, with which is the
  own organization read again (found 2026-12-04, verification round 16:
  the own mark moved meanwhile, "is admin" ticked saved an external
  admin); refused, the message above the form, nothing saved.
- **Leaving the own organization** (moved, merged, another one marked,
  unmarked in the admin) drops the person's subscriptions in projects
  they can't open anymore (`forget_lost_access()`, through
  `access_changed()`); the same for another organization or "is client"
  changed in the Django admin (`UserAdmin.save_model()`, decided
  2026-11-28). For an inactive person it's judged as if they were
  active: deactivating keeps their subscriptions (`activation.md`), so
  only those they couldn't open once back go (found 2026-11-28: all
  went). They're also unassigned (`unassign()`, as when removed from a
  project) from the open to-dos they can't open any more
  (`items.operations.unassign_unseen()` in `access_changed()`: moved to
  an external organization, another organization marked as the own,
  the Django admin's change; decided 2026-11-29 by the user,
  verification round 5: they stayed assigned to what they couldn't
  open), judged as if active too.
- **Between staff and client in the Django admin** (decided by the user
  2026-11-28, verification round 1): staff made a client also lose
  what a client can't see, their assignments on open to-dos
  (`unassign()`, like being removed from a project) and subscriptions,
  and leave their teams (`org_ops.made_client()`). Own staff moved to
  an external organization (or none) are unassigned from the templates'
  open to-dos (`left_own_staff()`, decided 2026-11-28 by the user,
  verification round 2; `templates.md`) and leave the people asked of
  their check-ins; `mark_own()` does the same for everybody who stops
  being own staff (decided 2026-11-28 by the user, verification), and
  so does making own staff a client in the Django admin (decided
  2026-11-29 by the user, verification round 4: they stayed among the
  templates' people asked). A client becomes
  staff only in the own organization, an external one or none (an
  individual, an external then), staff a client only in the own
  organization, a client one or none; the form refuses the other kind
  ("Cleo Example is staff and Example Ltd a client organization, which
  has only clients."), also for another organization chosen there, and
  takes both changed at once (decided 2026-11-28, `UserAdminForm`). It
  checks only when the organization or "is client" changes: somebody
  left in an organization they don't fit (from before the kinds) is
  changed otherwise, deactivated too (verification round 4,
  2026-11-29: every change was refused).
- **The display** "Ada, Example Ltd", with the organization's current
  name, for clients and externals, not own staff; also in the `@` list.
- **Files:** "clients of the same organization replace, rename and move
  each other's files" (`files.md`) compares the foreign key.

## Managing (decided 2026-11-21)

**Admins manage staff, staff manages externals, and staff manages
clients** (decided by the user 2026-12-02, verification round 12: "I
think staff members should be able to manage people and organizations.
I don't want to have to do all of that."; from 2026-11-21 admins
managed externals too; `access.md`, "Who manages people"). "Staff" here
is own staff; admins manage the own team (own staff, admins, who is
admin), externals and clients manage nobody.
`org_ops.can_touch(user, *organizations, person=)` refuses others than
admins for the own team, which decides who sees all-access projects:
moving people in or out of the own organization, moving own staff and
admins anywhere (pages, API, CLI), merging into or out of it (the merge
modal and the palette's "Merge…" don't offer it to staff), inviting
into it (the invitation form, the new-project rows, the API's
`organization_id`; the domain's suggestion of the own organization is
dropped for staff, and inviting staff at its domain is refused, "Only
admins invite your own staff.", whatever organization they name: decided
2026-12-02 by the user, verification round 13, naming an external one
got around it). Who is admin, and making clients
staff, stay in the Django admin, which only admins open. Own staff (not
externals, who manage none) move externals between external
organizations or to none, merge external organizations, change their
kind (also external into client, making their staff clients) and take
people without an organization at their domains along, as for clients;
they invite externals into external organizations or none (the domain's
external organization suggested again, decided 2026-12-02) and
activate, deactivate, rename and reset them (`activation.md`, "Who
may"). With the kind stored (decided
2026-11-28) what existed only because moving staff decided the kind is
dropped: staff delete external organizations without people (nobody
moves), change the domains of external organizations (only staff fit
there, and the domains make nobody an external, they only suggest the
organization when inviting; `can_change_domains()` keeps them admins'
only with single sign-on, and the own organization's with or without it:
decided 2026-12-02 by the user, verification round 13, "Your own
organization: only admins change its domains." in the edit modal, a 403
in the API), and create external organizations and change kinds. Inviting
a client into an external organization is refused for not fitting,
before asking who may. Renaming the own or an external organization
stays all staff's (confirmed by the user 2026-11-22). Staff keep
everything for client organizations: create, rename, merge (in the
audit log), delete only without people. Externals manage none
(`access.md`).

- **Pages** (`/organizations/`, own staff only; linked from the People
  page, a project's people page and the palette's "Go to
  organizations"): the list with people and domains, an organization's
  page with its people and its kind (the list's badge; what the kinds
  mean is said only in the form's choices, decided 2026-12-13 by the
  user), and modals to create, edit (name, "Type": "Client: only
  clients" or "External: only staff, …", not for the own one; and
  domains), merge (only into
  one of the same kind or the own one) ("Merge…": people and domains move, the other one is deleted),
  delete and move a person ("Change organization",
  `/people/ID/organization/`, shown only where allowed). Moving decides
  on the person read again under their locks (`set_organization()`,
  `read_person_again()`; found 2026-12-02, verification round 13: made
  own staff or a client meanwhile, the request's reading decided, so
  staff moved own staff and a client landed in an external
  organization). What the operation refuses after the form's checks
  (a name taken meanwhile, a person moving along changed) is the form's
  error, creating as editing (found 2026-12-04, verification round 15:
  "New organization" was a 500). Deleting reads the organization again
  under its row's lock too: merged or deleted meanwhile, "Example Typo
  was merged into another one or deleted meanwhile." on the
  organizations' list (the API a 400), as merging and editing refuse
  (found 2026-12-04, the risks of verification round 16: it said "has
  been deleted" and deleted nothing).
- **Picking an organization** (`biwak/organizations/forms.py`): a text
  field completing existing names: the combobox's list (decided
  2026-11-28 by the user: "should use auto complete. Or a combo box"),
  finding the typed words anywhere in the names, from a `<datalist>`,
  which stays the browser's own suggestions without JavaScript; what's
  typed stays, Enter chooses only a name moved to with the keys; a new
  name asks "Create 'Exmaple Ltd'?" and creates it only once ticked,
  together with the invitation, which catches most typos; it's of the kind the person fits into, a
  client organization for a client, an external one for staff
  (`org_ops.kind_for()`, decided 2026-11-28). Inviting
  leaves an empty field to the address's domain; a domain of the own
  organization is suggested for admins only, an external one's to own
  staff too (decided 2026-12-02 by the user, verification round 12).
  People who exist keep their organization.
- **Inviting staff:** own staff invite staff as externals (decided
  2026-12-02 by the user, verification round 12: "staff manages
  externals"), admins own staff too: for staff who aren't admins the
  choice says "Staff (external)" (decided 2026-12-02 by the user), a
  known colleague's row "Staff", their role (decided 2026-12-02 by the
  user, verification round 13, `invitations.staff_label()`). An
  organization left empty is the one of the address's domain, if any,
  as the page says under the rows; without one the person is an
  individual external. Admins can pick the own organization. ("Move to
  organization" says what no organization means for staff.)
  Made-up staff in the tests (`biwak/test_utils.py`) belong to the own
  organization.
- **The Django admin:** organizations with their people count, the own
  mark, a person's organization with autocomplete. Its organization form
  saves through the operations (`update_organization()`, `set_signin()`,
  `mark_own()`), which read the organization again under its row's lock
  and check again; changed meanwhile in any field the form shows, it's
  refused: "Example Agency was changed meanwhile: nothing was saved."
  above the form, like a person's (decided 2026-12-04, verification
  round 15: checked before any lock and saved unlocked, a client joining
  meanwhile stayed in an organization made external, a conversion or
  single sign-on set meanwhile was undone by a rename). Single sign-on
  turned off, the sign-in is changed before the domains (so they can be
  cleared in the same save), else after them (so single sign-on finds
  the new ones); merged or deleted meanwhile, the message names the
  organization as the form was built from it, not the form's new name
  (found 2026-12-04, the risks of verification round 15). Adding one
  checks the name and the domains as the pages do (`clean_name()`,
  `clean_domains()`: taken, free-mail, another organization's), under
  the fields (found 2026-12-04, verification round 16: the add form
  saved the own organization's domain into a client organization).

## The People page (decided 2026-11-21)

- **`/people/`, "People" in the navigation** and "Go to people" in the
  palette; the way into the organizations pages.
- **Order:** the own organization first, then the other organizations by
  name, each marked as a client or external organization by its kind,
  then people
  without an organization (freelancers, individual clients). Headings
  link to the organization's page for own staff. The own organization
  has no mark, for everybody, here, on a project's people page and on
  the organizations' pages, where it's first too (decided 2026-12-13 by
  the user, UI review: "Your own organization" and "Ours" were badges
  for the normal case; it replaces 2026-11-22's mark for its people).
- **Each person:** name, address, role (admin, staff, external, client:
  clients the clients' badge, admins and externals plain secondary
  text, staff nothing, also on the person's page, `organizations/_role.html`;
  decided 2026-12-13 by the user, UI review),
  their name linking to their page. Own staff get "Change
  organization" (the own organization for admins only) and links to the
  organizations. "Change organization" in a row (here and on an
  organization's page) is a quiet icon (the building, no border; decided
  2026-11-23, the user: "the repeating change organization button is
  somewhat ugly"), named "Change the organization of Cleo Example" as
  its `title` and `aria-label`, a modal and also a page
  (`organizations/_change_organization.html`); the person's page keeps
  the labelled button.
- **Clients and externals** see the people they share a project with
  (`known_people()`, `access.md`), grouped the same way. Externals see
  addresses as on a project's people page; clients only those of their
  own organization, everywhere: the People page, a project's people page
  and the API's `members/` (`people.shows_email()`, decided 2026-11-29 by
  the user, verification: the project's page and the API showed clients
  none), the `@` list too (verification round 6: it showed clients none),
  and nobody without a name by their address (`people.md`, "Names").
  `shows_email()` lives in `biwak/accounts/models.py` now.
- **Active people only** by default (decided 2026-11-23 by the user:
  "the default in the people list should be active people", the
  "Everybody" filter became "Active"), for everybody; inactive people
  and people who left are under the "Inactive" and "People who left"
  filters for own staff (`activation.md`), for others only through
  their pages and names. Like the API's people list and `biwak people`.
  **Every filter groups by organization** (decided 2026-11-28 by the
  user, GitHub issue #3: "Group all"), "Inactive", "People who left" and
  "Invited" the same as "Active" (`grouped()`), with the plain names
  under the headings; "Invited" keeps the oldest invitation first within
  each group.
  Invitations and the "Invited" filter: `activation.md`.
- **Integrations** (`integrations.md`, decided 2026-12-17 by the user,
  issue #15), the accounts of tools, under their own heading
  "Integrations" at the end, for own staff, with the quiet
  "integration" mark; admins get a link "Integrations" to
  `/integrations/`. A project's people page shows its integrations in
  their own group after the organizations', for everybody seeing the
  members.
- Teams, at the end for staff: `teams.md`.

## Projects and organizations

- **The new-project modal** (`biwak/projects/views.py`, two steps) asks
  for the organizations involved (all but the own). Without any it adds
  the project at once. With some, "Continue" shows their people
  (externals included), all ticked, own staff to tick (externals come with
  their organization), and three rows to invite people without an
  account (address, name, organization: the domain's if left empty, else
  the only client organization involved; invited as clients, so the rows
  offer only the client organizations involved, decided 2026-11-28). Leaving an address selects
  the domain's organization if it's one of those involved and the
  inviter may put people there (as in `activation.md`, "Filled in from
  the address", decided 2026-11-22), else "By the address's domain"; only
  while the inviter hasn't changed the row's organization. An address of
  somebody with an account fills in their name and, if it's one of
  those, their organization (`activation.md`, "Filled in from a person",
  decided 2026-11-29 by the user). The
  organizations involved can't change in that step (hidden there), so
  nothing is filled in again for them. Everybody picked becomes a
  member, the invitations go out with the project, and an invitation
  that fails adds nothing. The rows are one invitation, as on the invite
  page (`create_project(members=, invite=)`, `invite_people()`): a
  refused row says so on the row ("Nobody has been invited: correct the
  rows marked below."), and the invitation's locks
  (`lock_invitation()`: the addresses', the projects of people waiting
  to be activated with the template's, then the rows of everybody
  picked or with an account at the rows' addresses in one id order) are
  taken before the project is written (found 2026-12-05, verification
  round 18: a row each, an existing person's row locked after a new
  one's organization deadlocked with a merge, and somebody waiting took
  another project's lock after the new one was written). Somebody
  picked who was deactivated or whose invitation was withdrawn between
  the form and the save is an error on the people picked, naming them
  ("… has been deactivated meanwhile.", "The account of … was deleted
  meanwhile."), with the rows' errors, and nothing is created (decided
  2026-12-07 by the user, verification round 19: the whole request was
  a 410; `InvitationErrors.members`). The API's
  `POST projects/` adds `member_ids` the same way (the same refusal, a
  400), and accepts exactly whom the page offers: active people of an
  organization (any but the own one, which are those it lets you choose
  as involved) and own staff, the creator ignored, else a 400 "Only
  active people of an organization involved and your own staff can be
  added." (`new_project_people()`; decided 2026-12-07 by the user,
  verification round 19: it accepted any active person, an individual
  too). `form_response(template=)` takes a template
  extending `modal_form.html` (block `fields`) for the rows.
- **The project page's "Members"** (decided 2026-11-28 by the user,
  GitHub issue #4: "a compact row of avatars", "the names of
  organizations wouldn't repeat"): the same groups as the project's
  people page, each organization's name once (or "Without an
  organization") over a row of avatars linked to the people's pages,
  named by their title (`projects/_member_avatars.html`,
  `{% person_avatar %}`). Only there: the people page lists everybody
  with names ("when we look at people we want to see them all").
- **Inactive people are hidden** (decided 2026-11-29 by the user, GitHub
  issue #6: "manage people on projects: hide inactive people (in the
  sidebar of the overview as well)"): members who can't sign in (waiting
  to be activated, or who left) aren't in the project page's "Members"
  (an organization with nobody else isn't either) nor in the people
  page's groups. Those managing members (own staff) find them at the end
  of the people page, collapsed under a quiet "N inactive people"
  (`<details>`, `data-inactive-people`), in the same groups and rows
  ("Remove", the notification choice); clients and externals don't see
  them. Pickers, mentions and assignees offered active people already;
  names in texts, events and assignments keep showing them as inactive,
  and the API's members list keeps them with `is_active`.
- **A project's people page by organization** (`project_groups()` in
  `biwak/organizations/people.py`): own staff, client organizations,
  external organizations (by name), then people without an organization;
  within a group by name, the full name without the organization under
  its heading. For own staff each organization with active people who
  aren't members gets "Add people from …": the "Add someone" modal with
  `?organization=ID`, offering only them, preselected when there's one.
  Clients and externals see the same groups without actions (clients
  without addresses).
- **The page's actions** (decided 2026-11-22): "Add someone", "Invite by
  email" and "Organizations" in the page header (all quiet, icons only on
  phones). **Each row has its actions in it** (decided 2026-11-22, the
  user: the "…" menu and its modals took too many clicks): the choice of
  `notifications.md` as a small select ("Only what concerns me", "Everything") where `can_change_notify_choice()` allows it, saving
  itself on change (`frontend/save-on-change.js`,
  `[data-save-on-change]`, posting to `member_notify`; a Save button
  without JavaScript), and for own staff "Remove", which asks first in
  the existing modal. No "…" menu, no "saved" message (confirmed by the
  user 2026-11-22). While it saves the select is disabled; saved, it's
  enabled with the new value; when the save fails (offline, a network
  error, an answer other than 2xx) it shakes (`.wb-shake`, not with
  reduced motion), goes back to the stored value and is enabled again
  (decided by the user 2026-11-22). The focus stays on it.
- **Removing asks first, and nobody leaves** (decided 2026-11-22):
  "Remove" in the row opens a question (`member_remove`, GET asks
  through `form_response(form=None)` like the trash, POST removes; a page
  without JavaScript): "Remove Bob Example from Website?", saying
  whether Bob still sees the project (own staff in an all-access one) or
  doesn't any more and stops hearing about it, and that Bob is
  unassigned from its open to-dos; for oneself "Remove yourself from
  …?", then the projects page. Only own staff (`can_manage_members()`)
  remove people, anybody including themselves; clients and externals
  can't leave (403 on the page and in the API): notifications cover
  dropping a project or not hearing about it ("Only what concerns me", "No
  mails", unsubscribing), and letting clients and externals leave let
  them get around the organization's decisions about who works on a
  project.

## API, CLI, importer

- **API** (`biwak/organizations/api.py`), own staff only, with the
  pages' rules: `GET|POST /api/v1/organizations/`, `GET|PATCH|DELETE
  /api/v1/organizations/{id}/` (with its people and the read-only sign-in
  setting; `move_ids` for people without an organization at its domains, asked
  whenever `domains` is sent,
  above; `kind`, "client" or "external", "client" when not sent, and
  changed with PATCH while everybody fits, 400 naming who doesn't; external into client with `confirm`, the key its 400 sends, making the staff clients;
  organizations carry `kind` and, for older CLIs, `is_own` too), `POST /api/v1/organizations/{id}/merge/` (`into_id`,
  `confirm`, `sso.md`), `PUT /api/v1/people/{id}/organization/`
  (`organization_id`, null for none). People carry `organization` (the
  name) and `organization_id`; invitations take `organization_id` or an
  existing `organization` by name (400 for an unknown one: create it
  first), else the address's domain decides.
- **CLI:** `biwak orgs [show|create|update|merge|delete|move]` (`create`
  and `update` with `--move ID`, `--move-nobody` and `--kind
  client|external`, `update --confirm KEY` making an external organization's staff clients; the list and `show` say the kind), `biwak members
  invite … --organization NAME | --organization-id ID`; `biwak members`
  shows the organization.
- **The importer** (`biwak/importer/importer.py`): Basecamp's companies
  become organizations by name (ignoring case and spaces); clients and
  collaborators (staff who aren't Basecamp employees) get theirs, a new
  one a client organization for a client, an external one for a
  collaborator (decided 2026-11-28); somebody whose company is an
  organization of the other kind gets none, and the report says so (a
  collaborator without one is an external too). Employees get the own
  organization. The dry
  run says "external" and the company. Clients and collaborators without
  a company get the organization of their address's domain where they
  fit, as invitations do (decided by the user 2026-11-23, `import-basecamp.md`). It assigns and mentions as in
  Basecamp, also for a creator who's an external now.
