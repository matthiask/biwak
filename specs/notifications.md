# Notifications: events, subscriptions, mentions, mails, replies

**Status:** built (2026-11-22); the daily digest's to-dos, "For you"
and one line per item built 2026-11-23; the weekly to-dos built
2026-11-23 and removed 2026-11-26 (`stale-todos.md`); watching a list (new to-dos, moves between its groups)
built 2026-11-26; to-dos moved into a list tell its watchers, built
2026-11-28; mentions added by editing comments and removed mentions
built 2026-12-02.

`biwak/activity/` (`operations.record()`, `mentions.py`,
`notify.py`, `mails.py`, `./manage.py send_mails`, the settings pages,
the API, `biwak notifications`); replying by mail in `biwak/inbound/`.
The lantern (notifications in the app, reading): `lantern.md`. Adding
others as subscribers: `subscribers.md`. The outbox: `mail-sending.md`.

## Events

Every change worth telling anybody about writes an `Event`
(`biwak.activity.operations.record`): created, completed, reopened,
assigned, commented, moved, edited, visibility changed, archived,
trashed, restored, pinned, shared, project events (joined, added,
removed). Events store enough to render without the item (the title at
the time, in `data`) and respect visibility like their item
(`Event.objects.visible_to()`). They feed the activity feed (`feed.md`)
and notifications. **Moving tells nobody** (decided 2026-11-22,
`handover.md`): to-dos to another list or group, files into folders,
anything into another project; the feed and the history say it
(`notify.SILENT`). **Except into another group of its list** (a
board's column, decided 2026-11-26, `notify.column_move()`) **and into
another list, to its watchers** (decided 2026-11-28,
`notify.moved_in()`): "Watching a list" below. **Pausing and resuming
a check-in tell nobody** either (decided 2026-12-13 by the user,
verification round 28, `checkins.md`): the feed says it.

**Edits merge:** an `edited` event by the same person on the same item
within 10 minutes of their last one updates that event's time instead of
creating a new one, even when others' events came in between (never a
later one: an import's edit at Basecamp's time left the person's edit of
today alone, verification round 2, 2026-11-28), and never one mailed to
somebody already (the 30-minute cap or the digest went out while the
person kept editing): what follows is a new event, unread again and
mailed by the usual rules (decided 2026-11-28, verification round 3:
the edits after the capped mail were never told). Mailed means mailed:
a notification marked sent without a mail (`Notification.skipped`:
unsubscribing, an item hidden from the person for now, an address that
bounced) doesn't end the session, and a merged edit tells that person
again if they're still told, bringing the notification back as waiting
(decided 2026-11-29 by the user, verification round 5: somebody
unsubscribing split another person's edits into two events). A merged
edit tells nobody again who was mailed already, except people mentioned
in it for the first time. Its `mentioned` follows the text after its last
change (consistent, 2026-11-28, `mentions.update()`): somebody mentioned
in an earlier part and removed again isn't "mentioned" (no "mentioned
you", not in "For you" or pushes), and isn't told at all unless the edit
tells them anyway ("Removed mentions" below, decided 2026-12-02; it was
"who was told already stays told"). An edit of a batch ("Due date…" of several
to-dos, `handover.md`) and one outside it merge only when the one
outside changed nothing but fields the batch changed (decided
2026-11-23).

## Subscriptions

- **Subscribing is the switch** (decided 2026-11-21, like Basecamp):
  subscribed means notified of everything on the item, whatever the
  person's level; every subscription counts the same, also the automatic
  ones. Unsubscribing is how to stop hearing about one item; the
  subscribers box ("You're subscribed / Subscribe") is the one setting
  per item. Levels (below) decide who gets subscribed automatically.
  What waits to be mailed or pushed about the item isn't sent after
  unsubscribing (decided 2026-11-29 by the user, verification round 4):
  `unsubscribe()` marks the item's unsent notifications sent and pushed
  without a mail (`skipped`; they stay in the lantern), except those that would
  tell them unsubscribed too (mentioning or assigning them, reactions
  to theirs, sharing with them). Unsubscribing from a container (a check-in
  question, a watched list, a folder) also stops what waits about the
  items in it they'd hear of only through it: a question's answers
  ("a mail per answer"), a list's column moves and to-dos moved in, new
  posts; not what's about an item they're subscribed to themselves
  (decided 2026-11-29 by the user, verification round 5,
  `operations._skip_waiting()`).
- Subscribing to a container also means hearing about items created in
  it later, as "Levels" says: on "everything" (a list's watchers: every
  new to-do, even when not assigned); on "only what concerns me" new
  to-dos only when mentioned or assigned, new posts in a followed
  folder always (fixed 2026-11-28, verification round 1: this bullet
  said "new to-dos, even when not assigned" for everybody;
  `notify.wanting()` follows "Levels").
- **Automatic:** the author, assignees, people mentioned, people
  commenting. **Not a folder's creator** (decided 2026-11-22: creating
  a folder is housekeeping, and following one brings every new file
  whatever the level). They respect an earlier unsubscribing
  (`Unsubscription`); being assigned or mentioned, being added, or
  subscribing oneself overrides it (`subscribe(..., explicit=True)`).
- **Joining a project subscribes to nothing that exists already**
  (decided 2026-11-20): Basecamp subscribes late joiners to every
  message, which floods them.
- Everybody can subscribe themselves ("Subscribe" next to the
  subscribers on every item, decided 2026-11-20), unsubscribe from
  anything, also from a mail with one click, and add others
  (`subscribers.md`).
- **Assigned means subscribed** (decided 2026-11-21): while assigned to a
  to-do, nobody can unsubscribe the person (`StillAssigned`, one check
  for the page, the mail link, the API and the CLI). The box says
  "You're assigned, so you hear about it" and offers "Unassign me"; the
  mail's link does nothing and its page says why; the API answers 400.
- **Notifications are additive** (decided 2026-11-21): "Report by default to those
  who want to hear about it according to their settings, and allow
  additional people to hear about it." The poster can't hide something
  new from people who want it ("if people don't want to be notified
  about files, then upload them to Google Drive or wherever"). Posting a
  message, doc or file always tells `notify.told_by_default()`: the
  subscribers of its container (folder) and the members whose level for
  it is "everything", of those who see it, never the poster; being told
  subscribes them. The poster can only add people (`also`), whatever
  their level, subscribed and told like them. `notify_people(item,
  actor=, also=)` does it for `create_message()`, `create_doc()` and
  `create_upload()` (not inside `importing()`). Mentions and
  assignments as before. API: `also` (IDs of members; multipart: comma
  separated); an older CLI's `notify` is accepted, its IDs count as
  `also`, `everybody` and `nobody` are ignored. CLI: `--also IDS`.
- **The form** (`files.common.NotifyForm`, decided 2026-11-21): no
  choice, **"Subscribers"** (decided 2026-11-23 with the user, it was
  "Also tell…" below a line saying who will be told, which went
  unnoticed above the label): the people picker (`PeopleField`) shows
  the poster and those told by default as pills with a lock instead of
  × (`fixed_pills()`, the picker's `data-fixed`), all of them however
  many, each saying why when pointed at ("You are always subscribed to
  your own posts.", "Subscribed to this folder.", "Wants to hear about
  everything in this project."; those the poster may not know as one
  "2 others" pill), and offers the members who see it (in a folder as
  the folder says; what clients post is visible) and aren't in already,
  nothing preselected. The hint: "They hear about it and its comments."
  (the poster is subscribed, but never told). Without JavaScript the
  line saying who will be told stays ("Ada, Bob and 3 others will be
  told.", `told_line()`, `.wb-nojs`). **At the top the pills follow
  "Visible to clients"** (decided 2026-11-22): staff's form has them
  (and the lines) for both and shows the ticked one's,
  and offers the clients of the project only while it's
  ticked (`frontend/told.js`: unticking takes the clients picked away);
  the server tells exactly that (`notify_people()` with the item's
  visibility). Clients picked for an internal item are a form error,
  and a 400 in the API ("Clients can't see it."). A doc begun as a
  draft asks at its first "Done" ("Tell people about it?",
  `docs.TellForm`): the same "Subscribers" (the project's
  members too, decided 2026-11-22) with a note; "Tell them too" records
  `shared` to those told by default
  (not subscribed yet) and those added, "No one else" to those told by
  default only; without an answer, an hour after the last change, as
  "No one else" (`files.md`, decided 2026-11-21).

## Mentions

- **Syntax** in the stored Markdown: `[@Ada](person:12)`, the Basecamp
  CLI's, so agents know it. The label is only a fallback: pages and
  mails show the person's **current short name** ("@Ada"; `people.md`,
  "Names", for people with the same first name), the full name in the
  `title`, so renaming updates old mentions. Where the reader may not
  know the person, the label as written (`mentions.visible_people()`;
  clients read the label for people who aren't members, `access.md`).
  The `@` list and `syntax()` (also for the API's and mail replies'
  `@Name`) write the short name as the label. **Never an address**
  (decided 2026-11-29, verification round 7: the typist's view of a
  person without a name, the address's local part, was stored and read
  by clients in the API's text and where the label is shown): the label
  of a person without a name is the neutral one ("Someone at Example
  Ltd", `organizations.names.mention_label()`, the `@` list's `label`,
  in the typist's language); the API, mail replies and the pages' forms
  (typed by hand, `mentions.safe_labels()`, found 2026-11-29,
  verification round 8) replace an address or its local part written as
  a label (the API's `short_name` for
  staff), and labels stored before that are the address or its local
  part (and not the person's name) read as the neutral name wherever the
  label is shown (pages, mails, `*_html`, plain text, public pages).
  An address is the whole address, or the local part of a person who
  has no name: a label that was the person's name when written ("Hans"
  of hans@example.org, renamed "Johannes" since) stays, and mentions a
  text already had stay as stored when it's saved again, so saving a
  text unchanged stores and records nothing (found 2026-11-29,
  verification round 9: a form saved unchanged rewrote them to "Someone
  at …" and recorded an edit; `safe_labels(text, previous)`, the API's
  `resolve(…, previous=)`).
  Brackets are left out of a label (an organization "Example [Zurich]"
  ended the syntax early, found 2026-11-29, verification round 8;
  `names.safe_label()`, like `frontend/mentions.js`), and so are
  backticks and backslashes, also by the editor's serializer
  (`frontend/editor/markdown.js`; decided 2026-12-07 by the user,
  verification round 19: a short name with a backtick made code of the
  rest of the paragraph, its files never linked and deleted) and the
  server's of live docs (`richtext/serialize.py`, the parity test's
  random labels have both; found 2026-12-08, verification round 20: an
  old label kept its backtick, inline code typed later made a file's
  reference code, the file deleted). Every label new in a save loses
  them, through every entry point: the API, the CLI, mail replies, the
  pages' forms, adding from text (`mentions.safe_labels()`,
  `clean_label()`; escaped brackets stay escaped, as the editors write
  them; the pages' forms in titles too, one line fields as well as
  texts, `BootstrapMixin._clean_fields()`: found 2026-12-09,
  verification round 22, a title's label was stored as typed, backticks
  and addresses; a field the neutral name makes longer than its
  `max_length` is the form's error, "Too long: at most 500 characters.
  Mentions count with the full name." (until 2026-12-13 "mentions counted
  as written out", decided 2026-12-09 by the user,
  verification round 23: a 500), and labels stored before lost them in a migration
  (`items/migrations/0033_mention_labels_cleaned.py`: labels only, not
  in code; decided 2026-12-08 by the user, verification round 20:
  hand-typed labels were stored as written). A backslash in the syntax
  escapes what follows it, as the pages read it: `[@Bob\](person:12)`
  is text everywhere, not a mention to the server and text to the pages
  (`mentions.MENTION`; found 2026-12-08, verification round 20's
  risks). As the pages read it too, an escaped `\[` starts no mention
  (`\\[` does; any odd number of backslashes escapes it, any even
  number doesn't: `mentions.matches()`, decided 2026-12-09, verification
  round 22: four deep, 5, 7, 9 and 11 still started a mention) and an
  unescaped `[` in a label ends it, so
  ``\[@all\] run `make`, then ask [@Bob](person:12)`` and
  `[@Bob\](person:12) … [@Ann](person:13)` mention only the last one
  (found 2026-12-08, verification round 21: the match ran from the first
  `[@` to the last mention on the line, every save stripped the
  backticks between, `plain()` swallowed the sentence, and 0033 did the
  same to stored texts: a text still as 0033 left it gets its value
  from before, from the audit log, cleaned the right way,
  `items/migrations/0036_mention_labels_restored.py`; decided
  2026-12-08 by the user; doc versions aren't in the audit log and stay).
  **Not in code, URLs and links' texts** (decided 2026-12-09 by the
  user, verification round 22: one in a code span was counted, told and
  rewritten while the page showed it as code): the syntax in code spans
  and code blocks, in a URL (linkified or an autolink), in a link's text
  or an image's description isn't a mention, neither counted, told,
  shown with the current name in plain text, nor rewritten
  (`safe_labels()`), as references to files in code (`files.md`).
  `mentions.matches()` reads the text with the pages' parser
  (`files.references.spans()`), as the pages and the editors do; the
  code a label's own backticks make doesn't count, as saving leaves them
  out. Nothing stored changes: such syntax was shown as written, and
  rewritten labels stay. **Titles are plain text** (decided 2026-12-09
  by the user, verification round 23): `matches()`, `plain()`
  (`title()`, `|item_title`, the lists' names in mails, the feed, the
  timeline, the history), `safe_labels()` (the pages' one line fields)
  and `resolve()` (the API's titles: to-dos', lists', messages',
  files', check-in questions' and folders', creating and changing,
  labels made safe, a 400 when too long with mentions written out,
  `api_conventions.mention_title()`; decided 2026-12-10 by the user,
  verification round 24: only to-dos' went through it; questions' and
  folders' decided 2026-12-13 by the user, verification round 29:
  questions' were stored as sent, folders' kept `@Bob` as text) read them with `markdown=False`,
  where only escaping counts (`\[@Bob](person:12)` stays text), no code,
  links or URLs; and separately from the text, `mentions.titled(title,
  text)` for `update()`: `f"{title}\n\n{notes}"` read a title starting
  with a fence (```` ``` ````, `~~~`) as code to the end, so the notes'
  mentions were shown and told nobody, and renaming the title later
  told them, credited to the renamer. `frontend/editor/plugins.js` reads only the
  syntax the `@` list gives. **Stored neutral
  labels** ("Someone at Old Ltd", "Jemand von …", in the typist's
  language, stale after renames and moves) are shown as the reader's
  current name for the person, in the reader's language (decided
  2026-11-29 by the user, verification round 8; `names.shown_label()`):
  readers who may know the person (`known_to()`) read what they read
  elsewhere (an address's local part for staff, the name given since);
  the others (clients reading non-members, public pages) the neutral
  name with the organization as written, in their language, never more
  than the text says (`access.md`: guessing IDs lists nobody). Addresses
  stored as labels are shown the same way to those who may know the
  person. The stored text keeps what was written. The editors (the
  fields' and the live doc's) show such labels the same way: the page
  gives the reader's names in `data-mention-names`
  (`mentions.editor_names()`, `mentionViews()` in
  `frontend/editor/schema.js`), the node keeps its label (`data-label`,
  also when copied); other labels stay one for all in the live editor.
  The fields' names come from the form's item (`form.mentions(item,
  …)`, a new item's project), and each editor keeps its own (found
  2026-11-29, verification round 9: the fields asked without the item,
  so clients read the neutral name for a person the page names, and a
  modal's field replaced the live doc's names).
  The API's raw text of mentions stored before keeps them (left as is:
  rewriting stored texts would also mean docs' live state).
- **Mails and plain text** (excerpts) render mentions the same way,
  through `reader()`, so a mail uses its recipient's view; in mails and
  the API's `*_html` mentions aren't links.
- **Where:** every Markdown text of an item and its title (read as
  plain text, apart from the text: above), and comments. Every title
  field of an item's form offers `@` (to-dos', messages', files', and
  lists' new, edited and copied: decided 2026-12-11 by the user,
  verification round 25, only the API mentioned in lists' titles, their
  forms showed the syntax); a new list's `@` list asks for the people
  who will see it, its switch included, as a new message's. A copy's
  title tells only the mentions the list's own title didn't have, to
  who sees the copy (decided 2026-12-11 by the user, verification round
  25: the copy form offered `@` and told nobody; `lists-across-projects.md`).
- **Titles are shown as their reader reads them** wherever an item is
  named: `Item.shown_title` (`mentions.title()` with the item, plain
  text), which `{{ item }}`, `str(item)`, `|item_title`, form choices,
  messages ("… is in the trash"), "Share “…”", merging's notes, the
  lantern's and pushes' batches and mails use; `title` stays the stored
  syntax, for the forms and the API (found 2026-12-11, verification
  round 25: lists' titles mentioning somebody and docs whose first line
  does showed `[@Bob](person:12)` on the list's page, the project's, the
  to-dos page, in "Move to…", forwarding's choices, the trash and its
  messages, the stale mail and a moved batch's title and subject). A
  title stored apart from its item, a doc version's, is read with the
  doc as item (`|title_for:item`, decided 2026-12-11 by the user,
  verification round 25: the versions showed the stored labels). The
  palette's jumps and bookmarks, and the lists the feed's, the
  timeline's and mails' moves and merges name (`feed.shown_titles()`)
  too (found 2026-12-11, verification round 26: they showed the stored
  labels).
- **Typing `@`** in a field with `data-mentions="URL"`
  (`frontend/mentions.js`): a list of people filtered by first, last and
  short name and email; Up/Down, Enter or a click, Escape. Endpoints:
  `GET /items/<pk>/mentionable/?q=`, `/lists/<pk>/mentionable/` for new
  to-dos, `/projects/<pk>/mentionable/?visible=1&folder=<pk>` for new
  messages, docs and files (who will see them); JSON `[{id, name,
  short_name, label, email, available, reason}]`, at most 10. Staff find
  teams last, which insert a mention per member (`teams.md`; the web
  endpoints only, not the API's).
- **Who is offered** (`mentionable_people(item)`): active people who can
  see the item; people matching who can't are greyed out with the reason
  ("can't see internal items", "not a member of this project"). Clients
  find only the project's members and see the addresses `shows_email()`
  shows them (their own organization's, verification round 6); they
  find people by what they read (decided 2026-11-29 by the user,
  verification round 7): people without a name by "Someone at
  <organization>" (each word: "Someone", "at", the organization's
  name), and by address only those they see (`mentions._matching()`).
  The list doesn't add the organization to "Someone at <organization>"
  again (`organization` empty, `User.name_has_organization()`; found
  2026-11-29, verification round 8), nor does the feed's person filter.
  Mail replies resolve `@` as the one replying reads (`reading_as()`,
  like the API: staff's `@localpart` of a person without a name didn't
  resolve, found then), the labels in their language.
- **Saving** (`mentions.update(item, text, comment=None, actor,
  event=None)`, called by the operations saving texts: to-dos' titles and
  notes, messages, docs, files' descriptions, lists' titles and
  descriptions (`create_list()`, `update_list()`; decided 2026-12-02 by
  the user, verification round 12: they told nobody), check-in
  questions' and folders' titles (decided 2026-12-13 by the user,
  verification round 28: they had no rows, search found them by the
  labels only), check-in answers (with their question's title, whose
  mentions they carry silently, `mentions.carried()`), comments; the API resolves `@Ada` in them as in the others): ignores people
  who can't see the item (a hand-typed mention of them stays plain text)
  and returns those **newly** mentioned into `event.data["mentioned"]`.
  Only mentions a save adds count (`previous`, decided 2026-11-21: a
  client's rejected mention of staff doesn't notify them when staff save
  later); people removed from a text are forgotten, so mentioning them
  again is new. The syntax in code (or escaped) before counts too
  (`mentions.all_counts()`, as references to files, `files.md`,
  `references.all_keys()`; decided 2026-12-09 by the user, verification
  round 23): a mention leaving code by an edit that doesn't type it (a
  backtick or backslash deleted, a fence closed) isn't new and tells
  nobody; in a live doc it's credited to whoever typed it
  (`live.merge()`). A mention typed next to a copy in code is new: the
  syntax is there more often than before (decided 2026-12-09 by the
  user: the copy in code kept it from telling).
  **Copied mentions aren't known** (decided 2026-12-13 by the user,
  verification round 28, not as recommended): copies (`copy_list()`,
  what a new project gets of its template, the next to-do of a repeating
  one: decided 2026-12-13 by the user, verification round 29) store their mentions
  silently as `copied` rows (`Mention.copied`, `mentions.copied()`);
  `update()` doesn't count them, nor the same mentions in `previous`,
  as known, only the syntax's count does: an edit typing a mention of
  a person whose mention there was only copied (the syntax there more
  often than before) tells them as a new mention, and their row is
  told from then on (`copied` off, its time the edit's). An edit not
  typing it tells nobody; originals keep their behaviour (a mention
  typed again where the person is mentioned already is silent). A
  copied mention without a row (the copier may not know the person, or
  they didn't see the copy then) counts as known, as a rejected one in
  an original.
- **A new mention** notifies and subscribes the person (`explicit=True`)
  on every level (decided 2026-11-22: a mention is someone deliberately
  asking for you). A mention doesn't come back after
  unsubscribing unless the person is mentioned again. Also one added by
  editing a comment, through the comment's `commented` event, telling
  nobody else (decided 2026-12-02 by the user, `core.md`, "Comments").
- **Removed mentions** (decided 2026-12-02 by the user): a mention
  removed before its mail went out sends no mail, in every text
  `mentions.update()` saves (to-dos, lists, messages, docs, files,
  answers, comments; deleting a comment removes all its mentions).
  `notify.forget_mentions()`, from `mentions.update()` before the
  `Mention` rows go: of the events telling of the mention (a comment's
  `commented` event; an item's other events, assignments too) the person
  is no longer `mentioned`, and their unmailed notification is deleted
  (unsent, or marked sent without a mail, `skipped`: the item trashed
  or hidden from them when the mail was due; found 2026-12-02,
  verification round 13: it stayed unread in the lantern), unless the event tells them anyway (`notify.told_anyway()`):
  subscribed to the item no later than the mention (the subscription's
  `created_at` against the mention's; posting subscribes those told by
  default before the mentions for this; for a comment's mention added
  by an edit against the comment's event, since subscribing after the
  comment was posted told nobody of it: found 2026-12-02, verification
  round 12), or, about a new item, through
  its container (on "everything", a check-in's answers to those wanting
  a mail each); never those the event leaves out but for a mention
  (`replaced`, below; found 2026-12-16 in verification round 33: replaced,
  then mentioned and the mention edited out, all one merged edit, the
  subscription of the assignment taken back kept "Ada changed it.").
  Still assigned, the assignment's notification stays as
  it was, "(and mentioned you)" too (decided 2026-12-14 by the user,
  verification round 30); taken off again within the creation's minute,
  the mention was all it told, so it goes with a mention edited out,
  before the taking off (`notify.forget_taken_off()` asks the texts) or
  after it (found 2026-12-14 in verification round 30: "Ada added it
  (and mentioned you)." stayed), also after the creation's minute: what
  the assignment told them of in place of its change's event tells them
  then (`_tell_instead()`; found 2026-12-14 in verification round 32: a
  mention edited out later left a list's watcher without "Ada added
  it.", and one assigned and mentioned by an edit without "Ada changed
  it.").
  Those whose notification went are the event's `unmentioned`, which
  `candidates()` leaves out unless mentioned again: a merged edit
  telling its subscribers doesn't bring it back. Only while the mention
  was their one reason to be told (decided 2026-12-02 by the user,
  verification round 12): commenting, being assigned, subscribing or
  being added as a subscriber later brings them back
  (`operations.bring_back()`). **Seen since the
  mention, nothing changes** (decided 2026-12-02 by the user,
  verification round 12): mailed, pushed, read or marked unread in the
  lantern after the mention, the notification stays and the event stays
  "mentioning" them; only unread, unmailed, unpushed ones go. An
  assignment told of the mention at its time, never of a later one: a
  mention made anew since (edited out and back) is judged from the
  assignment's time, so one read before stays (found 2026-12-16 in
  verification round 33: judged by the new mention's time, the read
  notification of an assignment taken back within the creation's minute
  was deleted). What `_tell_instead()` tells in place of such an
  assignment is only the changes up to it (the creation, an edit within
  the minute), never a later change assigning and mentioning them again,
  whose own assignment tells them (found the same day: "Ada changed it."
  next to "assigned you"). **A mail
  given up or built again counts as never mailed** (decided 2026-12-03
  by the user, verification round 14: a mention removed while its mail
  waited for a retry stayed, then the retry was given up): a mention
  removed after it was given up goes as for an unmailed one; removed
  while it waits for a retry, the notification keeps when the mention
  was made (`removed_mention_at`), and when the outbox gives the mail up
  or builds it again (`notify.forget_after_mail()`) it goes then, unless
  the person is mentioned there again; sent after all, it was mailed and
  stays. The outbox rewrites the events' `data` then like the edits, so
  its retries take the locks of the projects of their notifications'
  items first, without waiting (found 2026-12-04, the risks of
  verification round 15: reading the event unlocked and writing it back
  whole, an edit at the same moment lost its change, a mention added
  say, or the outbox its forgetting; a held project: the next run,
  `mail-sending.md`). A to-do added from text and moved to another
  project changes its list's `added_todos` event under that other
  project's lock: forgetting its mentions locks the events' rows, as
  does a merge carrying the adding (`_carry_additions()`; the risks of
  verification round 24, shown: a mention edited out during the merge
  came back), and so does forgetting an adding emptied by its to-dos
  leaving (`forget_emptied()`; found 2026-12-11, verification round 25:
  a to-do moved to another project trashed during the merge of its old
  list read the event as before the merge, counted against the trashed
  source and deleted a notification the carry had skipped as told).
  The events' rows are locked after the projects' and items' locks, in
  the order of their IDs, all those of one change at once: to-dos
  trashed or moved lock their addings' events together before forgetting
  their mentions and what emptied (`forget_left()`; found 2026-12-11,
  verification round 26: locked per to-do, two to-dos of two addings
  moved together deadlocked against a merge of their old list). Mailed
  before the mention, the mail was about the event, not the mention: the
  notification waiting since, which only the mention brought, goes, and
  the event no longer "mentions" them (found 2026-12-02, verification
  round 12: it kept "mentioning" them). **The subscription the mention made stays** (decided
  2026-12-02: undoing it would need new stored data, since an explicit
  subscription also deletes an earlier unsubscription), so the person
  hears about later changes as a subscriber.
- **A mail whose comment changed before it went out** (decided
  2026-12-03 by the user, verification round 14, replacing 2026-12-02's
  giving up when all its comments changed: a typo fixed dropped the
  mention's mail): a mail built but not sent yet (the outbox retrying
  it) with a comment deleted, or edited after it was built, is built
  again: the deleted comments' notifications go, the rest wait to be
  mailed again with the text as it is then; a digest likewise, with its
  to-dos; nothing left, no mail (`mail-sending.md`, "Retries to people
  who can't get them any more"). The same for an answer or message it
  quotes edited since, and for what the person can't see any more, which
  the mail built again leaves out (decided 2026-12-04 by the user,
  verification round 16). Every digest's retry is built again, with its
  to-dos as they are then (decided 2026-12-04 by the user, verification
  round 17).
- **The API and mail replies** may write `@ada@example.org`, the syntax,
  or `@Ada` when exactly one person who can see the item matches. What
  clients write resolves and notifies the project's members only, and
  `@address` only to people whose address they may see
  (`shows_email()`), otherwise it stays text (decided 2026-11-29 by the
  user, verification round 7: any member's address resolved, which let
  clients test addresses). Not in code spans and blocks, URLs (also
  those the pages link, `www.…`), links' texts and destinations and
  images' descriptions: they stay as written (`mentions.resolve()`;
  decided 2026-12-09 by the user, verification round 22:
  `https://medium.com/@bob/post` became a mention, the URL broken and
  Bob told, and one in a link's text nested a link in it). Nor after a
  backslash (`Thanks \@Bob`, an odd number of them) or a `!`
  (`Done!@Bob`): as written (found 2026-12-09, verification round 23:
  the syntax after a backslash is text, shown raw, after `!` an image).
  Titles are plain text there: no code, links or URLs, and `!` doesn't
  matter (an image needs Markdown); a backslash does, as it escapes the
  syntax in titles too.

## Levels

Per person (`User.notification_level`), overridable per **project** and
per **list** only (`LevelOverride(user, project null, item null,
level)`, the list's wins; decided 2026-11-21: other items have no level,
"Notifications…" is in lists' "More" menu only, the API answers 400 for
other items). **Folders have no level of their own, they follow the
project's** (confirmed 2026-11-21).

- **Only what concerns me** (the default, decided 2026-11-22): a new
  message, doc or file tells them only when they follow its folder or
  the poster adds them; being mentioned or assigned and their own things
  (creating, commenting) subscribe them. New to-dos in a list they
  follow reach them only when they're mentioned or assigned; so do
  to-dos added from text (decided 2026-11-28: their `added_todos` event
  told every list subscriber).
- **Everything:** a new message, doc or file they see tells and
  subscribes them (`told_by_default()`); subscribed to a list, they
  watch it (below).

### Watching a list

Decided 2026-11-26 with the user, for using a board for Kanban:
subscribed to a list with "everything" as their level for it
(`notify.watchers()`), a person watches it:

- **Every new to-do subscribes them** (`create_todo()`, automatic:
  `explicit=False`; the next one of a repeating to-do too, decided
  2026-11-28), those who see it only; so they hear its comments,
  completing and moves too. Not while importing (the importer brings the
  source's subscriptions). Choosing "everything" for a list subscribes
  to it (`set_level_override()`), one setting instead of two; choosing
  another level unsubscribes nobody (notifications are additive), and
  unsubscribing from the list ends the watching. The list's
  "Notifications…" says so.
- **To-dos moved in or added from text subscribe them too** (decided
  2026-11-28, the user: "People who want to know everything about the
  list should be subscribed and they should also receive a note about
  new to-dos on the list"): moved from another list or project
  (`move_todos()`, `move_todos_to()`) and added from text
  (`add_from_text()`), the same way (`ops.subscribe_watchers()`), those
  who see them only. Added from text, they're told by the list's one
  `added_todos` event ("Bob added 12 to-dos.", `todos-from-text.md`),
  only they and the people the to-dos mention, once each (decided
  2026-11-28, like new to-dos one by one: the list's subscribers on
  "only what concerns me" aren't told; the mentioned since 2026-12-07,
  decided by the user: no longer silent; the text assigns nobody). A
  to-do of the adding trashed before the mail drops its mentions as
  removing them does (decided 2026-12-08 by the user, verification round
  20, `notify.forget_left()`). A move by itself tells nobody new
  (decided 2026-12-08 by the user, verification round 21): watchers
  follow the list (the old list's are told what's still in it, the
  target list's nothing of the adding; a list merged into another
  while the adding's mail still waits (for anyone) carries the adding
  to the target's watchers,
  `merging-lists.md`), mentions follow the to-do, as a
  form's to-do's do: moved away, it still tells those it mentions who
  see it in its new place, counted for them; those who don't are
  forgotten as if the mention had been removed (replacing round 20's
  "moved away drops its mentions"). Its list leaving their sight
  later is judged when delivered: no longer mentioned, not told
  unless watching (found 2026-12-09, verification round 22,
  `todos-from-text.md`).
- **To-dos moved in tell them** (decided 2026-11-28 with the user):
  the to-dos' `moved` events into the list (`notify.moved_in()`, from
  another list or project) tell the list's watchers who see them, unless
  they unsubscribed from the to-do, never the mover; nobody else (the
  to-do's other subscribers neither: moves stay silent otherwise). One
  to-do: "Ada moved it to Launch."; the to-dos of one "Move…" (one
  `batch`, also across projects with `move_todos_to()`) are one lantern
  entry and one mail, merged like "Assign…" (`lantern.batch_key()` per
  mover and list, `chain()`): "Ada moved 5 to-dos to Launch.", the list
  as the title, each to-do linked (`lantern.moved_line()`; the subject
  "[Website] Ada moved 5 to-dos to Launch"). Dragging several between
  the columns of one list is no such batch and tells nobody new.
  Merging a list into another tells nobody: its to-dos' `moved` events
  are marked `merged` (`merging-lists.md`, decided on the way
  2026-11-29, like project merges).
- **Moving a to-do into another group of its list** (dragging between
  the board's columns, "Move to…" within the list, the same
  `move_todos()`) tells the to-do's subscribers and the list's watchers,
  also about to-dos from before they watched it ("Ada moved it to
  Review."). Moving within its group, into another list or another
  project stays silent. Moves into any of the groups tell; watching
  single groups was left for later (the user, 2026-11-26).
- Moves merge like edits (`record()`); a person's moves back to where
  the to-do was aren't mailed or shown in the lantern
  (`timeline.moved_back()` in `mails._cancelled()`, like completing and
  reopening). **A move into a list and back within the window tells
  nobody** (decided 2026-11-28 by the user, verification round 2): the
  target list's watchers hear the move in, the other list's the move
  back, so each holds one half; `mails._move_partners()` counts the
  to-do's moves within `timeline.MERGE_WINDOW` (10 minutes) of the
  reader's own, told or not, in the lantern and in mails. **Whoever made
  the moves** (decided 2026-11-28 by the user, verification round 3:
  Ada's move in and Bob's move back told both lists' watchers): a
  move into another list and back, each within the window of the one
  before, cancels out also across people (`moved_back(anybody=True)`);
  other moves (columns, onwards) still count per person. The
  subscriptions the move gave stay (decided).
- The unsubscribe link of a new to-do's mail unsubscribes from the
  to-do, since they're subscribed to it (`unsubscribe_url()`), like a
  post in a followed folder; the list stays subscribed (confirmed by
  the user 2026-11-26).
- **Unsubscribing from a to-do also stops its moves** (decided
  2026-11-28): a watcher who unsubscribed from a to-do
  (`Unsubscription`) isn't told when it moves between the list's
  groups (`notify.candidates()`). The link of a mail about a to-do
  always unsubscribes from the to-do, also when the person heard of
  its move only as the list's watcher; the list stays.

**Why "only what concerns me" is the default** (decided 2026-11-22, it
was "everything"): being told about a new post subscribes, so on
"everything" a message meant as a hallway chat in a bigger project
subscribed every member to every comment. Basecamp users expect to hear
the follow-ups of what they were told about, so being told keeps
subscribing; what changes is who is told by default. People who want
everything opt in, for themselves or per project. `User.notification_level`
and adding and inviting (`add_member()`, `invite()`, `invite_people()`,
the forms, the API's `notify`, the importer through `add_member()`) all
default to it; the API keeps the values `default` (everything) and
`tagged`. Tests' made-up people (`test_utils.person()`) are on
"everything", which most tests of telling rely on.

Never a notification about one's own actions.

**No level "Nothing"** (decided 2026-11-22): such a level wasn't really
nothing (mentions, "Tell them now" shares and reactions aside, it was
"only what concerns me") and read as "No mails", which was misleading.
The real ways to stay quiet are the mail delivery (no mails; the lantern
still has everything) and unsubscribing from items or folders; a
mention is someone deliberately asking for you.

**Notified by default or only when tagged** (decided 2026-11-20): how
someone is in a project is the project's level, not a new setting.
Whoever adds or invites someone chooses "Only when tagged" ("only what
concerns me", the default since 2026-11-22) or "Everything new"
("everything", called "Notified by default" and "Notified of everything
new" before; shortened 2026-11-23 for phones, with the help under the
choice explaining "Everything new" instead of the default; since
2026-12-13, decided by the user, the choice uses the levels' own names,
"Only what concerns me" and "Everything": one name per thing), stored as the person's `LevelOverride` for the project
(`add_member()`, `invite()`, `set_notify_choice()`,
`notify_choice()` in `biwak/projects/operations.py`); adding someone
again doesn't change it. The project's people page shows it under
each member to own staff, as a select in the row saving itself
(decided 2026-11-22, `organizations.md`); own staff change
it for others, clients and externals see and change only their own
(externals too, decided 2026-11-21 after a review:
`can_change_notify_choice()`). API: `notify` (`default` or `tagged`;
`null` for clients and externals about others) on the members list, adding
and inviting; `biwak members --project ID`, `biwak members
add|invite … [--notify-about-everything]` (decided 2026-11-22: no
switch for the default; `--everything` read like "add to everything").

Pages: the level and delivery on `/accounts/notifications/`; a project's
override in its "More" menu, a list's in the list's. The settings page
lists the overrides, lists only while the person sees them, projects
only while they have access (an override of a project one left stays,
unseen, and counts again on coming back).

## Who gets told

`notify(event)` in `biwak/activity/notify.py`, after the commit
(`transaction.on_commit`):

1. Candidates: the item's subscribers; for `created` also its
   container's, for a move into another group the list's watchers;
   plus people newly mentioned or assigned by the event. For a move into
   another list only that list's watchers (decided 2026-11-28). A
   `shared` event has only the people it names.
2. Without the actor, inactive people and people who can't see the item
   **now** (`visible_to()`; `who_can_see(item)` for everybody at once).
3. Told (`wanting()`): every subscriber of the item, whatever their
   level, and the people the event assigns; the newly mentioned,
   `shared` and reactions on every level (decided 2026-11-22; reactions
   in the lantern only, never mailed or pushed, decided 2026-12-03,
   `reactions.md`); the
   container's
   subscribers about a new item on "everything" (`effective_levels()`,
   the same number of queries for any number of people); of the list's
   subscribers, those on "everything" about to-dos added from text
   (`added_todos`, decided 2026-11-28), and those the to-dos mention
   (decided 2026-12-07). Check-in
   answers: `checkins.md`.
4. One `Notification(user, event, created_at, sent_at, read_at)` per
   person, at most one unsent per person and event (a database
   constraint: two `notify()` at once can't tell anybody twice).

Project events and pinning notify nobody, but for one mail: **added to
a project** (found 2026-11-29, verification round 9: `activation.md`
promised "the 'added to' notification", and nobody was told). Somebody
added by somebody else (invited with an account, "Add someone", the
API's and CLI's adding, staff added by assigning or a move, joining
through a merge, a new project's people) gets "[Website] Ada added you"
saying they're subscribed to nothing that exists already, with the
project's link (one round of inviting: one mail, "[Biwak] Ada added
you", naming the projects, with the round's personal message quoted
above, `activation.md`, "Personal message", decided 2026-11-29)
(`projects.operations.tell_added()` from `add_member()`). Decided building it, as the smallest consistent way:
a notification mail through the outbox (kind `notification`), in their
language, waiting for their working time or return
(`quiet.next_release()`, the row's first attempt then, however far
the return; decided 2026-12-04, verification round 17); not for those
on "No mails", an address marked undeliverable, inactive people, while
importing, or for people a mail invites (new ones, those activated by
inviting): the invitation tells them. It's not in the lantern (no item
to open: notifications are about items), and the digest doesn't hold
it (one mail, like an invitation). Held for the working time, it's
checked when it goes, like a retry (decided 2026-12-03 by the user,
verification round 14: it went to somebody who had switched to "No
mails"): not sent to somebody deactivated, on "No mails" or with an
address marked undeliverable meanwhile, nor to somebody who isn't a
member of any of its projects any more (`OutgoingMail.projects`, "Not
sent: the recipient isn't in the project any more."). One naming several
projects whose recipient left some of them meanwhile is built again
naming only those they're still in, from the same actor with the round's
personal message, in their language then (decided 2026-12-03 by the
user; `outbox.sending._narrow()`: the row keeps the actor and message,
`OutgoingMail.added`; the old row is given up quietly, "Not sent: the
recipient left some of its projects, the mail is built again.", the new
one goes at once or waits again for their working time). Held, or
retried after a failure, while their mails wait again (away meanwhile,
quiet hours), it waits like a notification mail's retry (decided
2026-12-04 by the user, verification round 15: one held for Monday
morning went to somebody away until Wednesday, its retries at night):
built again for the start of their working time or their return, the
old row given up quietly ("Not sent: the recipient's mails wait, it goes
with the mail after."). Rows made before the actor was kept go as they
are. A held one, or one waiting for its retry, is replaced by a later
one for the same person and project (decided 2026-12-05 by the user,
verification round 18: removed and added again overnight gave two
identical mails; waiting retries since 2026-12-07, the risks of
verification round 19: the same during the working time): given up quietly
("Not sent: a later mail about the project replaces it."), built again
naming the rest when it names other projects too; the later one carries
on how long it was tried (`outbox.sending.replace_added()`). Not a
member any more when it's released, it's dropped as above.

Notification records are kept
(decided 2026-11-21: small rows, pruned only if the table actually grows
large).

## Mails

- **Delivery** per person (`User.mail_delivery`): each change (the
  default), a daily digest, or none (`lantern.md`). Switching from
  none or the digest to a mail per change sends what waited as one
  digest-form mail (decided 2026-11-28, `lantern.md`). None means no mails
  at all, check-in questions and summaries included (decided
  2026-11-21, `checkins.md`); digests leave check-in mails alone.
- **Each change:** `send_mails`, every minute by cron, sends one mail
  per person and item once the newest unsent notification for it is 10
  minutes old (`MERGE_AFTER`, decided 2026-11-21: "if it were urgent, they would have gotten a phone call,
  or they would have Biwak open"; the lantern is immediate), so quick
  edits merge; **a busy thread at the latest 30 minutes after its oldest
  waiting change** (`WAIT_AT_MOST`, `Notification.waiting_since`, which
  a merged edit doesn't move forward and being read starts again;
  `mails.due()`; decided 2026-11-28 by the user, verification round 2:
  it waited without an upper bound), unless an item of it is within its
  creation's minute (`feed.WITH_CREATION`): then it waits until that has
  passed, so somebody taken off in it is forgotten first (found
  2026-12-16 in verification round 33: a chain of "Assign…" batches due
  that way mailed a to-do created seconds before). Pushes go by the same rule. **A batch of
  uploaded files is one mail** (`batch_mail()`, `mails/batch.*`,
  `files.md`), whose unsubscribe link is the settings page (there's no
  one item); one person's uploads into one folder (or the top level)
  are one group, so rounds within the 10 minutes merge too (decided
  2026-11-21), chained as the lantern does (`lantern.chain()`, decided
  2026-11-22: a round more than 10 minutes after the one before is a
  mail of its own unless it's the same batch). A batch still going up
  waits: while the newest file's event says `more` follow, up to
  `BATCH_WAIT` (an hour) after it. **The to-dos of one "Assign…" are one
  mail** the same way, per assigner across projects ("Ada assigned you
  23 to-dos", `handover.md`), and so are those of one "Move…" into a
  list, per mover and list ("Ada moved 23 to-dos to Launch", decided
  2026-11-28).
- **Digest:** at 07:00 in `TIME_ZONE`, the unsent notifications of the
  day before, grouped by project and item, a batch as one entry; nothing
  to say, no mail. The to-dos of one "Assign…", "Due date…" or "Move…"
  across projects are one entry too (decided 2026-11-28, like the lantern and
  the mail), in "For you" or, when not for the reader, under their
  project, or under "Biwak" (the mail's subject) for several; the mail
  after quiet hours or being away the same. Subject `[Biwak] What happened on 19. November 2026`
  (or "from … to …" for more than one day, the first and last day with
  notifications), from `Biwak <DEFAULT_FROM_EMAIL>`. What it holds:
  "The daily digest" below (decided 2026-11-23).
- **Content:** the full text (the comment, the to-do with its notes, the
  message), plain text and HTML (`templates/mails/`). Attachments are
  links (the download checks access). The first line says when the item
  is visible to clients (`access.md`). A mail about one item links to it
  at the top ("Open this to-do →", after that line) and again with a
  button below the item ("Open this to-do", the plain text "Open this
  to-do: URL" in both places), named by its kind (`mails.OPEN`); the
  title stays a link too (decided 2026-12-03 by the user: the link back
  was hard to spot), check-in question mails too (decided 2026-12-04
  by the user, `checkins.md`). Digests keep their linked titles. The
  links to items (a mail per change, digests, a batch's to-dos and
  files) read the item when followed signed in (`?read=<token>`,
  decided 2026-12-11 by the user, `lantern.md`, "Reading"); settings
  and unsubscribe links don't. A to-do and the assignments its creator
  made with it (the feed's minute) are the lantern's one line, "Ada
  added it and assigned you, Dan." ("… (and mentioned you)." when one
  of them mentions the reader), not a line each
  (`mails.joined_lines()`, decided 2026-12-13 by the user, verification
  round 27), in a mail per change and in digests alike, at the
  creation's place, without those taken off again within the minute
  (the lantern's rule, decided 2026-12-13 by the user, verification
  round 28). Those taken off again within the minute get no mail about
  the assignment, nor about the creation when only the assignment's
  subscription told them; mentioned by the to-do, "Ada added it (and
  mentioned you)." (`notify.forget_taken_off()`, decided 2026-12-13 by
  the user, verification round 29, `lantern.md`). Read, marked unread
  or pushed already, a notification stays and nothing is told in its
  place, taken off before a mention is edited out or after it, as for a
  removed mention (decided 2026-12-14 by the user, verification round
  32: the read one went, a new unread "Ada added it." in its place).
  The change taking them off within the minute (an edit replacing them,
  "Assign…" with "Instead of") and the assignment replacing them in it
  don't tell them either, unless they mention them: no lantern entry,
  mail or push (`notify.keep_out()`, `replaced` on those events, which
  `operations.bring_back()` clears like `unmentioned`, and only it, so
  a later edit merged into one doesn't tell them though they hold the
  subscription, decided 2026-12-16 by the user, verification round 33;
  the rest decided 2026-12-14 by the user, verification round 32: subscribed only by the
  assignment taken back, they got "Ada assigned Dan."). What only the
  assignment's subscription told them meanwhile (a comment, an edit,
  another assignment) goes too, unless seen: not what an event tells
  them by itself (a mention, an assignment), nor for those subscribed
  no later than the creation or mentioned by the to-do, whose mention
  subscribed them too (`notify._forget_told_meanwhile()`, decided
  2026-12-16 by the user, verification round 33; found the same day:
  an edit replacing them merged into an earlier one that had told
  them, and "Ada changed it." stayed). Told of the creation
  otherwise: mentioned by it, or subscribed to the to-do no later than
  its creation (its list's watchers are subscribed before its event, a
  repeating one's next to-do copies the subscribers before assigning),
  not by the assignment or a mention (`_told_of_creation()`; decided
  2026-12-14 by the user, verification round 31: a subscription older
  than the assignment counts, its `created_at` deciding, which settles
  watchers changing within the minute too). Assigned and mentioned by
  the same change, the assignment tells them in its place (`assigned`
  on the change's event); taken off within the minute and told of the
  assignment no more, the change's event tells them as without it
  (`_tell_instead()`, after the commit): the creation those it tells
  otherwise, an edit through the subscription kept (round 30's
  decision; found 2026-12-14 in verification round 31: a watcher
  assigned and mentioned, the mention edited out and taken off, was
  told nothing). Clients aren't told where an item
  moved (notifications of moves from before moving became silent): the
  name may be internal.
- **Headers:** `From: "Ada Lovelace (Biwak)" <DEFAULT_FROM_EMAIL>`;
  `Subject: [Project] Item title`, the same for every mail about an
  item; `In-Reply-To` and `References` `<item-<pk>@<host>>` for one
  thread per item; `Auto-Submitted: auto-generated`;
  `List-Unsubscribe` and `List-Unsubscribe-Post` (RFC 8058) with a
  signed `/unsubscribe/<token>/` (no login). A `GET` of it only asks
  (link checkers), the `POST` unsubscribes; only who still sees the item
  is shown its title. Through a container, it unsubscribes from the
  container, except for to-dos (always the to-do, "Watching a list"). Digests: the settings page, no one-click.
- **Completing and reopening back and forth** (decided 2026-11-21):
  every one is
  recorded and notifies as usual. Of a person's unsent notifications,
  those of one person's consecutive completing and reopening of an item
  are mailed as the net change (`timeline.cancelled()` in
  `mails._deliverable()`): the last one, or nothing (and they're deleted)
  when the to-do is back where it started. Those not mailed yet outside
  the mail count too (`mails.done_neighbours()`, decided 2026-11-22): a
  to-do completed in the evening and reopened before the 07:00 digest is
  in no digest, and the cancelled ones after midnight are deleted with
  the others; a visibility switched at 23:50 and back at 00:10 the same
  (`mails.NETTED`, every action of `timeline.NET_TOGGLES`; found
  2026-12-14, verification round 32). A completion already mailed is
  followed by a mail of the reopening, so the inbox ends up right. One
  marked sent without a mail (`skipped`, e.g. while the address
  bounced) and still unread counts as not mailed: its reopening cancels
  out in mails as in the lantern, both deleted (verification,
  2026-11-29: the reopening was mailed alone). The
  lantern does the same with the unread ones (`lantern.md`), also when
  one of them was mailed already: someone may get both mails while the
  lantern shows neither, by design (the inbox ends up right, the lantern
  shows what's left to see).
- **Switching the visibility and back** cancels out the same way
  (`timeline.NET_TOGGLES`, decided 2026-12-14 by the user, verification
  round 31). Clients are never told of the switch to internal (an
  internal event), so they'd hold only "Ada made it visible to
  clients.": their "made it visible to clients" is left out when the
  same person made it internal within the hour before
  (`feed.MERGE_WINDOW`), the missing half read as `_move_partners()`
  does for moves (`mails._untold_halves()`, counted as that
  person's run by `timeline._runs()`; decided 2026-12-14 by the user,
  verification round 32). Made visible again by someone else, or after
  the hour, they're told.
- **Trashing and restoring** cancel out the same way
  (`timeline.NET_TOGGLES`, decided 2026-12-16 by the user, verification
  round 33, as the feed nets them out). Trashing tells nobody (the item
  is in the trash), so everybody would hold only "Ada restored it from
  the trash.": it's left out when the same person trashed the item
  within the hour before (`feed.MERGE_WINDOW`), the trashing read as the
  missing half (`mails._untold_halves()`), in the lantern, mails,
  digests and pushes. Restored by someone else, or after the hour,
  they're told.
- **Checked again when sending:** inactive people and people who can't
  see the item any more get nothing, and read ones are left out
  (`lantern.md`). Inactive people's notifications are deleted, and so
  are clients' of events internal when they happened. Those of an item
  trashed or hidden from the person for now are kept, marked sent
  without a mail (decided 2026-11-28, `mails._unseen()`, `skipped`): restoring
  the item (or showing it again) brings them back unread in the lantern,
  not mailed late. The lantern, its counts and digests leave them out
  while the item is trashed or hidden (`visible_to()`); the level decided who was
  told, it doesn't hold mails back later. Nothing left to say, no mail.
- **Once:** notifications are marked sent in the transaction that puts
  their mail into the outbox (`mail-sending.md`); a mail failing to be
  built is logged and its notifications stay unsent, the other mails,
  digests and check-ins go out anyway.

## The daily digest (decided 2026-11-23)

Decided with the user 2026-11-23 (good digests rather than more
calendar work, `SPEC.md`). `biwak/activity/digest.py`, `mails.digest_mail()`,
`templates/mails/digest.*`, `_digest_todos.*`, `_digest_item.*`; plain
text and HTML, in `language_for(recipient)`.

1. **Needs you today**, at the top: the recipient's own open to-dos
   which are overdue, due today or start today (`start-dates.md`),
   each with its link, project, "Overdue", "Today" or "Starts today"
   and its dates (the rows' range, "23–27 Nov"). From their to-dos, not
   from notifications: `due.todos(user, assignee="me")`, Home's and the
   to-dos page's query (`Item.objects.visible_to()`, no archived
   projects or lists, no templates, nothing trashed), the most urgent
   first.
2. **Waiting on others:** open, overdue to-dos the recipient assigned to
   others (`due.todos(user, assigned_by="me")` without those also
   assigned to them, as Home's "Waiting on others"), with who has them
   (the other assignees, by the names the reader may know,
   `people_known_to()`) and "(away until 3 Dec)" for those away.
3. **For you:** the notifications mentioning or assigning them
   (`digest.for_you()`, push notifications' test), and the to-dos of
   one "Assign…" assigning them, first and **in full**, as before: the
   comment, the to-do with its notes (decided: assignments in full too,
   like mentions, someone deliberately asking for them; the whole item's
   notifications of the day come along, so the mention has its
   context).
4. **The rest, one line per item**, by project: the item linked and
   what happened in the mails' words, each line once ("Ada changed it.
   Ada completed it.", a creation and its assignments one line: "Ada
   added it and assigned Bob."), then "3 comments by Ada and Bob."
   (`digest.summary()`; reactions are in the lantern only since
   2026-12-03, `reactions.md`; deleted comments aren't
   counted, as everywhere since round 12, and an item with nothing but
   deleted comments says "Deleted comment", as a mail per change does:
   decided 2026-12-02 by the user, verification round 13); a batch is its line ("Ada
   uploaded 5 files to Minutes."). No unsubscribe link per line (the
   settings link at the end; the item's page has the subscribers box);
   the "For you" items keep theirs. Only the digest changes: mails per
   change stay as they were, and so does **the mail after quiet hours or
   being away of people getting a mail per change** (the digest's form,
   `short=False`: they chose the full text), which has "For you" first
   but no to-do sections.

Sections 1 and 2 are in every daily digest (delivery "daily digest"),
before the heading "What happened on …", on any day the digest goes
(weekends included), with the held digest after being away too; the
subject stays "What happened on …". Clients get them too: only to-dos
visible to them (`visible_to()`), only names of people they may know.

**No digest without notifications** (decided 2026-11-23 by the user:
"no mails when the digest would be empty; just enrich the digest with
additional useful info"): overdue to-dos alone send nothing. The
choices above (digest people only, the "each change" mail after quiet
hours or away in full without to-do sections, assignments in full, no
unsubscribe link on the one-liners, "Waiting on others" without the
to-dos also one's own, the wording) were confirmed the same day.

## The weekly to-dos (removed 2026-11-26)

A Monday mail of one's open to-dos (decided 2026-11-23) was removed
2026-11-26: it repeated the to-dos page. Old to-dos are marked obsolete
after a warning instead (`stale-todos.md`).

Events may have no actor: Biwak itself (marking stale to-dos obsolete);
everything reading events says "Biwak" (`stale-todos.md`).

## API and CLI

`GET/PUT /api/v1/me/notifications/` (level, delivery; `weekly_todos`
accepted and ignored since 2026-11-26),
`GET/PUT/DELETE /api/v1/projects/{id}/notifications/` and
`/api/v1/items/{id}/notifications/` (lists only), `GET
/api/v1/items/{id}/mentionable/?q=`. `biwak notifications` shows and
sets the level and delivery, `--project` and `--item` the overrides
(`--level default` removes one); `biwak subscriptions add ITEM`
and `biwak subscriptions remove ITEM` for oneself.

## Replying by mail (stage 2)

Commonly used, especially by clients who rarely open the app; in scope
from the start (decided 2026-11-20). `biwak/inbound/`: `ReplyToken`,
`InboundMessage`, `tokens.py`, `providers.py`, `strip.py`, `receive.py`,
the webhook `/inbound/resend/`, `./manage.py receive_mail`.

- **Address:** a receiving subdomain of its own (`REPLY_DOMAIN`) with
  its MX at Resend; the organization's normal mail is untouched. Every
  notification mail about something commentable (not lists, digests or
  check-in summaries) and every check-in question mail gets `Reply-To:
  r-<token>@` it and says "Reply to this mail to comment." (to answer,
  for check-ins; `can_reply`).
- **Token:** `ReplyToken(token, item, user, created_at, expires_at,
  revoked_at, error_sent_at)`, 20 lowercase letters and digits (some
  servers lowercase local parts), one per mail, valid 6 months (decided
  2026-11-20). Revoked by admins in the Django admin; not revoked
  automatically when someone is deactivated or removed from a project
  (decided 2026-11-21: access is checked on every reply anyway). A reply to a
  question mail answers that occurrence.
- **Provider:** Resend (decided 2026-11-20) behind an interface
  (`providers.py`, `InboundMail`). Its webhook (`email.received`)
  carries metadata only, signed by Svix (verified by us, no Svix
  package, within 5 minutes). `GET /emails/receiving/{id}` gives
  `authentication: {spf, dkim, dmarc}` and the raw message, which we
  parse ourselves (one parser for the webhook and `receive_mail`). An
  answer of its API that isn't a JSON object fails like a network error,
  so Resend tries again.
- **Sender check** (decided 2026-11-20): posted as the token's person
  only if `From` is theirs and DMARC or DKIM passed (Resend's `gray`
  DKIM means unsigned or not aligned, so `pass` is aligned); SPF alone
  never (Resend doesn't report its alignment), so a domain without DMARC
  and DKIM can't reply. If Resend's `from` differs from the `From` we
  parse, its results count as `unknown`. The token alone isn't enough:
  forwarded mails carry it. `receive_mail FILE.eml` takes `--spf`,
  `--dkim`, `--dmarc` (default `unknown`), never from the file.
- **Order of checks:** each provider ID once (`InboundMessage`, keeping
  sender and status, not the mail); auto-replies and bounces dropped
  (`Auto-Submitted` other than `no`, `Precedence: bulk/junk/list`, an
  empty envelope sender, `X-Autoreply`, `X-Autorespond`,
  `multipart/report`), never answered; unknown tokens dropped; more than
  20 mails per token and hour dropped; then sender, authentication,
  token valid, access, shown since, and nothing left to post (below).
  Only these six get a short answer, at most once
  per token (`error_sent_at`): to `From` only when the receiving server
  confirmed it, else to the token's person; nothing about the item,
  `Auto-Submitted: auto-replied`, no `Reply-To`.
- **Access** means now: active, the item in `visible_to()` (not
  trashed), commentable; for check-ins `can_answer()`. A reply to a
  visible item is visible. **Moved meanwhile** to another project, the
  reply follows the item there (`_post_stored()` locks its project by
  the item's id, `locks.lock_projects_of()`) and is posted where the
  person sees it, "no access" where they don't (`add_comment()` and
  `answer()` decide under the lock); the new project held by somebody
  else, `Busy`: the webhook fails and Resend delivers it again (decided
  2026-11-29 by the user, after verification round 10: refused "no
  access" before, `MovedAway`). **Sent internal, visible now:** refused
  (decided 2026-11-28 by the user, verification round 2: the mail and
  the reply quoting it showed what was internal then).
  `ReplyToken.internal` stores whether the item was internal when the
  mail was sent, or the mail showed events from while it was (decided
  2026-11-28, verification: a mail sent just after showing the item
  quoted the internal comment; staff-only actions, internal on visible
  items too, don't count: `was_internal()`) (tokens from before the migration
  `inbound/0003_reply_token_internal` are False, behaving as they did);
  once clients see the item, a reply is `InboundStatus.SHOWN`, answered
  like the others: "Clients see this now: reply in the app.", decided
  again under the project's lock (verification round 11, 2026-11-29: a
  switch to clients between the first check and the lock let it
  through; the attachments stored are deleted again). Only
  replies to comments' mails: an answer to a check-in question's mail
  (the token's `occurrence`) goes through (decided 2026-11-28 by the
  user, verification round 3). Replying to a question already answered
  changes the answer; when the answer is in the trash and restoring it
  shows clients what they didn't see, the reply is
  `InboundStatus.RESTORING_SHOWS` (decided 2026-11-28, `checkins.md`):
  "Your answer is in the trash and would show clients what they didn't
  see: answer in the app."
- **Posting** goes through `add_comment()` (or the answer), mentions
  resolved as above.
- **Stripping** (`strip.py`): cut at the first quote header ("On …
  wrote:", "Am … schrieb …:", wrapped over up to three lines but not
  past a blank line or another line starting with "On"/"Am", so the
  person's own "On Friday …" stays), Outlook's header block (English and
  German), "-----Original Message-----", forwarding markers and `-- `;
  phones' last lines; then `email-reply-parser`. HTML-only mails are
  turned into text, cut where clients' quotes start. Signatures without
  a delimiter stay. Nothing written (only quotes, no attachments, or
  written below the quote, cut at its header): nothing posted, and the
  short answer of the checks above, "Nothing was found to post above the
  quoted mail." (decided 2026-11-28 by the user, verification round 2;
  `InboundStatus.EMPTY` was silent).
- **Attachments** become the comment's (`files.md`): every part with a
  file name, except inline parts under 20 KB (signature logos, decided
  2026-11-21). Larger than 25 MB left out, with a line in the comment
  saying which (decided 2026-11-21; no mail back), the name escaped
  like the files' (`files.models.markdown_name()`; found 2026-12-05,
  verification round 18's risks: a backtick started a code span). They
  go below the
  text, a fence it leaves open closed first (`references.closed()`), and
  are linked by their rows (`attachments.attach()`), also where the text
  makes them code (decided 2026-12-04 by the user, verification round
  17: in code they were never linked and deleted the next day).
- **Retention:** `InboundMessage` rows and reply tokens expired or
  revoked more than 90 days ago are deleted by `fairy_tasks`
  (`tokens.prune()`, `RETENTION_DAYS`, decided 2026-11-20).

**Forwarding** to `inbox@REPLY_DOMAIN` uses the same webhook, the same
sender check and the same parser (`forwarding.md`): mails without a
reply token sent to the inbox go to `biwak/forwarding/`.

**Setting it up:** a receiving subdomain added to Resend with receiving
enabled and its MX record; a webhook to `https://<host>/inbound/resend/`
for `email.received`; an API key that can read received mails (full
access). `REPLY_DOMAIN`, `RESEND_API_KEY`, `RESEND_WEBHOOK_SECRET`
(`whsec_...`): without all three replying is off (no `Reply-To`, the
webhook answers 404).
