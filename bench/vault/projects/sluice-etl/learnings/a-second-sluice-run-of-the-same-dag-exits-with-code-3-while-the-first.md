---
title: A second sluice run of the same DAG exits with code 3 while the first is still running
uuid: 928766dd-0f43-4d47-b71a-b07d1f53e810
summary: The runner inserts a row into sluice_meta.runs with state running, and a partial unique
  index on dag allows only one such row, so an overlapping start fails fast with exit code 3
  instead of loading the same data twice.
created: '2026-01-07T11:02:18Z'
updated: '2026-01-07T11:02:18Z'
---
`sluice run nightly` claims the DAG by inserting its run row:

```sql
INSERT INTO sluice_meta.runs (run_id, dag, state, started_at)
VALUES ($1, $2, 'running', now());
```

Migration `0003_runs_guard.sql` adds the index that makes the insert fail when another
run of the same DAG is active:

```sql
CREATE UNIQUE INDEX runs_one_running_per_dag
  ON sluice_meta.runs (dag) WHERE state = 'running';
```

The runner catches the unique violation and exits with code 3 and this message:

```
run: dag nightly already running as run 20260107-0200 (started 02:00:04 UTC)
```

Exit codes: `0` success, `1` a stage failed, `2` config error, `3` DAG already
running. The CronJob treats 3 as a skipped tick, not a failure, so the alert only
fires on 1 and 2.

The guard lives in the warehouse, not in the CronJob, because `concurrencyPolicy:
Forbid` only covers scheduled starts. A manual `sluice run` from a laptop or a debug
pod would bypass it.

Different DAGs (`nightly`, `hourly_orders`) run side by side; the index is per `dag`.

## Read when

- a manual run exits with code 3
- two runs of the same DAG loaded duplicate data
