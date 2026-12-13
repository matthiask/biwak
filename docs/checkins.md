# Check-ins

A check-in asks chosen people the same question on a schedule ("What
are you working on this week?") and collects the answers in one place.
It's mostly used for the team itself.

## Setting one up

Staff open **Check-ins** on the project's page and choose "New
check-in":

- **Question**: the text people see.
- **Asked**: how often (daily, weekly, monthly, yearly, with an
  interval and weekdays), **First asked on** (at most a year ago, at most 20 years ahead) and
  **Time of day**, in the installation's time zone. 09:00 stays 09:00 on the wall clock
  through the changes to and from daylight saving time.
- **Visible to clients**: only then can clients be asked and see the
  answers ([Clients](clients.md)).
- **People asked**: who gets the question. Type a name, or a team's to
  add its members at once; clients are offered only while "Visible to
  clients" is ticked. Deactivated people and people who can't see the
  question any more (they left the project, or clients once it's
  internal) stay in the list until you take them out, but aren't asked
  and can't be added. The question's page marks them "(inactive)" or
  "(not asked: can't see the check-in)"; back, they're asked again.
  The activity says who was added and who was taken out; only they are
  notified, not the question's subscribers.

"Pause" stops the asking and "Resume" starts it again; dates missed
while paused aren't asked afterwards. Pausing and resuming notify
nobody; the activity shows them. Questions that were paused (for
example after an import) can be resumed together on the project's
check-ins page with "Resume all paused".

Staff move a check-in to another project with "Move to another project…" in its "More"
menu, with its rounds and answers. Staff asked who aren't in the other
project are added to it, like assigned staff when a list moves; clients
and subscribers who won't see it there aren't asked there and are
unsubscribed (the dialog names them first). People asked who can't see
it anymore (they left the project) aren't added anywhere.

## Answering

When the question is due, everybody asked gets a mail with a link to
the answer form, and links to the question at the top and below ("Open
this check-in question"). Anybody who can see the question may answer too, asked
or not ("Answer" on the question's page). Open the link, write your answer (Markdown, with
mentions and attachments) and "Save the answer". When the mail says
"Reply to this mail to answer.", replying to it answers too. Answering again changes your answer: once you
answered, the page's button says "Edit answer". A paused question offers
no "Answer" at the top, and neither does a resumed one until it's asked
again: what was asked before the pause isn't waiting for an answer any
more, once the pause skipped a date it would have been asked on. The
same after restoring a question from the trash or unarchiving its
project. You can still answer it late, through the mail's link. Staff bring their answer back
from the trash by answering again; when that shows clients what they
didn't see (comments made while the question was internal), the form
says so first and a reply by mail isn't posted. Clients whose answer is
in the trash answer anew; staff can still restore the old one from the
trash. Both show then, each with its own "Edit"; answering again changes
the newer one. A form left open while your answer went to the trash
saves your text the same way. A form opened before you answered
elsewhere (by mail, say) doesn't save over that answer: it says so and
keeps your text. A check-in waiting for
you shows on Home and on the project's page.

There are no reminders: the mail is the only time you are asked. Who
hasn't answered yet is listed on the question's page. Rounds brought
from Basecamp list nobody, and "Answer" (on the page, in the CLI)
answers the latest round asked in Biwak (at the top of the page); to
answer an older or imported round, use its own "Answer" next to its
date. Somebody away
(out of office, see [Notifications](notifications.md)) isn't asked that
time and isn't missing.

## Reading the answers

The question's page shows the latest round's answers, newest first,
with who hasn't answered yet, and older rounds below ("Show older").
Every answer has comments and reactions. A person's name leads to everything they
answered over time.

## Mails about answers

The question's **subscribers** hear about the answers; at first they
are the people asked and whoever created the question. Like on any item,
"Subscribe" and "Unsubscribe" on the question's page change it, and
"Manage…" adds others; while they are exactly the people asked, the
page says "The same as the people asked." instead of listing them
again. Your notification level doesn't matter here:
subscribed means you hear about the answers. Answering subscribes you to
your own answer (comments on it reach you), not to everybody's. People
asked who can't see the question for a while are subscribed again when
they can (back in the project, the project open to all staff again, the
question visible to clients again); added to "People asked" later, they
aren't subscribed.

Each subscriber chooses on the question's page how they hear about
answers ("Mails about answers"):

- **one summary the morning after** (the default): one mail at 07:00
  with all the answers of that round (while you're away or in quiet
  hours it waits, and what waited comes as one mail per question; it
  doesn't come if you chose another way or unsubscribed meanwhile;
  choosing a mail for each answer, the answers it would have had come
  as their mails, also those of a summary that couldn't be sent yet);
- **a mail for each answer** (one not sent yet doesn't come if you chose
  another way meanwhile, unless it mentions you or the answer came after
  the round's summary);
- **no mails**.

While a question is in the trash, or all of a round's answers are, its
summary waits; restored, it goes out.

"Unsubscribe from this" in the question's mail or the summary stops the
summaries, or the mails about each answer if you chose those. If you're asked, you're still asked and get the question's
mail; a staff member can take you off "People asked".

With "No mails" in your settings you get no check-in mails at all,
neither the questions nor the answers; the check-ins waiting for you
show on Home.
