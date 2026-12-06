---
title: '@every intervals are anchored to the schedule''s created_at, not to process start'
uuid: ab580184-98b3-4736-a3bc-d8d7c096e4e1
summary: An @every 15m schedule fires at created_at plus whole multiples of 15 minutes, so
  restarting rjsched or failing over the leader does not shift the run times.
created: '2026-02-20T14:31:07Z'
updated: '2026-02-20T14:31:07Z'
---
The first `@every` implementation computed the next run as "now plus the interval"
each time the leader loaded the schedule. Every restart and every leader failover
pushed the series later, and a deploy loop could starve a schedule entirely.

`cronspec.Every.Next(after)` now computes from the anchor stored in
`relay_schedules.anchor_at`, which is set to `created_at` on insert:

```
next = anchor + ceil((after - anchor) / interval) * interval
```

So a schedule created at 10:07 with `@every 15m` runs at 10:22, 10:37, and so on,
regardless of when the leader came up.

Changing the interval through the admin API resets `anchor_at` to the time of the
change. Editing the row directly does not, which gives a surprising first run; use the
API.

## Read when

- @every jobs drift after restarts
- editing a schedule's interval
