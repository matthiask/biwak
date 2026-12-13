# People: the mark, names and a page per person

How people are shown: a face or a colored mark makes lists, comments
and the lantern quicker to scan; names stay short but unambiguous. The
People page and organizations are `organizations.md`.

**Status:** stage 1 built (2026-11-21); stage 2 (drawn marks) built
(2026-11-22).

## The mark

Decided 2026-11-21:

- `{% avatar person size %}` (`sm`, `md`, `lg`; `frontend/avatar.js` for
  what scripts build), everywhere a person is shown in a list or next to
  their words: the People page and the person's page, comments, messages,
  feed entries, the lantern, assignee pills and the picker, the `@` list,
  subscribers, members, check-in answers and those asked, the live
  editor's others, the "Me" menu (only the mark on phones). Not in mails
  (images there need public URLs and are often blocked) and not in an
  item's history.
- Without a photo: the person's drawn mark (below) in white on the fill
  of a palette color chosen from the id (`PALETTE[id % 10]`,
  `User.avatar_color`), no setting. No initials (decided 2026-11-22:
  they collide and say little to people who don't know the person).
  The full name is the `title` and `alt`.

## Profile images

- **Uploading** in the settings, "Profile image" at the top of
  Appearance: JPEG, PNG or WebP up to 5 MB and 50 megapixels (the
  previews' limit, `biwak/images.py`, checked before decoding: a small
  file can decode to a huge bitmap; refused with "The image has too
  many pixels (50 megapixels at most).", found 2026-11-29, verification
  round 7); a JPEG's pixels are counted after its smaller scale, the
  smallest still 256 pixels across that it's decoded at (Pillow's
  `draft()`, up to an eighth), so a larger photo is fine (wording
  2026-11-29, verification round 6), cut to the middle square,
  scaled to 256 pixels and stored as WebP (`operations.image_data()`,
  storage name `people/<id>/<version>.webp`, a random version per
  upload); "Remove" goes back to the person's drawn mark. People set only their
  own image; admins remove anyone's (an unfitting image) on the person's
  page, recorded in the audit log (`User` is audited).
- **Serving** through a view, never from the storage directly
  (`accounts.views.person_image`,
  `/accounts/people/<id>/image/<version>.webp`): visible exactly where
  the person's name is, to whoever `organizations.people.known_people()`
  lists (own staff everybody, clients the members of their projects,
  externals their projects' people), else 404, also for an old version.
  `Cache-Control: private, max-age=1 year, immutable`; streamed through
  the app also with a bucket (a presigned redirect would be cached past
  its expiry).
- **API and CLI:** `image_url` (or null) on every person; `PUT` (multipart,
  field `image`) and `DELETE /api/v1/me/image/`; `biwak me image FILE |
  --remove`.
- **Basecamp's images** are imported once, never overwriting one set in
  Biwak, and those Basecamp generated are skipped (`import-basecamp.md`,
  decided 2026-11-21).

## The person's page

`/people/<id>/` (`organizations.people.person`), for whoever may know
the person, else 404: the large mark, name, role, organization, the
projects both people are in, admins' "Remove image", and where the
viewer may manage them "Change organization", "Edit the name…",
"Activate…" or "Deactivate…" and "Reset sign-in…": admins manage staff,
staff manages externals, and staff manages clients (decided 2026-12-02
by the user, verification round 12: own staff for clients and
externals, admins for everybody; `access.md`, "Who manages people",
`organizations.md`, "Managing", `activation.md`). The notice that mail
to them bounces, for staff and the person (`mail-sending.md`). No "All people" link at the bottom (decided
2026-11-22: the navigation has the People page).

**Their recent activity** (decided 2026-11-22): their last 5 entries ("Recent activity"), rendered and
merged as the activity does with the person filter (`feed.preview()`,
`activity/_entries.html`), only what the viewer sees, then "All
activity" to `/feed/?person=<id>` (also in the palette), for whoever
may open the page (one rule with the activity's person filter, decided
2026-11-22), and nothing at all when there are no entries.

**Names and marks link here** (decided 2026-11-21) wherever people are
listed (subscribers, a to-do's assignees, members, a team's members, an
organization's people) and in mentions, and (decided 2026-11-22) names
in the activity (actors and the people an event names), the timeline,
the history, comments, a message's and a version's author, when the
viewer may open it (`known_people()`), else plain text: `{% person_page
person %}` for lists (with the mark), `{% person_link %}` for a name
alone, both through `people.linked_name()`, quiet (`.wb-person-link`).
Names inside a link (rows, the lantern) and in mails stay text. Mentions
in mails and in the API's `*_html` aren't links (the text leaves the
site).
Mentions of people deactivated later (decided 2026-11-28, verification
round 1) show their current name, linked, marked "(inactive)" like
assignees (`handover.md`); who the reader may know stays the rule
(`mentions.visible_people()` through `people_who_see(…, active=False)`),
and they can't be mentioned anew (`mentionable_people()` stays active
people only).

## Names

- **Changing a name** (decided 2026-11-21): one's own full and short name
  in the settings ("Name"); others' through "Edit the name…" on the
  person's page, with the split of `activation.md` (staff correct
  clients' and externals' names, admins everybody's: decided 2026-12-02
  by the user, verification round 12), e.g. somebody who signed up as
  "NACHNAME VORNAME". The audit log has it. Others' names are changed
  as the person is under their row's lock (`set_name(actor=)`, found
  2026-12-02, verification round 13: made own staff meanwhile, staff
  renamed them; a 403); deleted meanwhile (its invitation withdrawn),
  the form says "The account of … was deleted meanwhile." (verification
  round 14: a 500 on the page; the API's 400). Not oneself there:
  `/people/<own id>/name/` leads to the settings. Also in the palette
  where the button is. The API: `PUT people/{id}/name/` with
  `full_name` and `short_name` (empty: the first name), the same split,
  one's own too (as the settings); `biwak people rename PERSON NAME
  [--short-name S]` (decided 2026-11-28 by the user, verification round
  2). A `short_name` left out keeps the stored one, and the CLI sends it
  only with `--short-name` (decided 2026-11-28 by the user, verification
  round 3: renaming without it cleared the short name); `MINIMUM` is
  0.83.0, refusing the CLIs 0.81 and 0.82 that still reset it (decided
  2026-11-29 by the user, verification round 4).
- Short names where people are listed (mentions, subscribers, assignees,
  reactions' "Who?", the lantern, pickers): `get_short_name()` (the short
  name if set, else the first word of the full name). The full name in
  every `title`.
- **Without a name** (decided 2026-11-29 by the user, verification round
  6: invited without one, people were shown to clients by their
  address). **Names are required when inviting** (decided 2026-11-29
  by the user, verification round 9, replacing round 6's "names stay
  optional": two nameless people of one organization read the same;
  the page's rows, the API, `--name` in the CLI, `activation.md`);
  people without one, existing or imported, keep what follows. A person without a full name is their address
  only to those who see it (`shows_email()`: staff and externals,
  clients of the same organization, the person); the others read
  "Someone at Example Ltd" (German "Jemand von Example AG"), "Someone"
  ("Jemand") for an individual, decided building it. Also as the short
  name (the address's local part otherwise). `User.name_for(viewer)` and
  `short_name_for(viewer)`; `__str__()` and `get_short_name()` ask them
  for who reads now (`biwak/accounts/readers.py`, the request's person
  or the mail's recipient; nobody, as in the live editor's labels shared
  by everybody in a doc, reads like a client), so every page, mail
  sender, the API's `name` and the `@` list follow. `display_name`
  ("Ada, Example Ltd") doesn't add the organization to "Someone at
  Example Ltd" again (found 2026-11-29, verification round 7), nor do
  the `@` list and the feed's person filter (found 2026-11-29,
  verification round 8; `User.name_has_organization(viewer)`). The
  invitation mail (also "Resend" and "Activate with the mail") and the
  sign-in reset mail are rendered for their recipient like the others
  (`reading_as()`, found 2026-11-29, verification round 7: they showed a
  nameless sender's address to clients). Mentions store the neutral name
  as their label, never the address (`notifications.md`, "Mentions",
  decided 2026-11-29, verification round 7).
- **The same first name** (decided 2026-11-21, several staff share one):
  where someone else the viewer may know has the same short name, it
  becomes "Moritz F." (the last name's first letter); if that still
  collides, everybody involved gets the full name. `display_names(viewer)`
  in `biwak/organizations/names.py`, computed once per viewer (a request's
  user, a mail's recipient) over `known_people()`, not stored, in one
  query (people without a name took two more each until 2026-11-29,
  verification round 8); `{%
  short_name person %}` in templates. The `@` list writes the form unique
  for the one typing. Not for the API's and CLI's `short_name` (data),
  the live editor's labels (one for all who see it) or the audit log.

## Addresses

- **One account per address, ignoring case** (decided 2026-12-04 by the
  user, verification round 15: the Django admin added an account whose
  address differed from another only in case, and every lookup, inviting,
  signing in, the outbox, is `iexact`): a unique index on the lowered
  address (`accounts_user_email_ci`) besides the exact one. Addresses
  change only in the Django admin; its add and change forms say
  "Another account has this address already (capitals don't count)."
  under the address, for the same address exactly too. Inviting finds
  the account ignoring case already (`activation.md`); what still
  races (the importer reading people once per run) fails at the index
  instead of making a twin. Migration `accounts/0035` stops, listing
  them, while addresses differing only in case exist: merge those
  accounts first (production checked before deploying).

## Stage 2: drawn marks

Decided with the user 2026-11-22. **Status:** built (2026-11-22).

- **The drawings** (approved 2026-11-22): 35 in
  `biwak/static/biwak/marks/`, 23 alpine (tent, ibex, marmot, lantern,
  cable car, …) and 12 generic (fox, owl, cup, rocket, …);
  `preview.html` there shows them at 20, 32 and 96 px. One color: a
  shape in `currentColor`, a second tone by opacity only,
  `viewBox="0 0 64 64"`, the motif inside a centered circle of radius
  24, readable at 20 px (no lines under 4 units). New ones follow the
  same rules.
- **Everybody has a mark**, stored (`User.mark`, the file's name), given
  when the account is created: the mark fewest active people of the
  same organization have (ties: the first in the list's order), so a
  team of up to 35 has no repeats. Imported people get one the same way;
  people who left keep theirs. The color stays the id's: a repeated
  mark usually differs in color.
  Confirmed by the user 2026-11-22: `User.save()` gives it to
  every new account without one (sign-up, invitation, the importer, the
  admin), `marks.mark_for()`; the list's order is `marks.MARKS` (the
  preview's: the alpine ones, then the generic ones), people without
  an organization count among each other. "Active" counts everybody
  who hasn't left (`left_at`), also those waiting to be activated: an
  import's people are inactive until then and would otherwise all get
  the first mark. A changed organization keeps the mark. A data
  migration gave everybody there a mark in the order of their ids.
- **No initials:** the mark is shown wherever there's no photo. The full
  name stays the `title` and `alt`.
- **No color choice** (decided 2026-11-22: deriving it from the accent
  color would give everybody the default's).
- **The settings,** "Profile image" at the top of Appearance: **Symbol**
  ("Drawn" until 2026-12-13, decided by the user: the copy names the
  thing, not how it's made; hint "Shown when there's no photo."), the grid of all marks with one's own selected, a click chooses
  (saved at once, like the other choices there); **Photo**, uploading
  as now. A photo is shown instead of the mark; "Remove" brings the mark
  back. Confirmed by the user 2026-11-22: each drawing is a submit button
  (`settings_mark`, `/accounts/settings/mark/`, no script), on the
  person's own color, the chosen one ringed (`aria-pressed`), named
  for screen readers (`MARKS`' names, translated); saving says "Your
  symbol has been saved." and comes back to the section. German:
  "Symbol"/"Foto".
- **Drawing:** like the icons (`frontend/styles/icons.css`), white
  through a CSS mask on the circle, one class per mark
  (`wb-mark-ibex`), so `{% avatar %}`, `frontend/avatar.js` (the live
  editor's others included) and the page's colors need nothing else.
  A test checks that every file has its class and every class its file
  (like `biwak/test_icons.py`). Built: `frontend/styles/marks.css`, the
  class sets the drawing (`--wb-mark-image`), `.wb-mark::before` masks
  `currentColor` with it; the bundle inlines the small drawings.
  `avatar_data` has `mark` instead of `initials`.
- **API and CLI:** `mark` on people (read), changing one's own mark in
  the settings endpoint; the CLI shows nothing new. Built: `mark` on
  every person, `PUT /api/v1/me/` takes `mark` (one of the names, else
  422); `biwak me image --remove`'s help says "Back to the drawn mark."
- **Done when:** tests for giving marks (fewest used, per organization,
  the importer), the settings as staff and client, the avatar's markup
  with and without a photo, the mark classes; the help's settings
  chapter says how.
