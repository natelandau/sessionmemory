---
title: sluice run --dry-run prints the stage plan and each source's starting watermark without touching data
uuid: ee151416-c96a-4b3f-b4f8-da94f9ca4645
summary: A dry run resolves the DAG, lists the stages in the order they would run, and shows where
  each incremental source would start its pull, so a watermark change can be checked before the
  nightly run uses it.
created: '2026-12-03T15:50:02Z'
updated: '2026-12-03T15:50:02Z'
---
```
$ sluice run nightly --dry-run
plan nightly (22 stages, max_parallel 4)
  1  sweep_staging
  2  ingest_vendor_prices    sftp  3 files ready
  2  ingest_vendor_inventory sftp  49 files ready
  2  ingest_orders           http  from 2026-12-03T01:49:58Z (watermark 01:59:58 - 10m)
  2  ingest_returns          http  from 2026-12-02T23:12:40Z
  3  validate_*              4 stages
  ...
  7  publish
```

The number is the stage's wave: stages in the same wave can run in parallel.

A dry run lists the SFTP inboxes and applies the settle check, so it takes at least
`sftp.settle_seconds`. `--dry-run --no-list` skips the SFTP connections and prints
`files: not listed`.

It inserts no run row, so it works while a real run is in progress, and it never
writes watermarks, staging tables, or quarantine.

Exit code is `0` when the plan resolves and `2` for a config or DAG error, such as a
stage that names a missing upstream.

## Read when

- checking a manual watermark change before the nightly run
- reviewing a DAG change
