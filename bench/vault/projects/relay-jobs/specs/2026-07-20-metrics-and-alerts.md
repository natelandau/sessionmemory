---
title: Metrics and alerts
created: '2026-07-20T09:00:00Z'
updated: '2026-08-14T13:00:00Z'
status: shipped
---
# Metrics and alerts

Name the metrics `rjsched` exports and the alerts every deployment should run, after a
week without a leader in staging went unnoticed.

## Goals

- One page listing every exported metric and what it means.
- A standard alert set shipped with the Helm chart.
- Metric names stable across releases.

## Non-goals

- Tracing. Jobs carry a `trace_parent` metadata field that handlers may use; the
  scheduler itself does not emit spans.
- Per-job-id metrics. Cardinality stays bounded by queue and kind.

## Design

Metrics are served on `metrics.listen` (default `127.0.0.1:7342`) at `/metrics` in
the Prometheus text format, through the `skeinmetrics` package vendored in
`internal/skeinmetrics`. Label sets are limited to `queue`, `kind`, and `reason`.
`kind` is dropped (aggregated as `other`) beyond 200 distinct kinds per process.

Core metrics:

| Metric | Type | Meaning |
| --- | --- | --- |
| `relay_leader_present` | gauge | 1 on the leader |
| `relay_leader_transitions_total` | counter | Times this replica became leader |
| `relay_queue_depth{queue, state}` | gauge | Rows per state, sampled every 15s by the leader |
| `relay_job_pickup_seconds{queue}` | histogram | Enqueue commit to handler start |
| `relay_job_duration_seconds{queue, kind}` | histogram | Handler run time |
| `relay_jobs_failed_total{queue, kind}` | counter | Failed attempts that will retry |
| `relay_jobs_dead_total{queue, kind, reason}` | counter | Jobs moved to dead |
| `relay_jobs_reaped_total{queue}` | counter | Expired leases requeued |
| `relay_schedule_misfires_total{schedule}` | counter | Missed slots dropped by policy |

`relay_queue_depth` is computed with one `GROUP BY queue, state` query over the
partial indexes' states only (`scheduled`, `available`, `running`); counting
finished rows took 2 seconds on a large table and was dropped.

Alerts in `deploy/helm/rjsched/alerts.yaml`:

- `RelayNoLeader`: `sum(relay_leader_present) == 0` for 2m.
- `RelayManyLeaders`: `sum(relay_leader_present) > 1` for 30s.
- `RelayDeadJobsRising`: `increase(relay_jobs_dead_total[1h]) > 50`.
- `RelayPickupSlow`: p99 of `relay_job_pickup_seconds` above 10s for 10m.
- `RelayReapedRising`: `rate(relay_jobs_reaped_total[15m]) > 0.1`.

## Testing

A golden test scrapes `/metrics` from a test instance and compares metric names and
label keys against `testdata/metrics.golden`, so a rename fails CI.

## Rollout

Shipped 2026-07-21 in v0.10.0. Notification metrics were added with the LISTEN/NOTIFY
change in August.
