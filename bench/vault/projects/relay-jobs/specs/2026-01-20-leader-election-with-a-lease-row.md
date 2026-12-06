---
title: Leader election with a lease row
summary: Elect one rjsched leader with a single lease row in Postgres that the leader renews
  every 5 seconds and another candidate takes over once it expires.
created: '2026-01-20T09:00:00Z'
updated: '2026-03-09T11:00:00Z'
status: superseded
superseded_by: 2026-03-09-leader-election-with-an-advisory-lock.md
---
# Leader election with a lease row

Pick one `rjsched` process to run work that must not run in parallel: promoting
scheduled jobs, and soon the cron schedule tick. Use a single row in Postgres as a
lease that the leader renews.

## Goals

- At most one leader at a time under normal operation.
- A new leader within 20 seconds of the old one dying.
- No dependency beyond the Postgres database the queue already uses.

## Non-goals

- Fencing tokens on every leader write. The scheduler's writes are idempotent enough
  for a short overlap.
- Leader election for workers. Workers do not need a leader.

## Design

Table:

```sql
CREATE TABLE relay_leader (
  id         int PRIMARY KEY CHECK (id = 1),
  holder     text NOT NULL,
  term       bigint NOT NULL,
  expires_at timestamptz NOT NULL
);
```

- The leader renews every `election.renew_interval` (5s) with
  `UPDATE relay_leader SET expires_at = $now + 15s WHERE holder = $me`.
- A candidate checks every `renew_interval` and takes over with
  `UPDATE relay_leader SET holder = $me, term = term + 1, expires_at = $now + 15s
  WHERE expires_at < $now`.
- `$now` is the node's own `time.Now()`.
- A leader whose renew updates no row three times in a row steps down.

Handover after a crash takes the lease length plus up to one check interval, 15 to
20 seconds.

## Testing

Unit tests with a fake clock; one database test that kills the leader goroutine and
asserts a second candidate becomes leader within 20 seconds.

## Superseded

On 2026-03-04 staging ran two leaders for four minutes. One node's clock was 23
seconds fast, so the current lease always looked expired to it; and the old leader
needed three failed renews, with backoff, to notice. Replaced by a Postgres advisory
lock, which involves no clock. See the advisory lock spec.
