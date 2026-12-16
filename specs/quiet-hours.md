# Quiet hours and out of office

Mails wait while people aren't working: outside their working hours
(like Basecamp's "Work can wait") and while they're away. Decided with
the user 2026-11-22.

**Status:** built (2026-11-22).

## One time zone

The installation's (`TIME_ZONE`) for working hours and away dates; no
time zone per person (decided 2026-11-22: Biwak is for working
together, so the shared time matters more than the local one, and DST
doesn't change everywhere on the same day). Check-ins use it too: their
own time zone per question goes (`checkins.md`, decided 2026-11-22).

## Quiet hours

- **Per person, off by default** (decided 2026-11-22): working days
  (Monday to Friday preset) and hours (08:00–18:00 preset, in the
  installation's time zone) in Settings
  under Notifications; the API (`GET/PUT /api/v1/me/notifications/`)
  and CLI (`biwak notifications --quiet-hours …`) too. The fields on
  `User`: `quiet_hours`, `working_days`, `working_from`,
  `working_until`; when mails wait: `biwak/accounts/quiet.py`.
- **Mails only:** the lantern in the app keeps everything as it
  happens. Outside working time, notification mails and digests wait;
  at the start of the next working time they go out as **one mail**
  (the digest's form: everything that happened, grouped by project),
  or as usual when only one is waiting.
- **Nothing bypasses** (decided 2026-11-22): mentions and "Tell them
  now" wait too.
- **Not held:** sign-in codes, security mails, invitations, mail reply
  errors, check-in questions (they're asked at their own time, which
  the person can set); a question mail's retry after a failed attempt
  does wait, like other retries (decided 2026-12-04 by the user,
  verification round 16, `mail-sending.md`). Bounce handling unchanged.
- **Check-in summaries are held** (decided 2026-11-22) during quiet
  hours and while away, like other mails: `summarize_due()` keeps a
  `HeldSummary` per person whose mails wait, `send_held_summaries()`
  (part of `checkins.run()`, so of `send_mails`) mails it once they may
  get mail again, as its own check-in mail next to the rest. Checked
  again then like `summarize_due()` (decided 2026-11-28): not after
  choosing another mode or unsubscribing, not to who can't see the
  question any more; while every answer is in the trash (the
  question's too) it keeps waiting, until restored or purged (decided
  2026-11-28 by the user, verification round 2: it was dropped). **One
  mail per question** (decided 2026-11-28 by the user, verification
  round 2; it was one per occurrence): the occurrences that waited one
  after the other, oldest first, the subject "answers from 22 March 2027
  to 5 April 2027" for several (`mails.summary_mail()` with a list);
  only the occurrences with answers left.
- **People away aren't asked check-in questions** (decided 2026-11-22):
  no question mail, not among the occurrence's people asked, so not
  missing in it (`_ask()`; away on the occurrence's date, in the
  installation's time zone, not the run's: decided 2026-11-28). Quiet
  hours don't keep questions back.
- **Delivery "daily digest"** sends the digest at the start of the
  first working time of the day instead of its fixed time when quiet
  hours are on. "None" stays none.
- Where it's decided: in the sending loop (`send_mails`): a
  notification whose recipient is in quiet time is left unsent and
  looked at again on later runs; nothing is dropped. A mail that failed
  and is retried in quiet time waits the same way (`mail-sending.md`,
  decided 2026-11-29 by the user, verification round 9), check-in and
  stale to-dos mails too (decided 2026-12-04 by the user, verification
  round 16). The waiting doesn't count towards the outbox's 24 hours of
  trying: released, it's tried again (decided 2026-12-04 by the user).

## Out of office

- **"Away until <date>"** with an optional note (one line, at most 200
  characters), set by the person in Settings ("Out of office"), by
  admins for others (when someone forgot), and in the API (`PUT/DELETE
  /api/v1/me/away/` and `/api/v1/people/{id}/away/`, `away_until` and
  `away_note` on every person the reader may know, null and empty on
  the others) and CLI (`biwak away`). Ends by itself
  the day after the date; "I'm back" ends it early. The date is today or
  later and within 20 years of today, like due and start dates
  (`start-dates.md`; decided 2026-12-02 by the user, verification round
  13): "Dates must be within 20 years of today." at the form's field, a
  400 in the API. `User.away_until`,
  `User.away_note`; `set_away()`/`end_away()` in
  `biwak/accounts/operations.py`.
- **Shown** (decided 2026-11-22): their mark gets a small away sign
  and the title "Away until 3 Dec: <note>"; the people picker, the `@`
  list and teams' entries say "away until 3 Dec"; assigning or
  mentioning them shows the note once in the form ("Ada is away until
  3 Dec: back on the 4th, ask Bob meanwhile"). Their person page says
  so. An open to-do's page shows that note under "Assigned to" for
  each assignee away, overdue or not (decided 2026-11-23: overdue
  to-dos especially, but useful on all; not once it's completed). Its
  row (lists, Home, by due date) says "(away until 3 Dec)" after the
  name, also only while open. The CLI's `todos` lists add "(away until
  2026-12-03)", `todos show` and `todos assign` with the note; the
  triage skill mentions it for to-dos the user waits on. Not told when
  assigning or mentioning through the API, the CLI or a mail reply, nor
  later in the lantern or mails (decided 2026-11-23: too much). Not a reason to leave them out: they can still be assigned.
- **Mails held** (decided 2026-11-22): nothing is mailed while away
  (also not digests); the lantern collects as usual. When the away
  time ends, one digest of what happened meanwhile goes out (grouped by
  project, like digests), respecting quiet hours.
- Clients see the away sign and note of people they may know, like the
  mark itself (`{% avatar %}` asks `known_people()` as for the image:
  found 2026-12-14 in verification round 30, the title carried the note
  of staff they may not know on every feed entry). The title's name
  stays the full name: who acts is named (`access.md`), a comment's
  header too. The API the same: `person_out()` gives `away_until` null
  and `away_note` "" for people the reader may not know (`known_ids()`,
  looked up once per request as for `{% avatar %}`; decided 2026-12-14
  by the user, verification round 31: comments, the feed, reactions,
  answers and `completed_by` carried the notes of staff). Neither for
  people who left: deactivating keeps the away time and note, the
  pages and the API leave them out (`person_out()` checks `is_active`,
  verification round 32).
  The live editor's presence carries no away note at all: one message
  goes to everybody in the doc, clients too (decided 2026-12-14 by the
  user, verification round 30).

## How it's built (2026-11-22, confirmed by the user the same day)

- **Held, then one mail** (`hold()` and `_send_held()` in
  `biwak/activity/mails.py`, `Notification.held_at`): every
  `send_mails` run marks the unsent notifications of people whose
  mails wait now (`hold()`: away today, or quiet hours and outside the
  working time) with `held_at`, and
  leaves those people out. Once they may get mail again, what's held
  goes at once: one digest-form mail (`digest_mail()`, kind `digest`),
  or the usual item or batch mail when it's one mail's worth (one item
  or one batch). Only the groups (an item, a batch) whose newest change
  is `MERGE_AFTER` (10 minutes) old, with what came since the holding:
  a group with a newer change isn't held any more and waits as a whole,
  from the release as a new change does (`waiting_since`, `due()`;
  found 2026-12-14 in verification round 32: released at once, a mail
  went within a to-do's first minute, before somebody taken off in it
  was forgotten; decided 2026-12-16 by the user, verification round 33:
  releasing only the older changes split one item's into two mails, the
  older at the release, the newer minutes later). Nothing depends on remembering when the quiet time
  started, so "I'm back", turning quiet hours off and changing the days
  all just work. Notifications read in the lantern meanwhile aren't
  mailed, as before; switching to "No mails" keeps them unsent, and
  switching back to a mail per change sends them, and whatever piled up
  meanwhile, as this one mail (decided 2026-11-28, `lantern.md`);
  switching from the daily digest to a mail per change sends what
  waited for the digest as this one mail too (decided 2026-11-28), a
  digest whose mail failed and waits for its retry too: its retry puts
  them back held, since when they were due (decided 2026-12-07 by the
  user, verification round 19: they went as a mail per item).
- **Digests** with quiet hours: due whenever the person is in their
  working time (so at its start on working days), with the
  notifications before today's midnight and everything held; without
  quiet hours at 07:00 as before, plus what was held while away. What
  waited for digest people goes with the next 07:00 after it stopped
  waiting, not at once on "I'm back" or turning quiet hours off (decided
  2026-11-29 by the user, verification round 4): `hold()` moves
  `held_at` to the run's time once after each 07:00 it still holds it,
  and without quiet hours a held notification goes with the digest
  once `held_at` is before the last 07:00 (`mails._last_digest_time()`).
  With quiet hours the digest goes at the start of the working time,
  and so does what waited: at the next start of the working time after
  it stopped waiting, not at once on "I'm back" during the working time
  (decided 2026-11-29 by the user, verification round 5): `hold()`
  moves `held_at` past each start of their working time it still holds
  it (`quiet.last_working_start()`, `mails._last_release()`), and the
  digest leaves out what was held since the last start. Nor does a
  digest take what is about an item within its creation's minute
  (`feed.WITH_CREATION`, as `mails.due()`): held after the digest
  (`mails._not_too_new()`), it goes with the next one (found 2026-12-16
  in verification round 33: a to-do of the last seconds, held, was in
  the digest at the start of the working time before somebody taken off
  in it was forgotten). This doesn't
  depend on a `send_mails` run having held it since the last release
  (found 2026-11-29, verification round 5: with cron down, it went at
  once): "I'm back" (`end_away()`) and changing the quiet hours or the
  working time (`set_notification_settings()`) first hold what waits
  for the person, if their mails wait at that moment, as of then
  (`mails.hold_before_release()`), so it goes at the next release after
  the change. Away ending by itself needs nothing: it ends at midnight,
  and the next release is after that anyway. The mails the outbox holds
  as rows (question, stale to-dos and "added you" mails, made for their
  release) follow the same way (decided 2026-12-04 by the user,
  verification round 17: held for the old return, a daily question was
  dropped as not due then): "I'm back", setting the time away and
  changing the quiet hours or the working time move them to the
  release after the change, `quiet.next_release()`
  (`outbox.sending.follow_release()`; at once when the mails don't wait
  any more).
- **Working time:** `working_from` inclusive, `working_until`
  exclusive, both on the same day (no working time over midnight; quiet hours
  need a working day, turning them off keeps the days and hours);
  `working_days` as `date.weekday()` (0 Monday). Away ends at the
  installation's midnight after `away_until` (without quiet hours the
  mail after being away goes then, a digest at 07:00); nothing clears the
  fields, `is_away` compares with today.
- **Away for others:** admins only (`can_set_away()`), on the person's
  page ("Set away…" as a modal, `organizations.people.person_away`;
  "End away" while away) and the API; not for oneself there (the settings) and not for inactive people
  (`can_set_away()` refuses them, so the API answers 403; verification
  round 4, 2026-11-29: the API set them away).
- **One mail's worth:** "as usual when only one is waiting" means one
  item, or one batch of files or assigned to-dos. What waited goes at
  the start of the working time without the 10-minute merge. A batch
  of files still going up then waits its usual time, as without quiet
  hours (`mails.uploading()`; decided 2026-11-29 by the user,
  verification: its first files went at the start, the rest in a mail
  of their own). So does a digest, with or without quiet hours, and it
  takes the whole batch, also its files after midnight or not held
  (`mails._whole_batches()`; decided 2026-11-29 by the user,
  verification round 6: it took the held part, or the part before
  midnight, the rest came the next day). Digests
  have no cap, so neither has the mail after being away.
- **Wording:** "Out of office" (the settings' heading), "I'm back",
  "Welcome back.", "Set away…" and "End away" (admins), "Set Ada away"
  (the modal), "In the time zone Europe/Zurich, the same for
  everybody."; German "Ruhezeiten", "Abwesenheit", "Abwesend bis 3.
  Dez.: …", "Ich bin zurück". The CLI's `members` and `people` show
  "(away until 2026-12-03)" after the name.
- **Shown:** a ring in ember around the mark and a beach umbrella
  (`bi-umbrella-fill`) on an ember dot at its lower right (`{% avatar %}`,
  `frontend/avatar.js`; decided 2026-12-14 by the user: the small grey
  moon before it went unnoticed, above all among a conversation's
  faces);
  the mark's title is the name and on a second line "Away until 3 Dec:
  <note>" (the date with the year when it isn't this one). Pickers and
  the `@` list add "away until 3 Dec" to the entry; the team's page and
  the People page's teams section after the member. The note shows in
  the form below the field (`.wb-away-notes`, `frontend/away.js`), once
  per person and form,
  also for each member when a team is picked. "Teams' entries" are the
  members on a team's page and in the People page's Teams section.
