---
title: LISTEN/NOTIFY wakeups for workers
created: '2026-08-10T09:00:00Z'
updated: '2026-08-14T13:00:00Z'
status: shipped
---
# LISTEN/NOTIFY wakeups for workers

Wake idle workers through Postgres notifications when a job becomes available, instead
of relying on polling alone. Cuts pickup latency from hundreds of milliseconds to
milliseconds and removes most empty claim queries.

## Goals

- p99 pickup latency (enqueue commit to handler start) under 100 ms for jobs that are
  due at enqueue.
- Fewer claim queries than polling at idle.
- A missed notification delays a job by a bounded time, never indefinitely.
- No change to the claim protocol; notifications are hints, claims stay the only way
  to get a job.
- Works when services connect through PgBouncer in transaction mode.

## Non-goals

- Delivering job data through notifications.
- Per-queue channels.
- Notifying for jobs whose `run_at` is in the future at enqueue.

## Background

Measured before the change on production (16 replicas, 3 queues each):

- p50 pickup 240 ms, p99 4.6 s (queues backed off to 5s when a job arrived).
- About 30 claim queries per second in the day, 70% returning no rows.

The webhooks team needs p99 under 100 ms for partner callbacks. Polling faster would
make the empty-claim load worse.

## Design

### Notifying

Enqueue of a job that is due now runs, in the insert transaction:

```sql
SELECT pg_notify('relay_jobs', $1)  -- $1 is the queue name
```

Only the queue name. The first prototype sent a JSON object with the job id and
payload. Postgres requires a notification payload below 8000 bytes, so a 12 KB job
failed its whole enqueue with `ERROR: payload string too long`. A notification also
cannot hand out a job: every listener receives it, and they must still claim with
`SKIP LOCKED`.

Notifications are delivered only after the sending transaction commits, so a woken
worker always finds the row, and a rolled-back enqueue sends nothing.

Postgres folds identical channel and payload pairs within one transaction into one
notification. A bulk enqueue of 5,000 jobs on one queue sends one notification.

Other senders:

- The leader's promotion tick sends one notification per queue it promoted rows into.
- The reaper sends one per queue at the end of a pass that requeued jobs (added
  2026-12-03; until then reaped jobs waited for the fallback poll).

### Listening

Each replica runs one `internal/notify.Listener`:

- dials its own connection with `pgx.Connect`, never from the pool;
- runs `LISTEN relay_jobs`;
- dispatches each notification to the fetch loop of that queue, if this replica serves
  it, through a channel of capacity 1 (a pending wakeup absorbs more wakeups);
- drops notifications for queues it does not serve.

The connection is kept outside the pool because the pool closes connections older
than `postgres.max_conn_lifetime` (30m) to rebalance after failovers. When the
listener used a pooled connection, every 30 minutes it was closed, and notifications
sent during the 50 to 300 ms before `LISTEN` ran again were lost. Postgres does not
queue notifications for a session that is not listening.

On any connection failure the listener reconnects with backoff from 100 ms doubling
to 5 s and logs `notify: listener reconnected after N attempts`. After every
successful `LISTEN`, including the first, it wakes every queue's fetch loop once,
since notifications may have been missed.

### Pooled deployments

`LISTEN` belongs to a server session, so it cannot work through PgBouncer in
transaction mode. The listener connects with `postgres.listen_dsn`, falling back to
`election.direct_dsn`, then `postgres.dsn`. It checks `SHOW pool_mode` as election
does and refuses a transaction-pooled connection:

```
notify: LISTEN requires a session-pooled connection; set postgres.listen_dsn
```

Each replica therefore holds two connections outside the pool (election and
listener). With 16 replicas that is 32 direct connections.

### Fetch loop

A fetch loop claims when woken or when `workers.poll_interval` elapses, whichever is
first. After a claim that returned as many jobs as it asked for, it claims again
immediately, so one wakeup drains a large batch.

With `workers.listen = true` (default), `poll_interval` defaults to `5s` and
`max_poll_backoff` is ignored. The fallback poll catches what notifications miss:

- retries written to `available` with a future `run_at`;
- notifications lost while the listener reconnected, beyond the wake-all on reconnect;
- any bug in the notification path.

With `workers.listen = false`, polling works as before with `poll_interval = 500ms`
and backoff to 5s. `rjsched` warns if `listen = false` and `poll_interval` is above
1s: `workers: listen is off and poll_interval is 5s; jobs may wait up to 5s`.

### Fan-out cost

Every replica wakes for every notification on a queue it serves. With 16 replicas, one
job causes up to 16 claims, 15 of them empty. This is still far below the polling
load. Per-queue channels would let Postgres filter, but channel names are identifiers
limited to 63 bytes while queue names are free text, and building `LISTEN` statements
from queue names invites quoting bugs. Revisit if replica counts grow past about 50.

### Configuration

```toml
[postgres]
listen_dsn = "postgres://relay@db-primary:5432/relay"
max_conn_lifetime = "30m"

[workers]
listen = true
poll_interval = "5s"
```

### Metrics

- `relay_job_pickup_seconds{queue}`: histogram, enqueue commit to handler start.
- `relay_notify_received_total{queue}`: notifications received, including dropped.
- `relay_notify_reconnects_total`: listener reconnects.

## Error handling

- `pg_notify` fails inside an enqueue transaction: the enqueue fails with it, since
  they share the transaction. With only a queue name as payload this has not been
  observed; the 8000 byte limit cannot be reached by a queue name, which is limited to
  40 characters.
- The notification queue in Postgres fills (8 GB by default) because a listener
  session stopped reading: Postgres then fails `NOTIFY` and therefore enqueues. The
  listener reads continuously on its own goroutine and never blocks on dispatch (the
  capacity-1 channel drops a wakeup that is already pending), so a slow fetch loop
  cannot cause this. `relay_notify_queue_usage`, sampled from
  `pg_notification_queue_usage()` by the leader every 15s, is alerted above 0.1.
- The listener cannot connect at start: `rjsched` starts anyway, logs
  `notify: listener unavailable, polling every 5s` at WARN, and keeps retrying in the
  background. Jobs are picked up by the fallback poll meanwhile.

## Operational notes

- To confirm notifications work, compare `relay_notify_received_total` with
  `relay_jobs_enqueued_total` on a queue during a quiet period: the ratio should be
  near 1 for single enqueues and lower for bulk enqueues.
- To see listeners from SQL: `SELECT pid, application_name FROM pg_stat_activity
  WHERE query = 'LISTEN relay_jobs'`. Each replica shows one row with
  `application_name = 'rjsched-listen/<hostname>'`.
- Turning notifications off for one replica during debugging is safe:
  `workers.listen = false` on that replica only. The others keep notifying.

## Alternatives considered

- **Faster polling** (100 ms): about 150 empty claims per second across the deployment
  at idle, for p99 around 120 ms. Worse on both counts.
- **Job data in the notification**: payload limit, and no claim semantics.
- **A notification per job**: no benefit over per-queue, and loses the transaction
  folding that makes bulk enqueues cheap.

## Testing

- `TestNotifyAfterCommit`: enqueue inside an open transaction, hold it 500 ms, assert
  no notification arrives before commit; a rolled-back enqueue sends none.
- `TestListenerReconnect`: kill the listener's backend with `pg_terminate_backend`,
  assert reconnect, the log line, and one wakeup of every queue.
- `TestListenerOutsidePool`: set `max_conn_lifetime` to 1s and assert the listener's
  backend pid stays the same over 5 seconds.
- Coalescing load test: 50,000 jobs in 50 transactions of 1,000 produce 50
  notifications and are all picked up within 1.8 seconds by 16 replicas.
- Staging soak, 24 hours at 50 jobs per second on `webhooks`: pickup p50 7 ms, p99
  21 ms, max 140 ms; zero listener reconnects; night-time claim rate fell from about
  3 per second to about 10 per minute.

## Rollout

Shipped 2026-08-14 in v0.11.0 with `workers.listen = true` by default. Production set
`postgres.listen_dsn` to the primary's direct address before the upgrade, because
without it the start-up check refuses to run behind PgBouncer. The webhooks team's p99
target was met in the first week (p99 24 ms).
