---
title: A run stuck in running after its pod was killed is cleared with --clear-stale once dag.stale_after has passed
uuid: 9b5c2e3e-c707-43be-a34f-7c3e3d313e48
summary: A killed runner never marks its run failed, so the guard index blocks every later run;
  sluice run --clear-stale marks it failed only when started_at is older than dag.stale_after
  (3h by default).
created: '2026-01-07T15:55:02Z'
updated: '2026-01-07T15:55:02Z'
---
When the node under the runner pod is drained or the pod is OOM-killed, the process
gets no chance to update `sluice_meta.runs`. The row stays `running` and every later
start exits with code 3.

```
$ sluice run nightly --clear-stale
clear-stale: run 20260106-0200 started 26h ago (stale_after 3h), marked failed
run: starting 20260107-0915
```

The flag refuses a run younger than `dag.stale_after` (default `"3h"`) and exits 3
as usual. The nightly DAG takes about 70 minutes on a normal day and 2h10m at
month end, so 3 hours leaves room for a slow run without letting a dead one block the
next night.

Stage rows of the cleared run that were `running` become `failed` with
`error = 'cleared as stale'`. That makes `--resume` work on the cleared run
afterwards.

Never delete the row by hand. The cleared row keeps the run in history, and
`--resume` needs it.

## Read when

- every run exits with code 3 but nothing is running
- a runner pod was evicted or killed
