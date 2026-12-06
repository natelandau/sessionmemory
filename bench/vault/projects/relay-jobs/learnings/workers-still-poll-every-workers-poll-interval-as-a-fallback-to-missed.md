---
title: Workers still poll every workers.poll_interval as a fallback to missed notifications
uuid: 3ea97e43-b5cc-4a42-b02d-3e960cc3e0dc
summary: With LISTEN/NOTIFY on, poll_interval went from 500ms to 5s instead of being removed,
  because a lost notification would otherwise leave a job waiting until the next enqueue on
  its queue.
created: '2026-08-14T09:52:36Z'
updated: '2026-08-14T09:52:36Z'
---
Before notifications, each worker pool polled every `workers.poll_interval` (500ms),
backing off to `workers.max_poll_backoff` (5s) when the queue was empty. That was
about 30 claim queries a second across a 16-replica deployment doing nothing.

With notifications the default `poll_interval` is `5s` and the backoff is disabled.
Polling stays because a notification can be lost: the listener reconnecting, a job
whose `run_at` was promoted by the scheduler tick on another node, or a job reaped
back to `available`.

Worst-case pickup latency is therefore `poll_interval` when a notification is missed
and about 5 to 20 ms when it arrives.

Setting `workers.listen = false` returns to the old behavior with the old 500ms
interval; `rjsched` warns if `listen = false` and `poll_interval` is above 1s, since
that combination makes every job wait seconds.

## Read when

- tuning job pickup latency
- turning notifications off
