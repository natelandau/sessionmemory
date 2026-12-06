---
title: Dates listed in quality/calendar.toml suspend the row count check for one source
uuid: 5f47b8c6-be1f-4a46-bee2-e86a7124b870
summary: Vendors send small files on their holidays, which tripped the row count check; a calendar
  entry per source and date skips that check only, and the run is left out of the next week's
  baseline.
created: '2026-06-11T11:10:09Z'
updated: '2026-06-11T11:10:09Z'
---
On 2026-06-04 the prices vendor's office was closed and the file held only automatic
updates, 31 percent of a normal day. The row count check blocked `publish`.

`quality/calendar.toml` lists known quiet days per source:

```toml
[vendor_prices]
quiet_days = ["2026-06-04", "2026-12-24", "2026-12-25", "2026-12-31"]

[orders]
quiet_days = ["2026-12-25"]
```

On a quiet day the row count check is skipped and logs
`row_count suspended (quiet day 2026-06-04)`. Every other check (null rate, uniqueness,
freshness) still runs.

A run on a quiet day is not counted in the 7-run median, so a holiday does not lower
the next week's baseline.

Dates are in the source's own calendar, so `price_date`, not the run date. The file
for 2026-06-04 arrives in the run of 2026-06-05.

## Read when

- the row count check fails on a holiday
- adding a vendor's holiday list
