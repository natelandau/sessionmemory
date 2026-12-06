---
title: Stage DAG runner
created: '2026-01-05T10:00:00Z'
updated: '2026-01-08T09:30:00Z'
status: shipped
---
# Stage DAG runner

Run the pipeline as a directed acyclic graph of stages, declared in TOML, with each
stage in its own Kubernetes Job and all run state kept in the warehouse. Replace the
shell script that ran `python -m` commands in a fixed order and stopped at the first
error, leaving no record of which steps had finished.

## Goals

- A failed nightly can be resumed from the failed stage without repeating stages that
  succeeded.
- Independent stages (the four ingests, for example) run in parallel.
- One stage running out of memory or crashing affects that stage, not the run.
- Every run and stage attempt is recorded with timings and errors, queryable with SQL.
- A DAG with a cycle or a missing upstream is refused before anything runs.
- No external workflow service. The pipeline already depends on the warehouse and
  Kubernetes; adding a third system to operate for one nightly job is not worth it.

## Non-goals

- Scheduling. A Kubernetes CronJob starts `sluice run nightly` at 02:00 UTC.
- Dynamic DAGs generated at run time. The stage list is static per DAG file.
- Data passed between stages in memory. Stages exchange data through warehouse tables
  and small JSON outputs.
- A web UI. `sluice runs` and SQL are enough for one team.

## Design

### DAG files

One file per DAG under `dags/`. `dags/nightly.toml`:

```toml
[dag]
name = "nightly"
max_parallel = 4
stale_after = "3h"

[stages.ingest_orders]
kind = "ingest"
source = "orders"
retries = 2
retry_delay = "5m"
timeout = "60m"

[stages.validate_orders]
kind = "validate"
source = "orders"
needs = ["ingest_orders"]

[stages.publish]
kind = "publish"
needs = ["quality_fact_orders", "quality_fact_vendor_prices"]
```

Stage keys:

| Key | Default | Meaning |
| --- | --- | --- |
| `kind` | required | `sweep`, `ingest`, `validate`, `dedupe`, `load`, `quality`, `publish` |
| `needs` | `[]` | upstream stage names |
| `retries` | `0` | extra attempts after a failure |
| `retry_delay` | `"5m"` | wait between attempts |
| `timeout` | `dag.stage_timeout` (`"60m"`) | per attempt |
| `resources` | pod template default | memory, cpu, node pool |

Stage names are unique per DAG and match `^[a-z][a-z0-9_]{2,62}$`.

### Validation

`sluice_etl.dag.load_dag()` builds the graph and refuses:

- a cycle: `dag nightly: cycle ingest_orders -> dedupe_orders -> ingest_orders`,
- an unknown upstream: `dag nightly: stage load_orders needs missing stage dedupe_order`,
- a stage of kind `load` with no upstream `dedupe` or `validate` stage for the same
  source,
- an unknown key in a stage table (typos like `retires` would otherwise silently use
  the default).

Validation errors exit with code 2.

### Waves and parallelism

The runner computes waves: wave 1 holds stages with no upstream, wave N holds stages
whose upstreams are all in earlier waves. Within the limits of `dag.max_parallel`
(default 4), a stage starts as soon as all of its upstreams succeeded; waves are for
display, not barriers. The nightly DAG has 22 stages in 7 waves: `sweep_staging`;
four ingests; four validates; four dedupes; four loads; four quality stages; `publish`.

### Execution

The runner process is small (256 MiB) and does no data work. For each stage it creates
a Kubernetes Job from the `sluice-stage` pod template, running:

```
python -m sluice_etl.stage --run-id 20260106-0200 --stage ingest_orders
```

with the stage's `resources` applied. The runner watches the Job and reads the result
from `sluice_meta.stage_runs`, not from the pod's exit code alone, because a stage
that writes `succeeded` and then crashes during cleanup still succeeded.

A worker exit without a final state write (OOM kill, node loss) is recorded by the
runner as `failed` with `error = 'worker exited with code <n>'`.

For tests and local work, `--executor local` runs each stage in a subprocess on the
same machine instead of a Job.

### States

`sluice_meta.runs (run_id, dag, state, started_at, finished_at, trigger)` and
`sluice_meta.stage_runs (run_id, stage, state, attempt, started_at, finished_at,
error, outputs jsonb)`.

Stage states: `pending`, `running`, `succeeded`, `failed`, `skipped`,
`upstream_failed`. A stage becomes `upstream_failed` when any upstream ends `failed`
or `upstream_failed`. `skipped` is for stages a run was told to leave out
(`--only`, `--skip`).

Run ids are the UTC start time, `YYYYMMDD-HHMM`. A second run in the same minute gets
a `-2` suffix.

### Stage outputs

A stage may return a small JSON object, stored in `stage_runs.outputs` and readable by
downstream stages: the ingest stage's file list, the new watermark value, the staging
table name. Outputs over 64 KiB are refused with
`stage ingest_orders: outputs are 81 KiB, limit 64 KiB`. Larger data goes through
warehouse tables.

### One run per DAG

The run row is inserted first. A partial unique index allows one `running` row per
`dag`:

```sql
CREATE UNIQUE INDEX runs_one_running_per_dag
  ON sluice_meta.runs (dag) WHERE state = 'running';
```

A second start exits with code 3. The CronJob's `concurrencyPolicy: Forbid` is not
enough on its own, because it does not cover a run started by hand.

### Resume and stale runs

- `--resume`: reuse the newest failed run's id and run every stage not `succeeded`.
- `--resume-from <stage>`: rerun that stage and everything downstream of it.
- `--clear-stale`: mark a `running` run older than `dag.stale_after` as `failed`,
  together with its `running` stages, then start.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | every stage succeeded or was skipped on request |
| 1 | at least one stage failed |
| 2 | config or DAG error, or nothing to resume |
| 3 | the DAG is already running |

## Testing

- Unit tests of `load_dag()`: one table of valid and invalid DAG files with the
  expected error message for each, including cycles of length 1 (`needs` naming
  itself), 2, and 5.
- Wave computation for the nightly DAG file in the repository: 22 stages, 7 waves.
  The test reads the real file, so a DAG change that breaks the structure fails CI.
- Runner tests with `--executor local` and stub stages (`kind = "test_stub"`, enabled
  only when `SLUICE_TEST_STAGES=1`) that succeed, fail, sleep, or exit without writing
  a state:
    - a failure marks downstream stages `upstream_failed` and leaves parallel branches
      running to completion,
    - `max_parallel = 2` never has more than two stub stages `running` at once,
    - a stub that exits with code 137 without writing a state is recorded as
      `failed` with `worker exited with code 137`,
    - retries: a stub that fails once and then succeeds ends `succeeded` with
      `attempt = 2`, and the gap between attempts equals `retry_delay` on a fake clock.
- Guard tests against a real warehouse (`SLUICE_TEST_WAREHOUSE_DSN`): two concurrent
  `run` calls of one DAG, exactly one exits with code 3; two different DAGs both run.
- Resume tests: resume after a failure in wave 4 reruns only waves 4 to 7 stages that
  were not `succeeded`; `--resume` on a succeeded run exits 2.

## Rollout

The runner replaced the shell script on 2026-01-06 for the nightly DAG. The first
night ran 22 stages in 68 minutes. On 2026-01-07 a manual run overlapped the
scheduled one, which led to the one-run guard shipped the same day, followed by
`--resume` and `--clear-stale`.

## Operational notes

- `sluice runs --dag nightly --limit 10` lists recent runs with state and duration.
  `sluice runs show <run_id>` lists the stages with attempts and errors.
- A Job left behind by a runner that died is deleted by the next run's
  `sweep_staging` stage when its run is no longer `running`. Jobs carry the labels
  `sluice/run-id` and `sluice/stage`.
- Kubernetes keeps finished Jobs for 24 hours (`ttlSecondsAfterFinished: 86400`) so
  their pod logs can be read after a failed night. Pod logs are also shipped to the
  log store, where they are kept 30 days and found by the `sluice_run_id` field.
- The runner itself runs with `restartPolicy: Never`. A restarted runner would insert a
  second run row while the first is still `running`, hit the guard, and exit 3, which
  is harmless but confusing in the CronJob history.
- Changing `max_parallel` above 4 needs the warehouse connection budget checked first:
  each running stage holds up to 3 connections (data, metadata, and a COPY stream),
  and the `sluice_loader` role is limited to 20.
- When an attempt passes its `timeout`, the runner deletes its Job with
  `propagationPolicy: Foreground` and waits for the pod to be gone before starting the
  retry. Without the wait, two attempts of one ingest stage could download and stage
  the same file at the same time, and the later COPY would fail on the staging table
  the first one had already created. A timed-out attempt is recorded with
  `error = 'timed out after 60m'`.
