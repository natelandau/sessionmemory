---
title: Incremental loads with source watermarks and overlap
summary: Set each watermark to the largest change time actually received from the source and
  re-request a fixed overlap window before it on every run, so changes the source shows late
  are still loaded.
created: '2026-03-02T09:00:00Z'
updated: '2026-07-13T15:00:00Z'
status: shipped
---
# Incremental loads with source watermarks and overlap

Base each incremental pull on the largest change time the pipeline has actually
received from the source, and re-request a fixed window before it on every run.
Replaces the run-start watermarks of 2026-02-09, which missed orders that the partner
made visible after their `updated_at`.

## Goals

- No row missed when the source makes changes visible late, up to a configured bound.
- Correctness that depends only on values the source sent, never on the runner's clock.
- A watermark that can never be ahead of the data in the warehouse.
- A watermark that never moves backwards on its own.
- Manual changes to a watermark leave an audit record.
- Backfills that cannot move the watermark the nightly run uses.

## Non-goals

- Change data capture from the partner's database. The partner offers only the HTTP
  API.
- Detecting deletes.
- SFTP sources. Their unit of progress is the file, tracked in
  `sluice_meta.ingested_files`.

## Background

The run-start design stored the time a run began. The partner's list endpoint reads
from a replica that lags the primary, and `updated_at` is stamped on the primary. An
order stamped at 01:59:12 and visible at 02:01 was missed by the run starting at
02:00:03, and by every run after it. Between 2026-01-02 and 2026-02-25, 1,359 orders
were missed this way (1,047 in January, 312 in February). A one-hour measurement
around 02:00 found a median lag of 9 seconds, p99 of 2 minutes 50 seconds, and a
maximum of 6 minutes 40 seconds.

## Design

### Settings

```toml
[sources.orders.watermark]
column = "updated_at"
precision = "1s"
overlap = "10m"
initial = "2026-01-01T00:00:00Z"
```

| Key | Default | Meaning |
| --- | --- | --- |
| `column` | required | source column that orders changes |
| `precision` | `"1s"` | resolution of that column |
| `overlap` | `"10m"` | how far before the watermark each pull starts |
| `initial` | required | starting point when no watermark exists |

`overlap` below `precision` is refused at start:

```
config: sources.orders.watermark.overlap 0s is below the 1s precision of updated_at
```

### Table

```sql
CREATE TABLE sluice_meta.watermarks (
  source     text NOT NULL,
  namespace  text NOT NULL DEFAULT 'live',
  value      timestamptz NOT NULL,
  run_id     text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, namespace)
);
```

`namespace` was added with backfills (2026-07-13). The nightly run reads and writes
`live` only.

### Pull window

```
updated_since = value - overlap
```

The ingest stage pages through the API from there (see the orders API learnings for
paging, cursor expiry, and rate limits). It tracks the largest `updated_at` among the
rows it hands to the load.

### New value

```
new_value = max(current_value, largest updated_at received)
```

The `max` matters on quiet nights: with no new changes, every row received is from the
overlap window, before the current watermark. Without it, each quiet run would move the
watermark back by up to the overlap.

Rows received from the overlap that are already loaded are dropped by the dedupe stage
on `(order_id, updated_at)`. An order changed again within the window has a new
`updated_at` and is a real update.

### When the value is written

The ingest stage does not write the watermark. It passes `new_value` to the load stage
through stage outputs. The load stage writes it in the same transaction that commits
the final load batch:

```sql
UPDATE sluice_meta.watermarks
SET value = $2, run_id = $3, updated_at = now()
WHERE source = $1 AND namespace = 'live';
```

Earlier batches are committed before it. A load that fails partway leaves part of the
range loaded and the watermark at the start of the range, and the next run pulls the
range again. That is the safe direction: the watermark can be behind the data, never
ahead of it.

### Manual changes

```
sluice watermark show [<source>]
sluice watermark set <source> <timestamp> --reason <text> [--namespace <ns>] [--yes]
```

`set` refuses to run without `--reason`, asks for confirmation when moving forward
(which skips data), and warns when moving back more than 31 days. Each change writes
`sluice_meta.watermark_audit (source, namespace, old_value, new_value, reason, set_by,
set_at)`. `set_by` is `SLUICE_ACTOR` or the shell's `USER`.

### Backfill namespaces

A backfill writes its progress under `backfill:<id>`. Code running inside a backfill
cannot write `live`:

```
watermark: backfill bf-0007 may not write namespace live
```

See the backfills spec for how ranges are split and resumed.

### Visibility lag metric

The ingest stage records, for each row first received in this run (not from the
overlap), `response_time - updated_at`, and exports the per-run p99 and max as
`sluice_source_visibility_lag_seconds{source, quantile}`. An alert fires when the max
exceeds 80 percent of the overlap. The overlap is a bound on lag; the metric shows how
close the source comes to it.

## Testing

- Fake orders API with a replica lag knob: an order with `updated_at` before the
  watermark becomes visible after a run read past it. With `overlap = 10m` and lag 7
  minutes it is loaded on the next run; with lag 11 minutes it is missed, and the test
  asserts the lag alert fires on the run that would have caught it.
- Quiet night: a run that receives only overlap rows leaves the watermark unchanged.
- Ties: 600 rows with the same `updated_at` second, split across two pages and two
  runs, all loaded exactly once.
- Failure in load batch 3 of 5: watermark unchanged; next run pulls the same window and
  the warehouse ends with every row once.
- Audit: `watermark set` without `--reason` exits 2; with it, one audit row with old and
  new values.
- Namespace guard: a backfill context writing `live` raises with the message above.
- Config: `overlap` below `precision` refused; `column` missing refused.

## Rollout

- 2026-02-26: hotfix for `orders` with a 10 minute overlap, as a separate watermark
  write after the load.
- 2026-02-27: `returns` moved to the same design. Re-pulled 2026-01-02 to
  2026-02-25, recovering 1,359 orders.
- 2026-03-04: the watermark write moved into the transaction of the load's last
  statement, and `sluice watermark` with the audit table.
- 2026-05-07: with batched loads, the write moved into the final batch's transaction.
- 2026-07-13: namespaces for backfills.

## Operational notes

- The overlap costs about one extra API page per run at current volume (about 300
  orders in 10 minutes of the night). Raising it to 30 minutes would add 3 or 4 pages.
  Raise it if the lag alert fires more than once a month.
- On the partner's month-end settlement run, every order of the closed month gets a
  new `updated_at`. The first-of-month pull is therefore about 6 million rows. The
  watermark design handles it; the load batching spec covers the warehouse side.
- If the partner ever restores its database from a backup, `updated_at` values can
  move backwards. The pull would then miss rows between the restored time and the
  watermark. The fix is a manual `watermark set` to the restore point with a reason,
  then a normal run; dedupe absorbs everything already loaded. The partner has agreed
  to announce restores in its status feed.
- The `hourly_orders` DAG pulls orders every hour for the operations dashboard. It
  uses its own namespace, `hourly`, and loads only `mart.fact_orders_intraday`, which
  is truncated each night after the nightly load succeeds. The two DAGs never share a
  watermark: an hourly run moving `live` forward would make the nightly run skip the
  rows the hourly run had already pulled into a different table.
- `sluice watermark show` prints each namespace with its age:

  ```
  source   namespace  value                 age     run
  orders   live       2026-07-13T01:59:40Z  13h02m  20260713-0200
  orders   hourly     2026-07-13T14:58:51Z  3m      20260713-1500
  returns  live       2026-07-13T01:57:02Z  13h05m  20260713-0200
  ```

  An alert, `SluiceWatermarkStale`, fires when a `live` watermark is older than 30
  hours, which is one missed nightly run plus margin. It is separate from the
  freshness quality check: a watermark can be stale while the table is fresh if only
  the overlap rows keep arriving.
- Clock of the runner: no longer part of correctness, but `response_time` in the lag
  metric is the runner pod's clock. A pod clock off by a minute shows up as a lag
  shifted by a minute, not as missed rows.
- `initial` is read only when no row exists for the source and namespace. Changing it
  later does nothing to a running source. Deleting the `live` row to restart a source
  from `initial` is refused by a trigger on the table; use `watermark set`, which
  leaves an audit row, instead.
