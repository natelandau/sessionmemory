---
title: Worker leases and heartbeats
summary: Give each running job a lease that its worker extends by heartbeat, and have the
  leader return jobs with an expired lease to the queue, so a crashed worker's job runs again.
created: '2026-03-23T10:00:00Z'
updated: '2026-03-30T17:00:00Z'
status: shipped
---
# Worker leases and heartbeats

Give every running job a time-limited lease that its worker keeps extending, and let
the leader return jobs whose lease ran out to the queue. Without this, a job whose
worker crashed stays `running` forever.

## Goals

- A job abandoned by a crashed, killed, or partitioned worker runs again within about
  40 seconds.
- A live worker never loses a job it is still running because of slow heartbeats,
  except when its database connection is failing.
- A worker that has lost its lease stops the handler, so the job does not run in two
  places for longer than it must.
- No comparison between two machines' clocks anywhere.
- Jobs that crash their worker every time end up `dead` instead of looping.

## Non-goals

- Exactly-once execution. A handler that ignores its context can still run beside
  the next attempt. The lease bounds this; it cannot prevent it.
- Per-kind lease durations. One setting per deployment is enough so far; jobs that run
  longer simply heartbeat longer.
- Detecting a hung handler that heartbeats normally. The heartbeat is a goroutine
  separate from the handler and proves the process is alive, not that the handler is
  making progress. A per-kind `timeout` is the tool for that.

## Background

Before this spec a claim set `state = 'running'` and nothing else. During the March
staging incidents, 214 jobs were left `running` by pods killed mid-job and had to be
reset by hand with SQL.

## Design

### Lease fields

Two existing columns: `lease_owner` (`<hostname>/<pid>`, so a restarted process on
the same host does not inherit its predecessor's leases) and `lease_expires_at`.

### Clock rule

Every timestamp that another process compares is computed in SQL with `now()`:

```sql
lease_expires_at = now() + $1::interval
```

Go's `time.Now()` is used only for local timers. The first implementation computed
expiry in Go; on a staging VM whose clock was 40 seconds fast, its leases were written
40 seconds too far ahead. The same rule applies to retry `run_at` values.

### Claim

The claim from the queue spec sets `lease_owner` and `lease_expires_at` in the same
`UPDATE` that sets `running`.

### Heartbeat

Each running job has a heartbeat goroutine. Every `workers.heartbeat_interval`
(default 10s):

```sql
UPDATE relay_jobs SET lease_expires_at = now() + $2::interval
WHERE id = $1 AND lease_owner = $3 AND state = 'running';
```

- **Zero rows**: the lease is gone (reaped, cancelled through the admin API, or taken
  by a reaper after a pause). Cancel the handler's context at once with cause
  `relayjobs.ErrLeaseLost`.
- **Statement error** (timeout, connection failure): count it. After two failures in
  a row, cancel with the same cause. By then roughly a third of the lease remains, and
  the handler must stop before the reaper hands the job to another worker.
- **Success**: reset the failure count.

Heartbeats for all jobs on a worker are sent individually, not batched. Batching
was measured (one `UPDATE ... WHERE id = ANY`) and saved little at 16 jobs per worker,
while making one slow row delay every lease.

Constraint checked at start:

```
workers: heartbeat_interval 15s must be <= lease_duration/3 (10s)
```

### Completion and failure

Completion and failure clear `lease_owner` and `lease_expires_at` and add
`AND lease_owner = $me` to their `WHERE`. A worker whose lease was reaped cannot
overwrite the state written by the job's next attempt; its update matches no row, and
it logs `lease: completion for job 4821 ignored, lease lost` at WARN.

### Reaper

`internal/lease.Reaper` runs on the leader only, every `workers.reap_interval`
(default 10s):

```sql
SELECT id, attempt, max_attempts, lease_owner FROM relay_jobs
WHERE state = 'running' AND lease_expires_at < now()
ORDER BY lease_expires_at LIMIT 500
FOR UPDATE SKIP LOCKED;
```

For each row, in the same transaction:

- `attempt < max_attempts`: `state = 'available'`, `run_at = now() + backoff(attempt)`.
- otherwise: `state = 'dead'`, `finished_at = now()`.
- append `{"attempt": n, "error": "lease expired", "worker": "<lease_owner>"}` to
  `errors`; clear the lease fields.

The attempt the lost run used is not refunded. A job that kills its worker (OOM, a
panic in cgo) would otherwise be retried without limit, taking down a worker every
time. With `max_attempts = 8` such a job reaches `dead` after 8 crashes.

Supporting index, migration 0008:

```sql
CREATE INDEX relay_jobs_running_lease_idx
  ON relay_jobs (lease_expires_at) WHERE state = 'running';
```

### Recovery time

A crashed worker's job becomes claimable after at most `lease_duration` (30s) plus
`reap_interval` (10s), then waits its backoff delay. Measured with `kill -9`: 31 to
42 seconds until another worker started it.

### Configuration

```toml
[workers]
lease_duration = "30s"
heartbeat_interval = "10s"
reap_interval = "10s"
```

`lease_duration` below `10s` is refused, since a single slow heartbeat under load
would then lose leases routinely.

### Metrics

- `relay_jobs_reaped_total{queue}`: jobs returned by the reaper. A rising rate means
  handlers ignore context, or workers are being killed.
- `relay_heartbeat_failures_total{queue}`: failed heartbeat statements.
- `relay_lease_lost_total{queue, reason}`: `reason` is `zero_rows` or
  `heartbeat_failures`.

## Alternatives considered

- **Lease length per job, set by the enqueuer**: rejected for now; nothing needed it,
  and it complicates the reaper's index.
- **Heartbeat from inside the handler** (`job.Heartbeat()` called by user code):
  catches hung handlers but makes every handler author responsible for liveness. The
  automatic goroutine was chosen; a handler-driven progress signal can be added later.
- **Worker table with per-process heartbeats** (`relay_workers`), reaping every job of
  a worker whose process heartbeat stopped: one heartbeat per process instead of per
  job. Rejected because it does not help with the partitioned-worker case: the reaper
  would release jobs whose handlers are still running, and nothing would tell the
  handlers to stop.

## Error handling

- The reaper's statement fails: logged at ERROR as
  `lease: reap pass failed: <error>` and retried on the next interval. Nothing is
  requeued twice, because each pass locks its rows with `SKIP LOCKED` and commits per
  batch.
- More than 500 expired leases: the reaper takes 500 per pass, oldest expiry first,
  and logs `lease: 500 expired leases this pass, more pending` at WARN so a mass
  worker loss is visible.
- A handler returns after its context was cancelled for a lost lease: its result is
  discarded. A success is not recorded, because the job may already be running on
  another worker, and recording it would hide that run's outcome.
- The heartbeat goroutine panics (it should not): recovered, logged, and treated as
  two consecutive failures, so the handler is cancelled.

## Operational guidance

- Long jobs need no special setting; they heartbeat for as long as they run. A job
  that runs for hours is fine as long as its process stays connected.
- A handler that blocks on a call without passing its context (a raw socket read, a
  driver without context support) cannot be stopped by a lost lease. This is the usual
  source of `relay_jobs_reaped_total` and of jobs running twice. Wrap such calls with a
  deadline taken from the context.
- During a database failover all heartbeats fail together. With the defaults, any
  failover longer than about 20 seconds cancels every running job on every worker; the
  jobs rerun after the database returns. This is intended: after such an outage
  nobody can tell which leases the new primary still has.
- Raising `lease_duration` shortens nothing and delays recovery after a crash. Lower
  it only if crash recovery must be faster than 40 seconds and the database is
  reliably fast.

## Testing

- Unit tests for the heartbeat state machine with a fake database: zero rows cancels
  immediately; one error does not; two errors in a row do; a success between errors
  resets the count.
- Database test: claim a job, stop its heartbeat goroutine, advance by waiting
  `lease_duration` (set to 2s in the test config), run the reaper, assert the job is
  `available` with `attempt = 1` and one error entry naming the worker.
- Database test: a job reaped 8 times ends `dead`.
- Database test: a completion after the lease was reaped matches no row and leaves
  the next attempt's state untouched.
- Process test: start `rjsched` with a handler that sleeps, `kill -9` the process,
  start a second one, assert the job runs on the second within 45 seconds.

## Rollout

Shipped 2026-03-30 in v0.6.0. Migration 0008 adds the running-lease index; no data
migration was needed, because the 214 stuck rows were reset before the release. The
first week in production reaped 37 jobs, all from one kind whose handler ignored its
context during a long HTTP call; fixing that handler brought the rate to near zero.
