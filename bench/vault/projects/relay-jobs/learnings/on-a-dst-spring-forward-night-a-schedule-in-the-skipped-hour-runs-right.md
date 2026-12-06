---
title: On a DST spring-forward night a schedule in the skipped hour runs right after the gap
uuid: 0d2bc955-f714-438c-9015-6771dcfa99c6
summary: Local 02:30 does not exist when clocks jump from 02:00 to 03:00, so cronspec runs such
  a schedule at 03:00 that day instead of skipping it, which is what classic cron does.
created: '2026-11-03T09:17:46Z'
updated: '2026-11-03T09:17:46Z'
---
This is the opposite case to the fall-back fix and was checked at the same time. On
the spring-forward night, local times from 02:00 to 02:59 do not exist. A plain
stepper never finds a match for `30 2 * * *` and moves on to the next day, so the job
silently skips one day a year.

`cronspec` treats a day whose matching wall-clock time falls in the gap as matching at
the first instant after the gap. `CRON_TZ=Europe/Berlin 30 2 * * *` ran at 03:00 CEST
on 2026-03-29.

This applies only to fixed hour and minute fields. A schedule with an hour range or
step like `*/15 2 * * *` gets no runs in the missing hour, since each slot is its own
time and none exists.

The rule is in `cronspec.resolveGap`, tested by `TestNextSpringForward`.

Schedules in `UTC`, the default `scheduler.timezone`, never meet either case.

## Read when

- a daily job did not run on a daylight saving night
- reviewing how cronspec handles missing local times
