# Coming from Basecamp

Biwak learned from Basecamp: projects with to-do lists, a message
board, docs and files, check-ins, clients who see only what's shown
to them, and mails you can answer. Most of what you know works the
same. This page lists where Biwak is different and why, so that
nothing surprises you.

## The same as in Basecamp

Notifications in the app (the lantern) that aren't mailed once read,
quiet hours and out of office, reactions, the badge and the tab on what
clients see, no internal comments on what clients see, docs written
together live, adding to-dos from a dropped file, start dates, teams
and public links all work much as you know them.

## Fewer places to look

- **One kind of list.** There's no card table next to the to-do
  lists: any list can be shown as a board, its groups as columns
  ([to-dos](todos.md)). A to-do stays the same thing in both views.
- **No chat, no pings, no schedule.** Conversations stay on the to-do
  or message they're about, where you'll find them again. Due dates
  are on to-dos; the to-dos page lists them by date, and your own can
  go into your calendar app.
- **No comments on lists and folders.** A comment on a list becomes a
  to-do of its own that nobody can tick off. Comment on the to-dos, or
  post a message.
- **Only projects and lists are archived.** To-dos are completed,
  everything else is trashed when it's no longer needed.

## Hearing about less

- **New members aren't flooded.** Joining a project subscribes you to
  nothing that's already there; you hear about what happens from now
  on.
- **"Only what concerns me" is the default level**: you're told when
  you're mentioned or assigned, and about your own things.
  "Everything" is a choice, per person or per project
  ([notifications](notifications.md)).
- **One notification per change.** Assigned and mentioned in the same
  change is one notification ("assigned you (and mentioned you)"), not
  two.

## Clients

- **The switch is only on what's at the top**: lists, folders,
  check-ins, and messages, docs and files outside folders. What's inside
  follows its list or folder and has no switch of its own. That matters
  most for files: a folder shown to clients shows everything in it,
  subfolders included, and a file moved into an internal folder is
  hidden ([clients](clients.md)).
- **Showing asks first** and says what changes ("Makes 12 to-dos and
  34 comments visible to 3 clients"). Hiding is one click.

## Writing

- **Checklists in any text.** Notes, comments, messages and docs can
  have checklists (`- [ ]`), ticked right on the page and counted on
  the to-do's row.
- **The API and CLI return texts as Markdown.**
- **Adding to-dos from text** puts everything into the list you drop it
  on: headings become groups, not new lists.
- **Links to Basecamp** in texts lead to the imported to-do, list
  (a group's or column's link to the group on its list), message, file,
  check-in answer, comment or reply to an email forward once it's in Biwak and you can see it, also links
  pasted later; otherwise they lead to Basecamp.

## Getting around

- **The command palette** (<kbd>Ctrl</kbd>+<kbd>K</kbd> or <kbd>/</kbd>)
  jumps to projects, people and items and runs the page's actions;
  single keys work inside pages and can be turned off
  ([keyboard](keyboard.md)).
- **Public links expire** after 1 to 30 days, and the dialog first
  offers the item's own link: people with an account never need a
  public one.
- **When somebody leaves**, their assignments stay, so their open to-dos
  can still be found and handed over, several at once.

## Signing in and the rest

- **No passwords.** You sign in with a code by mail, a passkey, or
  Google or Microsoft, as your organization allows
  ([signing in](sign-in.md)).
- **Biwak runs on your organization's own server**, in English and
  German, chosen per person.
- **Basecamp projects can be imported** by an admin, with their
  people, comments and files. People get the organization of their
  Basecamp company (a company with clients becomes a client
  organization, its collaborators get none); without one, the
  organization of their address's domain. Imported again, a project takes over what changed in
  Basecamp since, also what was moved (a group to another list with its
  to-dos; two folders you nested the other way round than Basecamp go
  the way Basecamp has them); a to-do, card, doc, file or folder you moved yourself stays
  where you put it, unless Basecamp moved it too, or it's internal in
  Basecamp and would be shown to clients; a to-do you handed over from
  somebody deactivated here stays with who took over; what you changed in Biwak on something unchanged
  in Basecamp stays, and so do a project's name, description and access
  where Basecamp didn't change that one, and whether clients see a
  list, folder or check-in, unless Basecamp switched that one (a
  message, doc or file changed in Basecamp gets Basecamp's switch, but not
  a doc or file you moved out of its folder to the top or into a folder; the
  import's report names those you made internal which clients see again). What was put in Basecamp's trash goes into the
  trash here (of a group or a card table's column, its to-dos, not those
  you moved into it: groups have no trash, the import's report names
  them; a comment stays and is listed in the report); what Basecamp moved out of a list or folder in Biwak's
  trash comes back out of the trash, unless you trashed it on its own;
  what was deleted here isn't imported again. What was internal in a
  list or folder shown to clients goes into an internal one next to it,
  "… (internal)", also when Basecamp shows the list or folder to clients
  later (not what you moved out of it), or when Basecamp moves it into
  an internal list or folder (or to the top level, internal) while you
  moved its list or folder to another project (there); it goes into the trash and comes back with its list or folder.
  A list you merged into another one stays merged, also one merged
  while an import runs: later imports (and the rest of that one) put
  its to-dos, new ones too, into the list it was merged into, which
  keeps its own title and visibility. Merged into its "… (internal)"
  list, everything goes there and stays when Basecamp trashes the list;
  that one merged into it, its internal to-dos go into the list that
  stays. Its "… (internal)" list, not merged, still goes into the trash
  and comes back with the list in Basecamp, unless it's in another
  project than the list it was merged into. Restored from the trash, with the other list merged back
  into it, the list follows Basecamp's changes again. The "… (internal)"
  list merged into another list shown to clients: what's internal in Basecamp goes
  into a new internal list next to that one, "… (internal)" with its
  title, or into the "… (internal)" list that one already has from
  Basecamp: one list for both.
  A title longer than Biwak allows (500 characters, a group's 200) is
  cut with "…"; the full title is at the top of the to-do's notes, the
  list's description or the message's text.
  A check-in with internal answers stays internal. Clients who answered
  a check-in are asked once they're activated. An imported
  item's History starts with its import ("Created" by the Basecamp
  import, at the time of the import) and the assignments it brought;
  the import's setting of Basecamp's times, completions and visibility
  right after isn't listed.

## What Biwak doesn't do

- **Time tracking and invoices.** Use the tools you have for that; a
  project can link to them (add a link on the project's page).
- **Chat.** Discussion happens in comments on to-dos and messages.
- **A project calendar.** To-dos have due dates and the to-dos page
  lists them by date; your own to-dos can be subscribed to in a
  calendar app ([to-dos](todos.md)).
- **Hill charts and doors.** Link to the tools you use from the
  project's page.
- **To-dos outside lists.** Every to-do belongs to a list.
