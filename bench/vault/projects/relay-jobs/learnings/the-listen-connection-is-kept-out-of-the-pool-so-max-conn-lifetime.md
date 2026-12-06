---
title: The LISTEN connection is kept out of the pool so max_conn_lifetime cannot recycle it
uuid: 19bad82e-4dd1-43ac-8db1-4e96539d7fa3
summary: Notifications sent while a listener reconnects are lost, and pool recycling every
  postgres.max_conn_lifetime (30m) closed the LISTEN session, so the listener owns a separate
  long-lived connection.
created: '2026-08-13T11:31:04Z'
updated: '2026-08-13T11:31:04Z'
---
`LISTEN` belongs to one session. Postgres does not queue notifications for a session
that does not exist yet, so anything sent while the listener is disconnected is gone.

The first implementation acquired the listener connection from the shared pool. The
pool closes connections older than `postgres.max_conn_lifetime` (default `30m`) so
load spreads after a failover, and it did so to the listener too. Every 30 minutes
there was a gap of 50 to 300 ms with no listener.

`internal/notify.Listener` now dials its own connection with the same DSN and keeps it
until it fails. On failure it reconnects with backoff (100ms doubling to 5s) and logs
`notify: listener reconnected after 3 attempts`. Right after reconnecting it wakes
every queue once, because something may have been missed.

The listener connects through `postgres.dsn`. PgBouncer in transaction mode does not
support LISTEN, so a pooled deployment sets `postgres.listen_dsn` to a direct address.

## Read when

- workers stop waking on enqueue
- changing pool lifetime settings
