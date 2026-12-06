---
title: A paused schedule keeps next_run_at frozen, and resuming applies its misfire policy
uuid: 47efe395-bfb4-47ac-918d-c304340cb875
summary: POST /v1/schedules/{name}/pause sets paused_at and leaves next_run_at in the past
  after a while, so resume runs it through misfire_policy; pass ?skip_missed=true to jump to
  the next future time instead.
created: '2026-07-06T08:44:15Z'
updated: '2026-07-06T08:44:15Z'
---
Pausing a schedule through `POST /v1/schedules/{name}/pause` (or
`rjctl schedule pause <name>`) sets `paused_at` and nothing else. The leader skips
paused rows, so `next_run_at` stays where it was.

On `POST /v1/schedules/{name}/resume`, the next tick sees a `next_run_at` in the past
and treats it exactly like downtime: `run_once` enqueues one job straight away, and
`catch_up` enqueues up to `catch_up_limit` jobs.

That surprised an operator who paused an hourly export for a day of maintenance and
got an immediate export on resume. Both behaviors are wanted at times, so resume takes
`?skip_missed=true` (`rjctl schedule resume --skip-missed`), which recomputes
`next_run_at` from now before clearing `paused_at`.

Pausing does not touch jobs already enqueued by the schedule; cancel those through
`POST /v1/jobs/{id}/cancel`.

## Read when

- pausing or resuming a schedule
- a job ran right after a schedule was resumed
