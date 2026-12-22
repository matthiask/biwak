# Search

Finding things across projects: a to-do, a message, a doc, a file, a
comment, a check-in answer, by words in their title or text.

**Status:** built (2026-11-20). Mentions matched as shown (2026-12-11);
a mention's stored label keeps matching, also for readers who see the
person's current name (decided 2026-12-11 by the user, verification
round 26: clients reading the label need it, stopping it for the others
would need the label per mention).

## Decided

- **PostgreSQL full-text search**, no outside service (2026-11-20). The
  `simple` configuration with prefix matching, the same for every
  language (English and German texts), no stemming.
- **Newest first** by `updated_at`, not by relevance; 50 results per
  page, excerpts of 200 characters, like the feed (confirmed
  2026-11-21). It moves with every edit of the item's own title or text
  (a to-do's notes, ticking a box in them too, a message's text, a
  file's description or new version, a list's description), and when it's
  restored from the trash; not with comments, dates, categories,
  assignees and other fields (decided 2026-12-22 by the user,
  verification round 39: only titles, docs' texts and new versions moved
  it). A question's new title is the question's, not its answers'. An
  import sets Basecamp's times.
- **All words anywhere in an item:** the title, its text and its
  comments together.
- **"Only mine":** items you created and to-dos assigned to you
  (2026-11-21).
- **Archived** (decided 2026-11-21): archived projects, archived lists
  and their to-dos are left out unless "Include archived" (no negation
  in the label; `archived=true` in the API, `--archived` in the CLI);
  results are then marked "Archived" (`archived` and `project_archived`
  in the API, `(archived)` in the CLI).

## How it works

In `biwak/search/`.

- **Indexes, not stored vectors:** expression GIN indexes on
  `to_tsvector('simple', …)` of every searched text (without the
  mentions' syntax, below)
  (`biwak/search/migrations/0001_indexes.py`: item titles, list
  descriptions, to-do notes, messages, docs, file descriptions, answers,
  comments). They follow every write, whoever makes it (importer, admin,
  SQL), and the audit trigger doesn't see a vector column. **Rule:**
  `vector()` in `biwak/search/queries.py` must use the same expression
  as the migration (`shown_vector()` for the items' texts), and a new searchable text gets its index in a
  migration and its entry in `TEXTS`. Old doc versions aren't searched.
- **The query:** each word is read by the database
  (`to_tsvector('simple', …)`, so "1.5" and addresses match as indexed),
  quoted and made a prefix (`'word':*`); at most 10 words and 200
  characters, never query syntax. Per word the IDs of every source are
  united (each using its index), then `Item.objects.visible_to(user)`
  filters: comments are found through their item, trashed items never
  show. Cursor paginated (`?before=` on the page, `cursor` in the API).
  Paging by `updated_at` may miss an item edited while somebody reads
  the pages (it jumps to the top, before the cursor): accepted (decided
  2026-11-28 by the user, verification).
  Fast enough on a few hundred thousand items (measured 2026-11-20: 15
  to 130 ms for realistic words).
- **Mentions** are matched as the pages show them, never their syntax
  (decided 2026-12-11 by the user, verification round 26: "person", a
  person's ID and the stored label matched, the current name didn't;
  a client found what mentions a person they read as "Someone at …"
  by the ID). Two parts:
  - The indexes have the texts with each `[@Label](person:ID)` as
    `@Label` (`regexp_replace()` in the index expression,
    `search/migrations/0002_texts_without_mention_syntax.py`,
    `queries.shown_vector()` and `MENTION_SQL`, a test keeps them the
    same; escaped ones and those in code too). Labels are what readers
    who don't read the current name see (clients reading non-members).
  - Current names through the mentions (`queries.mentioning()`): the
    people whose name as the searcher reads it (`display_names()`, so
    only people they may know) has the word, and the items whose
    `Mention` rows name them where the searcher reads that name: the
    person sees the item (`people_who_see()`) and the searcher may
    know them in its project (`known_to()`), which comes down to a
    member (clients only in what clients see) or own staff in an
    all-access project, the latter not for client searchers. The
    palette asks the same for titles (the syntax in the title, not
    escaped: an escaped one is text; found 2026-12-13, verification
    round 27, it matched when the description mentioned the person).
  Chosen over rewriting the labels on renames: that would change the
  stored texts (docs' live state, the audit log, the API's Markdown)
  and show new names to readers who may not know the person. Mentions
  without a `Mention` row (typed by hand for somebody the typist may not
  know, or who couldn't see the item then) are found by their label
  only. Check-in questions', folders' and answers' titles have rows too
  (answers' copied from their question's, silently; decided 2026-12-13
  by the user, verification round 28, those made before added by
  `activity/migrations/0038_title_mentions_stored.py`). Copies (lists with their to-dos, and what a new project gets of
  its template; the next to-do of a repeating one, decided 2026-12-13
  by the user, verification round 29) store their mentions silently (`mentions.copied()`,
  nobody told), so they aren't among those (decided 2026-12-13 by the
  user, verification round 27). The old label keeps matching for readers who see the current
  name (left open, see the status line).
- **Excerpts:** `ts_headline` for the page's results in one query,
  with private-use characters as markers, then escaped, `<mark>` the
  only markup; texts made plain first (Markdown rendered, mentions as
  the reader reads them, with the item: a query or two per text with a
  mention, so the current name a result was found by is marked;
  following the decision of 2026-12-11, verification round 26, above). The item's text if it has the words, else the first
  matching comment ("Comment:"), none if only the title has them. The
  comment matching as the reader reads it, as it was found: its label
  or a current name through its `Mention` rows, never the syntax (found
  2026-12-13, verification round 27: picked by the syntax, an item found
  by a renamed person's name got no excerpt).
- **Results:** kind icon, title, project with its color, the excerpt,
  the client badge, the date, the checklist count.
- **Page:** `/search/?q=` with project, kind, "only mine" and "Include
  archived"; a project the person can't open is a form error (404 in
  the API). Reached through the palette (`keyboard.md`).
- **API and CLI:** `GET /api/v1/search/?q=` with the same filters
  (`excerpt`, `excerpt_html`, `title_html`, `in_comment`,
  `project_name` on top of `ItemOut`); `biwak search
  TERMS… [--project] [--kind] [--mine] [--archived] [--limit]`, marking
  `[clients]`. `shown_title` is the title as plain text with its
  mentions as the reader reads them (`@` and the current name, or the
  label), which the CLI prints; `title` stays as stored, with the
  syntax (decided 2026-12-13 by the user, verification round 27; CLI
  0.102.4; every item's since 2026-12-22, `api-cli.md`).
- The palette's jumps (`keyboard.md`) are separate: archived projects
  last and marked, archived lists listed like active ones.
