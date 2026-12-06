---
title: Leader election breaks behind PgBouncer transaction pooling; use election.direct_dsn
uuid: f26a2842-aeeb-4a68-98f4-051798f7a625
summary: The leader's advisory lock is held by one session, and PgBouncer in transaction mode
  hands that session to other clients, so election connects with election.direct_dsn
  straight to Postgres.
created: '2026-03-05T17:22:13Z'
updated: '2026-03-05T17:22:13Z'
---
Leadership is `pg_try_advisory_lock(lock_key)` on one dedicated connection, held for
as long as the process is leader. A session-level advisory lock belongs to the server
session, not to the client.

Behind PgBouncer with `pool_mode = transaction`, the server session that took the lock
is returned to the pool after the statement and given to other clients. The lock then
looks held by whichever client is using that session, and a second `rjsched` could
take leadership on another server session the moment the first one was unassigned. In
staging this produced two leaders for about 40 seconds.

`internal/elect` now refuses a pooled connection. At start it runs `SHOW pool_mode`,
which only PgBouncer answers, and exits with:

```
elect: advisory lock requires a session-pooled connection; set election.direct_dsn
```

Set `election.direct_dsn` to a DSN that reaches Postgres directly (port 5432, not
6432). Workers and the admin API keep using `postgres.dsn` through the pooler.

## Read when

- two schedulers both claim to be leader
- deploying behind a connection pooler
