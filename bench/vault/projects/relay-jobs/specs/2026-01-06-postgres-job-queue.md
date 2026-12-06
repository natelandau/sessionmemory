---
title: Postgres job queue
created: '2026-01-06T10:00:00Z'
updated: '2026-01-09T16:30:00Z'
status: shipped
---
# Postgres job queue

Store background jobs in a Postgres table and let any number of worker processes
claim and run them safely. This is the core of relay-jobs: every later feature
(schedules, leases, retries, the admin API) reads and writes the table this spec
defines.

## Goals

- Enqueue a job from any Go service with one call that participates in the caller's
  own transaction, so a job is created if and only if the caller's write commits.
- Many workers across many hosts claim jobs concurrently with no job claimed twice
  at the same time.
- Jobs run at least once. A job that was claimed and not completed runs again.
- Claim latency stays flat as finished jobs accumulate, up to tens of millions of
  rows.
- Throughput of at least 5,000 no-op jobs per second on one Postgres primary.
- Operators can inspect the queue with plain SQL.

## Non-goals

- Exactly-once execution. Handlers must be idempotent; the queue does not try to
  guarantee more than at-least-once.
- A broker other than Postgres. Teams already run Postgres and already back it up.
  Adding a second stateful system for jobs was the thing this project exists to avoid.
- Strict FIFO across priorities or queues.
- Cross-database or cross-region queues.

## Background

Services enqueue work today through three different mechanisms: a cron container per
service, a homegrown table polled with `SELECT ... LIMIT 1` and a row lock that
serializes all workers, and an external message broker used by one team. The polled
table already showed the failure mode this spec avoids: one worker at a time, and a
claim that took 300 ms once the table held a year of history.

## Design

### Module and packages

The module is `quillhaven.dev/relayjobs`. Public API lives in the root package
`relayjobs`; everything else is under `internal/`. Two binaries:

- `rjsched`: the daemon. Runs workers, and on the elected leader also runs the
  scheduler tick and housekeeping.
- `rjctl`: the operator CLI.

Services that only enqueue import `relayjobs` and never run `rjsched` code.

### Table

`relay_jobs` holds one row per job:

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | `bigserial` | Primary key; also the final tie-breaker in ordering |
| `queue` | `text` | Worker pool that runs it; default `default` |
| `kind` | `text` | Handler name |
| `payload` | `jsonb` | Handler input, at most `queue.max_payload_bytes` |
| `priority` | `smallint` | 0 to 4, lower runs first, default 2 |
| `state` | `relay_job_state` | See states below |
| `attempt` | `int` | Number of claims so far |
| `max_attempts` | `int` | Default 8 |
| `run_at` | `timestamptz` | Earliest time it may run |
| `lease_owner` | `text` | Worker holding it, while running |
| `lease_expires_at` | `timestamptz` | End of the current lease |
| `errors` | `jsonb` | Array of `{attempt, at, error}` |
| `created_at`, `finished_at` | `timestamptz` | Bookkeeping |

`bigserial` ids rather than UUIDs, because the claim index and admin paging order by
id and an 8-byte integer keeps both small.

### States

`relay_job_state` is a Postgres enum:

- `scheduled`: `run_at` is in the future. Not visible to workers.
- `available`: may be claimed once `run_at <= now()`.
- `running`: claimed by a worker.
- `succeeded`, `dead`: terminal.
- `failed`: reserved for an attempt that failed and awaits retry. (Retries are
  written straight to `available`; see the retry spec.)

An enum rather than text with a CHECK constraint, so a typo in a query is an error,
not an empty result. The cost is that adding a value needs `ALTER TYPE` outside a
transaction.

### Enqueue

`Client.Enqueue(ctx, params)` and `Client.EnqueueTx(ctx, tx, params)`. The `Tx`
form takes the caller's `pgx.Tx`, which is the transactional guarantee in the goals.
Enqueue validates the payload size and kind name, then inserts with `state =
'available'` if `run_at` is now or past, else `scheduled`.

Payload limit: `queue.max_payload_bytes`, default 262144. Larger payloads fail with
`relayjobs.ErrPayloadTooLarge` before the insert. The claim returns whole rows, so
large payloads slow every claim batch they appear in; large inputs belong in other
storage, referenced from the payload.

### Claim

One statement claims up to `n` jobs:

```sql
UPDATE relay_jobs SET state = 'running', lease_owner = $1,
       lease_expires_at = now() + $2::interval, attempt = attempt + 1
WHERE id IN (
  SELECT id FROM relay_jobs
  WHERE state = 'available' AND queue = ANY($3) AND run_at <= now()
    AND kind = ANY($5)
  ORDER BY priority, run_at, id
  LIMIT $4
  FOR UPDATE SKIP LOCKED)
RETURNING *;
```

`SKIP LOCKED` lets concurrent claims pass over each other's locked rows instead of
waiting. Incrementing `attempt` in the claim, not at completion, keeps the count
correct when a worker dies mid-job.

Supporting index, partial so it holds only claimable rows:

```sql
CREATE INDEX relay_jobs_available_idx
  ON relay_jobs (queue, priority, run_at, id) WHERE state = 'available';
```

`n` is the worker's free concurrency, so a worker never holds a job it cannot start.

### Completion

Successful jobs are completed in batches by `internal/queue.Completer`: up to 100
ids, or 50 ms after the first pending id, in one `UPDATE ... WHERE id = ANY($1) AND
state = 'running'`. One commit per job capped throughput at about 5,000 per second on
commit latency; batching reached about 11,000. A crash inside the 50 ms window reruns
those jobs, which at-least-once already allows.

Failures are written one at a time, because each needs its own retry delay.

### Future jobs and promotion

`scheduled` rows are moved to `available` by the leader every
`scheduler.tick_interval` (1s), at most `scheduler.promote_batch` (1000) per tick,
oldest `run_at` first. Index: `relay_jobs_scheduled_idx ON relay_jobs (run_at)
WHERE state = 'scheduled'`. Before leader election exists every process runs the
promotion; it is idempotent.

### Priority and starvation

Priority is strict within a queue. A steady flow of priority 0 jobs starves priority
4 jobs on the same queue. Aging was considered and rejected because it makes the
order depend on a computed expression that cannot use the index. Put bulk
low-priority work on its own queue with its own concurrency.

### Unknown kinds

A worker claims only kinds it has handlers for (`kind = ANY($5)`). If a job still
reaches a worker without a handler, it fails with
`no handler registered for kind "<kind>" on queue "<queue>"` and is retried, since
the usual cause is a rolling deploy.

### Configuration

```toml
[postgres]
dsn = "postgres://relay@db:5432/relay"
max_conns = 20
schema = "public"

[queue]
max_payload_bytes = 262144

[workers]
concurrency = 16
queues = ["default"]
poll_interval = "500ms"
max_poll_backoff = "5s"

[scheduler]
tick_interval = "1s"
promote_batch = 1000
```

Config is decoded by `ferncask`, which rejects unknown keys with the line number.
`rjsched --check-config` validates and exits without connecting.

## Alternatives considered

- **Advisory lock per job** (`pg_try_advisory_xact_lock(id)` in the WHERE clause):
  the planner can evaluate the function on rows the LIMIT discards, leaving locks on
  rows nobody processes. Measured a third of claims returning short with 8 workers.
- **One claim query per job**: simple, but each claim is a round trip, and with 16
  workers per host the round trips dominated.
- **A separate `relay_running` table**: moving rows between tables on claim doubled
  write volume and complicated the admin API.

## Error handling

- Enqueue errors are returned to the caller unchanged except for
  `ErrPayloadTooLarge` and `ErrUnknownQueue` (a queue name not matching
  `^[a-z0-9_]{1,40}$`).
- A claim that fails (connection lost) is retried by the fetch loop after
  `poll_interval`; the claimed rows, if the statement committed, are recovered by
  lease expiry once leases exist.
- A completer flush that fails is retried 3 times with 100 ms spacing, then the ids
  are dropped and the jobs rerun after their leases expire. Logged at ERROR as
  `completer: dropping 100 completions after 3 failed flushes`.

## Testing

- Unit tests for parameter validation and the payload limit.
- Database tests through `internal/testschema`, one schema per test, gated on
  `RELAY_TEST_DSN`.
- A concurrency test claims 10,000 jobs with 32 goroutines and asserts every id is
  returned exactly once and none is lost.
- A plan test runs `EXPLAIN (FORMAT JSON)` on the claim with 1,000,000 finished rows
  loaded and fails if the plan contains a `Seq Scan` on `relay_jobs`. This guards the
  index against a column-order change; reversing the first two index columns caused a
  sort node and failed this test during development.
- Benchmark `BenchmarkClaimComplete` in `internal/queue`: on the reference laptop
  (Postgres 16, `synchronous_commit = on`) the batched completer reaches 11,200 jobs
  per second with 16 workers; the target in Goals is 5,000.

## Rollout

Shipped 2026-01-09 as the first internal release, v0.1.0, with one service
enqueueing `send_digest` jobs. Migrations 0001 to 0003 create the type, the table,
and both partial indexes. `rjsched` refuses to start if the database schema is newer
than the binary.
