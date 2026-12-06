---
title: Load sessions set lock_timeout to 5 seconds and retry a batch three times when the lock is busy
uuid: 568e4234-067d-4ba1-acfe-593e41d9e154
summary: A load batch that waits on a lock held by an analyst's long transaction now gives up after
  load.lock_timeout (5s) and retries up to load.lock_retries (3) times with a 30 second pause,
  instead of queueing every reader behind it.
created: '2026-05-07T11:30:16Z'
updated: '2026-05-07T11:30:16Z'
---
Every load connection runs at start:

```sql
SET lock_timeout = '5s';
SET statement_timeout = '10min';
```

Values come from `load.lock_timeout` and `load.statement_timeout`.

Why the lock timeout matters: a batch waiting for a lock also blocks every later
request for a conflicting lock on that table. One analyst's open transaction on
`mart.fact_orders` made the load wait, and every dashboard query queued behind the
load.

When the timeout fires Postgres raises `55P03 lock_not_available`. The load catches
that code only, rolls back the batch, waits `load.lock_retry_delay` (`30s`), and
tries again up to `load.lock_retries` (`3`). After that the stage fails with:

```
load fact_orders: batch 14 could not get a lock in 4 attempts (lock_timeout 5s)
```

Other errors are not retried here; stage-level retries handle them.

`statement_timeout` is a guard against a bad plan. A 50000-row batch that takes 10
minutes means something is wrong with the table, not that it needs more time.

## Read when

- a load fails with lock_not_available or 55P03
- dashboards stall during the nightly load
