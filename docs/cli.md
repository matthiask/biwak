# The CLI and the API

The API covers what the pages do, and the `biwak` command line tool
uses it. It is for scripts, for people who
like a terminal, and for agents working for you. You find the page
for it under Settings, "API tokens and the command line".

## Tokens

A token is a personal key for scripts. On the API tokens page you give
it a title and choose "read only" or "read and write". The secret is
shown once; copy it then. A token sees exactly what you see (a client's
token only what clients see), it writes under your name, and it expires
30 days after the day of its last use, or three days after the day you
created it where your organization requires single sign-on ([Signing
in](sign-in.md)); it works until the end of that day.
"Revoke" ends it at any time.

## Integrations

An integration is the account of a tool working with Biwak unattended,
like a server task creating to-dos every day and checking whether they
were completed. It has a name and an image (a plug without one), it
can't sign in, and what it does shows under its name, in the activity
and the notifications. Admins make integrations under People,
"Integrations", or with `biwak integrations create`.

- **Its tokens** are made on its page ("New token…", or `biwak
  integration-tokens create INTEGRATION TITLE --access read|write`),
  read only or read and write; the secret is shown once. They never
  expire and single sign-on doesn't limit them.
- **When a token wasn't used for 30 days**, the admins get a mail with
  a link to its integration's page, once, and again only after it was
  used and stopped again. Revoke a token there ("Revoke…") or with
  `biwak integration-tokens delete TOKEN` when it isn't needed any more.
- **Its projects:** an admin adds it to a project on the project's
  people page or with `biwak members add`. There it sees and does what
  staff do, internal items too; nothing outside them. Anybody managing
  a project's people may remove it.
- **Nobody hands it work:** it isn't assigned, mentioned, asked by
  check-ins or in teams, and it gets no notifications. It doesn't count
  as somebody looking after a project.
- **Deactivating it** on its page or with `biwak integrations
  deactivate` revokes its tokens; activated again, it needs a new one.
  It's managed only there, its name too: `biwak people activate`,
  `deactivate` and `rename` refuse it. It's never away.

## Installing the CLI

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install 'git+https://github.com/matthiask/biwak#subdirectory=cli'
biwak login https://biwak.example.org --write
```

`biwak login` opens the browser, asks you to confirm and stores a token
(`--read` for a read-only one). `BIWAK_URL` and `BIWAK_TOKEN` override
the stored login, for scripts.

Completing commands and options with Tab, once per shell:

```sh
echo 'eval "$(biwak completion bash)"' >> ~/.bashrc     # bash
echo 'eval "$(biwak completion zsh)"' >> ~/.zshrc       # zsh
biwak completion fish > ~/.config/fish/completions/biwak.fish   # fish
```

In a terminal, titles are links to their page in Biwak. Mentions in
titles show as the name, as on the pages.

## A few examples

```sh
biwak projects
biwak projects --discover
biwak todos --mine --due overdue
biwak todos --mine --started
biwak todos create LIST "Order the tent" --due 2026-12-01 --starts 2026-11-28 --assign 3
biwak lists add-from-text LIST plan.md --preview
biwak todos complete TODO
biwak checklists --item TODO
biwak checklists tick TODO 2
biwak todos --assignee 7
biwak todos --list LIST --mine
biwak todos --list LIST --group none
biwak todos assign 12 13 14 --to 7 --replace
biwak todos comment TODO "The plan" --attach plan.pdf
biwak comments --item TODO
biwak comments create --item MESSAGE "Agreed"
biwak comments update COMMENT "The new text"
biwak comments delete COMMENT
biwak checkins due
biwak checkins answer QUESTION "Busy with the launch"
biwak checkins update QUESTION --time 08:30 --people 3 --people 7
biwak messages create PROJECT "Kick-off" "We start Monday" --also 12
biwak docs tell DOC --also 12 --note "Please have a look"
biwak lists create PROJECT "Launch"
biwak lists copy LIST --to PROJECT --shift 7
biwak lists merge LIST --into TARGET --confirm KEY
biwak projects --templates
biwak projects create "Website" --template 5 --member 12
biwak items move ITEM --to PROJECT --confirm KEY
biwak items history ITEM
biwak items show-to-clients ITEM
biwak items trash ITEM
biwak items restore ITEM --show-to-clients
biwak trash --project PROJECT
biwak docs versions DOC
biwak docs restore-version DOC VERSION
biwak projects archive PROJECT
biwak projects merge PROJECT --into TARGET --confirm KEY
biwak files move 31 32 --project PROJECT --folder 30
biwak files trash 33 34 --project PROJECT
biwak search tent
biwak lantern --unread
biwak lantern --mark-unread ITEM
biwak lantern --all --until 2026-12-10T09:30:00.123Z
biwak forwarded file 21 --todo LIST
biwak invitations create dora@example.net eve@example.net --name "Dora Example" --name "Eve Example" --project 4 --project 7 --message "We're moving our to-dos here."
biwak invitations
biwak people --inactive
biwak people --left
biwak people activate 12 13 --mail
biwak people deactivate 14
biwak projects --all --inactive-todos
biwak people reset-sign-in 12
biwak teams show 3
biwak integrations create "Newsletter outreach"
biwak integration-tokens create 21 "Workbench production" --access write
biwak feed --team 3
biwak todos --team 3
biwak settings --language de
```

The numbers are the IDs in the pages' addresses. Every command takes
`--json`. Times are in the time zone of your Biwak, as on the pages.
Items visible to clients are marked **[clients]**: check that
before you write anything a client could read; commenting, answering,
posting or subscribing people there also says "Clients can see this".
Clients see neither the marker nor the warning: everything they see is
visible to them (`--json` still says `visible_to_clients`). Writes through the CLI
and the API do what the pages do: they record the same events and send
the same notifications.

Where the pages would ask first (showing something to clients, a move
showing clients something, people added or dropped by a move to another
project, merging projects or lists), a command stops and says why, and which of its options goes
ahead anyway (`--show-to-clients`, `--confirm`). Merging and moving to
another project name a key for `--confirm`: it merges or moves what the
command said, and stops again when something changed since. What it can't take is
named by the option or argument it came from (`--due: Input should be a
valid date…`).

A command given several IDs (`biwak todos assign 12 13 14`, `biwak todos
obsolete 12 13`, `biwak todos keep 12 13`, `biwak files move 31 32`)
changes all of them or, when one of them can't be changed, none.

`biwak docs update` doesn't save over a newer version somebody saved
meanwhile. Editing a comment or answering again does the same with
`--version` and the `version` of what you read (`--json`): when the
text changed since, a box ticked for instance, it is refused instead of
undoing that (`biwak comments update COMMENT "The new text" --version
VERSION`).

Teams are a shortcut of the web pages: a team's name in a text or
among the assignees sent through the CLI, the API or a reply by mail
isn't expanded. `biwak teams show TEAM` lists its members; send them
instead. Staff filter by a team: `biwak feed --team TEAM` shows what its
members did, `biwak todos --team TEAM` the to-dos assigned to one of
them.

`biwak --help` lists the commands: one group per thing in the plural
(`biwak todos`, `biwak lists`, `biwak messages`, …), which alone lists
them (`biwak lists --project 4`) and has the verbs `show`, `create`,
`update` and `delete` and its own (`biwak todos complete`); `biwak
GROUP --help` lists a group's. The CLI's
[README](https://github.com/matthiask/biwak/tree/main/cli) has more
examples.

## Agent skills

The CLI brings skills for [Claude Code](https://claude.com/claude-code),
which do common work through `biwak`. Link them into your Claude Code
once, and again when `biwak` brings new ones:

```sh
biwak skills install
biwak skills
```

- **biwak-triage:** what needs you: the unread entries of the lantern,
  the to-dos due within 7 days and the check-ins waiting for your
  answer, grouped into act, wait and keep an eye on. It marks entries read only when you ask.
- **biwak-from-mail:** a mail (pasted or an `.eml` file) into a to-do
  or a message, with its attachments.
- **biwak-weekly-summary:** a project's last 7 days; posted as an
  internal message only when you ask (by a client, visible to the
  project's clients).
- **biwak-handover:** someone's open to-dos when they leave or are
  away, handed over project by project.

They propose and write only what you agreed to; new things are internal
unless you confirm that clients may see them. Upgrading `biwak` updates
them.

## The API

The API is under `/api/v1/` on your Biwak, with its documentation at
`/api/v1/docs` (when you are signed in). Send the token as a bearer
token in the `Authorization` header. Texts are Markdown, returned with
an HTML version as well, and lists are paged with a cursor.
