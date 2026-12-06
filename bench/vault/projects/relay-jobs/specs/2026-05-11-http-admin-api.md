---
title: HTTP admin API
created: '2026-05-11T09:00:00Z'
updated: '2026-07-06T10:00:00Z'
status: shipped
---
# HTTP admin API

Give operators and tools a way to inspect and act on jobs and schedules without a
database login. Every `rjsched` replica serves a small JSON API; `rjctl` becomes a
client of it.

## Goals

- List and filter jobs, see one job with its error history, retry a dead job, cancel
  a pending one, and enqueue a job by hand.
- List schedules; trigger, pause, and resume one.
- Health and readiness probes that suit Kubernetes and do not amplify a database
  outage.
- Operators need no database credentials.
- Fast enough to page through millions of dead jobs.

## Non-goals

- A web UI. Dashboards read metrics, not this API.
- Fine-grained authorization. There is one admin token; holders can do everything.
- Editing a job's payload. Cancel and enqueue a new one.
- Serving the API from only the leader. Any replica answers any request.

## Design

### Listener

`admin.listen`, default `127.0.0.1:7341`. Binding to all interfaces requires setting
it explicitly (Kubernetes uses `0.0.0.0:7341`). `admin.read_timeout` 10s,
`admin.write_timeout` 30s, maximum request body 1 MiB.

### Authentication

Every route except `/healthz` and `/readyz` requires `Authorization: Bearer
<token>`. The token is read once at start from `admin.token_file`. There is no
`admin.token` key: `rjsched.toml` is often committed, and a secret key in it would be
committed with it.

Start-up checks on the token file, each fatal with exit code 2:

- unreadable: `admin: cannot read token file /etc/rjsched/admin.token: permission denied`
- mode allows group or others: `admin: token file /etc/rjsched/admin.token is mode
  0644, want 0600 or stricter`
- shorter than 32 bytes after trimming whitespace: `admin: token is 12 bytes, want at
  least 32`

Kubernetes secrets mount with mode 0644 unless `defaultMode: 0400` is set; the check
was added before the first production deploy for that reason. Comparison uses
`crypto/subtle.ConstantTimeCompare`. A failed check returns 401 with
`{"error": "unauthorized"}` and no detail; failures are counted in
`relay_admin_auth_failures_total`. Rotating the token needs a restart.

### Routes

| Method and path | Purpose |
| --- | --- |
| `GET /v1/jobs` | List jobs; filters `state`, `queue`, `kind`, `cursor`, `limit` |
| `GET /v1/jobs/{id}` | One job with payload and `errors` |
| `POST /v1/jobs` | Enqueue; body mirrors `EnqueueParams` |
| `POST /v1/jobs/{id}/retry` | Move a `dead` or `cancelled` job to `available` with `attempt = 0` |
| `POST /v1/jobs/{id}/cancel` | Move a `scheduled` or `available` job to `cancelled` |
| `GET /v1/schedules` | List schedules with `next_run_at` and `paused_at` |
| `POST /v1/schedules/{name}/trigger` | Enqueue one run now |
| `POST /v1/schedules/{name}/pause` | Stop enqueueing |
| `POST /v1/schedules/{name}/resume` | Resume; `?skip_missed=true` skips missed runs |
| `GET /v1/status` | Leader, replica list, queue depths |
| `GET /healthz`, `GET /readyz` | Probes |

`POST /v1/jobs` returns 201 for a new job and 200 with `"duplicate": true` when a
pending job with the same unique key exists (added with unique jobs in June).

Cancelling a `running` job is refused with 409 `job 4821 is running; it can only be
cancelled before it starts`. A cancel would have to reach the worker holding it, and
there is no channel for that; clearing the lease would make the heartbeat fail and
stop the handler within 10 seconds, which was judged too surprising for a "cancel".

Retrying a job resets `attempt` to 0 and keeps `errors`, so the history shows both the
original failures and the retry.

### Paging

List routes return `{"jobs": [...], "next_cursor": "..."}`. The cursor is base64 of
the last row's `(run_at, id)` and the query is a keyset scan,
`WHERE (run_at, id) > ($1, $2) ORDER BY run_at, id LIMIT $3`. An empty `next_cursor`
means the end. Clients must treat the cursor as opaque.

`limit` defaults to 50; above 500 the request fails with 400
`{"error": "limit 2000 exceeds maximum 500"}`. The first draft used `offset`; page
400 of dead jobs took 6 seconds on a table with 2 million dead rows and held a pool
connection for all of it. Offset is not accepted.

Listing by `state=dead` uses the index `relay_jobs_dead_idx ON relay_jobs (run_at, id)
WHERE state = 'dead'`, added in migration 0012 for this API.

`/v1/schedules` pages on `name` with the same cursor shape.

### Probes

- `/healthz`: 200 when the main loops (election, worker pool, admin server) have each
  reported within 30 seconds. No database access. A version with a database ping made
  Kubernetes restart every pod repeatedly during a 4-minute failover, which slowed
  recovery.
- `/readyz`: 200 when migrations are done and `SELECT 1` through the pool answers
  within 1 second. Otherwise 503 with a reason: `migrating`, `database`, or (since
  graceful shutdown) `shutting_down`.

Readiness does not depend on leadership.

### Errors

All errors are JSON `{"error": "<message>"}` with a status: 400 for validation, 401
for auth, 404 for unknown ids or names (`job 99999 not found`), 409 for state
conflicts, 503 when the database is unreachable. Messages name the value and the
expected condition, for example `state "deadd" is not one of scheduled, available,
running, succeeded, failed, dead, cancelled`.

### rjctl

`rjctl` calls this API. Address and token from `RJCTL_ADDR` and `RJCTL_TOKEN_FILE`,
then `~/.config/rjctl/config.toml`. Commands:

- `rjctl status`
- `rjctl jobs list [--state] [--queue] [--kind] [--limit] [--all]`; `--all` follows
  cursors to the end.
- `rjctl jobs show <id>`, `rjctl jobs retry <id>...`, `rjctl jobs cancel <id>...`
- `rjctl enqueue --kind K [--queue Q] [--payload JSON|@file|-] [--run-at T]
  [--priority P] [--unique-key K] [--max-attempts N] [--dry-run]`
- `rjctl schedule list|trigger|pause|resume <name>`; `resume --skip-missed`.

`rjctl jobs retry` with many ids sends one request per id, at most 8 at a time, and
prints a summary line `retried 120 of 123 jobs (3 not dead)`.

### Audit log

Every request that changes state (all `POST` routes) writes one INFO line to the
`rjsched` log with the route, the target, the client address, and the outcome, for
example:

```
admin: POST /v1/jobs/4821/retry from 10.4.2.17 -> 200 (dead -> available)
```

The token is never logged, and payloads are logged only as their byte length. There
is no separate audit table; the log pipeline keeps these lines for 90 days.

### Rate limiting the API

None inside `rjsched`. Bulk operations through `rjctl` are limited to 8 concurrent
requests on the client side, and the API's own database work per request is a single
indexed statement. A runaway script could still exhaust the pool; the admin API uses
a separate small pool (`admin.max_conns`, default 4) so it cannot starve workers.

### Request IDs

Each response carries `X-Request-Id`, taken from the request header if present (at
most 64 characters, else replaced) or generated. The id appears in the audit line and
in any error log for that request, so an operator can match a failed `rjctl` call to
server logs.

## Alternatives considered

- **gRPC**: better typed clients, but operators wanted `curl`, and the payloads are
  small.
- **Leader-only API**: avoids nothing, since every route is a plain database read or
  write that any replica can do.
- **mTLS instead of a token**: the clusters have no client certificate distribution
  yet. The token can be replaced later without changing routes.

## Testing

- Handler tests with `httptest` and a test schema for every route, including each
  error status.
- Auth tests: missing header, wrong token, token of the right length differing in the
  last byte, token file with mode 0640, token of 31 bytes.
- Paging test: 2,345 jobs listed with `limit=100` visit every id exactly once across
  24 pages, while jobs are inserted concurrently with `run_at` in the past.
- Probe test: `/healthz` stays 200 while the test Postgres is paused with
  `pg_ctl` stop, and `/readyz` returns 503 `database` within 2 seconds.
- `rjctl` tests run the CLI against an in-process server.

## Rollout

Shipped 2026-05-20 in v0.8.0. `rjctl` lost its direct database mode in the same
release; operators were moved off database credentials over the following week. Pause
and resume were added 2026-07-06 together with `skip_missed`.
