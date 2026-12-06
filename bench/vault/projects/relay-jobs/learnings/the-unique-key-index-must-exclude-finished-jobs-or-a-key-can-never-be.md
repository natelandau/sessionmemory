---
title: The unique_key index must exclude finished jobs, or a key can never be enqueued again
uuid: 5676618d-e825-4fa6-affd-619207436e3f
summary: relay_jobs_unique_key_idx is partial over states scheduled, available, and running;
  the first version covered all states, so after one nightly report succeeded the next
  night's enqueue was a silent duplicate forever.
created: '2026-06-10T17:30:11Z'
updated: '2026-06-10T17:30:11Z'
---
Unique jobs prevent two pending copies of the same work. The constraint is a partial
unique index:

```sql
CREATE UNIQUE INDEX relay_jobs_unique_key_idx ON relay_jobs (queue, unique_key)
WHERE unique_key IS NOT NULL
  AND state IN ('scheduled', 'available', 'running');
```

The first migration (0009) had no state filter. A schedule enqueueing
`report:nightly` with a fixed key worked once; every later night found the old
succeeded row, `ON CONFLICT DO NOTHING` returned it, and nothing ran. No error
appeared because a duplicate is not an error.

Migration 0010 replaced the index with the partial one. It is built
`CONCURRENTLY`, so that migration also carries `-- ledgerwick:no-transaction`.

`failed` is not in the list because no code path writes it: a retry goes straight back
to `available` with a later `run_at`. The value stays in the enum from migration 0001
only because Postgres cannot drop an enum value in place.

## Read when

- a unique job stops being enqueued
- changing which states count as pending
