# To-dos

A to-do is one thing to do. It belongs to a list, which belongs to a
project. Staff create lists with "New list" on the project's page: a
title, a description, and whether it's shown as a list or a board.
Type `@` in the title or the description to mention a person.

## Lists and groups

- **Add a to-do** opens a form in the list: title, notes, assignees, a
  start and a due date and how it repeats. <kbd>Ctrl</kbd>+<kbd>Enter</kbd> adds it
  and starts the next one, <kbd>Esc</kbd> closes the form.
- **Add from text:** drop a Markdown or text file (`.md`, `.txt`)
  onto a list's page, or onto a list on the project's page, or use "Add
  from text…" in the list's "More" menu to paste a text or choose a
  file. Headings become groups, list items become to-dos (`- [x]` ones
  completed), and what's indented under an item becomes its notes. A
  text without list items gives a to-do per line. The preview shows
  what will be added before you press "Add 12 to-dos"; you can pick
  another list there. Up to 500 to-dos at once. Those watching the list
  and the people mentioned get one notification for all of them ("Ada
  added 12 to-dos."), counting the to-dos they still see when it
  reaches them.
- **Groups** are cards inside a list, each with its name as the heading
  ("New group"); the to-dos outside groups come first. The "…" next to
  a group's name edits it (its name and a color), moves it up or down
  or removes it; removing it keeps its to-dos. A color tints the group's
  heading. In a long group the heading stays at the top
  of the window while you scroll. Drag a group by its grip to move it
  with its to-dos.
- **Order:** drag a to-do by its grip to move it within the list or
  into another of its groups. Click several grips to select several
  to-dos and drag them together. Into another list, and without a
  mouse, use "Move to..." in the to-do's "More" menu.
- **Board:** "Board" shows the groups as columns, "List" goes back, for
  this visit. How a list opens is its "Shown as" in "Edit list…" in its
  "More" menu. Dragging between columns moves the to-do to that group
  and tells who is subscribed to it or watches the list (see
  [Notifications](notifications.md)).
- **Filters:** "Filters" in the list's header shows only the to-dos
  assigned to somebody, to you or to nobody, or (staff) to someone in a
  team, and in a list with groups only one group; clicking a group's
  heading shows it alone. "Reset filters" shows all again.
- **Completed:** the latest finished to-dos show below the list, under
  "Completed (N)", newest first; "Show more" adds older ones.
- **Archive:** finished lists go out of the way with "Archive" in the
  list's "More" menu; "Unarchive" brings them back. An archived list
  stays readable, but is left out of the project's lists (under the
  lists, "3 archived lists" leads to them), of your to-dos and of the
  calendar link, and its recurring to-dos don't repeat. No to-dos can
  be added to it.
- **Copy:** "Copy…" in the list's "More" menu (staff) copies its open
  work into this or another project: the description, the groups and
  the open to-dos with their notes, checklists, attachments and repeat
  rules, not comments. Assignees stay where they can see the copy; the
  dialog names who would be added to the project or left out. The due
  dates stay, move by a number of days or go. The copy is internal
  unless you tick "Visible to clients". The mentions it copies tell
  nobody; mentioning somebody again in the copy tells them, as does a
  mention you add to its title.
- **Move to another project:** "Move to another project…" in the list's
  "More" menu moves it with everything in it. The dialog names who
  would be added to the project and who won't see it there, and asks
  first if clients there would see it. Single to-dos move between the
  lists of their project only.
- **Merge into another list:** "Merge into another list…" in the list's
  "More" menu (staff) moves its groups and to-dos into another list of
  the same project and puts the emptied list in the trash, from where
  it can be restored. The dialog says first what changes for clients.
  Nobody is notified.

## Changing several at once

On a list (also as a board) and on the to-dos page you can select
to-dos and assign, move or date them together, for example when
somebody leaves and their to-dos go to someone else:

- **Selecting:** <kbd>Ctrl</kbd>-click (<kbd>⌘</kbd>-click on a Mac) a
  to-do to add it to the selection or take it out, <kbd>Shift</kbd>-click
  to select everything from the one clicked last. With the keyboard,
  <kbd>x</kbd> selects the current row (<kbd>j</kbd>/<kbd>k</kbd> move),
  <kbd>Shift</kbd>+<kbd>↓</kbd>/<kbd>↑</kbd> selects on. A plain click
  opens the to-do as always. <kbd>Esc</kbd> or "Deselect" clears the
  selection.
- **Assign…** in the bar at the bottom: choose the people and whether
  they come "Instead of the current assignees"; without it they're
  added. Each new assignee gets one notification for all of them ("Ada
  assigned you 23 to-dos"); assigning only yourself, those following
  the to-dos read "Ada took on 23 to-dos". Taking somebody off is done
  per to-do.
- **Move…** moves them to a list or one of its groups. Staff can choose
  another project, or "New list". Before to-dos become visible to
  clients it asks first, saying what clients will see; into another
  project it first says who will be added to it and who won't see the
  to-dos there. Clients move within the project.
- **Due date…** gives them all one due date ("Set a date"), moves their
  dates by a number of days ("Move by") or removes them ("Remove").
  Their subscribers are told once for all of them.

Every change is all or nothing: if one of the to-dos was trashed or you
can't see it anymore, nothing changes and the form says so.

`biwak todos assign 12 13 14 --to 7 [--replace]`, `biwak todos move 12
13 --list 5 [--group 8] [--confirm KEY] [--show-to-clients]` (`--confirm` with the key
the command names, into another project, once you've read who's added
and dropped; `--show-to-clients` for
internal to-dos into a list clients see, once you've read what they'll
see) and `biwak todos dates 12 13 --due 2026-12-20`
(or `--shift 7`, `--remove`) do the same.

## A to-do

Tick the checkbox on a row to complete it (<kbd>Shift</kbd>+<kbd>x</kbd>
on the current row), or open the to-do and press "Complete". "Reopen"
undoes it. A completed row stays checked for 5 seconds (it can't be
dragged or selected then), so a mis-click is undone with the same
checkbox; a reopened to-do goes back where it
was in its list (at the end of its group if that place is taken).
Everybody who sees a to-do can complete it, and completing it
completes it for all assignees.

A to-do that won't be done any more is **obsolete**: "Mark as obsolete"
in its "More" menu (or the command palette) completes it without it
counting as done; "Reopen" undoes it. A repeating to-do marked obsolete
creates no next one.

The to-do's page shows its facts (assigned to, due on, starts on, repeats,
when and by whom it was created) and notes. Click them, the title or
"Edit" (<kbd>e</kbd>) to change them in place; "Save" or "Cancel" goes
back. To choose people, type in the field: the list shows who matches,
<kbd>↑</kbd>/<kbd>↓</kbd> and <kbd>Enter</kbd> pick, the × on a name
removes it. From the keyboard, <kbd>←</kbd> at the start of the field
reaches the names: <kbd>←</kbd>/<kbd>→</kbd>, <kbd>Home</kbd> and
<kbd>End</kbd> move between them, <kbd>Delete</kbd> or
<kbd>Backspace</kbd> removes the one you're on, and typing goes back to
the field.

- **Title and notes.** A task list in the notes (lines starting with
  `- [ ]`) can be ticked in place, and the list's rows show how many are
  done.
- **Assignees:** any number of people who can see the to-do. Staff who
  aren't members of the project become members when you assign them.
  Clients can only assign members. Removing somebody from the project
  takes them off its open to-dos. Deactivated people stay assigned until
  someone hands their to-dos over; "(inactive)" follows their name.
- **Due on:** a date. Overdue to-dos are marked.
- **Starts on:** for work that can't start yet, a start date before the
  due date. Rows show both ("3–7 Dec"). Until it starts, My to-dos, the
  to-dos page and Home list it at the end under "Starting later (N)".
- **Repeat:** see below.

Below the notes are the comments, with reactions (a quick emoji or a
short text) and attachments ([Messages, docs and files](files.md)).
Type `@` to mention a person; they are told and subscribed
([Notifications](notifications.md)).

Your own comments have a "…" menu: **Edit comment…** changes the text;
the comment then says "edited" next to its date. **Delete comment…**
asks first, then removes its text, reactions and files; "Deleted
comment" stays in its place. Nobody can edit or delete someone else's
comment. Editing or deleting doesn't tell the people following the
item; a mention you add by editing notifies the person. The same goes
for comments on messages, docs, files and check-in answers.

Between the comments, quiet lines say what happened to the to-do, with
who did it and when: completed and reopened, moved, people assigned or
removed ("Ada took this on" and "Ada gave this up" for herself), a new
title or due date, trashed and restored. Edits of the
notes aren't listed; staff find them in the History, in the to-do's
"More" menu.

The line saying someone completed the to-do takes reactions of its own:
a "🎉" for getting it done. Only the person who completed it is told,
in the lantern.

## Old to-dos

When nobody touched an open to-do for 90 days (no change, no comment, no
move), the staff following it get a mail ("12 to-dos will be marked as
obsolete"). Two weeks later it's marked as obsolete, unless somebody
kept it: "Keep open" in the mail or in the banner on the to-do's page
(staff only), or any comment or change. "Reopen" brings it back.

A group can keep its to-dos for a year instead, for a backlog or a list
of ideas: "Keep untouched to-dos for a year" in the group's form (staff
only).

## Repeating

Choose how often it repeats: daily, weekly, monthly or yearly, with an
interval, weekdays, or the nth weekday of the month. Optionally set
"Repeats until" or "Repeats left". A repeating to-do shows a repeat
icon; pointing at it says how it repeats.

Completing a repeating to-do creates the next one at the end of the
same list and group, with the same title, notes, assignees and
subscribers, due on the rule's next date after today (or after the due
date, when you complete it early). Its checklist starts again with every
box unticked, and the new one links back ("Previous: ..."). Bookmarks
move to the new one. Comments stay with the completed to-do. Putting the
next one in the trash ends the series.

## The to-dos page

**To-dos** in the bar shows your open to-dos across all projects, by
project, list and group. Grouped by due date, they are in Overdue,
Today, This week (until Sunday), Next week, one section per month after
that, and No date. Every project has the same page for its own to-dos.
Completing works in place. Open to-dos whose start date hasn't come yet
are in "Starting later" at the end.

The filters apply as you change them:

- **project** and **assigned to**: your own by default, or anybody,
  nobody, or a person. People who left are listed under "Inactive", so
  their open to-dos can be found and handed over;
- **team** (staff, when there are teams): the to-dos assigned to its
  members;
- **assigned by**: "Me" shows the to-dos you gave to others;
- **state**: "Completed" shows finished to-dos, latest first;
- **visibility** (staff): visible to clients or internal;
- **group by**: project (the default) or due date.

Your browser remembers the filters; "Reset filters" forgets them and
keeps the grouping.
To-dos of archived lists don't show here.

## The calendar

"Calendar" in your menu shows a link to a calendar feed (iCal) of your
open to-dos that have a due date, as all-day events. Add it to your
calendar app as a subscription. The link works without signing in, so
keep it to yourself; "Make a new link" replaces it and the old one stops
working. The feed only shows what you can see.
