---
title: The row count check compares a load with the median of the last 7 successful runs and fails below 60 percent
uuid: 4830b047-a06f-4daf-8876-a18585500026
summary: quality.row_count_drop_pct (40) is measured against a trailing median rather than the
  previous run, so one unusual day does not shift the baseline; a load with fewer than 60 percent
  of the median rows fails the check.
created: '2026-06-10T13:20:38Z'
updated: '2026-06-10T13:20:38Z'
---
The `quality_<table>` stage runs `weirmark` checks after each load. The row count
check:

```
rows_loaded < median(rows of last 7 successful runs) * (1 - row_count_drop_pct / 100)
```

With the default `row_count_drop_pct = 40`, a load below 60 percent of the median
fails:

```
quality fact_vendor_prices: row_count 41,203 is 68% below median 128,770 (limit 40%)
```

The baseline is the median of 7 runs, not the previous run, so a single bad day
does not become the next day's baseline. Runs where the check was suspended or the
stage failed do not count.

Fewer than 3 earlier runs means no baseline yet; the check passes and logs
`baseline not ready (2 of 3 runs)`.

Only drops are checked. A sudden rise is usually a vendor sending extra history,
which dedupe absorbs.

## Read when

- the row count check fails
- tuning row_count_drop_pct for a source
