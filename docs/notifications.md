# Notifications

Biwak tells you what happens to the things you follow, in the lantern
and by mail. You choose how much, and you can act on a mail without
opening Biwak.

## What you hear about

**Subscribed means you hear about everything on the item:** comments,
changes, completion. To stop, unsubscribe from it (for a to-do you're
assigned to: "Unassign me"); every mail about one item has a link for
it.

You're subscribed to an item when you:

- create it, are assigned to it or comment on it (a folder you follow
  with "Subscribe");
- are mentioned in it (type `@` and a name in any text), whatever your
  level;
- are in the project when somebody posts a message, doc or file, if
  your level is "Everything", you follow its folder, or they add you;
- press "Subscribe" on it, or somebody adds you ("Subscribers..." in its
  "More" menu).

Subscribing to a list or a folder also tells you about what's created in
it later. When somebody adds you to a project, a mail says so; you hear
about what's new from then on.

You're never told about what you did yourself, and only about what you
can see.

## Levels

In **Settings**, under Notifications, "Notify me about" is one of:

- **Only what concerns me** (the default): mentions, assignments and
  your own posts; new messages, docs and files only in folders you
  follow;
- **Everything:** every new message, doc and file you can see, and
  everything new in the lists you follow.

Mentions, reactions to what you wrote and people telling you about
something reach you on both levels; reactions only in the lantern. To
hear less, unsubscribe from items or folders, or choose "No mails"
below.

A project can have its own level ("More", then "Notifications…" on the
project's page), and so can a list ("Notifications…" in its "More"
menu): the closest one wins.

**Watching a list:** choose "Everything" in a list's "Notifications..."
and you hear about every new to-do in it, its comments and completion,
and when a to-do moves to another group (a column of the board): a
board works for Kanban. Unsubscribing from the list stops it.

On a project's people page staff choose, in each person's row, whether
they hear "Only what concerns me" or "Everything"; clients and externals
change only their own. Whoever adds you picks the first setting.

## The lantern

The lamp icon in the bar shows a dot while something is unread. Opening
it lists the unread entries grouped by item, newest first, then the
latest read ones. The page "All notifications" has the whole list, with
"Unread" and "Mentions only".

- **Opening an entry reads it** and takes you to the item, at the
  comment where it applies.
- **Mark all as read**, or mark one item as read or unread. What you
  mark as unread isn't mailed any more.
- **Acting on an item reads it:** completing or changing a to-do,
  ticking its checklist, commenting, reacting, or answering a check-in.
  Only looking doesn't.
- **Following a link in a mail or a push notification reads it.**
- **A new to-do and the people its creator assigned right away** are
  one line where the to-do was added: "Ada added it and assigned you,
  Dan.", in mails, digests and push notifications too. Someone taken
  off again right away isn't named and isn't told about the assignment:
  no lantern entry, mail or push notification about it, only "Ada added
  it (and mentioned you)." when the to-do mentions them. Nor are they
  told about the change replacing them ("Ada assigned Dan."), nor about
  what happened meanwhile that they only heard of as assignees (a
  comment, an edit). What they read already stays.
- **Each change is told, also when it's undone:** a to-do completed and
  reopened shows both in the lantern, the mail and the push
  notification; the feed shows only what's left. Restoring something from the trash tells nobody,
  like moving it to the trash.
- Bookmarked items with notifications stay in a "Bookmarked" section,
  and rows on Home with unread notifications are marked.
- Settings has an option for a dot on the browser tab's icon.

## Mails

Under Settings, "Mails":

- **A mail for each change** (the default): one mail per item, about
  ten minutes after its last change, so quick edits and several
  comments arrive together;
- **A daily digest** at 07:00, with what happened the day before (see
  below);
- **No mails:** the lantern only, also no check-in questions and
  summaries.

What you've read in the lantern before the mail goes out isn't mailed.
Mails carry the full text; the first line says when clients can see the
item.

**The daily digest** starts with your to-dos:

- **Needs you today:** your open to-dos which are overdue, due today
  or start today.
- **Waiting on others:** the overdue to-dos you assigned to others.

Then what happened: what mentions you or assigns you a to-do first, in
full; the rest one line per item, by project, linked to the item.

**Old to-dos:** staff get a mail about the to-dos they follow which will
be marked as obsolete in two weeks (not on "No mails"); see
[To-dos](todos.md).

## Push notifications

Biwak can notify you on your phone or computer while it isn't open, when
you're **mentioned** or **assigned**, not about anything else. Under
Settings, "Notifications", "Notify me on this device" asks your browser
for permission and adds the device to the list below it; "Remove" stops
it. Each device is chosen on its own, independent of mails.

- They come like mails, about ten minutes after the change, and not when
  you've read it in the lantern. Not in your quiet hours (they come when
  your working time starts) and not while you're away. One that can't be
  delivered for 12 hours is dropped.
- A mention added by editing a text you were already pushed about isn't
  pushed again. Turning them on doesn't bring what happened before.
- A tap opens the item.
- "Rename…" gives a device a name ("Work laptop"); "Send a test" sends a
  notification to it at once.
- Signing out on a device turns its notifications off; turn them on
  again after signing in.
- To stop them on a device where you aren't signed in: "Turn off on this
  device" on a notification (not on iPhones or in Safari), "Remove" in
  the list on another device, or blocking notifications for Biwak in the
  browser's settings.
- On an iPhone or iPad, add Biwak to the home screen first (Safari's
  Share menu, "Add to Home Screen"), then turn it on in the app.

## Quiet hours and away

Mails wait while you aren't working; the lantern shows everything as it
happens.

- **Quiet hours** (Settings, "Notifications", off by default): your
  working days and hours, Monday to Friday 08:00–18:00 to start with,
  in the time zone Settings names. Outside them, mails wait and go out
  as one mail when your working time starts. The daily digest comes at
  the start of your working day instead of 07:00.
- **Away until a day** (Settings, "Out of office"), with an optional
  note of one line ("back on the 4th, ask Bob meanwhile"): nothing is
  mailed meanwhile. The day after, one mail says what happened; "I'm
  back" ends it earlier. Admins set somebody away on their page ("Set
  away…") when they forgot.
- An item changed in the last ten minutes before then follows as a
  whole, as usual about ten minutes after its last change.
- Mentions wait too. Sign-in codes, security mails and invitations go
  out at once; somebody away isn't asked check-in questions.

`biwak notifications --quiet-hours on --working-days mon-fri --from
08:00 --until 18:00` and `biwak away --until 2026-12-03 --note "…"`
(`--back` ends it) do the same from the command line.

**When mail bounces.** If mail to someone's address is rejected for good
or marked as spam, Biwak stops sending them mails; what happens stays in
their lantern. Their activity and settings pages say so. It starts again
once a mail to the address arrives (a sign-in code, say) or an admin
changes the address or clears it in the admin (People, "Mail to the
selected people works again").

## Replying by mail

When a mail ends with "Reply to this mail to comment." or "Reply to
this mail to answer.", your reply is posted as your comment, or as your
answer to a check-in. Reply from the address the mail was sent to, and
write above the quoted mail. If a reply can't be posted you get a short
mail saying why. A mail's reply address works for six months. Replying
works only where the installation has it switched on.

## Forwarding mails

Staff can forward a mail to Biwak and file it later. The address is on
the "Forwarded" page (in your menu at the top right, and in the command
palette), with "Copy"; it's the same for everybody. Forward from the
address you sign in with; other mails are refused with a short mail
saying why.

"Forwarded" lists your own forwarded mails, the newest first, with the
original mail's subject, sender and date, and a count in the menu while
some wait. Open "Text" to read it. Then:

- **File as message…**: pick a project and a category. The message is
  yours and internal (show it to clients later like any message), with
  a line saying whom it came from, the text and the files.
- **File as to-do…**: pick a list, or a group in it. The mail's text
  becomes the notes, the files are attached. Lists clients see are
  marked "(clients can see this)".
- **Delete**: gone for good.

Mails you don't file are deleted after 30 days. Attachments larger than
25 MB are left out. Forwarding works only where replying by mail is
switched on.
