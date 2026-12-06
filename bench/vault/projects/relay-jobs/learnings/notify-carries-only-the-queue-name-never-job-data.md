---
title: NOTIFY carries only the queue name, never job data
uuid: b965ee18-bf86-41fe-9117-807121614b3f
summary: Postgres limits a NOTIFY payload to under 8000 bytes and coalesces identical
  notifications in one transaction, so enqueue sends pg_notify('relay_jobs', queue) and
  workers claim from the table.
created: '2026-08-12T16:09:48Z'
updated: '2026-08-12T16:09:48Z'
---
Enqueue calls `pg_notify('relay_jobs', <queue name>)` in the same transaction as the
insert. Workers `LISTEN relay_jobs` and, on a notification for a queue they serve,
wake their fetch loop early.

The first version sent the job id and payload in the notification so the worker could
skip the claim query. Two problems:

- Payloads must be shorter than 8000 bytes; a large job made the whole enqueue fail
  with `ERROR: payload string too long`.
- A notification is not a claim. Several workers got the same id and still had to
  race for the row with `SKIP LOCKED`.

Sending only the queue name also gets free batching: Postgres delivers identical
channel and payload pairs from one transaction once, so a bulk enqueue of 5,000
`email` jobs produces one notification.

The notification is sent only for jobs that are available now. A job with a future
`run_at` sends nothing; the scheduler tick promotes it later and notifies then.

## Read when

- changing what enqueue notifies
- seeing "payload string too long"
