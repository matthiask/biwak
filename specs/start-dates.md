# Start dates on to-dos

An optional start date: a to-do that can't start yet stays out of
current work until it can. Decided with the user 2026-11-22.

**Status:** built (2026-11-22).

- **`Todo.starts_on`**, only together with a due date and not after it
  (validated in the operation, `check_dates()` in
  `items/operations.py`, the form, the API: "A start date needs a due
  date.", "The start date can't be after the due date."). Removing the
  due date removes the start date (API `due_on: null`, CLI `--due
  none`), as removing a rule removes its ends; moving the due date
  before the start is refused. Set next to the due date (decided
  2026-11-22: both fields are always there, start first, both with a
  short visible label, "Start" and "Due", and the calendar icon in the
  inline form; a start without a due date is refused with "A start date
  needs a due date." at the field; the start's `max` is the due date,
  `frontend/start-date.js`). The to-do's page shows "Starts on" as a
  fact of its own when set, before "Due on", mails a "Starts on" line.
- **Rows** show the range (`biwak.formats.format_range()`: "3–7 Dec";
  across months "28 Nov – 3 Dec"; in German "3.–7. Dez."; with the
  year when it isn't this one, on both ends across years) where they show the due date, the overdue
  badge too ("Overdue · 20–24 Nov"); overdue as now by the due date,
  "Today" alone on the due date.
- **Hidden until they start** (decided 2026-11-22): before its start
  date a to-do isn't in "My to-dos", the to-dos page's default view and
  Home's current work; those show a collapsed "Starting later (3)"
  part at the end (`due.started()`, `due.starting_later()`,
  `items/_starting_later.html`). Lists, the board and search show it
  as always.
  "Today" is the installation's (one time zone, `quiet-hours.md`).
  On the to-dos page that's the open to-dos in either grouping (not
  "Completed"), one flat list, not grouped like the page, the next to
  start first, each row with its project
  and list; on Home the part closes "Due" and holds my to-dos which
  would be there (due within the 7 days) but haven't started, and
  "Waiting on others" has its own (decided 2026-11-22). The API's
  `GET /todos/` takes `started` (true: started or without a start date;
  false: starting later; absent: everything, decided 2026-11-22), the
  CLI `biwak todos --started/--not-started`.
- **The calendar feed** shows the range as an all-day event from start
  to due date.
- **Recurrence:** the next to-do keeps the distance between start and
  due date.
- **Changing it** records an event like the due date: the edit lists
  `starts_on`, the data carries both dates and what they were; the
  timeline says "changed the dates to 3–7 Dec 2026" once a start date is
  or was set, also when only the due date moved, else as before. Notifications as for due dates.
- **API and CLI:** `starts_on` next to `due_on`; `biwak todos create|update … --starts
  DATE` (`none` removes it), tables show "start – due".
  **Importer:** Basecamp's `starts_on`; one without a due date or after
  it is dropped silently.
- Copying a list (`lists-across-projects.md`) shifts start dates with
  due dates.
- **Reasonable dates** (decided 2026-12-02 by the user, verification
  round 12: shifting past 9999 was a 500, finding 10): due and start
  dates and "repeats until" people enter are within 20 years of today,
  before or after (`ops.REASONABLE_YEARS`, `reasonable_range()`,
  `check_reasonable()`, the one place): further is an editing error,
  "Dates must be within 20 years of today." at the form's field, the
  API's 400. Through the pages' forms, the API, "Due date…" ("Set a
  date" and "Move by", `date_todos()`) and copying a list with shifted
  dates (`copy_list()`). Only what's entered and changes is checked: a
  date stored before (or imported, Basecamp's dates come as they are)
  stays when something else is saved or it's sent unchanged. Shifting
  (`ops.shift_date()`, decided on the way 2026-12-02): a date within
  the range must stay within it; one outside it from before moves along
  with the others (existing data isn't refused, and its to-do keeps the
  distance between its dates), unless it would pass what a date can be
  (year 9999), refused the same way, all or nothing. A repeat's next
  to-do isn't checked (its date comes from the rule).

## Decided on the way (confirmed by the user 2026-11-22)

- German: "Beginnt am", "Beginnt", "Beginnt später (N)", "hat die Daten
  auf … geändert", "Ein Startdatum braucht eine Fälligkeit.", "Das
  Startdatum kann nicht nach der Fälligkeit liegen."
