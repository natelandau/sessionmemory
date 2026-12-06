---
title: A file whose sha256 matches one already in sluice_meta.ingested_files is skipped, even under a new name
uuid: 7ed90a8e-827c-4bca-b16a-e8b8b89a9582
summary: Ingest hashes every file before parsing and skips one whose content was loaded before,
  which is what stopped a vendor's re-upload of 31 days of renamed files from loading again.
created: '2026-04-14T13:15:33Z'
updated: '2026-04-14T13:15:33Z'
---
Every ingested file gets a row:

```sql
sluice_meta.ingested_files (source, file_name, sha256, size_bytes,
                            ingested_at, run_id)
```

with a unique index on `(source, sha256)`. Before parsing, ingest hashes the file
while copying it to the landing bucket. A match is logged and the file is archived
without being parsed:

```
ingest: skip prices_20260312_r.csv.gz, sha256 matches prices_20260312.csv.gz
        loaded in run 20260312-0200
```

The name is not part of the check. After a server migration the prices vendor
uploaded 31 days of old files again with an `_r` suffix. Name-based tracking would
have loaded all 31.

The hash covers the compressed bytes. A vendor that regenerates a file with the same
rows in another order produces a new hash; row dedupe handles that case.

To force a reload of a file, delete its row with
`sluice ingested forget --source vendor_prices --sha256 <hash>`.

## Read when

- a vendor re-sends old files
- a file was skipped and should not have been
