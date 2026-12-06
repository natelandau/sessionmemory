---
title: A blocking quality check skips the publish stage, so dashboards keep the previous day's data
uuid: 38026063-94d9-4038-946a-34769975a421
summary: Checks with severity block fail their quality stage, which makes publish upstream_failed;
  the materialized views are not refreshed and dashboards show yesterday's correct numbers instead
  of today's wrong ones.
created: '2026-06-10T16:45:21Z'
updated: '2026-06-10T16:45:21Z'
---
Every check has a severity:

```yaml
# quality/fact_vendor_prices.yaml
checks:
  - row_count: {drop_pct: 40}
    severity: block
  - null_rate: {column: unit_price, max: 0.001}
    severity: block
  - null_rate: {column: promo_code, max: 0.9}
    severity: warn
```

`warn` sends an alert and the stage succeeds. `block` fails the stage.

`publish` needs every `quality_*` stage. It runs
`REFRESH MATERIALIZED VIEW CONCURRENTLY` on the `mart.mv_*` views that dashboards
read. When a quality stage fails, `publish` becomes `upstream_failed` and nothing is
refreshed.

The data is already loaded into `mart` tables at that point. Analysts who query the
tables directly see it. The materialized views are the contract with dashboards.

After a fix, `sluice run nightly --resume` reruns the failed quality stage and then
`publish`. `sluice run nightly --resume-from publish --skip-quality` publishes anyway
and records the override in `sluice_meta.stage_runs.error`.

## Read when

- dashboards show stale data after a nightly run
- deciding between warn and block for a check
