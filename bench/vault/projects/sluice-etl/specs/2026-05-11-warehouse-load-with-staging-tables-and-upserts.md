---
title: Warehouse load with staging tables and upserts
created: '2026-05-11T09:00:00Z'
updated: '2026-05-21T10:30:00Z'
status: shipped
---
# Warehouse load with staging tables and upserts

Define how rows move from a run's staging table into the `mart` tables: one load
strategy per table, upserts in short committed batches, timeouts on every load session,
and a clear rule for what a failed load leaves behind. Written after the month-end
orders load of 2026-05-01 held row locks for 41 minutes.

## Goals

- No load holds a lock on a mart table for more than a few seconds at a time.
- A load waiting on someone else's lock gives up quickly and retries, rather than
  queueing every other reader behind it.
- A failed load can be resumed without repeating committed work, and inspected.
- Full-snapshot dimensions load in one switch, with no window where they are empty.
- Grants, views, and column comments survive every strategy.
- The SQL is plain Postgres: `COPY`, `INSERT ... ON CONFLICT`, `DELETE`, `ALTER TABLE`.
  No vendor-specific bulk loader.

## Non-goals

- Partition management. `fact_inventory_snapshots` may need it later.
- Loading into anything other than the one warehouse.
- Schema migrations of mart tables. Those run from `migrations/` before a release,
  never from a load.

## Design

### Staging tables

Ingest (or dedupe) creates `stg.<table>_<run_id>` as an `UNLOGGED` table with the
mart table's columns plus `_batch_no int`, `_line_no bigint`, and `_file_name text`,
and fills it with `COPY ... FROM STDIN`. `_batch_no` is assigned while copying:
`(row_number - 1) / load.batch_rows`.

Unlogged tables skip WAL, which makes the COPY about twice as fast, and they are
truncated by a warehouse crash or failover. A resume after a failover therefore finds
an empty staging table and fails with a message saying so; start a fresh run.

After a successful load, the load stage drops the staging table in its final
transaction. After a failure, the table stays for `load.keep_failed_staging_days`
(default `3`), and `sweep_staging`, the first stage of every nightly run, drops older
ones.

### Strategies

Set per table:

```toml
[tables.fact_orders.load]
strategy = "upsert"
key = ["order_id"]

[tables.fact_inventory_snapshots.load]
strategy = "insert_only"
key = ["snapshot_date", "location_id", "sku_key"]

[tables.dim_regions.load]
strategy = "swap"
grants = ["SELECT TO reporting_ro", "SELECT TO analyst"]

[tables.dim_products.load]
strategy = "replace"
```

| Strategy | SQL | For |
| --- | --- | --- |
| `upsert` | `INSERT ... ON CONFLICT (key) DO UPDATE` per batch | facts that change |
| `insert_only` | `INSERT ... ON CONFLICT (key) DO NOTHING` per batch | append-only facts |
| `swap` | build `<table>__new`, rename both in one transaction | full snapshots, no dependent views |
| `replace` | `DELETE` then `INSERT` in one transaction | full snapshots with dependent views |

### Batches

`upsert` and `insert_only` run one statement per `_batch_no`, each in its own
transaction. `load.batch_rows` defaults to `50000`, which commits in 2 to 4 seconds on
the warehouse. Measured on the 6.1 million row month-end orders load:

| batch_rows | total | longest lock hold |
| --- | --- | --- |
| one statement | 44 min | 44 min |
| 200000 | 41 min | 14 s |
| 50000 | 43 min | 4 s |
| 10000 | 52 min | 1 s |

The last committed batch is written to `stage_runs.outputs`, so `--resume` starts after
it. The watermark update (for incremental sources) runs in the final batch's
transaction.

Between batches, a mart table holds part of a run's rows. Dashboards do not see this:
they read materialized views refreshed by `publish` after all loads and quality checks.

### Session settings

Every load connection sets, at connect:

```sql
SET lock_timeout = '5s';          -- load.lock_timeout
SET statement_timeout = '10min';  -- load.statement_timeout
SET application_name = 'sluice/<run_id>/<stage>';
```

and the `sluice_loader` role has `idle_in_transaction_session_timeout = '2min'`, so a
pod that dies mid-batch does not leave a session holding row locks.

On SQLSTATE `55P03` (`lock_not_available`) the batch rolls back, waits
`load.lock_retry_delay` (`30s`), and retries, up to `load.lock_retries` (`3`) times.
Then the stage fails with the batch number. `sluice locks <table>` shows who holds
locks on a table.

### Swap

1. `CREATE TABLE mart.<t>__new (LIKE mart.<t> INCLUDING ALL)`.
2. `INSERT INTO mart.<t>__new SELECT ... FROM stg...`.
3. In one transaction: each `GRANT` in `load.grants` on `__new`, column comments,
   rename `<t>` to `<t>__old`, rename `__new` to `<t>`, drop `__old`.

Before step 1 the load checks `pg_depend` for views on the table and refuses:

```
load: swap refused for dim_products, 2 dependent views (v_products_current,
v_price_history); use strategy = "replace"
```

A view is bound to the table it was created on, not its name, so after a rename it
would read the old table, and dropping the old table would need `CASCADE`, which drops
the views. An earlier version used `CASCADE` and dropped two views on 2026-05-20.

The rename needs an `ACCESS EXCLUSIVE` lock on the table, held only for the rename
itself; `lock_timeout` applies.

### Replace

`DELETE FROM mart.<t>` and `INSERT ... SELECT` in one transaction. Readers see the old
rows until commit. Slower than swap (40 seconds against 13 for `dim_products`) and it
leaves dead rows for autovacuum, but views, grants, and comments are untouched.

### Exit and errors

| Error | Handling |
| --- | --- |
| `55P03` lock not available | batch retry as above |
| `57014` statement timeout | stage fails; a 10-minute batch means a bad plan |
| `23505` unique violation in `insert_only` | cannot happen (`DO NOTHING`); a violation on another unique index fails the stage |
| `40P01` deadlock | stage fails; stage `retries` applies |
| connection lost | stage fails; resume continues after the last committed batch |

## Testing

All load tests run against a real Postgres (`SLUICE_TEST_WAREHOUSE_DSN`), one schema
per test, marked `warehouse`.

- Batches: with `batch_rows = 4` and 10 rows, three commits; the watermark changes only
  in the third.
- Lock retry: a second connection holds `FOR UPDATE` on one row; with
  `lock_timeout = "100ms"` and `lock_retry_delay = "0s"` the load fails after 4 attempts,
  earlier batches stay committed; releasing the lock after attempt 2 lets it finish.
- Resume after a failure in batch 2 starts at batch 2.
- Swap: grants and comments present on the new table; a table with a view is refused
  with both view names; the old table is gone after success; a failing grant rolls the
  swap back and leaves the old table in place.
- Replace: a view on the table returns the new rows after commit.
- Idle in transaction: a session killed between `BEGIN` and `COMMIT` loses its locks
  within the role timeout (the test sets 1 second for its own role).

## Rollout

- 2026-05-07: batches, timeouts, lock retries, and `sluice locks` in production. The
  margin function's unneeded `FOR KEY SHARE` removed the same day.
- 2026-05-12: kept staging tables for failed runs, with the sweep.
- 2026-05-19: `dim_products` and `dim_regions` moved to `swap`.
- 2026-05-20: the swap dropped two views and lost `reporting_ro`'s grant on
  `dim_regions`. Views restored, swap refusal and `load.grants` added, `dim_products`
  moved to the new `replace` strategy.
- 2026-05-21: this spec updated to describe the four strategies.

## Operational notes

- The first month-end under batching is 2026-06-01: expect `load_orders` near 43 minutes
  and about 123 batches, with no dashboard gap.
- Each load stage holds three warehouse connections: data, metadata (stage state,
  watermark), and the COPY stream during staging. The `sluice_loader` role's connection
  limit is 20.
- When `sluice locks fact_orders` names a long-open analyst session, the warehouse
  administrators end it; the pipeline never terminates other sessions itself.
- Column comments come from contract field descriptions. The load stage rewrites them
  with `COMMENT ON COLUMN` after every swap and replace, from the contract, not from the
  old table, so a description changed in the contract reaches the warehouse on the next
  run without a migration.
- `insert_only` on `fact_inventory_snapshots` relies on the unique index over
  `(snapshot_date, location_id, sku_key)`. At about 1.2 million rows a night the index
  is the largest object in the warehouse after the table itself. If the table is ever
  partitioned by `snapshot_date`, the key must keep `snapshot_date` first so each
  partition can carry its own unique index.
- `swap` is refused while a backfill or another run holds a staging table for the same
  mart table, since both would try to build `<table>__new`. The check reads
  `stg` table names; the error is
  `load: swap of dim_regions blocked, stg.dim_regions_20260520_0915 exists`.
