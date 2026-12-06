---
title: relayjobs.Snooze reschedules without using an attempt, up to retry.max_snoozes
uuid: b197c730-1719-40d8-8070-f76371a3da74
summary: Returning relayjobs.Snooze(d) sets run_at to now + d and leaves attempt unchanged,
  but the 51st snooze of one job dead-letters it with "snoozed 51 times, limit is 50".
created: '2026-04-22T13:58:44Z'
updated: '2026-04-22T13:58:44Z'
---
`relayjobs.Snooze(5 * time.Minute)` is for "not yet" rather than "failed": waiting on
another system, outside a business-hours window. The worker:

- sets `state = 'available'`, `run_at = now() + 5 minutes`,
- decrements `attempt` back to its value before the claim,
- increments `snoozes`.

Because snoozes never use an attempt, a job that snoozes forever would never finish.
`retry.max_snoozes` (default 50) bounds it. Past the limit the job goes to `dead`
with:

```
snoozed 51 times, limit is 50
```

A snooze shorter than 1s is raised to 1s so a handler returning `Snooze(0)` cannot
spin a worker.

Snoozed jobs do not count in `relay_jobs_failed_total`; they have their own counter,
`relay_jobs_snoozed_total`.

## Read when

- a job should wait on something without counting as a failure
- a job died with a snooze limit message
