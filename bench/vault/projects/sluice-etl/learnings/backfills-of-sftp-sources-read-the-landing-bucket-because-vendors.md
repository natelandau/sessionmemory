---
title: Backfills of SFTP sources read the landing bucket, because vendors delete their files after 30 days
uuid: d0422548-e08d-4ae2-b8ec-3f216b48add0
summary: The vendor SFTP servers only keep 30 days of drops, so a backfill of an SFTP source never
  touches SFTP; it lists raw/<source>/<date>/ in the landing bucket, which keeps every file 400
  days.
created: '2026-07-08T11:40:05Z'
updated: '2026-07-08T11:40:05Z'
---
Ingest copies every SFTP file to the landing bucket before parsing it:

```
s3://sluice-landing/raw/vendor_prices/2026-07-08/prices_20260707.csv.gz
```

The bucket has a 400 day lifecycle rule. Both vendors clean their outbound folders
after 30 days.

`sluice backfill vendor_prices --from ... --to ...` therefore builds its file list from
the bucket. Each chunk lists the date folders in its range and runs the normal
validate, dedupe, and load stages on those files.

A backfill does not consult `sluice_meta.ingested_files` to skip files, because the
point is to load them again, usually after a contract or dedupe fix. It still records
them, with `run_id` set to the backfill id.

Ranges older than 400 days fail at start:

```
backfill: vendor_prices has no raw files before 2025-06-03 (landing retention 400 days)
```

Orders and returns backfills call the API, which keeps full history.

## Read when

- backfilling an SFTP source
- a backfill finds no files
