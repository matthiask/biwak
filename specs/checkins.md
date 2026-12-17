# Check-ins

A question asked automatically on a schedule to chosen people, answers
collected in one place with comments: "What are you working on this
week?", "Read any good books lately?". Used heavily for the team itself,
less for client projects.

**Status:** built (2026-11-20). The code: `biwak/checkins/`
(`schedule.py` the time arithmetic, `operations.py` asking, summaries
and answering, `mails.py`).

## Decided

- **One time zone** (decided 2026-11-22): the installation's
  (`TIME_ZONE`), as for quiet hours (`quiet-hours.md`). Questions have
  no time zone of their own: no field, form field, API field or CLI
  `--zone`. Asking, occurrences and summaries are in the installation's
  time zone; `schedule.py` takes a zone, called with
  `schedule.time_zone()`. The CLI shows "Next" in it too
  (`biwak checkins`, `checkins resume`; it was UTC, decided 2026-11-28
  by the user, verification round 2, `api-cli.md`).
- **No reminders** for missed check-ins (2026-11-20): the question mail
  is the only one asking; who hasn't answered shows on the question's
  page and in "due".
- **No skipping** (2026-11-20): without reminders it isn't worth having;
  "due" and "missing" mean not answered.
- **Answers' mails:** `QuestionMail(question, user, mode)`: `summary`
  (the default, decided 2026-11-20: ten mails per question are too
  many), `each` or `none`; choosing a mode other than `none` subscribes.
- **"No mails" stops them all** (decided 2026-11-21: check-ins aren't
  special compared to assigned to-dos): people whose mail delivery is
  "none" get neither question mails nor summaries (`mails.queue()`);
  "due" on Home still asks them.
- **People asked and subscribers are two lists** (decided 2026-11-21):
  the people asked get the question mail and are "due"; the question's
  subscribers hear about the answers, whatever their level for the
  project ("subscribing is the switch", `notifications.md`). A question
  has the subscribers card like any item; created, its subscribers are
  the people asked plus its creator; changing who's asked later leaves
  them alone. Losing access drops the subscription
  (`forget_lost_access()`); **people asked who get access back are
  subscribed again** (decided 2026-11-28 by the user, verification
  round 2): added to the project again, moved into another
  organization (`subscribe_asked()`, from `add_member()` and
  `organizations.access_changed()`), automatically, so an earlier
  unsubscribing stays; not while importing. **Any change giving them
  sight of the question again subscribes them** (decided 2026-11-29 by
  the user, verification round 4: the project made all-access again, the
  question made visible again didn't): `asked_sight()` before and
  `subscribe_regaining()` after `update_project()`'s save and
  `set_visibility()`'s switch of a question; its organization marked as
  the own one again (decided 2026-11-29 by the user, verification round
  5: `mark_own()` handled only the people it took sight from; its
  `access_changed()` takes the newly marked organization's people too).
  **Only a change that gives
  them sight of the question they didn't have subscribes them** (decided
  2026-11-28 by the user, verification round 3: people added to "People
  asked" later, never subscribed, were subscribed when activated again
  or when their organization was merged): `questions_seen()` before the
  change, `subscribe_asked(seen=…)` after it. Sight is judged as if the
  person were active, as `forget_lost_access()` does, so activating
  subscribes nobody to questions (to-dos assigned to them it does,
  `activation.md`, decided 2026-11-29; deactivating kept their subscriptions; what they
  lost meanwhile comes back with what gives them sight again). An
  inactive person who gains sight (moved into another organization) is
  subscribed like an active one: subscriptions of inactive people are
  judged as if they were active also when they get sight back (decided
  2026-11-29 by the user, verification round 4: deactivated, moved out
  and back, they weren't; `subscribe(even_inactive=True)`). The question in the trash
  counts as seen (decided 2026-11-28, verification round 3: who got
  access back while it was there wasn't subscribed when it was
  restored); they're subscribed then, and hear about it once it's
  restored.
- **Anybody who can see the question answers** (decided 2026-11-21),
  asked or not: `can_answer()` is active and `can_see()`; pages, API,
  CLI and mail replies alike. Also in archived projects, like comments:
  the occurrence was asked (decided 2026-11-29 by the user,
  verification round 7, `archiving.md`); nobody is asked there. Answering subscribes the author to their
  own answer, not to the question. **One active answer per person and
  occurrence** (decided 2026-11-29 by the user, verification round 4: a
  client whose answer was in the trash was told about internal comments
  and, answering, restored it with them; restoring is staff only):
  answering again changes it (`active_answer()`, the newest); staff's
  answer in the trash comes back by answering (`restorable_answer()`),
  a client's stays in the trash, restorable, and they answer anew, told
  nothing about the old one (the page, the API ignoring
  `show_to_clients`, the CLI, a reply by mail). No constraint in the
  database (the trash lives on the item): `answer()` checks under the
  occurrence's lock. Restoring the old one next to a newer one is a
  staff decision, from the trash as any item; both show then, and
  answering again changes the newer. **Each of a person's active
  answers has its own "Edit"** (decided 2026-11-29 by the user,
  verification round 5: "Edit" on the older edited the newer): the form's
  `?answer=`, the API's `answer_id`, the CLI's `biwak checkins answer
  --answer ID` (`answer(answer=…)`, `chosen_answer()`: only the person's
  active answers to the question). Naming another occurrence too
  (`occurrence_id`, `--occurrence`) is a 400, "The answer belongs to
  another occurrence." (decided 2026-11-29 by the user, verification
  round 7: the occurrence was ignored). The form posts the answer it shows,
  also without `?answer=` (found 2026-11-29, verification round 6: with
  another one active meanwhile it edited the newest, and the stale edit
  check blamed the person). **The answer trashed meanwhile** (another
  tab), the form saves the text as the plain form would, answering the
  answer's occurrence: a client's answers anew, staff's restores their
  answer by answering (asking first where that shows clients something
  new); the inline "Edit" (`?answer=`) of a trashed answer opens that
  form (decided 2026-11-29 by the user, verification round 6: a 404 and
  the text lost, since the form posted its answer). The API's
  `answer_id` and the CLI's `--answer` naming a trashed answer stay
  refused: they name one on purpose. **Trashed or restored while
  answering:** trashing and restoring take the answer's row, which
  `answer()` locks under the occurrence's and reads its status again
  (2026-11-29, verification round 8: the text was saved into an answer
  trashed meanwhile, and restoring one restored meanwhile was a 500):
  trashed, it's answered as above (staff's restored by answering, a
  client answers anew); restored, it's changed (a form opened without
  an answer refuses it as answered elsewhere meanwhile); the answer the form, the
  API or the CLI named, trashed, is refused (the form's error with the
  text kept, sending it again answers as the plain form). A reply by
  mail whose answer was trashed after its check is refused as
  `RESTORING_SHOWS` when restoring would show clients something. **The question trashed meanwhile**
  (after the request checked it): `answer()` reads its status again
  under the question's lock, which it takes before the occurrence's, and
  refuses with "This isn’t here anymore: it was trashed, or you can’t
  see it anymore." (`ops.Gone`): the form's error with the text kept, a
  400 in the API and the CLI, a reply by mail answered as for a question
  trashed before (`no_access`, its attachments not kept) (decided
  2026-11-29, after verification round 6: the answer was active inside
  the trashed question). **Access lost meanwhile** (made internal, the
  person removed): `answer()`'s `NotAllowed` is answered as the check
  before it, 404 for what they can't see anymore, else 403 (the page,
  the API: "You can't answer this question."), a reply by mail as
  `no_access` (2026-11-29, verification round 7: a 500). `answer()`
  checks access again under the project's lock (`access.md`, one lock
  per project): the switch and removing a member take it too
  (2026-11-29, verification round 8: a client's answer was created
  inside a question made internal meanwhile). **Moved meanwhile** to
  another project: `answer()` reads the question again under its lock,
  so the answer is created where the question is now, access checked
  there, a mail reply's attachments following it (2026-11-29,
  verification round 9: created in the old project, its clients saw
  it). Editing "People asked" likewise: `set_people()` locks the
  question's item and reads it again, the people checked against its
  project now. **Moving or merging** a check-in counts only the people
  asked who see it now (as if active) as its assignees (decided
  2026-11-29 by the user, verification round 9): those who left or lost
  sight of it are added nowhere, staying listed as not asked; the move
  dialog says of clients asked who won't see it there "they won't be
  asked" (not "unassigned"). **Answered elsewhere meanwhile**: the
  plain form opened without an answer of the person's carries
  `base=none` (`ops.NO_ANSWER`), and `answer()` refuses it like a stale
  edit (`StaleEdit`, the text kept in the form) when the person has an
  active answer to the occurrence by then, given by mail, the API or
  another tab (decided 2026-11-29 by the user, verification round 6: it
  replaced that answer silently, `check_base()` skipping without a
  base). The API and mail replies send no base, as before. A person's answers page pages by
  date, so a date's two answers show together. Restoring it by answering
  asks like the trash page when it shows clients something new
  (`visibility.shown_by_restoring()`; decided 2026-11-28 by the user,
  verification round 3: an internal comment came back to clients
  without a word): `answer()` raises `RestoringShows` unless
  `show_to_clients`; the form says it first (`trashed_answer()`,
  "Answer and show to clients", a post without `show_to_clients` asks),
  the API answers `Refused` asking for `show_to_clients`, the CLI's
  `biwak checkins answer --show-to-clients`, a reply by mail is refused
  (`InboundStatus.RESTORING_SHOWS`, one line in the answer).
- **"People asked" is the people picker** (decided 2026-11-22, the
  user: choosing several at once; `PeopleField` with
  `offer_teams()`, `teams.md`), offering who sees the question once
  visible (the project's people, staff of an all-access project too;
  externals and clients as `access.md` says), by name. "Visible to
  clients" comes before it in "New check-in", and clients are offered
  only while it's ticked (`data-clients-follow`, `frontend/told.js`,
  like "Subscribers" when posting; unticking takes them away). Editing offers clients
  only while the question is visible; on an internal one the clients
  asked before stay as pills, others aren't offered. People asked who
  were deactivated or left stay too, in the form and through the API
  (`_check_people()`'s `kept`): kept, not added (decided 2026-11-28).
  Who isn't asked is marked (decided 2026-11-28): "People asked" on
  the question's page says "(inactive)", or "(not asked: can't see the
  check-in)" for who can't see it (left the project, a client on an
  internal question); the API's `people` carry `asked`
  (`ops.asked_ids()`: active and seeing the question, as `_recipients()`)
  and `biwak checkins show` marks them the same (CLI 0.80.0). Back, they
  are asked again. Nobody asked is allowed, in the form as in the API
  (decided 2026-11-28 by the user, verification round 2; the form took
  it already, `PeopleField` isn't required: pinned by
  `test_views.FormsTest.test_asking_nobody`).
- **Clients** are asked only on questions visible to clients; adding
  clients to an internal question is refused, and if it turns internal
  they stay in the list but aren't asked or mailed. They learn only about
  the project's members among the people asked (the page's people and
  "hasn't answered yet", the API's `people` and `missing`, a person's
  answers: 404 for a non-member, `Project.people_known_to()`; decided
  2026-11-20). An answer's author is linked to their answers only where
  the viewer can open them (decided 2026-11-28 by the user, verification
  round 2: a client's link on a non-member's answer was a 404), the
  answer itself shows as before.
- People are asked whatever their level. No default time of
  day (the form asks). 5 occurrences per page.

## Model

- **Kind `question`** (no parent), switchable, not commentable:
  `Question(Detail)`, the question as the item's title, `rule` (an RRULE,
  `biwak/schedules/__init__.py`), `starts_on` (the first date the rule counts
  from, also the phase of "every two weeks"), `time_of_day`,
  `people` (who is asked), `paused_at`, `next_at` (stored, recomputed
  when one of them changes and after asking; empty while paused).
- **`Occurrence(question, date, asked_at, asked, summarized_at)`:** one
  per scheduled date in the installation's time zone (unique: editing the
  schedule on the day never asks a date twice); `asked` is whom it was
  asked, so who is missing is judged against them.
- **Kind `answer`** (parent: its question), commentable:
  `Answer(Detail)` with `content`, `occurrence` and `author` (one active
  answer per author and occurrence, checked by `answer()`; no constraint
  since 2026-11-29). Its title follows the question's.
- **Mentions in titles** (decided 2026-12-13 by the user, verification
  round 28: search found them by the stored labels only): a question's
  title stores its `Mention` rows and tells those it newly mentions on
  create and rename (`mentions.update()` with `titled(title, "")`), as
  other items' titles, the API resolving `@Ada` in them and making
  labels safe as in lists' (`mention_title()`, decided 2026-12-13 by the
  user, verification round 29: stored as sent); a template's copy stores them silently
  (`mentions.copied()`). Answers carry the question's mentions silently,
  as copied rows (`mentions.carried()`: the question's rows of people
  who see the answer), following renames (a copied row of somebody the
  title and the answer no longer mention goes); their own text's
  mentions are saved with the title (`titled(question title, content)`),
  so a mention of somebody the title mentions typed into an answer tells
  them (copied mentions aren't known, `notifications.md`). An edit
  dropping that typed mention while the title still mentions the person
  makes their row a copied one again, forgotten as a removed mention
  (`mentions.uncarried()`), so a later rename takes it (decided
  2026-12-13 by the user, verification round 29: the typed row stayed,
  mentioning nobody after the rename). Those made
  before got their rows silently
  (`activity/migrations/0038_title_mentions_stored.py`).
- Audited: the tables people change (not `Occurrence`, not `next_at`).

## Asking

`./manage.py send_mails` (every minute) creates the occurrences due and
mails the question to its people, one mail per person, only to people
still active and seeing the question. The mails are put into the outbox
in the transaction which asks (or summarizes), under the project's
lock, and attempted after it commits (`mails.queue()`): a run killed
during an attempt leaves the others' rows to the outbox's retries
(found 2026-12-05, verification round 18: made one at a time after the
commit, each attempting at once, everybody after the person whose
attempt was killed was never mailed). Who sees the question is decided
there, like notification mails; the outbox's retries check it again. A
mail which can't be built is logged, the others go out.

Traps the tests cover (`schedule.py`):

- **Wall-clock time:** 09:00 stays 09:00 in the installation's zone
  across daylight saving changes. A time which doesn't exist (02:30 when clocks
  go forward) is asked an hour later; one which happens twice, the first
  time. An occurrence's date is the rule's date, not the date of the
  moment it's asked (a gap just before midnight asks at 00:30 for the day
  before).
- **After downtime** a question is asked once, for the latest date due,
  not for every missed date. `schedule.latest_due()` asks the rule for
  the last date up to now at once (`schedules.previous_date()`, the rule
  parsed once), not walking every date since (found 2026-12-14 in
  verification round 30: `skipped()` took up to 2 seconds for an old
  daily question, under the project's lock).
- **Pausing** clears `next_at`; resuming counts from now, so missed
  occurrences aren't asked. **Pausing and resuming tell nobody** (decided
  2026-12-13 by the user, verification round 28: they were `edited`
  events, "Ada changed it." to the subscribers): `paused` and `resumed`
  events in `notify.SILENT`, as moving and archiving; the feed says
  "Ada paused How are you?" and "resumed". **What was asked before the
  pause isn't due after resuming** (decided 2026-12-13 by the user,
  verification round 28: the occurrence asked before was due again):
  `resumed_at`, set by `resume()`; `due()` takes only occurrences asked
  since (Home, the project page, `me/checkins/due/`, `biwak checkins
  due`, a question mail's retry), and the page's "Answer" at the top
  isn't there for an older latest (`Question.is_due()`) until the next
  asking. **Only when the pause skipped a date** (decided 2026-12-13 by
  the user, verification round 29: paused and resumed on the day it was
  asked, today's question stays due): `skipped()`, a date of the
  schedule as it is at resuming between the pause and now that wasn't
  asked (a new time on the day asked skips nothing, a new day does).
  Asked means by Biwak: an occurrence the importer brought from
  Basecamp for the date doesn't count, as for `due()` (found 2026-12-14
  in verification round 30: it kept the question asked before due).
  **The same after the trash and the archive** (decided 2026-12-13 by
  the user, verification round 29: an occurrence weeks old was due
  again): restoring a question (`_restore()`, from the item's or the
  project's trash alike) and unarchiving its project set `resumed_at`
  when a date was skipped since `trashed_at` or `archived_at`
  (`came_back()`). An imported occurrence Biwak takes over is asked then
  (`asked_at`). **A paused question can still be answered** (decided
  2026-12-13 by the user, verification round 28, no change: answering
  late is fine): through the mail's link, the older occurrences' own
  "Answer", the API, the CLI and replies by mail; only the page's
  "Answer" at the top isn't offered. Paused, trashed, archived questions and
  those of archived projects aren't asked, decided on the question's
  item and project read again under their locks (2026-11-29,
  verification round 8: trashed or archived meanwhile, it was asked). A project's paused questions
  resume together (the importer leaves them paused; `POST
  /api/v1/projects/{id}/checkins/resume/`, `biwak checkins resume
  --project ID`). **An imported occurrence of the date asked** (the
  question resumed on the day of an answer imported from Basecamp)
  becomes Biwak's: those Basecamp didn't ask are asked (and mailed),
  except who answered it in Biwak already (2026-11-29, verification
  round 7: they were asked again): they're added to the people asked
  without a mail, so trashing the answer makes them missing (decided
  2026-11-29, verification round 8), it
  is due and summarized the next morning like the others, Basecamp's
  answers included (`_ask()`; found 2026-11-29 in verification round 6:
  it found the occurrence, took it as asked already, and asked nobody
  that day).
- **Editing the schedule** (the rule widget, `rule-widget.md`) counts
  from now: today's time only if still ahead, never a date already
  asked.
- **A stored rule which isn't valid any more** gives no date
  (`todos.md`): that question isn't asked and its `next_at` is cleared,
  the others and the summaries go on (`schedule.latest_due()` returns
  None; decided 2026-11-28 after one such rule stopped asking every
  question every minute). Its edit form saves title and people and keeps
  the rule (`update_question()` validates a rule only when it changes;
  verification round 2, 2026-11-28: a 500).
- **A first date that doesn't match the rule:** the first date the rule
  gives on or after it; "every two weeks" counts its phase from the
  first date's week (fine as it is, 2026-11-20).
- **A first date at most a year in the past** when it's set or changed
  (decided 2026-11-28 by the user, verification: a typo in the year
  would count the rule from long ago): `check_starts_on()` in
  `create_question()` and `update_question()`, so the form, the API and
  the CLI say "The first date can be at most a year in the past."; an
  existing question keeps its date when edited, the importer brings
  Basecamp's. **And at most 20 years ahead**, like due and start dates
  (`reasonable_range()` in `biwak/items/operations.py`, from the same
  day; decided 2026-12-02 by the user, verification round 13): "Dates
  must be within 20 years of today.", the form's error or a 400.
- **People** added are asked from the next occurrence; removing keeps
  their answers. **Changing them is an edit** (decided 2026-11-28 by the
  user, verification round 3: it recorded no event): `set_people()`
  records `edited` with `people_was` and `people` (the IDs before and
  after; the API's people keys, filtered for the reader), a line of its
  own in the feed ("added Dora to and removed Bob from the people asked
  on …", only the people the reader may know, `feed.attach()`), never
  merged with another edit (`_mergeable()`), but merging with the
  person's next change of the people in the editing session (the first
  `people_was` stays): `record()` looks for the person's newest change
  of the people for it, and for their newest other edit for those
  (decided 2026-11-29 by the user, verification round 4: the form saving
  the title and the people never merged with its next save, four events
  instead of two, each told). **Told only to the people added and
  removed** (decided 2026-11-29 by the user, verification round 4), the
  net change of a merged one, whatever their subscription, not the
  question's subscribers (`notify.people_asked_changed()`); somebody
  added and removed again in one session isn't told, what waited for
  them is deleted (found 2026-11-29, verification round 4: it stayed
  unsent for good), also when it was marked sent without a mail
  (`skipped`, e.g. unsubscribed in between: found 2026-12-02,
  verification round 13, it stayed unread in the lantern). It reads by acting, as edits do. The history
  shows it from the audit log ("Asked", "No longer asked") as before.
  Not when the question is created, nor the importer's adding who
  answered in Basecamp (the question's events keep Basecamp's times).
- **People away aren't asked** (decided 2026-11-22,
  `quiet-hours.md`): away on the occurrence's date (the installation's
  time zone; after downtime or a gap before midnight the day before the
  run, decided 2026-11-28), they get no question mail and aren't
  among the occurrence's people asked, so they aren't missing; the next
  occurrence asks them again. Their summaries wait while their mails
  wait (`HeldSummary`), checked again when they go (`quiet-hours.md`),
  one mail per question with the occurrences one after the other
  (decided 2026-11-28 by the user, verification round 2). A summary
  whose mail failed and is retried while their mails wait, or after an
  answer was edited or trashed, waits the same way and is built then;
  so does one whose question was trashed since (2026-12-07,
  verification round 19: dropped for good, `_undeliverable()` judging
  the question in the trash unseen): it waits until the question is
  restored, judged then as if restored (`who_can_see(even_trashed=True)`,
  `summary_recipients(even_trashed=True)`), so who lost access
  meanwhile (removed, a client on a question made internal) gets none;
  a question's retry waits for the working time or the return (decided
  2026-12-04 by the user, verification round 16, `mail-sending.md`),
  and is dropped once the person isn't due for it any more (`due()`:
  no longer asked, paused, archived, answered; decided 2026-12-04 by
  the user, the risks of verification round 16). A summary's retry is
  dropped once they don't get the question's summaries any more
  (unsubscribed, another mode), as the summaries held are (decided
  2026-12-04 by the user, verification round 17).

## Summaries and replies

- **The summary:** at 07:00 on the day after the occurrence's date in
  the installation's time zone, or the day after it was asked when that was
  later (after downtime), to subscribers in `summary` mode who see the
  question; none for an occurrence without answers; later answers
  aren't sent. An occurrence that was asked gets its summary also when
  the project is archived or the question paused meanwhile (decided
  2026-11-28: it was asked). **An occurrence whose answers are all in
  the trash waits unsummarized** (decided 2026-11-28 by the user,
  verification round 2: the 07:00 run marked it summarized and mailed
  nobody, so restoring never sent it): the question in the trash (its
  answers go with it) or each answer trashed by itself
  (`waits_in_the_trash()`), until they're restored (the summary goes
  with the next run, whatever the time) or purged (then there's nothing
  to send; purging the question deletes its occurrences). Held
  summaries wait the same way.
- **`each`** goes through the normal notifications to the question's
  subscribers; everybody else gets nothing per answer unless mentioned.
  "Each" counts only while the person is subscribed to the question (decided 2026-11-21): a choice left from before
  unsubscribing doesn't bring the answers back. Switched to the summary
  or to none, an answer's mail told already still goes, sent, held or
  retried (decided 2026-12-17 by the user, review of the notification
  code, reversing 2026-12-05's `answers_not_wanted()`; rough edge,
  accepted: such an answer may come in its mail and in the summary
  too). **A late answer's mail is kept** (decided 2026-12-07 by the user, verification round 19:
  switched to the summary after the occurrence was summarized, it was
  marked sent without a mail, though no summary carried it): an answer
  given after its occurrence's `summarized_at` keeps its mail, unless
  the person's summary of it still waits (`HeldSummary`), which carries
  it. The rule (decided by the building agent 2026-12-07): the answer's
  time, not the switch's (`QuestionMail` has none), so an answer given
  before 07:00 whose mail still waited after it (held, retried) for who
  was on "each" at 07:00 and switched later is dropped, though that
  summary left them out. Staff answering again,
  restoring their answer from the trash and changing it, isn't mailed
  as an answer (decided 2026-11-29 by the user, verification round 5):
  it's the restoring and an edit of the old answer, told as those are.
  **Switched from the summary to "each"**, the answers the summary would
  have carried go as their mails (decided 2026-12-07 by the user,
  verification round 19: no notification was made for them, and at
  07:00 they weren't summary people any more, so they were lost):
  `set_mail_mode()` notifies the person (`notify(only=)`, after the
  commit) of the `created` events of the active answers of the
  question's occurrences not summarized yet, and of those whose summary
  waits for them (their `HeldSummary` rows deleted); only who got the
  summaries before (`summary_recipients()`: subscribed, seeing it), not
  from "none"; not their own answers, mentions told already aren't told
  twice (`_tell()`). Also those of a failed summary waiting for its
  retry, which the switch gives up (`outbox.sending.dropped_summaries()`,
  decided 2026-12-08 by the user, verification round 20: they were
  lost; given up at the switch, under the row's lock, found 2026-12-09,
  verification round 22: left for the retry to drop, switching back to
  the summary after the answers' mails went sent the summary too, and
  a switch between the summary's commit and its first attempt, which
  doesn't ask again, sent both), and answers in the trash (`notify(even_trashed=True)`, a risk
  of verification round 20, fixed 2026-12-08: the `HeldSummary` that
  waited for them was deleted, restored they reached nobody): their
  notification waits as one about an answer trashed after it was
  written, mailed if restored before its mail, else unread in the
  lantern after the restoring (`mails._prepare()`, decided 2026-11-28).
- **"Unsubscribe from this"** in the question mail (and the summary)
  unsubscribes from the question: the summaries stop, as before. The
  page says so honestly (decided 2026-11-28 by the user, verification
  round 2; it said "You won't get mails about … any more"): "You won't
  get the summaries of the answers …", and to people asked
  (`asked_ids()`) that they're still asked and get the question's mail,
  a staff member can take them off "People asked" (like the page for
  assigned to-dos). It speaks of the person's mails (decided 2026-11-28
  by the user, verification round 3): the summaries, or for who chose
  "a mail for each answer" (or "no mails") "You won't get mails about
  the answers …".
- **The question mail** links to the answer form ("Answer") and, like
  other mails about one item (`notifications.md`, "Content"), to the
  question at the top ("Open this check-in question →") and with a
  button below ("Open this check-in question", the plain text "Open
  this check-in question: URL" in both places; decided 2026-12-04 by
  the user, verification round 15: it had neither). The summary keeps
  its link to the question at the end.
- **Replying** to the question mail answers that occurrence
  (`reply_headers()` in `biwak/checkins/mails.py`, `notifications.md`);
  the summary has no `Reply-To`.

## Pages, API and CLI

- `/projects/<pk>/checkins/`: the questions with their schedule
  (`describe()`), next date, paused; "Resume all".
- `/questions/<pk>/`: the latest occurrence's answers (newest first)
  and who hasn't answered; older occurrences below (`?occurrence=`,
  `?before=`); each answer with its comments. **One "Answer" per
  occurrence** (decided 2026-12-13 by the user, UI review: two for the
  latest): the header's primary one answers the latest; older and
  imported occurrences not answered yet have their own next to their
  date, the latest not. The header's says **"Edit answer"** once the
  person answered the latest (the form shows their answer), and isn't
  there while the question is paused (decided 2026-12-13 by the user,
  verification round 27; the older occurrences keep theirs and the
  answers their "Edit"), nor after resuming until it's asked again
  (round 28, "Pausing" above). **Subscribers the same as the people asked**
  (decided 2026-12-13 by the user, UI review: the same names one list
  above the other): the subscribers card says "The same as the people
  asked." instead of the names, keeping its buttons; any difference
  (somebody unsubscribed or added) lists them again.
- `/questions/<pk>/answer/` (`?occurrence=` for an older one);
  `/questions/<pk>/people/<user pk>/`: a person's answers.
- Staff create, edit, pause and resume questions; the person's open
  questions ("due") on the project page and Home. Imported occurrences
  are never due (decided 2026-11-29 by the user, verification round 6;
  `import-basecamp.md`), **miss nobody and aren't the default to
  answer** (decided 2026-11-29 by the user, verification round 6:
  Basecamp's last one, months old and never summarized, was the target
  of "Answer", and a trashed answer put its author under "hasn't
  answered yet"): `missing()` is nobody for them (the page's "Hasn't
  answered yet", the API's `missing`), `latest_occurrence()` the latest
  asked in Biwak (the page's "Answer" at the top, the form without
  `?occurrence=`, the API without `occurrence_id` and its
  `latest_occurrence_id`, `biwak checkins answer` without
  `--occurrence`). With only imported ones the question counts as not
  asked yet, the smallest rule: no "Answer" at the top, the form without
  `?occurrence=` a 404, the API (400) and the CLI "The question hasn't
  been asked yet."; an imported occurrence is answered by choosing it
  (its own "Answer", `?occurrence=`, `occurrence_id`, `--occurrence`).
  **An imported occurrence newer than Biwak's latest** (the import ran
  again after Biwak asked) hides nothing: Biwak's latest stays due
  (`due()`'s newer ones are Biwak's only) and shows who hasn't answered
  under its own date on the page, not under the first row's; the API's
  `missing` is on it; `biwak checkins show` shows the occurrences down
  to it, `--limit` or more (CLI 0.91.1) (2026-11-29, verification
  round 7).
- API: questions, occurrences with answers (cursor-paginated), answering,
  the mail mode, `GET /api/v1/me/checkins/due/`. CLI: `biwak checkins
  --project PROJECT`, `biwak checkins show|answer|due|create|update|pause|resume|mail`
  (`update`: the fields given, `--people` replaces those asked,
  `--nobody` asks nobody; decided 2026-11-28 by the user, verification
  round 2: the API had it, the CLI hadn't).
