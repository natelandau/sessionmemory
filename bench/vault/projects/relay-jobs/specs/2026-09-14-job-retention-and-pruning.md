---
title: Job retention and pruning
created: '2026-09-14T10:00:00Z'
updated: '2026-09-17T14:00:00Z'
status: shipped
---
# Job retention and pruning

Delete finished jobs after a configurable time so `relay_jobs` stops growing, without
hurting claim latency while the deletes run.

## Goals

- Bounded table size: production had 61 million rows, almost all `succeeded`.
- Dead jobs kept long enough for someone to notice and retry them.
- Pruning never raises claim latency noticeably.

## Non-goals

- Archiving finished jobs elsewhere. Teams that need history log it from their
  handlers.
- Pruning by row count.

## Design

`internal/retention.Pruner` runs on the leader every `retention.interval` (1h).

TTLs, measured from `finished_at`:

| Key | Default | States |
| --- | --- | --- |
| `retention.completed_ttl` | `72h` | `succeeded`, `cancelled` |
| `retention.dead_ttl` | `720h` | `dead` |

`0` disables pruning for that group; values under `1h` are refused at start with
`retention: completed_ttl 10m is below the 1h minimum`.

Deletion is batched:

```sql
DELETE FROM relay_jobs WHERE id IN (
  SELECT id FROM relay_jobs
  WHERE state = ANY($1) AND finished_at < $2
  ORDER BY id LIMIT $3)
```

`$3 = retention.sweep_batch` (1000), with `retention.sweep_pause` (200ms) between
batches. A batch that deletes fewer rows than the limit ends the run.

The first release used one unbatched `DELETE`. Its first run removed 4 million rows in
a single 11-minute transaction, held back vacuum the whole time, and raised claim
latency from 2 ms to 90 ms for about two hours.

Migration 0014 sets, on `relay_jobs` only, `autovacuum_vacuum_scale_factor = 0.02`
and `autovacuum_vacuum_cost_limit = 2000`. The default scale factor of 0.2 waited for
millions of dead tuples on a table this size.

Index for the pruner: `relay_jobs_finished_idx ON relay_jobs (finished_at) WHERE
finished_at IS NOT NULL`.

## Testing

- Rows just inside and just outside each TTL; only the outside ones go.
- A run against 25,000 eligible rows with `sweep_batch = 1000` issues 26 statements.
- Claims during a prune of 1 million rows stay under 5 ms at p99.

## Rollout

Shipped 2026-09-16 in v0.12.0, batching in v0.12.1 the same day. The 50 million row
backlog drained over two days. No table rewrite was needed; the freed space was
reused by new rows.
