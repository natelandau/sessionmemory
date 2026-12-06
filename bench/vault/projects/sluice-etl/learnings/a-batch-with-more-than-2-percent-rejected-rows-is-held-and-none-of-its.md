---
title: A batch with more than 2 percent rejected rows is held and none of its rows are loaded
uuid: d071494b-27bd-4dd6-a2f2-aca5cc40c641
summary: validate.reject_threshold (0.02) is checked per source per run; past it, the validate stage
  fails, the valid rows stay in staging, and the load waits for a fixed contract or a vendor
  resend.
created: '2026-03-18T15:05:22Z'
updated: '2026-03-18T15:05:22Z'
---
The validate stage checks every row against `contracts/<source>.yaml` with
`tallyschema`. Rows that fail go to `sluice_meta.quarantine`. Then the stage compares
the rejected share with `validate.reject_threshold`:

```
validate: 3.4% of rows rejected in vendor_prices (limit 2.0%), batch held
```

Over the limit, the stage fails and the load stage becomes `upstream_failed`. None of
the valid rows are loaded either.

The reasoning: a few bad rows are typos, but a large share means the file format
changed or the contract is wrong. Loading the valid 96 percent of a changed file has
loaded prices into the wrong columns before.

Per-source override:

```toml
[sources.vendor_inventory.validate]
reject_threshold = 0.05
```

The inventory snapshot carries many discontinued SKUs with empty fields and runs at
around 3 percent rejects normally.

`reject_threshold = 0` holds a batch on any rejected row. `1` never holds.

## Read when

- validate fails with "batch held"
- choosing a reject threshold for a new source
