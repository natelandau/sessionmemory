---
title: Dequeue uses FOR UPDATE SKIP LOCKED and needs the partial index relay_jobs_available_idx
uuid: 0ded00b0-ff18-42ad-91f9-c12279c33f7a
summary: Workers claim jobs with SELECT ... FOR UPDATE SKIP LOCKED ordered by priority and
  run_at; without the partial index on state = 'available' the claim query seq-scans and
  takes 400 ms at a million rows.
created: '2026-01-08T15:42:10Z'
updated: '2026-01-08T15:42:10Z'
---
`internal/queue.Claim` takes up to `n` jobs in one statement:

```sql
UPDATE relay_jobs SET state = 'running', lease_owner = $1,
       lease_expires_at = now() + $2::interval, attempt = attempt + 1
WHERE id IN (
  SELECT id FROM relay_jobs
  WHERE state = 'available' AND queue = ANY($3) AND run_at <= now()
  ORDER BY priority, run_at, id
  LIMIT $4
  FOR UPDATE SKIP LOCKED)
RETURNING *;
```

`SKIP LOCKED` lets sixteen workers claim at once without waiting on each other's row
locks. The ordering only stays cheap with the partial index from migration 0002:

```sql
CREATE INDEX relay_jobs_available_idx
  ON relay_jobs (queue, priority, run_at, id) WHERE state = 'available';
```

Without it, a table holding a million finished jobs made each claim a sequential scan
of about 400 ms. With it, a claim of 16 rows takes under 2 ms.

Keep the index columns in the same order as the `ORDER BY`, and add any new filter
column to the partial predicate rather than to the column list.

## Read when

- claim latency rises as the table grows
- changing the dequeue query or the job ordering
