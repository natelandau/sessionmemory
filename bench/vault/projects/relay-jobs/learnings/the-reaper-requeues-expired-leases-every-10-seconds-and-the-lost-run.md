---
title: The reaper requeues expired leases every 10 seconds and the lost run counts as an attempt
uuid: 9bc2e8f5-0242-4dbc-bd59-f637b0f1ecf2
summary: Only the leader runs the lease reaper; it moves running jobs whose lease_expires_at
  passed back to available with a backoff delay, and the attempt the crashed worker used is
  not refunded.
created: '2026-03-30T14:11:26Z'
updated: '2026-03-30T14:11:26Z'
---
`internal/lease.Reaper` runs on the leader every `workers.reap_interval` (default
10s). It selects up to 500 rows with `state = 'running' AND lease_expires_at < now()`
and for each one:

- sets `state = 'available'` if `attempt < max_attempts`, else `dead`,
- sets `run_at` with the same backoff the retry policy uses,
- appends `{"error": "lease expired", "worker": <lease_owner>}` to `errors`.

The attempt is not refunded. A job that crashes its worker (out of memory, panic in a
cgo call) would otherwise loop forever, taking a worker down each time. With the
default `max_attempts = 8` it ends up `dead` and visible in the admin API instead.

Reaped jobs show in metrics as `relay_jobs_reaped_total{queue=...}`. A rising rate
usually means handlers ignore their context or workers are being OOM-killed.

## Read when

- jobs reappear after a worker crash
- reading relay_jobs_reaped_total
