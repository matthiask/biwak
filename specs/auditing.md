# Auditing and logging: where to look

What Biwak records, so that when something comes up ("who changed
this?", "did she get the mail?", "why didn't my reply arrive?") it's
clear where to look. Written with the user 2026-11-24, when the first
colleague started working with it.

**Status:** built; logging, the category audit and the outbox's 90 days
2026-11-24.

## Who changed what: the audit log

`biwak/audit/`: a PostgreSQL trigger writes every insert, update and
delete of the audited tables into `audit_logged_actions`, with the row
and the changed fields; a deleted row keeps its last content. Kept
forever.

- **Tables:** projects and memberships; items with their detail tables
  (lists, groups, to-dos and assignments, messages, folders, docs,
  uploads and file versions), comments, attachments; message
  categories; users, API tokens, passkeys and two-factor, push devices,
  sign-in addresses and linked Google and Microsoft accounts (without
  their profile data and tokens, decided 2026-11-28);
  reactions, bookmarks and links; check-in questions and answers;
  organizations, teams, notification levels. New tables people change
  get `audit_tables()` in a migration (AGENTS.md).
- **Who:** the row's `user_name`. Requests and API tokens set
  `user-<id>-…` (`set_user_name()`, the short name without accents:
  PostgreSQL keeps only ASCII in `application_name`, "Jürg" is "Jurg";
  the history finds the person by the ID), `user-0-anonymous` without a
  sign-in, the person from the moment they sign in (`user_logged_in`)
  or, signing in with Google or Microsoft, once allauth found them
  (`pre_social_login`: linking the account on the first sign-in is
  theirs; fixed 2026-11-28, verification); jobs name themselves: "Send mails", "Fairy tasks", "Inbound mail"
  (the webhook, until an incoming mail's sender is known), "Mail
  delivery" (its delivery events), "Basecamp import" (names without
  the mail provider's, decided 2026-11-28); other commands and migrations are "manage.py <command>"
  (`PGAPPNAME`, set in `manage.py`). Nothing named shows as 🧚 in the
  history (decided 2026-11-28). Production reaches
  PostgreSQL through PgBouncer in transaction mode, which keeps
  `application_name` per client (checked with 1.26.1 on 2026-11-28: two
  clients on one server connection each see their own name). Mail replies
  and forwarded mails run as the person. Saving what was typed live
  names who typed it, whoever caused the save (a pause, a viewer
  opening the page, `fairy_tasks`): one person as usual, several by
  their IDs (`users-5,7`, as many as fit in 63 bytes; the history names
  each, `audit_user_ids()`; decided 2026-11-29 by the user, verification
  round 4: by their short names, "Bob, Ada" since 2026-11-28, a short
  name `user-<id>-…` named that person and one without Latin letters
  vanished; rows from before stay text, only `user-<id>-…` at the start
  is read as a person, and not with ", " in it: an old row of several
  typists whose first short name looked like `user-<id>-` named that
  person, so single names are written without commas since, found
  2026-11-29, verification round 4; a short name with ", " in rows from
  before shows as text; the commas go after the name is made ASCII,
  which turns a fullwidth "，" into one, found 2026-11-29, verification
  round 8); the job's own name
  comes back afterwards (`user_name_kept()`; not in a transaction a
  database error aborted, whose rollback takes it back anyway: resetting
  there hid the error behind "current transaction is aborted", fixed
  2026-11-28, verification). The same for every other
  save merging somebody else's typing ("Save as a version", restoring a
  version, a save through the API, a tick: `files.operations._save()`;
  verification round 2, 2026-11-28: those were logged as who caused
  them). Live doc editing otherwise
  runs as the person, and so do the
  links signed for one person in mails ("Keep open", unsubscribing),
  whoever is signed in in that browser (decided 2026-11-28).
- **Left out on purpose:** timestamps that change all the time
  (`last_login`, API tokens' `last_used_on` and `expires_on`, …), secrets (people's `password`,
  never checked but set by `changepassword`: decided 2026-11-29 by the
  user, verification round 6, the rows before scrubbed by
  `audit/0004_passwords_left_out`; a migration redoing
  `audit_tables("accounts_user")` keeps it excluded, which
  `biwak/audit/test_secrets.py` checks for every secret below in the
  triggers' arguments; the updates the scrubs left with nothing changed
  are deleted by `audit/0005_emptied_rows_deleted`, decided 2026-11-29
  by the user, verification round 6; push
  keys and endpoints, API tokens' `key_hash`, the calendar token,
  passkey data, the provider's profile of a sign-in address
  (`socialaccount_socialaccount.extra_data`) and its tokens
  (`socialaccount_socialtoken`), reply tokens (`inbound_replytoken`;
  the test checks these and public links too, verification round 7);
  decided 2026-11-28 by the user, verification round 2,
  for the endpoints and `key_hash`; the rows written before were
  scrubbed by `audit/0003_secrets_left_out`, also of the secrets an
  update kept in its row: the trigger left excluded columns out of the
  changed fields only, fixed then), the live doc's working state
  (`collab_*`; the saved doc is audited), check-in occurrences,
  forwarded mails before they're filed (filing creates audited items),
  public links (their events say who shared and stopped, decided
  2026-11-24: one place is enough), and events, notifications and
  subscriptions, which are a log themselves or change too often.
  Also without the trigger (named 2026-12-21, verification round 38;
  no new triggers): doc versions and their co-authors
  (`items_docversion*`, a history themselves, the doc is audited),
  mentions (`activity_mention`, kept from the audited texts), stale
  warnings, held check-in summaries and who has an edit form open
  (`items_editing`), all passing; the importer's mapping
  (`importer_importedobject`); sessions (`django_session`,
  `usersessions_usersession`, the sessions' admin); the admin's own
  `django_admin_log`; outgoing and incoming mails, which have their
  places below; and Django's and allauth's tables nobody changes
  (permissions, groups, content types, migrations, social apps, mail
  confirmations).
- **Reading it:** the admin's "Logged actions" (filter by table and
  action; every row to every admin, limited projects' content included
  without being a member, as in "Outgoing mails" and "Reply tokens":
  decided 2026-12-21 by the user, verification round 38, `access.md`); for one item its "History" (the "More" menu, staff only),
  which condenses it with text diffs (`feed.md`). Mentions in titles
  and texts show as on the pages, `@` and the current name of whom the
  reader may know (`mentions.plain()`; decided 2026-11-29 by the user,
  verification round 4: the stored `[@Dora](person:5)` was shown).
  **The import's own
  stamping is left out** (decided 2026-11-28 by the user, verification
  round 2: an imported to-do read "Completed" twice, once at the run's
  time, once at Basecamp's): updates by "Basecamp import"
  (`IMPORT_USER_NAME`) following its insert of the item, with nobody
  else's in between, within 10 minutes (`history._stamping()`):
  Basecamp's times, completion, visibility, status. What stays: the
  "Created" line (by the import, at the run's time: when it came into
  Biwak), the assignments and people asked it brought, and everything
  later, a later run's changes too. The audit log keeps all of it.

## What happened: events

`activity_event`, one row per action in people's words (created,
completed, assigned, moved, shown to clients, shared publicly, …), the
source of the feed, the timelines, the lantern and mails. Kept forever.

## Who was told: notifications and mails

- **Notifications** (`activity_notification`): one row per person and
  event; `sent_at` says when it was mailed, `pushed_at` when pushed.
  "Did Urs hear about this?" Kept forever.
- **Outgoing mails** (admin "Outgoing mails", `outbox/`): every mail
  with its kind, recipients, state, attempts, last error and Resend's
  ID; the content only until the transport accepted it. Deleted after
  **90 days** (decided 2026-11-24, 30 before: "did she get the
  invitation?" a few months later). Bounces and complaints mark the
  person (`mail_undeliverable_at`, shown on their page).
- **Incoming mails** (admin "Inbound messages"): replies and forwarded
  mails with their status, error and sender, 90 days; reply addresses
  in "Reply tokens".

## Signing in

allauth's user sessions: each session with IP, browser and last
activity, listed in the person's settings. Security changes (sign-in
methods, the address) mail the person, so they're in the outbox. API
tokens record the day they were last used (`last_used_on`). Failed sign-ins are rate-limited by
allauth but not recorded; single requests only in the server's access
log.

## Errors and log lines

- **Sentry** (`SENTRY_DSN`): uncaught exceptions and everything logged
  at error level: mails or digests that couldn't be built, a daily task
  failing, a live doc not saved, an incoming mail not fetched, the
  outbox giving up on mails.
- **The pod's output** (decided 2026-11-24, `LOGGING` in
  `settings.py`): the `biwak` loggers from info up, with time, level and
  logger: each incoming mail's result, attachments left out of forwarded
  mails, failed pushes, mail sends retried, unknown delivery events, live
  doc warnings, files without a preview (`biwak.files.previews`: "No
  preview for file version …" for a file pdfium or Pillow refuses, "…
  took too long" or "… failed: …" for a PDF tried again at night, and
  "… failed again" for a night's try; named 2026-11-29, verification
  round 7). How long it's kept depends on the cluster. Tests print
  warnings only.
- **Project locks** (`biwak.projects.locks`, decided 2026-11-29 by the
  user, verification round 10; `specs/access.md`, "One lock per
  project"): a request that waited `LOCK_TIMEOUT` (10 seconds) for a
  lock is logged at error level before it's answered "busy, try again",
  and so is a deadlock (`deadlock detected`, still a 500): which
  projects the transaction held and wanted, the request (method, path,
  view) or the code that took it, how long it waited, the statement, and
  who held the lock (one query of `pg_locks` with `pg_stat_activity`,
  made when the wait began: their `application_name`, the audit log's
  name like `user-12-Ada`, "Fairy tasks", their query and how long their
  transaction had run; best effort, PostgreSQL's own detail for a
  deadlock). A project lock that took longer than 2 seconds to get is a
  warning with the same details, longer than 5 seconds an error. A job
  skipping a project somebody holds (`try_lock_projects(job=…)`: asking
  check-ins, the activity times, the live editors' saves) is an error
  once it skipped the same project for 10 minutes in a row; the first
  skip's time is kept in the cache (the shared Redis), cleared when it
  gets the lock; a stretch also ends when it didn't skip the project for
  10 minutes (it stopped trying). With the cache down the job goes on,
  a warning logged (decided 2026-11-29, verification round 11).
- **Daily:** `check_visibility` in `fairy_tasks` mails the admins when
  stored visibility and the item tree disagree.

## Sizes

The audit log, events and notifications grow without pruning; at the
size of one agency that's fine for years. Revisit when the database
grows noticeably.
