---
title: A worker cancels the job's context after two failed heartbeats in a row
uuid: c927452f-7858-4783-b86c-f3233c0c5f60
summary: With lease_duration 30s and heartbeat_interval 10s, two failed heartbeats leave about
  10 seconds of lease, so the worker cancels the handler's context with ErrLeaseLost before
  another worker can claim the job.
created: '2026-03-27T09:33:48Z'
updated: '2026-03-27T09:33:48Z'
---
Each running job has a heartbeat goroutine that extends the lease every
`workers.heartbeat_interval` (default 10s) by `workers.lease_duration` (default 30s).
The extension is conditional:

```sql
UPDATE relay_jobs SET lease_expires_at = now() + $2::interval
WHERE id = $1 AND lease_owner = $3 AND state = 'running';
```

Zero rows updated means the lease was already lost (reaped or cancelled); the worker
cancels the context immediately with cause `relayjobs.ErrLeaseLost`.

A failed statement (timeout, connection error) is counted. After two failures in a
row the worker cancels with the same cause, because by then roughly 10 seconds of
lease remain and the handler must stop before the reaper hands the job to someone
else. A handler that ignores its context keeps running anyway; that is the main way a
job still runs twice.

Config check at start: `heartbeat_interval` must be at most a third of
`lease_duration`, or `rjsched` exits with
`workers: heartbeat_interval 15s must be <= lease_duration/3 (10s)`.

## Read when

- a handler sees context canceled with ErrLeaseLost
- changing lease or heartbeat settings
