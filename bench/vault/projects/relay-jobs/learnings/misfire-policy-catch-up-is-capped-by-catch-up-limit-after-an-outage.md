---
title: misfire_policy catch_up is capped by catch_up_limit after an outage enqueued 10080 runs
uuid: 372b266b-2ed5-473a-8b94-5c0b44f509aa
summary: A schedule that missed runs while no leader was up runs each missed time under
  catch_up, but at most scheduler.catch_up_limit (default 10) of the most recent ones; skip
  and run_once are the other policies.
created: '2026-07-02T13:26:57Z'
updated: '2026-07-02T13:26:57Z'
---
When the leader finds a schedule whose `next_run_at` is in the past by more than one
interval, it applies the schedule's `misfire_policy` (default from
`scheduler.misfire_policy`, which defaults to `run_once`):

- `skip`: enqueue nothing for the missed times and move to the next future time.
- `run_once`: enqueue one job for the latest missed time.
- `catch_up`: enqueue one job per missed time, oldest first.

`catch_up` had no bound at first. A staging cluster sat without a leader for a week
because of an expired database password, and on recovery a `* * * * *` schedule
enqueued 10,080 jobs in one tick, which then hit a rate-limited API all at once.

`scheduler.catch_up_limit` (default 10) now keeps only the most recent N missed
times. The skipped count is logged as
`schedule cleanup_tmp: misfire catch_up enqueued 10 of 10080 missed runs` and added
to `relay_schedule_misfires_total`.

Each enqueued catch-up job carries `scheduled_for` in its metadata so a handler can
tell which slot it covers.

## Read when

- choosing a misfire policy
- a burst of scheduled jobs after downtime
