---
title: Periodic sync runs every sync.interval_minutes (30), and WorkManager never runs periodic work more often than every 15 minutes
uuid: fa06380b-85ec-46ed-aeea-402f22d3352c
summary: The unique periodic work fieldnote-sync-periodic uses the profile interval with a
  network constraint; values under 15 are raised to 15 by WorkManager itself, and Doze can
  delay a run well past the interval.
created: '2026-06-11T10:42:03Z'
updated: '2026-06-11T10:42:03Z'
---
`SyncScheduler.ensurePeriodic()` enqueues unique periodic work named
`fieldnote-sync-periodic` with `ExistingPeriodicWorkPolicy.UPDATE`, interval
`sync.interval_minutes` (default `30`), a flex window of 10 minutes, and
`NetworkType.CONNECTED`.

Things that surprised us:

- WorkManager silently raises any interval below 15 minutes to 15. A profile with
  `sync.interval_minutes = 5` logs `config: sync.interval_minutes 5 raised to the
  platform minimum 15` at start so nobody tunes a value that has no effect.
- The interval is a minimum, not a schedule. In Doze the phone batches work into
  maintenance windows, and a phone left in a vehicle overnight ran its first sync 3 h
  20 min after the previous one.
- `UPDATE` keeps the next run time when only the interval changes; `CANCEL_AND_REENQUEUE`
  would reset it and, on every app start, push the next run 30 minutes out.

Periodic sync is a backstop. The run that matters is the one-time sync after Submit
(see the expedited work learning), and the one on app start.

## Read when

- sync seems to happen less often than configured
- changing sync scheduling
