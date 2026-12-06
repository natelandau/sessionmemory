---
title: /readyz returns 503 while migrations run; /healthz never touches Postgres
uuid: 7105164b-a99d-4025-80d9-57038314d480
summary: Readiness fails until migrations finish and the pool answers a ping within 1s;
  liveness only checks that the process loop is running, so a database outage never gets
  pods restarted in a loop.
created: '2026-05-15T15:40:29Z'
updated: '2026-05-15T15:40:29Z'
---
The admin listener serves two unauthenticated probes:

- `GET /healthz` returns 200 if the main goroutines (schedule loop or candidate loop,
  worker pool, admin server) have each reported in the last 30 seconds. It runs no
  query.
- `GET /readyz` returns 200 only if migrations have completed and `SELECT 1` through
  the pool answers within 1s. During migrations it returns 503 with body
  `{"ready": false, "reason": "migrating"}`; while Postgres is unreachable the reason
  is `"database"`.

An earlier `/healthz` also pinged Postgres. During a 4-minute database failover,
Kubernetes restarted every pod several times, and the restarts themselves slowed
recovery because each new process re-ran the migration check. Keeping liveness free
of the database fixed that.

Readiness does not depend on leadership. Every replica serves the admin API and runs
workers, so a non-leader is just as ready.

## Read when

- configuring Kubernetes probes for rjsched
- pods restart during a database outage
