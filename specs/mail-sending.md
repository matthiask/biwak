# Sending mail through Resend, with an outbox

Outgoing mail is queued in the app and sent through Resend's API, so
nothing is lost when Resend is down and nothing is sent twice. Replies
coming in are `notifications.md`.

**Status:** built and live in production (2026-11-21).

## The outbox

- **Explicit, not Django's default mailer:** the app's mails call
  `outbox.send(message, kind)` (`biwak/outbox/sending.py`) instead of
  `message.send()`; allauth's go through the account adapter's
  `send_mail()`. The default mailer (`EMAIL_URL`) is the transport the
  outbox sends with, so `mail_admins` and Django's error mails go around
  the outbox (they can't loop), and tests keep the locmem mailer.
- **`OutgoingMail`:** the serialized message, its kind, attempts, next
  attempt, sent, Resend's message ID, the last error, the delivery
  state. Not audited (only the system writes it); a read-only admin with
  a state filter (waiting, sent, given up), showing the item a mail is
  about (`item`, linked to its page; found missing 2026-11-29,
  verification round 4).
- **Queued in the transaction of the change** (notifications and
  digests where they're marked sent, invitations, refused replies,
  login codes, check-in questions and summaries where the occurrence is
  asked or summarized). Every row a change makes is committed before
  any attempt (found 2026-12-05, verification round 18: check-in mails
  were made one person at a time after the commit, each attempting at
  once, and a run killed during a slow attempt, the CronJob's 300
  seconds, left everybody after that person unmailed for good).
- **Sending:** at once after the commit (one attempt, 10 second
  timeout); a new row is due for `retry()` only a minute later, so the
  two don't race. `send_mails` retries with backoff (1, 2, 5, 10, 30
  minutes, then hourly, at most 200 a run); Resend's 429 isn't a failed
  attempt (the run stops, the row waits a minute).
- **No double sends:** `deliver()` locks the row
  (`select_for_update(skip_locked)`), and an `Idempotency-Key`
  (`<host>/outgoing-mail/<id>/<created>/<to>`: installations may share a
  Resend account, and a recreated database starts at the same IDs again,
  which Resend refuses for 24 hours when the body differs; the creation
  time added 2026-11-23 after that happened; `<to>` a hash of the
  recipients, added 2026-12-04: a retry going to its person's new
  address is another mail, which Resend refused under the first
  attempt's key for a day, the risks of verification round 15) makes
  Resend answer a repeat with the first mail's ID. Rows waiting when
  that was deployed got a new key (a repeat of an attempt that reached
  Resend just before could go twice: accepted). Resend
  keeps keys 24 hours, **so nothing is tried after 24 hours**: such rows
  are given up. The 24 hours count only the time a mail is tried, not
  the time it waits for its recipient (quiet hours, away): **a mail is
  given up after 24 hours of trying in all**. A mail the outbox built
  again (held for the working time or the return, rebuilt after an
  edit) continues the one it came from: how long that one was tried
  (from its row's creation to the hold or rebuild, `tried()`) is
  carried on as `tried_for` (on the new row, on the notifications put
  back and on the summaries held; the longest when several go as one),
  and the new row is given up when its own trying and that make 24
  hours (found 2026-12-04, the risks of verification round 16: each
  new row restarted the 24 hours, so while the mailer was down a mail
  held every evening was never given up and the admins never told). A
  notification skipped or read and then told again (a mention,
  `notify._tell()`) is a new mail: it starts its own 24 hours, as its
  push does (found 2026-12-05, verification round 18: it kept the
  mail before's `tried_for` and was given up after the rest of that
  mail's 24 hours; found 2026-12-07, verification round 19: so did one
  put back and read, or marked unread by hand, and then told again). A
  mail released from waiting gets its attempts again (decided
  2026-12-04 by the user: "Holding a mail is great, but expiring a
  mail which didn't go out when the contents still would be
  interesting to the recipient is worse"; before, the 24 hours counted
  from the first attempt, and a mail failing once on Friday evening
  for somebody away until Monday was given up at release without
  another attempt). A held row is made for its release, so its waiting
  isn't trying. The time a row is due counts, whether its attempts
  failed or got only 429s (decided 2026-12-04 by the user, the risks of
  verification round 17: a row getting only 429s carried nothing on, so
  a lasting quota block never ended in giving up); a held row is due
  from its release. The new row has a new key, so an attempt that timed out but
  reached Resend may go twice (accepted 2026-12-04 by the user).
  Migrations `outbox/0011`, `activity/0036` and `checkins/0011` turned
  `trying_since` into `tried_for` for the rows waiting then, counting
  from the first attempt to their hold (earlier waits included). With other transports (SMTP) a crash between sending and
  our commit would send twice.
- **Giving up** tells the admins in one mail per run (kind,
  recipients, subject, attempts, the row's creation and how long the
  mails it continues were tried, last error, a link to the admin)
  through the plain mailer, and logs an error (Sentry). That notice goes
  through Resend too, so it may fail while Resend is down (accepted
  2026-11-21); then it's tried again by the next run. A row given up
  is marked "admins to tell" (`OutgoingMail.admins_to_tell`) in the
  same transaction, and every `retry()` tells the admins about the
  marked rows at its start and its end (`tell_admins_waiting()`, those
  another run is telling about left to it), clearing the mark once the
  notice went: a run killed after giving one up (the CronJob's 300
  second deadline while Resend times out) doesn't lose the notice. A
  row raising in `retry()` is logged and left for the next run, the
  rows behind it still go (found 2026-12-04, verification round 17:
  told only after the loop, one exception or a killed run lost the
  notice, and a row raising blocked those behind it). Login codes past their ten minutes are given up quietly, the last error kept after "Not sent before the login code expired." (decided 2026-11-23: it was lost, and with it why the code never came).
- **Retries to people who can't get them any more** (decided
  2026-11-28, `_undeliverable()`) are given up quietly the same way
  (result `dropped`, the reason before the last error): every
  recipient a person deactivated since ("Not sent: the recipient was
  deactivated."), whatever the kind, sign-in mails (invitations, "Reset
  sign-in…") too; or, for the kinds the mark stops (notifications,
  digests, check-ins, stale to-dos), every recipient's address marked
  undeliverable ("Not sent: the address was marked undeliverable.") or
  every recipient switched to "No mails" ("Not sent: the recipient
  switched to no mails.", decided 2026-11-28 by the user, verification
  round 3; a switch to the digest leaves a mail already written alone);
  or, for a mail about one item (a notification mail of one item, a
  check-in's mails: `OutgoingMail.item`), no recipient who can still see
  the item, trashed or deleted meanwhile too ("Not sent: the recipient
  can't see it any more.", decided 2026-11-29 by the user, verification
  round 4); a check-in question's retry also once the person isn't due
  for it any more, as `checkins.operations.due()` decides (removed from
  "People asked", the question paused, its project archived, answered,
  a newer occurrence; "Not sent: the question isn't due for them any
  more.", decided 2026-12-04 by the user, the risks of verification
  round 16: it went to somebody removed from "People asked"; the row
  keeps its occurrence, `source`); a check-in summary's retry once the
  person doesn't get the question's summaries any more (unsubscribed,
  another mode, as `send_held_summaries()` decides with
  `summary_recipients()`: "Not sent: the recipient doesn't get the
  question's summaries any more.") and the stale to-dos mail's once its
  person isn't staff ("Not sent: the recipient isn't staff any more.";
  decided 2026-12-04 by the user, verification round 17: they went after
  unsubscribing, choosing no mails or being made a client;
  `_not_theirs()`; dropped for a switch to "a mail each", its answers go
  as their own mails, decided 2026-12-08, `checkins.md`). Mails not about one item (digests, batches, stale to-dos,
  the mail after quiet hours of several items) aren't given up that way:
  they're built again without what the person can't see (below).
  A notification mail's or digest's retry (decided 2026-11-29 by the
  user, verification round 9: retries went out after unsubscribing and
  during quiet hours) is also given up when its recipient read
  everything it tells about meanwhile ("Not sent: the recipient read it
  in Biwak.") or unsubscribed from its item after the last change it
  tells about ("Not sent: the recipient unsubscribed."), or when it tells
  only of new check-in answers of a question its person switched to the
  summary or to none since ("Not sent: the recipient doesn't get a mail
  for each answer any more."; not those mentioning them, nor late
  answers given after their occurrence's summary, decided 2026-12-07,
  `checkins.md`; decided 2026-12-05 by the user, verification round
  18: it went, with the summary too, like summaries' retries
  `_not_theirs()`; `notify.answers_not_wanted()`). With more in it, it's
  built again without them ("Not sent: the recipient doesn't get a mail
  for each answer any more, the mail is built again."), and those put
  back or not mailed yet are marked sent without a mail when the mail is
  built (`activity.mails._prepare()`, kept in the lantern). One with a
  comment deleted, or edited after the mail was built, meanwhile isn't
  sent with the old text but built again (decided 2026-12-03 by the
  user, verification round 14, replacing 2026-12-02's giving up when
  every comment changed: a typo fixed dropped a mention's mail;
  `_rebuild()`, result `rebuilt`, "Not sent: a comment was edited or
  deleted since, the mail is built again."; a box ticked in it is an
  edit there, `updated_at`, though the page doesn't call it edited:
  decided 2026-12-07 by the user, verification round 19, the retry
  showed the old box): the deleted comments'
  notifications go, the rest wait again, as never mailed, for the next
  `send_mails` (held while the recipient's mails wait; else held as they
  were, if they were: what waited for the working time goes as it would
  have, a quiet-hours person's digest at its start, held mails per change
  as one; found 2026-12-04, verification round 16: put back as never
  held, the digest waited a day and held mails went separately; a
  digest's always held, since they were due, so after a switch to a
  mail per change they go as one mail and else with the next run, not
  the next digest: decided 2026-12-07 by the user, verification round
  19, they went as a mail per item), which
  builds the mail with the text as it is then, a digest with its "Needs you today"
  and "Waiting on others"; nothing left, no mail. Likewise, built
  again, a retry quoting a text edited since ("Not sent: a text it
  quotes was edited since, the mail is built again.", an edit of the
  text recorded after the mail was built: an answer's, a message's or
  doc's content, a to-do's notes, a file's description, any edit of a
  list, whose edits don't record what changed; its title alone or a
  to-do's dates don't; decided 2026-12-04 for answers and messages,
  2026-12-05 by the user for every quoted text, verification round 18:
  notes and descriptions went as they were), and one telling about something its person
  can't see any more ("Not sent: the recipient can't see some of it any
  more, the mail is built again."; its item trashed, hidden, moved into
  an internal list, or they left the project), which the next mail
  leaves out as it does when building (kept in the lantern for when it's
  shown again); nothing left, no mail (decided 2026-12-04 by the user,
  verification round 16: digests, batches and stale mails were retried
  as they were, decided 2026-11-29, so a client's retried digest named a
  to-do moved into an internal list meanwhile; an answer or message
  edited meanwhile went with the old text). **Every digest's retry is
  built again** that way, whatever changed ("Not sent: a digest's retry
  is built again with what's current."), so its "Needs you today",
  "Waiting on others" and notifications are those of the retry's time
  (decided 2026-12-04 by the user, verification round 17: one whose
  notifications hadn't changed went as it was, a client's naming a
  to-do moved into an internal list, a person removed from a project
  getting its to-do under "Waiting on others"). The mail built again
  goes on with the backoff where the one it continues stopped (by its
  `tried_for`, `_wait()`; found building it: each new row started at a
  minute again, so while the mailer was down a digest was tried every
  minute or two). Of a notification put
  back whose event has an unsent one for the person since (a mention the
  edit added), only that one waits, carrying how long the mail was
  tried (found 2026-12-04, the risks of verification round 17: it was
  lost with the one deleted). Those put back about items the person
  unsubscribed from since are skipped as unsubscribing skips what
  waits (kept in the lantern; mentions of them, assigning them, sharing
  with them and reactions to theirs still go; `skip_unsubscribed()`),
  and a mail about several items (files uploaded together) naming one
  is built again for it ("Not sent: the recipient unsubscribed from
  some of it, the mail is built again."; found 2026-12-05, verification
  round 18: unsubscribing passed them by as mailed, so a digest built
  again, a held mail or a batch's retry still named them). A retry
  telling of to-dos added from text ("Ada added 2 to-dos.") is built
  again when one of them was trashed, moved or restored after it was
  built, or one mentioning people had its title or notes edited ("Not
  sent: to-dos it counts were trashed, moved, restored or edited
  since, the mail is built again.", `_changed_additions()`), so it
  counts what its reader sees then and tells nobody of a mention the
  change dropped (found 2026-12-08, verification round 21: a client
  mentioned in a to-do moved into an internal list was still told,
  staff got the old count; the edits decided 2026-12-09, verification
  round 23: a mention edited out of a to-do moved away kept the old
  count). One read
  meanwhile is put back unsent and read, as one read before it was
  mailed (the mail never went): not in the mail built again, and to
  merging and removed mentions what it is, read and never mailed
  (checked 2026-12-05, the risks of verification round 18). A mail given up, held or built
  again counts as never mailed for mentions removed meanwhile, which go
  as unmailed ones (`notifications.md`, "Removed mentions", decided
  2026-12-03); so a retry of a mail with notifications takes the locks
  of the projects of their items first, without waiting, before its
  row's (`_lock_projects()`; found 2026-12-04, the risks of verification
  round 15: forgetting without them lost an edit's change of the event
  at the same moment): a project somebody holds leaves it for the next
  run (result `busy`, not an attempt), as `send_mails`' other jobs skip
  (`access.md`). Only while deciding: what becomes of it (given up,
  held, built again, forgotten mentions) is decided under those locks
  and the row's and committed, then it's sent in a second step under
  the row's lock alone, if it still waits as the first step left it
  (same attempts, same next attempt: sent at most once, no second
  attempt by another run in between; found 2026-12-04, verification
  round 16: the projects' locks were held while the mailer answered, up
  to 10 seconds, and requests there waited, "Somebody else is changing
  this right now"). While the
  recipient's mails wait (quiet hours, away, `quiet.mails_held()`) it
  isn't sent: what it tells about waits again, held, and goes with the
  mail at the start of the working time or after the return (result
  `held`, "Not sent: the recipient's mails wait, it goes with the mail
  after."). The row's notifications are those claimed when it was made,
  linked to it (`Notification.mail`; found 2026-12-03, verification
  round 14: found by their `sent_at`, the run's time, two mails to one
  person of one run took each other's, so one was sent though its
  comment was deleted, and away, one was held with the other's and the
  other sent anyway). Rows made before the link got theirs by that
  time, except two of one run to one person, which go as they are.
  Addresses that aren't a person's never stop a mail. The person
  checked is the row's (`OutgoingMail.person`, set for every mail to one
  person: notification mails, digests, "added you", check-ins, stale
  to-dos, and since 2026-12-04 invitations, "Reset sign-in…", security
  mails and refused replies to the person's own address; found
  2026-12-04, the risks of verification round 15: an invitation's retry
  after the typo in its address was corrected and the person
  deactivated went to the typo; decided 2026-12-04 by the user: they
  carry their person like notification mails), not whoever
  has its address, and the retry goes to their address now (found
  2026-12-04, verification round 15: a retry after the address changed
  found nobody by it and skipped every check, sent to the old address
  though they had unsubscribed, read it or were deactivated; decided
  2026-12-04: their current address). Somebody deleted meanwhile isn't
  mailed ("Not sent: the recipient was deleted."). Rows made before the
  person was kept find them by their notifications
  (`Notification.mail`), else by the address. The first attempt
  right after the commit doesn't check: its sender just did. Every other
  attempt does, also the first of a mail held for the recipient's
  working time ("added you"), made long before (found 2026-12-03,
  verification round 14: it skipped the checks), which isn't sent either
  when the recipient is in none of its projects any more (the row's
  `projects`, "Not sent: the recipient isn't in the project any
  more.", decided 2026-12-03 by the user); one naming several projects
  is built again naming only those the recipient is still in
  (`OutgoingMail.added` keeps its actor and message, decided 2026-12-03
  by the user, `notifications.md`), and one whose recipient's mails
  wait again (away meanwhile, quiet hours; also its retries) is built
  again for their working time or return (result `held`, decided
  2026-12-04 by the user, verification round 15). Check-in and stale
  to-dos mails' retries wait the same way (decided 2026-12-04 by the
  user, verification round 16: they went at night and while away;
  `_hold_again()`, result `held`): a summary waits with the summaries
  held (`HeldSummary`, "Not sent: the recipient's mails wait, it goes
  with the mail after."), built and checked then; a question or the
  stale to-dos mail goes again, the same message as a new row, at the
  start of the working time or after the return ("Not sent: the
  recipient's mails wait, it goes again then."), however far away the
  return is (`quiet.next_release()`; found 2026-12-04, verification
  round 17: it looked a year ahead, and such a mail, an "added you" one
  too, for somebody away longer was given up and never sent). Held
  that way, they follow "I'm back", the time away and the working time
  changed, like notifications (`quiet-hours.md`, `follow_release()`). What a summary or the
  stale to-dos mail tells about is kept on the row (`OutgoingMail.source`:
  the occurrences, the to-dos), so their retries check it too (decided
  2026-12-04 by the user, verification round 16, `_rebuild_from_source()`,
  result `rebuilt`): a summary whose answers were edited or trashed
  since waits with the summaries held, built then with the answers as
  they are ("Not sent: an answer was edited or deleted since, the mail
  is built again."; all trashed, it waits as held ones do); the stale
  to-dos mail is built again without the to-dos the person can't see
  or which aren't stale any more, the rule it was built with (kept,
  commented on, completed, marked obsolete meanwhile; "Not sent: a
  to-do it names isn't seen or stale any more, the mail is built
  again."), held while their mails wait; none left, no mail. Rows made
  before `source` was stored go as they are, held when their mails wait. **Every retry is
  in its person's language then** (decided 2026-12-05 by the user,
  verification round 18: digests built again followed a switch,
  one-change mails, summaries and held question or stale mails went in
  the old one): the row keeps the language it was built in
  (`OutgoingMail.language`, of mails to one person), and a retry after
  they switched is built again in theirs ("Not sent: the recipient's
  language changed, the mail is built again.", `_relanguage()`, result
  `rebuilt`, after the other checks): a notification mail's
  notifications put back, an "added you" mail told again, a summary
  waiting with the summaries held, a question or the stale to-dos mail
  built again at once. A held question or stale to-dos mail keeps the
  language of the message it copies and is built again at its release
  if theirs changed meanwhile. Rows made before the language was kept,
  and other kinds (invitations, sign-in mails), go as they are. A retry after a
  429 checks too, although the 429 didn't count as an attempt (fixed
  2026-11-28, verification). Withdrawing an invitation whose account is
  deleted gives up what waits for that address alone at once ("Not
  sent: the invitation was withdrawn.", `give_up_to()`): there's no
  person left for the retry to check (fixed 2026-11-28, verification).
- **Only bookkeeping is kept** (decided 2026-11-21): once the transport
  accepted a mail its content is deleted; recipients, kind, Resend's ID,
  attempts and delivery state stay. Mails given up keep their content.
  `fairy_tasks` deletes rows 90 days after they were queued (decided
  2026-11-24, 30 before; like incoming mails, `specs/auditing.md`).
- **Kinds** (Resend's tag `kind`): `notification`, `digest`, `stale` (stale to-dos,
  `stale-todos.md`), `checkin`,
  `login-code`, `invitation`, `reply-refused`, `account`, and `admin`
  for `mail_admins`.
- **From:** `DEFAULT_FROM_EMAIL`, with the acting person's name where
  there is one (invitations "Ada Example (Biwak)"), else "Biwak".

## Bounces and complaints

- Resend's events come to the existing `/inbound/resend/` (the same
  `RESEND_WEBHOOK_SECRET`, `biwak/outbox/events.py`): `email.delivered`,
  `email.bounced`, `email.complained`, matched by Resend's ID. The row
  keeps the worst state so far (delivered < bounced < complained).
- **A complaint or a `Permanent` bounce** (decided 2026-11-21) sets
  `User.mail_undeliverable_at` on the recipients (not allauth's
  `EmailAddress`: a person has one address, and the queries choosing who
  gets mail are on `User`); a temporary bounce is only noted on the row.
  **Not when a later mail was delivered** (decided 2026-11-28 by the
  user, verification round 3): reported after a mail to the same
  address sent after the bounced one was delivered, a bounce or
  complaint doesn't mark it (`events._delivered_since()`; the row still
  keeps its state).
- **What it stops:** notification mails, digests and check-in
  mails, also those waiting for a retry (above).
  Their notifications stay in the lantern and are dropped (marked sent
  without a mail, `skipped`) when the mark clears. Login codes, invitations and answers to refused
  replies still go out: someone asked for them.
- **Clearing:** when `User.email` changes, by the admin, or the admin
  action "Mail to the selected people works again"; and by a later
  successful delivery (decided 2026-11-28 by the user, verification
  round 2: a sign-in code got through): an `email.delivered` of a mail
  sent after the bounced one, whichever is reported first (decided
  2026-11-28 by the user, verification round 3, replacing round 2's
  "sent after the mark"; symmetric with `_delivered_since()`):
  `events._clear()` compares the delivered row's `sent_at` with the last
  bounced or complained mail to the address, or with the mark when none
  is kept any more. The bounced mail itself, one sent before it, or one
  sent before another that bounced later leave it. Cleared any way,
  what piled up is dropped, and when is kept (`User.mail_cleared_at`):
  bounces and complaints of mails sent before it are ignored (decided
  2026-11-29 by the user, verification: one reported late marked the
  address again right after an admin cleared it). Cleared by a delivery,
  that's the delivered mail's `sent_at`, not the report's time (decided
  2026-11-29 by the user, verification round 6: a mail sent between the
  clearing mail and its report that bounced was ignored).
- **Shown** on the person's page (staff and the person), their
  settings page and the admin. **Not on the login page** (decided
  2026-11-21): it would tell whoever types an address that it has an
  account.

## Setting it up

1. Resend: the sending domain verified (SPF, DKIM, the bounce MX), a
   DMARC record (`p=none` to start).
2. Resend's webhook to `https://<host>/inbound/resend/` with the events
   `email.delivered`, `email.bounced`, `email.complained` (one secret for
   replies and events).
3. Environment: `EMAIL_URL=resend:` (not switched on by
   `RESEND_API_KEY` alone, which replies use), `DEFAULT_FROM_EMAIL`,
   `RESEND_API_KEY`, `RESEND_WEBHOOK_SECRET`, `ADMINS`. In production
   From is `biwak@biwak.feinheit.app` (decided 2026-11-21),
   `REPLY_DOMAIN=biwak.feinheit.app`.

Rolling back: `EMAIL_URL` back to an SMTP URL; the outbox sends through
it.
