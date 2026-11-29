# Background tasks

Slow work out of the request: previews first, then what today waits for
the next cron run or a night. Django's task framework (`django.tasks`,
Django 6.1) with [Threadmill](https://github.com/codingjoe/threadmill)
as its backend (decided 2026-11-29 by the user: "we are using async and
should move to tasks anyway"; Threadmill chosen by the user, BSD-2,
by the author of other packages we trust).

**Status:** spec written (2026-11-29), not built; the questions below
come first.

## Why

- A PDF's first preview is rendered on the request that asks for it, in
  a child process for up to 10 seconds (`files.md`, "Previews"): a
  folder of slow PDFs holds a worker per file, and one that took too
  long waits for the night (`fairy_tasks`, up to three nights).
- Mails, pushes and check-in questions go out from `send_mails`, run by
  cron every minute: up to a minute late, and a run that fails waits for
  the next.
- The Basecamp import runs as a management command from a laptop
  (`fl manage-remote`), so a long run depends on that connection.

## The framework

- **`django.tasks`** for defining and enqueuing (`@task`, `.enqueue()`),
  so the backend stays replaceable. Threadmill adds what the framework
  leaves to backends: a worker pool (`manage.py threadmill worker`),
  retries (`retry=`, `ExponentialBackoff`), leases (a task whose worker
  died is run again after `lease_ttl`), Sentry metrics, KEDA queue
  stats.
- **Redis of its own:** Threadmill needs Redis 7 or newer, persistent and
  **without eviction** ("never lose data"). The shared Redis of
  `CACHE_URL` is a cache that may evict, so tasks get their own:
  `TASKS_REDIS_URL` (a separate Redis, or at least a separate database
  on a Redis configured without eviction and with persistence). Not set:
  tasks run immediately in the request (Django's `ImmediateBackend`), so
  development and small installations work without it, as today.
- **Tests** use the immediate backend (the task runs where it's
  enqueued) or Django's dummy backend where a test checks what was
  enqueued; no Redis in CI.
- **Enqueued after the commit** (`transaction.on_commit`), like the
  outbox's mails (`mail-sending.md`): a task never sees a row its
  request rolled back, and never runs before the row exists.
- **Arguments are IDs**, never model instances; a task reads its rows
  again and does nothing when they're gone or changed (trashed, made a
  new version): a task may run twice (a lease that expired while it
  still ran, a retry), so every task is idempotent.
- **Who did it:** a task names itself in the audit log like the jobs do
  (`set_user_name("Previews")`, `auditing.md`); events it records have
  no actor unless the task acts for a person (then the person, as
  `send_mails` does for mail replies).
- **Locks:** tasks change things through the same operations and take
  the same locks (`access.md`, "Decided under the locks"; the project
  lock once built).
- **Deployed:** a `threadmill worker` Deployment next to the web and ASGI
  ones (the argocd repository); `--max-tasks` to recycle; graceful
  shutdown on `SIGTERM` (Kubernetes' default). Optionally KEDA scaling on
  `/threadmill/queue-stats/` (staff-only or internal; see questions).

## First: previews

- Uploading a file (or a new version) enqueues `make_preview(version_id)`
  after the commit; the file's page, the folder's tiles and the editor
  show the file's icon until the preview exists, then the preview (the
  page asks again a few times, or a live update tells it; see
  questions).
- The task renders as today (`previews.render()`: images in the worker,
  PDFs in a child process), with a longer limit than a request's 10
  seconds (see questions), and stores the preview or "no preview".
- A request for a preview that doesn't exist yet never renders: it
  answers the icon (and enqueues the task if none is waiting, for files
  uploaded before this was built).
- The night retry of `fairy_tasks` (`retry_previews`) becomes the task's
  own retry (`ExponentialBackoff`) for timeouts and storage errors; a
  file pdfium refuses is "no preview" at once, as today.
- `FileVersion.preview_tries` stays the count of attempts (or goes, if
  Threadmill's attempts and results are enough; decided when building).

## Later candidates (each its own decision)

- **Sending mails and pushes:** the outbox enqueues a send task after the
  commit instead of waiting for `send_mails`; cron keeps the timed parts
  (digests, quiet hours' releases, merging edits after 10 minutes) until
  Django's tasks can be scheduled (`run_after`, which Threadmill
  supports as deferred tasks).
- **Check-in questions and summaries** at their time (`run_after`)
  instead of the minute's cron run.
- **The Basecamp import** as a task (started from the admin or the CLI,
  its report stored and mailed), so a run doesn't depend on a laptop.
- **`fairy_tasks`' daily jobs** stay cron: they're periodic, not
  triggered.

## Questions (for the user)

1. **Redis:** a separate Redis for tasks (persistent, no eviction), or a
   second database on the existing one reconfigured without eviction?
   (Threadmill keeps everything for one backend under one hash tag, so
   one Redis is enough.)
2. **A task's time limit for PDFs:** 60 seconds like the night now, or
   another?
3. **Waiting previews on the page:** the icon until a reload, or the
   page asking again (htmx polling for a few seconds), or a live update
   through the existing websocket (`biwak/live/`)?
4. **The queue stats endpoint** (`threadmill.urls`, for KEDA): mounted at
   all, and only reachable inside the cluster (not through the ingress)?
5. **Order of the later candidates:** mails and pushes next, or the
   import first?
6. **Development:** `fl dev` starting a worker (with a local Redis), or
   tasks running immediately unless `TASKS_REDIS_URL` is set (proposed
   above)?

## Done when

Previews are made by a task after the upload; no request renders a
preview; the night retry is gone; tests run without Redis; the worker
is deployed; `auditing.md`, `files.md`, `AGENTS.md` ("Running it": the
worker, `TASKS_REDIS_URL`) and the help (previews appearing shortly
after an upload) say so.
