---
title: Lease expiry is computed from the database clock, never the worker's
uuid: f06c90d1-2d0b-4162-9834-0a890ef7d439
summary: Claims and heartbeats set lease_expires_at = now() + lease_duration in SQL, because a
  worker whose clock ran 40 seconds fast made its own leases look expired to the reaper.
created: '2026-03-26T12:18:09Z'
updated: '2026-03-26T12:18:09Z'
---
Every time value that two processes compare comes from Postgres `now()`. The claim and
the heartbeat both write:

```sql
lease_expires_at = now() + $1::interval
```

and the reaper compares against `now()` too. Go's `time.Now()` is used only for local
timers (when to send the next heartbeat).

The first lease code computed the expiry in Go and passed a timestamp. One worker VM
had drifted 40 seconds ahead; its leases were still valid by its own clock but the
reaper on the leader saw nothing wrong either, because the expiry was 40 seconds later
than it should be. The reverse case, a slow clock, made leases expire early and jobs
ran twice.

The rule also applies to `run_at` for retries: the backoff delay is passed as an
interval and added in SQL.

## Read when

- adding a timestamp that another node compares
- jobs run twice or leases expire unexpectedly
