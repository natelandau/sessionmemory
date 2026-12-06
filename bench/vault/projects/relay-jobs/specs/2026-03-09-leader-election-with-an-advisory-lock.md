---
title: Leader election with an advisory lock
summary: Elect the leader with a Postgres session-level advisory lock held on a dedicated
  connection, which Postgres releases when the session ends, so no node's clock decides who
  leads.
created: '2026-03-09T11:00:00Z'
updated: '2026-07-02T10:00:00Z'
status: shipped
---
# Leader election with an advisory lock

Replace the lease-row election with a Postgres session-level advisory lock held on a
dedicated connection. The lease row trusted node clocks and produced two leaders for
four minutes in staging; an advisory lock has no expiry to compute and is released by
Postgres when the holder's session ends.

## Goals

- At most one leader, independent of clock drift between nodes.
- Handover within 10 seconds of a leader process exiting, and within 25 seconds of a
  leader being cut off from the network.
- A leader that may have lost its lock stops leader work before another node could
  start it.
- A deployment mistake that would break the guarantee (a transaction pooler in the
  path) is refused at start, not discovered in production.
- Operators can see who is leader from `rjctl status` and from SQL.

## Non-goals

- Leader election across databases or regions.
- Fencing every leader write with a term number. The schedule tick's compare-and-set
  on `last_enqueued_for` covers the one write where a duplicate matters.
- Leader-only workers. Every replica runs workers regardless of leadership.

## Background

The lease-row design (spec of 2026-01-20) kept `relay_leader (holder, term,
expires_at)` and had each node compute "now" from its own clock. On 2026-03-04 a
staging node 23 seconds fast saw the current lease as permanently expired and took
over, while the real leader took four minutes to notice it had lost the row. Both ran
the schedule tick, and every schedule fired twice in that window.

## Design

### Lock

The leader holds `pg_advisory_lock` on key `election.lock_key`, default
`0x52454c41` (1380271169, the bytes "RELA"). Keys are database-wide, so two clusters
sharing a database must configure different keys. The key must fit in a signed
32-bit integer so the same value works with the two-key lock functions.

### Connection

Election uses one dedicated connection, never a pooled one, dialed from
`election.direct_dsn` (falling back to `postgres.dsn`). It sets
`application_name = 'rjsched/<hostname>'` so the holder is identifiable in
`pg_stat_activity`.

A session-level advisory lock belongs to a server session. Behind PgBouncer in
transaction or statement mode, a client's statements run on whichever server session
is free, so the lock would be held by a session other clients use and a second
candidate could be handed that same session and "acquire" it. At start, election
runs `SHOW pool_mode`. Postgres rejects that statement; PgBouncer answers it. If the
answer is `transaction` or `statement`, start fails:

```
elect: advisory lock requires a session-pooled connection; set election.direct_dsn
```

`session` mode is accepted.

### Candidate loop

Every `election.renew_interval` (default 5s), a candidate runs
`SELECT pg_try_advisory_lock($1)`. It never blocks. On `true` the node becomes leader:
it logs `elect: became leader (lock 1380271169)`, increments
`relay_leader_transitions_total`, and starts leader work under a new context.

### Leader loop and step-down

The lock needs no renewal, but the leader cannot see from its side whether Postgres
still considers its session alive. Every `renew_interval` it runs `SELECT 1` on the
election connection with a timeout of `renew_interval`. If no check has succeeded for
`election.step_down_after` (default 15s), it:

1. cancels the leader context, which stops the tick, promotion, reaper, and pruner;
2. closes the election connection;
3. logs `elect: stepping down, lock unconfirmed for 15s`;
4. returns to the candidate loop after one `renew_interval`.

Postgres releases the lock of a vanished client when TCP keepalive gives up. With
the deployed server settings (`tcp_keepalives_idle = 10`,
`tcp_keepalives_interval = 3`, `tcp_keepalives_count = 3`) that is about 19 seconds.
`step_down_after` must stay below that, so the old leader always stops before any
other node can take the lock. `rjsched` refuses `step_down_after >= 20s` at start:

```
election: step_down_after 25s must be below 20s
```

Leader work checks `ctx.Err()` before each write, not once per loop iteration, so a
process paused by the OS (a long GC stop, `SIGSTOP`, a VM migration) does no leader
writes after it resumes with an expired confirmation.

### Voluntary release

On graceful shutdown the leader calls `pg_advisory_unlock` before waiting for its
workers, so another replica takes over during the shutdown wait. (Implemented with
the graceful shutdown spec.)

### Visibility

- `rjctl status` reads the holder from `pg_locks` joined with `pg_stat_activity` on
  `locktype = 'advisory' AND objid = lock_key` and prints its `application_name`. When
  the holder belongs to another schema it prints
  `leader: none (lock held by pid <pid> on another schema)`.
- Metric `relay_leader_present`, 1 on the leader and 0 elsewhere, summed across
  replicas. The alert fires when the sum is 0 for 2 minutes.
- Start-up log: `elect: candidate for lock 0x52454c41 on schema public`.

### Configuration

```toml
[election]
direct_dsn = "postgres://relay@db-primary:5432/relay"
lock_key = 0x52454c41
renew_interval = "5s"
step_down_after = "15s"
```

### Schema

Migration 0006 drops `relay_leader`. Nothing else in the schema changes.

## Alternatives considered

- **Fix the lease row in place**: compute expiry with `now()` in SQL and step down on
  the first lost renew. This fixes the clock bug, but the design remains a hand-written
  lock with a guessed lease length, and a dead leader still blocks for a full lease.
- **`pg_advisory_xact_lock` inside a long transaction**: holds the lock only while
  a transaction is open, which would keep an idle transaction open for the whole
  term and block vacuum. Rejected.
- **An external coordination service**: a new stateful dependency for one lock. The
  project's premise is Postgres only.
- **Deriving the lock key from the schema name**: renaming the schema would change the
  key and allow two leaders during the rename. An explicit key is clearer.

## Error handling

- Election connection fails to dial: the candidate logs at WARN and retries every
  `renew_interval`. A permanently broken `direct_dsn` therefore means no leader, not a
  crash; the `relay_leader_present` alert covers it. (This is how staging ran without
  a leader from 2026-06-25 to 2026-07-01 after a password rotation.)
- `pg_try_advisory_lock` returns an error: treated as `false`.
- The leader's `SELECT 1` times out: counts as an unconfirmed check, not an immediate
  step-down.

## Testing

All election tests use `testschema.LockKey(t)` for a random key, since advisory locks
are shared across the parallel tests' schemas.

- Two candidates, one database: exactly one becomes leader; kill it; the other leads
  within 6 seconds.
- Fault-proxy tests in `internal/elect/faultproxy_test.go` put a TCP proxy between the
  leader and Postgres:
    - Close the connection: handover in 1 to 6 seconds.
    - Black-hole packets: the leader steps down at 15 seconds; Postgres frees the lock
      at about 19; the other candidate leads at about 20. The test asserts the
      intervals never overlap.
    - Pause the leader for 30 seconds: on resume it performs no leader write.
- A PgBouncer test runs only when `RELAY_TEST_PGBOUNCER_DSN` is set and asserts the
  start-up refusal message for transaction mode and acceptance for session mode.
- Config tests for the `step_down_after` ceiling and the int32 key range.

## Operational notes

- Forcing a handover: `rjctl leader release` asks the current leader through the
  admin API to unlock and stay a non-candidate for `election.release_hold` (default
  30s), so another replica takes over. Used before maintenance on the leader's node.
- Terminating the leader's backend with `pg_terminate_backend` also forces a handover
  and is safe: the old leader's next `SELECT 1` fails and it steps down within
  `step_down_after`, while the lock is already free.
- A primary failover drops every session, including the lock. Expect one handover of
  5 to 30 seconds; schedules missed in that window are handled by the misfire policy.
- Each replica holds one connection outside the pool for election. Count it when
  sizing `max_connections`: replicas times one, plus pool sizes.

## Rollout

Shipped 2026-03-05 to staging and 2026-03-09 to production in v0.5.0, with
`election.direct_dsn` pointing at the primary on port 5432 in both. The load-test
cluster, which shares the staging database, was given `lock_key = 0x52454c42` on
2026-03-10 after it never elected a leader. Over the following eight months the
`relay_leader_transitions_total` counter rose only on deploys and one primary
failover, with no recorded overlap.
