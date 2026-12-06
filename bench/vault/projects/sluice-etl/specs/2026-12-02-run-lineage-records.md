---
title: Run lineage records
summary: Record, for each run and mart table, the files, API ranges, row counts, and contract
  version that fed it in a lineage table kept for 400 days.
created: '2026-12-02T10:00:00Z'
updated: '2026-12-03T16:30:00Z'
status: draft
---
# Run lineage records

Record, for each run, which inputs each mart table's changes came from: files with
their hashes, API ranges with their watermarks, row counts per step, and the contract
version used. Today that information is spread over `stage_runs.outputs`, the file
manifest, and logs, and answering "which file did this price come from" takes an hour.

## Goals

- From a mart row, find its run and from the run every input, with one query.
- From a file, find every table and run it reached.
- Kept as long as raw files: 400 days.

## Non-goals

- Column-level lineage through views.
- A graphical lineage view.

## Proposal

Every mart row already carries `_run_id`. Add:

```sql
CREATE TABLE sluice_meta.lineage (
  run_id           text NOT NULL,
  table_name       text NOT NULL,
  source           text NOT NULL,
  input_kind       text NOT NULL,  -- file, api_range, backfill_chunk, replay
  input_ref        text NOT NULL,  -- sha256 or "updated_since..until"
  contract_version int,
  rows_in          bigint,
  rows_quarantined bigint,
  rows_deduped     bigint,
  rows_inserted    bigint,
  rows_updated     bigint,
  rows_kept        bigint,
  PRIMARY KEY (run_id, table_name, input_ref)
);
```

Written by the load stage in its final batch transaction, from counts the earlier
stages pass through stage outputs. `sluice lineage show <table> --run <id>` and
`sluice lineage file <sha256>` read it.

Per-file row counts need the load to know which file each staged row came from;
`_file_name` on staging tables already exists.

## Open questions

- Quarantine replays add rows to an old run's table. A separate run id per replay
  (`<run_id>-r1`) or rows added to the original run?
- A dry run cannot produce lineage, since lineage records what was actually read and
  written (decided 2026-12-03). `--dry-run` shows inputs only.

## Testing plan

One nightly run over fixture files and a fake API, then assert that every
`mart.*._run_id` value has lineage rows whose inserted plus updated counts equal the
rows carrying that run id.
