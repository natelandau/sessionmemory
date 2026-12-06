---
title: Quarantined rows are loaded with sluice quarantine replay after the contract is fixed
uuid: 80739af1-60e5-42b7-a115-e3e132b61705
summary: Quarantine keeps each rejected raw line and its reason for 30 days; replay re-validates
  one run's rows against the current contract and loads the ones that now pass.
created: '2026-03-19T15:40:19Z'
updated: '2026-03-19T15:40:19Z'
---
`sluice_meta.quarantine` holds `(run_id, source, file_name, line_no, raw_line,
reason jsonb, quarantined_at)`.

```
$ sluice quarantine list --source vendor_inventory --run 20260318-0200
4,812 rows, top reasons:
  unit_cost: not a decimal(12,4)    4,790
  sku: required                        22
```

After changing the contract:

```
$ sluice quarantine replay --run 20260318-0200 --source vendor_inventory
replay: 4,790 rows now valid, 22 still rejected
replay: loaded 4,790 rows into mart.fact_inventory_snapshots
```

Replay runs validate, dedupe, and load for those rows only. It does not move the
watermark, and it skips the row count quality check, which would see a tiny batch.

Rows that pass are deleted from quarantine. Rows that still fail keep their original
`quarantined_at`.

Quarantine is pruned after `validate.quarantine_days` (default `30`). Replay after
that needs the raw file from the landing bucket and a backfill.

## Read when

- a contract fix should recover rejected rows
- quarantine is growing
