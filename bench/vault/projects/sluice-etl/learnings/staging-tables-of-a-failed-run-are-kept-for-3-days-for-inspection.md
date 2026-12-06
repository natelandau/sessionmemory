---
title: Staging tables of a failed run are kept for 3 days for inspection
uuid: 56dd4b5f-2857-4bc0-a7f9-4487233e885d
summary: A successful load drops stg.<table>_<run_id> at once, while a failed one keeps it for
  load.keep_failed_staging_days (3) so the rows that broke the load can be queried; a daily
  sweep drops the rest.
created: '2026-05-12T09:50:44Z'
updated: '2026-05-12T09:50:44Z'
---
Staging tables are `UNLOGGED` and named `stg.<table>_<run_id>`, for example
`stg.fact_orders_20260511_0200`. They are filled with `COPY` by the ingest or dedupe
stage and read by the load stage.

- Load succeeded: the load stage drops the table in its last transaction.
- Load failed: the table stays. `sluice staging list` shows it with its age.
- The `sweep_staging` stage, first in every nightly run, drops staging tables of failed
  runs older than `load.keep_failed_staging_days` (default `3`).

`--resume` reuses the existing staging table of the run it resumes, so resuming
within 3 days skips the ingest of that table.

Because the tables are unlogged, a warehouse crash or failover truncates them. A
resume after a failover finds them empty and fails with
`load fact_orders: staging table stg.fact_orders_20260511_0200 is empty`; run without
`--resume` in that case.

## Read when

- inspecting the rows of a failed load
- the stg schema is growing
