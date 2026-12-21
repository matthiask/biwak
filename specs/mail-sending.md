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
  verification round 4; retries don't check it, decided 2026-12-18).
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
  address is another mail) makes Resend answer a repeat with the first
  mail's ID. Resend keeps keys 24 hours, **so nothing is tried after 24
  hours** from the row's creation (a mail held for the working time is
  made for its release): such rows are given up. With other transports
  (SMTP) a crash between sending and our commit would send twice.
- **Giving up** tells the admins in one mail per run (kind,
  recipients, subject, attempts, the row's creation, last error, a link
  to the admin) through the plain mailer, and logs an error (Sentry).
  That notice goes through Resend too, so it may fail while Resend is
  down (accepted 2026-11-21); then it's tried again by the next run. A
  row given up is marked "admins to tell"
  (`OutgoingMail.admins_to_tell`) in the same transaction, and every
  `retry()` tells the admins about the marked rows at its start and its
  end (`tell_admins_waiting()`): a run killed after giving one up
  doesn't lose the notice. A row raising in `retry()` is logged and left
  for the next run, the rows behind it still go (found 2026-12-04,
  verification round 17). Login codes past their ten minutes are given
  up quietly, the last error kept after "Not sent before the login code
  expired." (decided 2026-11-23).
- **A retry goes as it was built** (decided 2026-12-17 by the user,
  review of the notification code: "a simple model with some rough
  edges"; reversed the rules of verification rounds 9 and 14–19, which
  built retries again after an edit, held them for quiet hours, narrowed
  and replaced "added you" mails, translated them again and carried
  `tried_for` on; `OutgoingMail.tried_for`, `added`, `source`,
  `language` and `HeldSummary.tried_for` were dropped with them). Every attempt but the first one right after the
  commit (its sender just checked) checks only whether the mail can't
  go any more, and gives it up quietly (result `dropped`, the reason
  before the last error; `_undeliverable()`):
  - every recipient a person deactivated since ("Not sent: the recipient
    was deactivated."), whatever the kind, or deleted ("Not sent: the
    recipient was deleted.");
  - for notifications, digests, check-ins and stale to-dos: every
    recipient's address marked undeliverable ("Not sent: the address
    was marked undeliverable."), or every recipient switched to "No
    mails" ("Not sent: the recipient switched to no mails.").
  Nothing else: the stale to-dos mail to somebody made a client since
  and an "added you" mail whose recipient is in none of its projects any
  more go as built too (decided 2026-12-18 by the user, verification
  round 36; given up before, decided 2026-12-04 and 2026-12-03;
  `OutgoingMail.projects` went).
  The person checked is the row's (`OutgoingMail.person`, set for every
  mail to one person), not whoever has its address, and the retry goes
  to their address now (decided 2026-12-04). Addresses that aren't a
  person's never stop a mail. Rough edges, accepted: a retry may quote a
  text edited since, name an item moved, made internal or trashed since
  (whether the person still sees the item it's about isn't checked: they
  could when it was built, as for a digest; decided 2026-12-18 by the
  user, verification round 36, replacing that part of the review's
  decision 3, which gave up a mail of one item and check-in mails "Not
  sent: the recipient can't see it any more.", decided 2026-11-29,
  verification round 4), go during quiet hours or while away, or in the
  language the person had when it was built; an "added you" mail names
  every project it was built with and isn't replaced when the person is
  added again. Withdrawing an invitation whose account is deleted gives
  up what waits for that address alone at once ("Not sent: the
  invitation was withdrawn.", `give_up_to()`).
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
- **What it stops:** notification mails, digests, check-in and stale
  to-dos mails, also those waiting for a retry (above).
  Their notifications stay in the lantern and are dropped (marked sent
  without a mail, `skipped`) when the mark clears. Login codes, invitations and answers to refused
  replies still go out: someone asked for them.
- **Clearing:** when `User.email` changes, or with the admin action
  "Mail to the selected people works again": the date is read only in
  the person's form (decided 2026-12-21 by the user, verification round
  38: a date set there in the future was never cleared by a delivery);
  and by a later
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
