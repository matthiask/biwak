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
   completed section show once the page is loaded again (or a live
   update brings them). A row reopened (from the completed section)
   stays where it is, no longer struck through, until then; the to-do is
   back where it was in its list (`todos.md`). `celebrate.js` takes over the submit
   (`data-celebrate="complete|reopen"`, so Shift+x is covered) and turns
   the form around; a failed request submits the form normally. Live
   updates leave a row with `is-toggled` alone (not replaced, removed or
   moved to another list) only until the server answered (decided
   2026-12-13 by the user, verification round 27: until the page was
   loaded again, so a row reopened from the completed section vanished
   with the next update, others' changes to it were lost and the same
   `#todo-N` was on the page twice). Then a reopened row is the to-do's
   row as any other (live updates move it among the open ones); a
   completed one stays its 5 seconds as a row of its own, without the
   to-do's id, so the completed section's row is the to-do's and live
   updates neither remove nor replace the one staying; reopened in place,
   it's the to-do's row again (one coming with an update meanwhile is
   taken out). Reopened by someone else meanwhile, their open row coming
   with an update takes the staying one's place (`data-staying` names
   the to-do; the risks of verification round 28: shown twice for up to
   5 seconds). Reopened in place where its position was taken, it moves
   to the end of its group, where the server put it (decided 2026-12-13
   by the user, verification round 28; `todos.md`), on the to-dos page
   and Home too, which fetch themselves for it (decided 2026-12-13 by
   the user, verification round 29). Reopening removes
   "All done.", also the server's (round 28: only the one the script
   added went). Live updates place the other rows around it, not by
   index. For its 5 seconds a completed row has no grip and can't be
   selected (`todos.md`, "Completed to-dos aren't dragged"); reopened in
   place, it gets back what it had, each attribute its own value (found
   2026-12-13, verification round 28: the rows of the to-dos page and
   Home, which have no `data-todo`, got `data-select-row="undefined"`
   and the selection bar answered 404); Shift+x on a
   row collapsing does nothing, and the keyboard's current row moves to
   the next one when it goes. On pages without live updates, a heading
   whose rows all collapsed stays until the page is loaded again. On the
   to-do's own page the icon pops and the page follows the redirect.
2. **The last open to-do of a list:** "All done." when the whole list
   is done: no open row in the list nor in the completed section (one
   reopened there is open, as the server counts it; verification round
   29: it said "All done." with one of them open). No burst of dots (cut, decided 2026-12-13 by the user, UI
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
