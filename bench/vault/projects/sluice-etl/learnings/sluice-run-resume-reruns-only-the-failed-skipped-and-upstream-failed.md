---
title: sluice run --resume reruns only the failed, skipped, and upstream_failed stages of the last run
uuid: 0129a951-b1ae-4d68-963d-0b9f69eb5a27
summary: Resume keeps the run_id of the last failed run and starts again from its failed stage, so
  the stages that already succeeded do not load their data a second time.
created: '2026-01-07T13:40:51Z'
updated: '2026-01-07T13:40:51Z'
---
Each stage writes its state to `sluice_meta.stage_runs (run_id, stage, state,
attempt, started_at, finished_at, error)`. The states are `pending`, `running`,
`succeeded`, `failed`, `skipped`, and `upstream_failed`.

`sluice run nightly --resume` looks up the newest run of `nightly`. If its state is
`failed`, the runner reuses its `run_id` and only schedules stages whose state is not
`succeeded`. A stage that succeeded is never run again in the same run, even if
its inputs changed since.

```
$ sluice run nightly --resume
resume: run 20260107-0200, 13 of 22 stages already succeeded
stage load_orders: pending -> running
```

If the newest run is `succeeded`, `--resume` exits with code 2 and
`resume: newest run of nightly (20260107-0200) succeeded, nothing to resume`. Start a
new run without the flag instead.

Resume is the default answer to a failed nightly. Starting a fresh run repeats every
ingest stage, which pulls the orders API again and costs about 40 minutes of the
rate limit budget.

`--resume-from <stage>` reruns that stage and everything downstream of it, even if they
succeeded. Use it after fixing data, not after a crash.

## Read when

- a nightly run failed halfway
- deciding between a fresh run and a resumed one
