---
title: Unique jobs
summary: Let an enqueuer set a unique_key so only one unfinished job per queue and key exists,
  enforced by a partial unique index. A duplicate enqueue returns the existing job.
created: '2026-06-01T10:00:00Z'
updated: '2026-06-11T12:00:00Z'
status: shipped
---
# Unique jobs

Let an enqueuer say "only one pending copy of this job", so retried requests, double
clicks, and overlapping schedules do not create duplicate work.

## Goals

- At most one pending job per `(queue, unique_key)`.
- Enqueueing a duplicate is not an error and tells the caller which job already
  exists.
- A key becomes usable again once its job finishes.

## Non-goals

- Uniqueness over a time window ("once per hour") after the job finished. Use the
  schedule's slot time in the key instead, such as `report:2026-06-08`.
- Merging the new payload into the existing job.

## Design

New nullable column `unique_key text`. Uniqueness is a partial unique index over the
pending states only:

```sql
CREATE UNIQUE INDEX relay_jobs_unique_key_idx ON relay_jobs (queue, unique_key)
WHERE unique_key IS NOT NULL
  AND state IN ('scheduled', 'available', 'running');
```

The first version (migration 0009) indexed every state. After a job with a key
succeeded, its row kept the key taken until pruning, so the next enqueue was always a
duplicate; the nightly report ran once and then never again. Migration 0010 rebuilt
the index as above, `CONCURRENTLY`, in a `-- ledgerwick:no-transaction` file.

`failed` is excluded because nothing writes it: retries go straight back to
`available`.

Enqueue:

```sql
INSERT INTO relay_jobs (...) VALUES (...)
ON CONFLICT (queue, unique_key)
  WHERE unique_key IS NOT NULL AND state IN ('scheduled', 'available', 'running')
DO NOTHING RETURNING id;
```

If no row returns, a `SELECT` finds the pending job's id. If that finds nothing (the
job finished in between), the insert is retried once. The result is
`EnqueueResult{ID, Duplicate}`. Over HTTP: 201 for new, 200 with
`"duplicate": true` for existing.

Keys are at most 200 bytes; longer keys fail with
`enqueue: unique_key is 245 bytes, limit is 200`.

## Testing

- 50 goroutines enqueue the same key concurrently; exactly one row is created and 49
  results have `Duplicate: true` with its id.
- After the job succeeds, the same key enqueues a new job.
- A `running` job's key still blocks a new enqueue.

## Rollout

Shipped 2026-06-08 in v0.9.0; the index fix shipped 2026-06-10 in v0.9.1. Schedules
gained an optional `unique_key` template, `{name}`, so overlapping slow runs of one
schedule are skipped.
