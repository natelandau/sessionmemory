---
title: Data quality checks
created: '2026-06-08T09:00:00Z'
updated: '2026-06-12T16:00:00Z'
status: shipped
---
# Data quality checks

Check each mart table after its load with a small set of declared rules, and let a
failed rule stop the dashboards from refreshing. Row-level validation stops bad rows;
these checks catch bad batches: a file half the usual size, a column that suddenly
went empty, a source that stopped arriving.

## Goals

- A batch that is valid row by row but wrong as a whole never reaches dashboards.
- Every check states its threshold in a file an analyst can read and change.
- One noisy check can be downgraded to a warning without code changes.
- Known quiet days (vendor holidays) do not page anyone.
- A missing delivery is noticed within a day even when nothing fails.

## Non-goals

- Anomaly detection with models or seasonality. A median and fixed thresholds are
  enough for four sources.
- Checks across tables (orders against returns). Possible later as a separate stage.
- Blocking the load itself. Checks run on loaded data; the mart tables are not
  rolled back.

## Design

### Checks library

`weirmark` is our check runner: it takes a table, a list of declared checks, and a
connection, runs each check as one SQL query, and returns results with the measured
value, the threshold, and pass or fail. It does not know about runs or stages; the
`quality_<table>` stage wraps it.

### Check files

`quality/<table>.yaml`:

```yaml
table: mart.fact_vendor_prices
source: vendor_prices
checks:
  - row_count: {drop_pct: 40}
    severity: block
  - null_rate: {column: unit_price, max: 0.001}
    severity: block
  - null_rate: {column: promo_code, max: 0.9}
    severity: warn
  - unique: {columns: [sku_key, price_date]}
    severity: block
  - freshness: {column: _loaded_at, max_hours: 26}
    severity: block
  - range: {column: unit_price, min: 0, max: 100000}
    severity: warn
```

Checks run on the rows of this run (`_run_id = $1`) unless stated otherwise.

| Check | Measures | Scope |
| --- | --- | --- |
| `row_count` | rows loaded vs median of last 7 successful runs | this run |
| `null_rate` | share of nulls in a column | this run |
| `unique` | duplicate key groups | whole table, last 14 days |
| `freshness` | age of the newest `_loaded_at` | whole table |
| `range` | rows outside min/max | this run |

### Row count baseline

```
fail if rows < median(rows of last 7 successful runs) * (1 - drop_pct / 100)
```

The median, not the previous run, so one unusual day does not become the baseline for
the next. Runs are counted only when their quality stage succeeded and the day was not
a quiet day. With fewer than 3 such runs, the check passes with
`baseline not ready (2 of 3 runs)`.

Only drops fail. A rise is reported in the stage output but never fails: rises have
been extra history from a vendor, which dedupe handles.

### Severity

- `warn`: the result is sent to the alert channel; the stage succeeds.
- `block`: the stage fails. `publish` needs every quality stage, so it becomes
  `upstream_failed`, and the materialized views keep their previous refresh.

All checks of a table run even when an earlier one fails, so one alert lists every
failure.

### Publish

`publish` runs `REFRESH MATERIALIZED VIEW CONCURRENTLY` for every `mart.mv_*` view, in
dependency order. Dashboards read only these views. Analysts who query `mart` tables
directly see loaded data whether checks passed or not; the channel topic says so.

### Quiet days

`quality/calendar.toml`:

```toml
[vendor_prices]
quiet_days = ["2026-06-04", "2026-12-24", "2026-12-25", "2026-12-31"]
```

On a quiet day, only `row_count` is skipped, and the run is left out of later
baselines. Dates are the source's own business date (`price_date` for prices), not
the run date.

### Overrides

`sluice run nightly --resume-from publish --skip-quality` publishes despite failed
checks. The override is written to the publish stage's `error` field as
`published with failed checks: quality_fact_vendor_prices (row_count)` so it shows in
run history.

### Alerts

Results go to `alerts.webhook_url` as one message per table per run:

```
quality fact_vendor_prices run 20260610-0200: 1 block, 1 warn
  BLOCK row_count 41,203 is 68% below median 128,770 (limit 40%)
  warn  null_rate promo_code 0.93 (max 0.9)
```

A table with only passing checks sends nothing.

### Alternatives considered

- **Previous run as the baseline.** Simpler, but the day after a holiday would compare
  against the holiday, and a 200 percent rise is then normal and a real drop the
  next week is hidden.
- **Mean of 7 runs.** One month-end run of 6 million orders moves a mean of seven
  nights of about 2,500 for a week. The median ignores it.
- **Checks inside the load transaction, rolling back on failure.** Loads commit in
  batches, so there is no single transaction to roll back, and an undone load would
  have to be repeated after the fix anyway. Blocking `publish` keeps dashboards correct
  without throwing work away.
- **A third severity that pages someone at night.** No dashboard is used before 07:00
  local time; a failure at 03:00 waits for the morning, and `--resume` fixes it in
  minutes. Alerts go to the team channel only.

## Testing

- Each check type against a fixture table: a passing case and a failing case, as one
  table-driven test per check, with the measured value asserted.
- Baseline: 7 prior runs with counts 100 to 130, a run of 50 fails at `drop_pct = 40`
  and 80 passes; a quiet-day run of 10 is excluded from the median of the next run;
  with 2 prior runs the check passes with `baseline not ready`.
- Severity wiring with `--executor local`: a `block` failure makes `publish`
  `upstream_failed` and the test view keeps its old contents; a `warn` failure leaves
  `publish` `succeeded`.
- `--skip-quality` publishes and writes the override text.
- Alert payload rendering: one test with one block and one warn, compared field by
  field (not as a string), so wording can change freely.

## Rollout

- 2026-06-01 to 2026-06-08: a prototype of every check, in `warn` mode, for `fact_vendor_prices` and
  `fact_orders`. Row count stayed within 15 percent of the median except on 2026-06-05
  (the file for 2026-06-04, a vendor holiday): 41,203 rows against 128,770.
- 2026-06-10: `row_count`, the `unit_price` null rate, `unique`, and `freshness` set to
  `block`. A staging test with a file cut to 20 percent of its rows failed the check
  and kept `mv_daily_margin` on its previous refresh.
- 2026-06-11: quiet days calendar.
- 2026-06-12: checks for `fact_inventory_snapshots` and `fact_returns`, warn mode for a
  week first.

## Operational notes

- Freshness at 26 hours: the nightly run starts at 02:00 and normally ends by 03:30.
  26 hours allows one slow night without alerting and still catches one missed night
  well before the second. It is also the check that notices a vendor who stopped
  writing marker files, since their data files are never taken and nothing errors.
- The `unique` check scans 14 days of the table, not only the run. It found the leading
  zero SKU duplicates of April again on its first day, in rows loaded before the
  `sku_key` fix that had not been merged.
- Thresholds in check files are reviewed with the analysts who own each dashboard.
  Changing a `block` to `warn` needs their agreement; the reverse does not.
- `weirmark` runs each check with `statement_timeout = '2min'`. The `unique` check on
  `fact_inventory_snapshots` came close to it (1m40s) and uses a 3-day scope there,
  set with `unique: {columns: [...], days: 3}`.
- A failed quality stage can be rerun alone after fixing data with
  `sluice run nightly --resume`. It reruns the failed quality stages and then `publish`;
  loads that already succeeded are not repeated.
- Check results are stored in `sluice_meta.quality_results (run_id, table_name,
  check_name, severity, passed, measured, threshold, detail jsonb)`, one row per check
  per run. The row count baseline reads its 7 prior values from this table, not from
  `stage_runs.outputs`, so changing a check file does not lose history. Results are
  kept 400 days, like the raw files, so a year of check history can be compared.
- A new table has no baseline for its first 3 runs and no freshness history. Add its
  check file in `warn` mode for at least a week before setting anything to `block`.
- The `range` check on `unit_price` (0 to 100000) is `warn` because the prices vendor
  sends a placeholder price of `99999.9999` for items on hold. Those rows are real and
  are filtered out by `mv_daily_margin` itself; the warning shows how many there were.
- `null_rate` thresholds are shares, not percentages: `max: 0.001` is one null in a
  thousand rows. A threshold above `1` is refused when the check file is loaded, since
  it was always a percentage typed by mistake:
  `quality/fact_orders.yaml: null_rate max 5 is above 1 (use a share, such as 0.05)`.
