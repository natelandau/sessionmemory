---
title: Graceful shutdown
created: '2026-10-12T09:00:00Z'
updated: '2026-10-15T12:00:00Z'
status: shipped
---
# Graceful shutdown

Stop an `rjsched` replica so that its running jobs either finish or are handed to
another replica at once, instead of waiting 30 to 40 seconds for their leases to
expire.

## Goals

- During a rolling deploy, no job waits more than a few seconds because its replica
  stopped.
- Leadership moves before the old leader's shutdown wait, not after it.
- Handlers get a fixed grace period to finish.

## Non-goals

- Checkpointing a handler's progress. A cancelled job restarts from the beginning.
- Draining a replica without stopping it.

## Design

On `SIGTERM` or `SIGINT`:

1. Stop every fetch loop and the listener. `/readyz` returns 503 `shutting_down`.
2. If leader, cancel leader work and `pg_advisory_unlock`, so another replica becomes
   leader within one `renew_interval`.
3. Wait up to `workers.shutdown_grace` (default `25s`) for handlers to return.
   Results that arrive are completed normally.
4. Cancel remaining handlers with cause `relayjobs.ErrShuttingDown`; wait 2 seconds.
5. `UPDATE relay_jobs SET lease_expires_at = now() WHERE lease_owner = $1 AND state =
   'running'`, then log `shutdown: released N leases`.
6. Flush the completer, close pools, exit 0.

A second signal jumps to step 4. Step 5 hands jobs to the reaper on its next pass; the
attempt still counts.

### Deployment requirement

`terminationGracePeriodSeconds >= preStop sleep + shutdown_grace + 5`. With the chart
defaults (5s `preStop`, 25s grace) that is 35; the chart sets 40, derived from
`shutdownGrace` rather than configured separately. The Kubernetes default of 30 killed
pods during step 3 in staging. `rjsched` cannot check this itself; a missing
`shutdown: released` line at the end of a pod's log is the sign.

## Testing

- Process test: a handler sleeping 60s; send `SIGTERM`; assert the job is claimable by
  another process within `shutdown_grace + reap_interval + 3s`.
- Process test: a leader receives `SIGTERM`; a second process becomes leader before
  the first exits.

## Rollout

Shipped 2026-10-15 in v0.13.0 with the chart change. Deploy-time pickup waits fell
from 30 to 40 seconds to under 1 second.
