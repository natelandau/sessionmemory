---
title: Streaming ingest for large files
created: '2026-10-12T09:00:00Z'
updated: '2026-10-12T09:00:00Z'
status: shipped
---
# Streaming ingest for large files

Process files as streams in fixed-size chunks through ingest, validation, in-file
dedupe, and staging, so memory use no longer grows with file size. Prompted by the
inventory vendor's full daily snapshot (1.1 GB compressed, 9.3 GB text, 61 million
rows), which got the ingest pod OOMKilled at its 4 GiB limit on 2026-10-08.

## Goals

- Peak memory of an ingest stage independent of file size.
- Identical results to whole-file processing: the same rows staged, quarantined, and
  dropped.
- No new infrastructure.

## Non-goals

- Parallel parsing of one file.
- Changing the reject threshold rule; it is still checked over the whole file.

## Design

- Read through the gzip stream and `csv.reader`; collect `ingest.chunk_rows` (default
  `100000`) rows; validate the chunk; `COPY` valid rows to staging; write rejects to
  quarantine. Only counters cross chunk boundaries.
- Check the reject threshold at the end. A held file's valid rows are already staged;
  the load never reads them, and the staging table is kept like any failed run's.
- In-file dedupe uses a temporary table with the key hash as primary key, in the same
  session, `ON COMMIT DROP`. The Python set it replaces took 5.8 GB for 61 million keys.
- `dedupe.against_warehouse = false` for `vendor_inventory`: its loads are insert-only
  per snapshot date, so the 14-day lookup cost 14 minutes for nothing.
- `ingest.max_field_chars` (default `1048576`) raises the CSV field size limit from
  Python's 131072. A longer field quarantines its row instead of failing the file.

| chunk_rows | peak RSS | time |
| --- | --- | --- |
| 20000 | 240 MiB | 26 min |
| 100000 | 610 MiB | 19 min |
| 500000 | 2.3 GiB | 18 min |

## Testing

A generated 2 million row file with 10 percent in-file repeats and 1 percent invalid
rows, run under a 256 MiB limit with `chunk_rows = 20000`; staged rows, quarantine,
and dedupe counts equal the whole-file reference run.

## Rollout

Shipped 2026-10-09: production run of the inventory stage at 640 MiB peak in 22
minutes. The 24 GiB highmem override used on 2026-10-08 was removed.
`sluice_stage_peak_rss_bytes` and `sluice_source_file_bytes` alert before either limit
is reached again.
