---
title: Per-queue rate limits
summary: Enforce a per-queue rate_limit such as 200/s across all replicas with a reservation
  in Postgres for each time window, and stop claiming when the reservation fails.
created: '2026-11-16T10:00:00Z'
updated: '2026-11-18T17:00:00Z'
status: draft
---
# Per-queue rate limits

Cap how many jobs per second a queue starts across the whole deployment, so a queue
that calls a rate-limited partner API stays under that API's limit no matter how many
replicas run.

## Goals

- A configured rate such as 200 jobs per second per queue, enforced across all
  replicas together.
- Correct while replicas scale up and down or shut down.
- No more than one extra database round trip per claim on rate-limited queues, and
  none on queues without a limit.
- Visible: operators can see when a queue is being held back by its limit.

## Non-goals

- Limits per kind or per payload field (per tenant). Possible later on the same
  mechanism with a different key, but out of scope.
- Smoothing within a second. A queue may start its whole second's budget in the first
  few milliseconds.
- Adapting the rate to 429 responses automatically. Handlers can `Snooze` on 429.
- Limiting jobs in flight. `workers.concurrency` already does that.

## Background

The `webhooks` queue calls a partner that returns 429 above 200 requests per second.
Today the only lever is `workers.concurrency`, which limits jobs in flight. With
short jobs, 16 replicas times 16 concurrency can start several thousand jobs per
second. The webhook handlers snooze on 429, which keeps them correct but wastes
claims and spreads latency.

## Design (proposed)

### Configuration

```toml
[queues.webhooks]
rate_limit = "200/s"
```

Accepted forms: `<n>/s` and `<n>/m`. A per-minute limit is enforced as one-minute
windows. `rate_limit` on a queue the replica does not serve is ignored. Parse errors
are fatal at start: `queues.webhooks: rate_limit "200 per s" must look like 200/s or
1000/m`.

### Rejected first idea: a token bucket per replica

Each replica would take `limit / replicas`. The share is wrong whenever the replica
count changes, a replica that is shutting down or idle holds a share nobody uses, and
replicas do not know the count without another coordination mechanism. Rejected.

### Shared window counter

A table of fixed windows:

```sql
CREATE TABLE relay_rate_windows (
  queue        text NOT NULL,
  window_start timestamptz NOT NULL,
  used         int NOT NULL,
  PRIMARY KEY (queue, window_start)
);
```

Before claiming on a rate-limited queue, the fetch loop reserves up to `want` slots
(its free concurrency) in the current window:

```sql
INSERT INTO relay_rate_windows AS w
VALUES ($1, date_trunc('second', now()), LEAST($2, $3))
ON CONFLICT (queue, window_start) DO UPDATE
SET used = w.used + LEAST($2, $3 - w.used)
WHERE w.used < $3
RETURNING used;
```

`$2` is `want`, `$3` the limit. When the window is already full, the conditional
update matches nothing and no row returns: the loop got 0 slots. Otherwise the loop
needs the number granted, not the new total. The prototype gets it by running the
statement in a CTE together with a read of the row's previous `used`, and returns
`new_used - old_used`. Whether that is clearer than a small PL/pgSQL function is open.
The loop then claims at most the granted number of jobs.

When the window is full, the loop sleeps until the next window boundary plus a random
0 to 20 ms, instead of waiting for `poll_interval`.

### Unused reservations

If a loop reserved 16 slots and claimed 9 jobs (not enough available), the 7 unused
slots are not returned. Under low load the real rate can fall below the cap. Returning
slots would need a second statement per claim; under load, where the limit matters,
reservations are nearly always used. Accepted.

### Cleanup

Windows older than 1 minute are deleted by the leader's pruner, in the same batched
style as job retention. The table stays at a few hundred rows.

### Hot row

Every replica updates the same row for the current second of a queue. In the
prototype at 200 per second across 16 replicas, the reservation added about 0.4 ms per
claim, and lock waits on the row were under 1 ms at p99. A limit in the thousands per
second with many replicas would make this row a bottleneck. If that is ever needed,
split the window into N sub-rows keyed by `replica_hash % N` with `limit / N` each.

### Metrics

- `relay_rate_limited_total{queue}`: fetch loop iterations that found the window full.
- `relay_rate_window_used{queue}`: gauge of the last reservation's `used`.

## Open questions

1. Burst: should a queue be allowed to borrow unused capacity from the previous
   window? The partner's limit is a sliding one-second window, so borrowing could
   exceed it. Current answer: no borrowing.
2. Should the claim and the reservation be one statement? It would remove a round
   trip, but the claim query is already the most complex statement in the system and
   is guarded by a plan test.
3. Interaction with priorities: a full window holds back priority 0 jobs too. Probably
   correct, since the partner limit does not care about priority.
4. Should notifications for a rate-limited queue be ignored while its window is full?
   Today a woken loop would just find the window full and sleep, costing one statement
   per replica per notification.

## Alternatives considered

- **Limit through concurrency alone**: setting `workers.concurrency` so that
  concurrency divided by average job duration equals the target rate. Breaks as soon
  as job duration changes, which for a partner API is exactly when the limit matters
  (fast 429 responses make jobs shorter and the rate higher).
- **A leader-issued token stream**: the leader hands out start permits through a
  table or notifications. Centralizes the decision but makes every rate-limited claim
  depend on the leader being up and adds a hop to every claim.
- **A sliding-window log** (one row per started job, counted over the last second):
  exact, but one insert per job and a count per claim. At 200 per second that is 200
  extra writes per second for a limit that a fixed window meets within 3%.
- **Delaying at enqueue** (assign `run_at` slots at enqueue so the queue is already
  spaced): works for steady load but not for jobs reaped or retried, which get their
  own `run_at`, and it breaks priorities.

## Error handling (proposed)

- The reservation statement fails: the fetch loop does not claim and retries after
  `poll_interval`. Failing closed keeps the partner's limit; a database problem already
  stops claims anyway.
- The clock: `date_trunc('second', now())` is the database's clock, so replicas agree
  on window boundaries without comparing their own clocks, in line with the lease
  rule.
- A limit changed in config while running takes effect on the next window of each
  replica after its config reload; for up to one window, replicas with the old and the
  new value may each grant against their own number. The `SIGHUP` reload therefore
  logs `queues.webhooks: rate_limit changed from 200/s to 180/s`.

## Testing (planned)

- 16 fetch loops against one queue with `rate_limit = "200/s"` for 10 minutes, with
  an unlimited supply of no-op jobs: assert no one-second window starts more than 200
  jobs and the average is above 190. The prototype held within 3%.
- Window rollover: a loop that reserved in second N and claims in second N+1 must not
  exceed the limit of N+1 (it does not reserve again for the same claim).
- Parse tests for `rate_limit` forms and errors.
- A queue without `rate_limit` must issue no statements against
  `relay_rate_windows`; asserted by counting statements in a test pool.

## Prototype measurements

From the `rate-windows` branch, staging, 16 replicas, `webhooks` limited to 200/s,
10 minutes with a backlog of 500,000 no-op jobs:

| Measure | Result |
| --- | --- |
| Mean jobs started per second | 194.1 |
| Highest one-second window | 200 (never exceeded) |
| Lowest one-second window | 171 |
| Added latency per claim, p50 / p99 | 0.4 ms / 0.9 ms |
| Row lock wait on the window row, p99 | 0.8 ms |
| `relay_rate_limited_total` rate | about 14 per second (loops finding a full window) |

The lowest windows came from unused reservations at window boundaries, which is the
cost accepted under "Unused reservations".

## Rollout (planned)

Behind config only; queues without `rate_limit` are unaffected. Migration 0016 creates
the table. First user: `webhooks` at 180/s, leaving headroom under the partner's 200.
The prototype lives on the `rate-windows` branch.
