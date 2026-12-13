# Project colors

A color per project, so projects are told apart at a glance.

**Status:** built (2026-11-21).

- **The names:** one of the palette's ten (`keyboard.md`: Heather, Lake,
  Forest, Glacier, Ember, Alpenglow, Moss, Slate, Bark, Berry), or empty.
  Never the clients' amber. `Color` in `biwak/accounts/models.py` is the
  one list (`Accent` the six of them offered as accents);
  `Project.color` stores the name.
- **Set by staff** on the new-project and edit forms, as a row of radio
  swatches (`ColorSwatches`, `forms/color_swatches.html`; decided
  2026-11-21): a small rounded square per color plus a struck-through
  "None", the name as accessible label and `title`, the checked one
  ringed in the accent color. API: `color` (a name or `""`) on `POST
  projects/` and `PATCH projects/{id}/`, `color` and `color_name` on
  `ProjectOut` (clients see them). CLI: `biwak projects create|update
  --color NAME|none`.
- **Folders** have colors too, chosen and never suggested
  (decided 2026-11-21, `files.md`, "Folders").
- **Suggested** for new projects (`suggested_color()`): the first color
  no active project has, else the least used; preselected in the form,
  used by the API when `color` is left out. Archiving frees a color.
- **Shown** always with the name, never as the only signal: the
  project's card has its name in a head of the color's tint (decided
  2026-12-13 by the user, UI review, instead of a stripe on the side; as
  a group's heading and a folder's tile), the project page's header on
  the same tint, the name in its ink (decided 2026-12-13 by the user, UI
  review, variant A of two, instead of a 3px line under it; neutral
  without a color), and
  `{% project_dot %}` (a small rounded square, not a round dot, which
  reads as "unread", decided 2026-11-21; contrast 3:1 checked) before
  the name in the archived list, the feed across projects, search, the
  to-dos page across projects, the check-ins due, the person's page, the
  bookmarks page (cards, and the dot before each project's heading of
  bookmarked items; decided 2026-11-30 by the user) and the palette. Not
  in breadcrumbs, mails or the lantern.
