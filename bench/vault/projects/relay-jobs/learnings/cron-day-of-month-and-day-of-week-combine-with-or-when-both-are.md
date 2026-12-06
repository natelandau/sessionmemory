---
title: Cron day-of-month and day-of-week combine with OR when both are restricted
uuid: 6ba29cd2-a9bf-482c-abf8-6b173ce0cba0
summary: In cronspec, "0 9 1 * MON" means the 1st of the month or any Monday, as in
  classic cron; the first parser used AND and ran the job only on Mondays that fell on the
  1st.
created: '2026-02-12T16:48:19Z'
updated: '2026-02-12T16:48:19Z'
---
Classic cron has an odd rule: if both the day-of-month and day-of-week fields are
restricted (neither is `*`), a time matches when either field matches. If only one is
restricted, that one alone decides.

The first version of `internal/cronspec` applied both fields with AND. A schedule
`0 9 1 * MON` meant to run "on the 1st and every Monday" ran about twice a year.

`cronspec.Schedule.matchDay` now checks `domStar` and `dowStar`, set at parse time
from whether the field text was exactly `*`. Note that `*/1` counts as restricted for
this rule, as it does in classic cron, so `0 9 */1 * MON` runs every day.

The test table in `cronspec_test.go` has cases for all four combinations.

## Read when

- a schedule with both day fields runs too rarely or too often
- changing day matching in the cron parser
