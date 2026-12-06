---
title: Loads upsert in transactions of load.batch_rows rows so dashboard refreshes are never blocked for long
uuid: 0ac204e9-005c-42dd-851b-7cdf29c3f49e
summary: One upsert of 6.1 million rows held row locks on mart.fact_orders for 41 minutes and stalled
  the dashboard refresh; batches of 50000 rows, each committed on its own, keep every lock under
  a few seconds.
created: '2026-05-06T18:40:27Z'
updated: '2026-05-06T18:40:27Z'
---
The load stage moves rows from `stg.<table>_<run_id>` into `mart.<table>` with:

```sql
INSERT INTO mart.fact_orders AS t (...)
SELECT ... FROM stg.fact_orders_20260506_0200
WHERE _batch_no = $1
ON CONFLICT (order_id) DO UPDATE SET ...
WHERE excluded._source_updated_at >= t._source_updated_at;
```

Each `_batch_no` holds `load.batch_rows` rows (default `50000`) and commits in its own
transaction.

Before batching, the month-end orders load ran as one statement over 6.1 million rows.
Its row locks blocked `REFRESH MATERIALIZED VIEW CONCURRENTLY mart.mv_daily_margin`,
which the dashboard refresh runs every 15 minutes, for 41 minutes.

A 50000-row batch commits in 2 to 4 seconds on the current warehouse. Halving it made
the whole load 20 percent slower without a visible effect on the refresh.

Partial loads are visible between batches. That is acceptable because the
`publish` stage, not the load, is what dashboards wait for.

## Read when

- a load blocks other warehouse queries
- tuning load speed
