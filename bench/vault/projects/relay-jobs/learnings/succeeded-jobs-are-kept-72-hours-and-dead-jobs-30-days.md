---
title: Succeeded jobs are kept 72 hours and dead jobs 30 days
uuid: a33ee774-631c-45e3-8684-402e058e570f
summary: retention.completed_ttl (72h) covers succeeded and cancelled jobs; retention.dead_ttl
  (720h) keeps dead jobs long enough to retry them by hand after a weekend or a holiday.
created: '2026-09-17T10:38:41Z'
updated: '2026-09-17T10:38:41Z'
---
The pruner removes finished rows after a per-state time to live, measured from
`finished_at`:

| Key | Default | States |
| --- | --- | --- |
| `retention.completed_ttl` | `72h` | `succeeded`, `cancelled` |
| `retention.dead_ttl` | `720h` | `dead` |

Jobs in `scheduled`, `available`, and `running` are never pruned.

Dead jobs stay much longer because they are the ones someone needs to look at:
`POST /v1/jobs/{id}/retry` only works while the row exists. 30 days covers a
long weekend plus the time it takes to notice a quiet failure.

A TTL of `0` disables pruning for those states. Values below `1h` are refused at start
(`retention: completed_ttl 10m is below the 1h minimum`), since a short value can
delete a job before the enqueuing service reads its result.

Pruning runs on the leader only, once per `retention.interval` (default `1h`).

## Read when

- a job is missing from the admin API
- changing how long job history is kept
