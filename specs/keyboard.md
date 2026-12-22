# Keyboard: the command palette, shortcuts, settings and colors

Working without the mouse: a command palette to jump anywhere and do
the common things, and single-key shortcuts inside pages, like GitHub
or Gmail. Also the person's settings page and the colors, which came
with it.

**Status:** built 2026-11-21.

## Decided (2026-11-21)

- The palette offers jumps and actions; searching is one of its actions.
- Single-key shortcuts inside pages, which a setting turns off (WCAG
  2.1.4: single-key shortcuts must be switchable); on by default.
- **Ctrl+K** (Cmd+K on Macs) opens the palette, also with shortcuts
  off; **/** too when not typing (a single key, so it goes with the
  setting). Inside a Markdown field Ctrl+K inserts a link (`editor.md`);
  Escape and then Ctrl+K reaches the palette.
- **The navigation's search** is a quiet magnifier button opening the
  palette, no field-like box (decided after trying it), on the right
  with the other controls on every screen and without the shortcut
  beside it (decided 2026-12-13 by the user; the palette and the help
  name it); without JavaScript a link
  to the search page. The palette's "Search for '…'" leads to the
  search page, which has its own field and filters.

## The palette

A `<dialog>` with the combobox and listbox pattern for screen readers
(`frontend/palette.js`). Arrow keys move, Enter runs, Escape closes,
focus returns where it was.

- **Empty field:** the page's actions, then the others, then bookmarks
  (at most 20), then the pages visited last in this browser
  (`localStorage`, at most 20; a per-browser convenience).
- **Typing** filters actions locally and asks the server for jumps
  (`GET /palette/?q=`, 150 ms debounce, the latest answer wins):
  projects, lists, messages, docs, files, folders, check-in questions and
  people (not to-dos or answers), every word starting a word of the
  title or name, at most 20, grouped by kind, in 5 queries (two for the
  names in mentions, `search.md`; and a query
  or two per title with a mention: titles are shown as the pages show
  them, `Item.shown_title`, found 2026-12-11, verification round 26). Through
  `accessible_to()`, `visible_to()` and `people_visible_to()`: a client
  never finds what they couldn't open or whom they may not know.
  People without a name are found like the `@` list finds them (decided
  2026-11-29 by the user, verification round 8; the search page lists
  no people): by their address for those who see it (`shows_email()`:
  staff, a client their own organization's), by what they read for the
  others ("Someone at <organization>": a word starting "Someone",
  "at" or the organization's name; `_person_matches()` in
  `biwak/palette/queries.py`). Named people aren't found by address.
  Archived projects and their contents last, marked "Archived"; what
  clients can see with the yellow "Clients" badge of the pages (decided
  2026-11-22). The title wins the row: the hint (kind, project,
  shortcut) is cut first. "Search for '…'" is always last.
- **Actions** are decided on the server (`biwak/palette/actions.py`,
  rendered per page as JSON by `{% palette %}` in `base.html`): label,
  URL, type (link, post, focus, copy, theme) and an optional shortcut,
  shown only where they apply and to people allowed to run them
  (`ops.can_create()`, `can_change()`, like the buttons; tested on the
  rendered JSON). The script never decides permissions. Not on form
  pages. Actions with side effects post with the CSRF token
  (`frontend/http.js`) and follow the redirect, like their buttons.
  "To-dos I assigned" is `exact`: it opens its own query, not the one
  remembered for the page.

## Shortcuts inside pages

Never while typing in a field, a `contenteditable` or the live editor,
never with Ctrl, Alt or Meta (except Ctrl+K). The one list is
`palette/_shortcuts.html`, shown in the `?` dialog and on
`/help/keyboard/` (`help.md`).

- **j / k:** next or previous row (to-dos, messages, feed entries,
  search results); the row is marked (`.wb-kb-current`) and its link
  focused. **Enter** (while focus is on the page or the row) or **o**
  opens it.
- **Shift+x:** completes or reopens the current to-do or the page's
  to-do (the palette's "Complete"/"Reopen" shows it). **x** selects:
  the current to-do row on a list, the board and the to-dos page
  (`frontend/select-rows.js`, decided 2026-11-22, `handover.md`), a
  focused tile of a folder (`frontend/files.js`, `files.md`); Shift with
  the arrow keys selects on.
- **c** comment, **e** edit, **b** bookmark, **s** subscribe or
  unsubscribe. A read-only doc, or one the person can't change, has
  "Watch live" like its page's button instead of "Edit", without a
  shortcut (found 2026-12-22, verification round 39).
- **g** then **h** (Home), **p** (projects), **f** (feed), **t**
  (to-dos), **b** (bookmarks); "g" waits one second.
- **?** the shortcuts dialog, **Escape** closes dialogs and menus and
  clears the current row.

**Ctrl+Enter** (Cmd+Enter on a Mac) **submits the form the focus is
in, every form** (decided 2026-11-22, the user: "for example the comment
form"): comments, modals, edit forms in place, new messages and docs.
One handler on the document (`frontend/submit-shortcut.js`), not one
per form, independent of the shortcuts setting: it presses the form's
default button (the first submit button, `requestSubmit()`, so htmx and
the browser's checks run as with a click), once per key press (a held
key or a second press within a second doesn't submit again). A form's
own handling comes first and wins by preventing the default: the
inline "Add a to-do" saves itself, the people picker's and the `@`
list's Enter pick while their list is open.

Rows say what they are through attributes, so one script serves every
page (`frontend/shortcuts.js`): `data-kb-row`, `data-kb-open`,
`data-kb-complete`, `data-select-row`. No page-specific JavaScript.

## The settings page

`/accounts/settings/`, "Settings" in the "Me" menu (decided 2026-11-21),
one form per part, each posting to its own URL and saving itself
(decided 2026-11-23, `ui.md`, "Saving on change"); the old
`/accounts/notifications/` redirects (301). Sections:

- **Appearance** first, so the navigation bar, which shows the accent
  most, stays in view while choosing: a card of its own with the theme
  (light, dark, as the system) and the accent color, stored on the
  person (`User.theme`, `User.accent`) so they follow them to other
  devices; the navigation's theme toggle saves there too, one save after
  the other (fixed 2026-11-29: two quick clicks sent two saves, and the
  first answered last won). Choosing
  applies at once (`data-theme-mode`, `data-accent` on `<html>`,
  `frontend/appearance-preview.js`) and saves; a failed save shows the
  stored choice again.
- **Profile** (decided 2026-11-23 by the user: the theme first, the
  name and image in a card of their own): the name and the profile
  image, drawn or a photo (`people.md`).
- **Language** (`languages.md`): Automatic, Deutsch, English.
- **Notifications** (`notifications.md`).
- **Keyboard:** `User.keyboard_shortcuts` and "All shortcuts" linking
  the help.
- **Sign-in** (decided 2026-11-21): passkeys, the authenticator app,
  connected accounts, sessions and the API tokens (`access.md`, "Sign-in").

The API's `GET` and `PUT /api/v1/me/` read and change
`keyboard_shortcuts`, `theme`, `accent` and `language`.

## The palette of colors

Decided 2026-11-21. Named after Biwak's mountain world, shared by the
accent colors and the project colors (`project-colors.md`); stored as
the name, so changing a value never touches data. The values are first
guesses, to be tweaked.

| Name | Character | Accent |
| --- | --- | --- |
| Heather | violet | yes |
| Lake | clear blue (the default) | yes |
| Forest | deep green | yes |
| Glacier | cool teal | yes |
| Ember | warm orange-red | yes |
| Alpenglow | rose | yes |
| Moss | olive green | |
| Slate | blue-grey | |
| Bark | earthy brown | |
| Berry | magenta | |

- **Lake is the default accent** (decided 2026-12-13 by the user, UI
  review: violet is the generic choice of generated interfaces; Heather
  was the default before): new people get it, and a migration gave it to
  everybody who had Heather (`accounts` 0038), as a stored Heather can't
  tell a choice from the default; Heather stays to choose in the settings.
  The stylesheet's `:root` falls back to Lake as well. The default comes
  first where the accents are listed (`ACCENT_NAMES`, the settings'
  swatches, the API's choices; decided 2026-12-13 by the user); the
  palette's order above, which the project, folder and group colors
  follow, stays as it is: they have no default.
- The clients' amber is not in the palette, so the client badge and
  banner always stand out.
- Tokens in `frontend/styles/main.css`: `--wb-palette-<name>-<shade>`
  (`fill` with white text on it, `fill-hover`, `text`, `text-hover`,
  `bar` for the navigation with white text on it, `tint-bg`, `tint-ink`,
  `ring`, and `-rgb` variants; the bar is in the accent again, white
  text, no amber rule, decided 2026-12-13 by the user: the neutral bar
  was too plain), for light
  and dark; an accent maps them to `--wb-accent-*`. Colors in the
  stylesheet are tokens, never hard-coded.
- **Contrast:** `biwak/accounts/test_palette.py` checks WCAG AA (4.5
  for text, 3 for controls) over all ten and the tones, on the page and
  on the cards' surface, and white and the links' 78% white on every
  `bar`.
- **The page background** is a flat cool neutral, untinted: `#f3f4f6`
  in light, `#111113` in dark (decided 2026-12-13 by the user, UI
  review; it was a warm stone with a hint of the accent before, `ui.md`,
  "Cool neutrals").
