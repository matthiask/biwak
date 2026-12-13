# Clients

A client is a person outside your organization, invited to the
projects they work on with you. Clients see only what staff show them.
Everybody can read this chapter, so you know how it looks from the
other side.

## What clients see

- **Only their projects:** a client sees a project only if they are a
  member, even when it is open to all staff.
- **Only what is shown:** inside it, only items that are visible to
  clients. Everything else doesn't exist for them: pages answer "not found", search, the activity feed,
  the palette, mails and the API leave it out.
- **Only people they work with:** a client sees the members of the
  project and people who act in what they see (a comment's author, for
  example), not the rest of the staff. Of addresses, they see only
  those of people in their own organization: somebody without a name is
  "Someone at Example Ltd" to them (their organization; "Someone"
  without one). After `@` and in the command palette they find them as
  they read them, by typing "Someone" or the organization's name, and
  their own organization's people also by address; staff find them by
  address.

## Showing and hiding

Staff decide per container. The switch is on **lists**, **folders**,
**check-ins** and on **messages, docs and files in the root folder**.
What is inside a list or folder follows it and has no switch of its
own. Everything is internal until it is shown: better to show too little
once.

- The switch is in the item's **More** menu (staff), and in the "…"
  menu of tiles in "Docs and files". When you create a list, folder,
  message, file or check-in in a project with clients (invited ones
  too) you can make it visible right away; projects without clients
  don't ask (and the API and the command line refuse it). To prepare what a client will see before inviting them, use
  "Show to clients…".
- **Show to clients…** asks first and says what changes ("Makes 12
  to-dos and 34 comments visible to 3 clients"). Hiding is one click
  ("Hide from clients") and hides the content again, with what clients
  wrote in it. Clients assigned to its open to-dos are unassigned, also
  when to-dos move into an internal list or a completed one in it is
  reopened; showing it again doesn't assign them again.
- Moving an item into a visible folder or list shows it to clients;
  moving it into an internal one hides it. Moving internal to-dos into
  a visible list, or internal folders, docs and files into a visible
  folder (also by dragging), asks first, like "Show to clients…" ("Makes
  2 to-dos and 5 comments visible to 3 clients"). So does restoring
  from the trash what clients see now who didn't see it when it was
  trashed, also after it moved to another project ("Restore…").
- Moving something visible to another project keeps it visible: the
  clients of that project see it, with its comments and what clients
  saw of its activity before. "Move to…" asks first when that's anybody
  new. Something arriving internal in another project leaves its
  activity from before behind: shown to clients there later, they see
  only what happened since. A copied list is internal unless you tick "Visible to clients".
- There are no internal comments on visible items: whatever is written
  under them, clients read.
- What happened before something was shown stays hidden from clients
  also afterwards (its earlier titles and events), and so do the older
  versions of docs and files.

## How you can tell

Staff never have to guess:

- a yellow **"Clients" badge** with an eye next to everything clients
  can see, wherever it is listed (lists, to-dos, messages, docs, files,
  search results and the to-dos page; the feed and the lantern don't
  carry it; where to-dos are grouped under their list, the list's
  heading has it);
- a yellow **tab** "Clients can see this." at the window's right edge on
  the page of such an item (instead of a badge next to its title),
  staying while you scroll, and a banner above its forms in a dialog;
- mails about such items say so in their first line, the daily digest
  next to their titles;
- the filter "Visible to clients" on the feed and the to-dos page.

Clients don't see the badge, the tab, the banner or the mails'
markers: for them, everything they see is visible to them.

## What clients can do

- Create to-dos in lists they can see, comment, react, and post
  messages. What a client creates is visible to clients.
- Change every field of a visible to-do (title, notes, assignees, due
  date, repeat), complete it and move it between visible lists. They
  can assign members of the project only.
- Answer check-ins they are asked.
- Change what they created. They can replace files they or clients of
  their organization uploaded. Somebody who was staff before keeps
  changing only the to-dos and messages they created then, not lists,
  folders, docs or files.

Clients can't create lists, folders, docs or files, pin messages, move
anything to another project, use the visibility switch, share publicly, or see internal items, history
and older versions. They sign in with a mail code or a passkey, or through their
organization's Google or Microsoft account where it's set up, and may
add an authenticator app as a second step ([Signing in](sign-in.md)).
Their notification settings work like everybody's
([Notifications](notifications.md)).

## Public links

For people without an account (a supplier, somebody you send a single
doc), staff can share one to-do, message, doc or file read only with a
**public link**: **Share…** in the item's "More" menu, or in the
palette.

- The dialog first offers the item's **own link**: people with an
  account open that one and never need a public link.
- A public link expires after **1, 3, 7 or 30 days** (7 unless you
  choose otherwise). Anybody with it can read the title, the text, its
  attachments and the file, without signing in; no comments (nor their
attachments), no project,
  nobody else. Links to other items in the text still need an account.
- An item has one public link at a time: creating a new one replaces
  it. **Stop sharing** ends it at once. While it's live, staff see a
  **"Public link"** badge next to the item's title on its page, which
  opens Share….
- Trashing the item (or what it's in), moving it (or what it's in) to
  another project, or archiving the project or a to-do's list ends its
  link for good; restoring or unarchiving doesn't bring it back. Moves
  within the project keep it.
- Nothing in a template, an archived project or an archived list can be
  shared publicly.
- **Public links** in your account menu lists the live links in your
  projects, each with "Stop sharing". Sharing and stopping show in the
  activity for staff, they notify nobody.

Clients can't create public links.

## Externals

Staff of another organization (freelancers, other agencies) are staff
who see only the projects they are members of. In those projects they
know everybody, like your own staff: the members and the staff who open
the project without being members. They can mention, assign and ask
them, and see their names. They don't learn about people outside their
projects.
