---
title: A watermark advances in the same transaction as the load's final batch
uuid: 463a302b-7ec4-48a7-8d18-6a4ce21ab2cb
summary: The UPDATE of sluice_meta.watermarks runs inside the transaction that commits the last
  load batch, so a load that fails partway leaves the old watermark and the next run pulls the
  same range again.
created: '2026-03-04T10:12:40Z'
updated: '2026-03-04T10:12:40Z'
---
Watermarks live in the warehouse, next to the data they describe:

```sql
CREATE TABLE sluice_meta.watermarks (
  source     text NOT NULL,
  namespace  text NOT NULL DEFAULT 'live',
  value      timestamptz NOT NULL,
  run_id     text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, namespace)
);
```

The ingest stage computes the new value but does not store it. It hands the value to
the load stage through the run's stage outputs. `load_orders` writes it with an
`UPDATE` in the same transaction as the commit of its last batch.

Earlier batches are already committed by then. If the load fails after batch 3 of 7,
the warehouse holds part of the range and the watermark still points at the start.
The next run pulls the whole range again; the upsert makes the repeated rows
harmless.

Storing the watermark in a file or in the ingest stage would let it move ahead of
data that never arrived, which is the failure this rule prevents.

## Read when

- a failed load and a watermark disagree
- writing a new incremental source
