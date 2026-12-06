---
title: Pruning deletes in batches of retention.sweep_batch so autovacuum keeps up
uuid: 4a3c9507-0692-4ae8-afd6-1b174ab2f6df
summary: The leader's pruner deletes at most 1000 finished rows per statement with a 200ms
  pause between batches; one big DELETE of 4 million rows bloated relay_jobs and made claims
  slow for hours.
created: '2026-09-16T15:14:22Z'
updated: '2026-09-16T15:14:22Z'
---
The first pruner ran `DELETE FROM relay_jobs WHERE state = 'succeeded' AND
finished_at < now() - interval '72h'` once an hour. The first run on a busy cluster
deleted 4 million rows in one transaction. It held back the xmin horizon for 11
minutes, autovacuum could not clean anything during that time, and claim latency went
from 2 ms to 90 ms until vacuum caught up.

`internal/retention.Pruner` now loops:

```sql
DELETE FROM relay_jobs WHERE id IN (
  SELECT id FROM relay_jobs
  WHERE state = ANY($1) AND finished_at < $2
  ORDER BY id LIMIT $3)
```

with `$3 = retention.sweep_batch` (default 1000) and a pause of
`retention.sweep_pause` (default 200ms) between batches. It stops for the hour when a
batch deletes fewer rows than the limit.

`relay_jobs` also sets `autovacuum_vacuum_scale_factor = 0.02` in migration 0014,
since the default 0.2 waits for far too many dead rows on a table this size.

## Read when

- relay_jobs grows or claims slow down after pruning
- changing retention
