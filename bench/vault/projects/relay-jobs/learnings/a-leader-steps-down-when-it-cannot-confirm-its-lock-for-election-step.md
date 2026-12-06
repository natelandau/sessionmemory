---
title: A leader steps down when it cannot confirm its lock for election.step_down_after
uuid: 7fc589d0-0b7c-4668-b579-0cc643ec7cd0
summary: Every renew_interval (5s) the leader checks its lock connection with a ping; after
  step_down_after (15s) without a successful check it stops scheduling and exits leadership
  before another node could win.
created: '2026-03-12T15:06:31Z'
updated: '2026-03-12T15:06:31Z'
---
Holding an advisory lock needs no renewal, but the leader cannot tell from its own
side whether the connection is still alive. A network partition leaves the old leader
believing it holds the lock while Postgres has already dropped the session and a
second node has taken it.

So the leader runs `SELECT 1` on the lock connection every `election.renew_interval`
(default 5s). If no check succeeds for `election.step_down_after` (default 15s), it:

1. stops the schedule loop and the reaper,
2. closes the lock connection,
3. logs `elect: stepping down, lock unconfirmed for 15s`,
4. returns to candidate mode.

`step_down_after` must stay below Postgres's `tcp_keepalives_idle` plus the probes,
which is about 20s with the deployed settings. Otherwise the server could release the
lock to another node before the old leader notices. `rjsched` refuses a
`step_down_after` of 20s or more at start.

## Read when

- tuning election timings
- a partitioned node kept enqueueing scheduled jobs
