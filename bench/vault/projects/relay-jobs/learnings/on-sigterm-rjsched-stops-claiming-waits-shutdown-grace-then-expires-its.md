---
title: On SIGTERM rjsched stops claiming, waits shutdown_grace, then expires its own leases
uuid: 67701fbc-2570-4023-8db0-30a8ebe90bb8
summary: Shutdown stops fetching at once, lets running handlers finish for workers.shutdown_grace
  (25s), cancels the rest, and sets their lease_expires_at to now() so another node picks them
  up within a reap cycle.
created: '2026-10-14T16:20:30Z'
updated: '2026-10-14T16:20:30Z'
---
The shutdown sequence in `cmd/rjsched/main.go`:

1. On `SIGTERM` or `SIGINT`, stop every fetch loop and stop listening for
   notifications. `/readyz` starts returning 503 with reason `"shutting_down"`.
2. If leader, release the advisory lock so another node can take over during the
   wait instead of after it.
3. Wait up to `workers.shutdown_grace` (default `25s`) for running handlers to return.
4. Cancel the contexts of handlers still running, with cause
   `relayjobs.ErrShuttingDown`, and wait 2 more seconds.
5. For every job still held, run
   `UPDATE relay_jobs SET lease_expires_at = now() WHERE lease_owner = $1 AND state = 'running'`.

Step 5 was added because a cancelled job otherwise sat with a valid lease for up to
30 seconds after the process was gone. Expiring the lease hands it to the reaper on
the next pass. The attempt still counts.

A second `SIGTERM` during the wait skips straight to step 4.

## Read when

- changing shutdown behavior
- jobs pause for 30 seconds during deploys
