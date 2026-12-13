# Celebrations and animations

The tool celebrates achievements a little, for example finishing a
to-do, and moves a bit more in general.

**Status:** built (2026-11-21).

## Principles

- **Short and quiet:** 150 to 600 ms, no sound, never blocking: the
  action is done on the server, the animation only follows it. Nothing
  animates on page load.
- **`prefers-reduced-motion: reduce` turns everything off;** the scripts
  then don't intercept, except a to-do row's check, which behaves the
  same without moving (below).
- **CSS first;** JavaScript only adds or removes a class. No animation
  library, no canvas. Colors from the palette tokens.
- **One celebration per action.** Not: confetti over the page, streaks
  or counters, sounds, more emojis in the picker.

## Moments (decided 2026-11-21)

`frontend/celebrate.js`, `reactions.js`, `lantern.js`, keyframes in
`main.css`.

1. **Completing a to-do:** the check pops in the accent color and the
   title strikes through. A row then stays where it is, checked and
   struck through, for 5 seconds, its check reopening it in place, and
   collapses after them; the page isn't loaded again, on every page with
   to-do rows (decided 2026-12-13 by the user, UI review: the row
   collapsed at once and the page reloaded, a mis-click was gone and the
   list jumped). Counts, the next occurrence of a repeating to-do and the
   completed section show once the page is loaded again. A row reopened
   (from the completed section) stays where it is, no longer struck
   through, until then. `celebrate.js` takes over the submit
   (`data-celebrate="complete|reopen"`, so Shift+x is covered) and turns
   the form around; a failed request submits the form normally. Live
   updates leave a row with `is-toggled` alone (not replaced, removed or
   moved to another list). On the to-do's own page the icon pops and the
   page follows the redirect.
2. **The last open to-do of a list:** "All done." when the whole list
   is done. No burst of dots (cut, decided 2026-12-13 by the user, UI
   review: decoration; the row collapses like any other).
3. **Reactions:** a new pill scales in (`is-new`), a growing count bumps
   (`is-bumped`, to 1.15, decided 2026-12-13 by the user, UI review:
   1.5 was loud), also when others' arrive live; nothing on load.
4. **The lantern:** its dot pulses (to 1.15, as the bump) when the
   unread count grows live; new
   entries slide in when a live event reloads the open menu.
5. **Small transitions:** menus and the reaction picker fade in (100
   ms), modals scale in (`@starting-style`); rows new to a list are
   highlighted (`wb-live-new`, `lantern.md`), they don't slide in too
   (decided 2026-12-13 by the user, UI review: one effect).
