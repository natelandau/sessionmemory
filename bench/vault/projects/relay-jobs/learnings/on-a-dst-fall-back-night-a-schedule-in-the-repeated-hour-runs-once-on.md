---
title: On a DST fall-back night a schedule in the repeated hour runs once, on the first pass
uuid: ab2d7df9-5d9c-4ced-9b6a-9aa36ed25dfa
summary: When clocks go back, 01:30 happens twice; cronspec matches only the earlier instant,
  after "30 1 * * *" ran twice on 2026-11-01 in America/New_York.
created: '2026-11-02T14:55:12Z'
updated: '2026-11-02T14:55:12Z'
---
`cronspec` evaluates fields in the schedule's zone but computes `next` by stepping
through absolute time. On the night clocks fall back, local times from 01:00 to 01:59
occur twice, an hour apart in UTC. The stepper found 01:30 EDT, then an hour later
found 01:30 EST, and both matched.

On 2026-11-01 a `CRON_TZ=America/New_York 30 1 * * *` billing schedule ran twice and
sent duplicate invoices.

`cronspec.Schedule.Next` now remembers the wall-clock time of the previous match. A
candidate whose local wall clock equals the previous one, with a different UTC
offset, is skipped. Only the first (earlier) occurrence runs.

`@every` schedules are not affected: they work in absolute time and run every
interval through the change.

Test: `TestNextFallBack` in `cronspec_test.go`, with New York, London, and Sydney
dates.

## Read when

- a schedule ran twice on a daylight saving night
- changing how cronspec steps through time
