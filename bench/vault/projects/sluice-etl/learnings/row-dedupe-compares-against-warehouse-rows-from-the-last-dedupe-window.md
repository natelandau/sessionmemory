---
title: Row dedupe compares against warehouse rows from the last dedupe.window_days, 14 by default
uuid: 4d2422ff-dbe1-4a6a-8a8b-8200ed6b432d
summary: Looking up every key in the whole fact table was too slow, so dedupe only checks rows loaded
  in the last 14 days and leaves older duplicates to the load's upsert.
created: '2026-04-15T10:05:58Z'
updated: '2026-04-15T10:05:58Z'
---
The dedupe stage removes two kinds of duplicates:

1. Within the batch: rows with the same key hash. The one with the latest
   `dedupe.order_by` value wins (default `_file_mtime`, then line number).
2. Against the warehouse: rows whose key hash and content hash both match a row loaded
   in the last `dedupe.window_days` (default `14`).

The second check only reads `mart.<table>` rows with `_loaded_at` in the window. A
full lookup against `mart.fact_vendor_prices` (180 million rows) took 22 minutes; the
14 day window takes about 40 seconds.

A duplicate older than the window is not dropped by dedupe. It reaches the load
stage, where the upsert on the table key makes it an update of the existing row with
the same values. The cost is a wasted write, not a duplicate row.

The window must be at least as long as the furthest back any vendor re-sends.
Before the 31 day re-upload, 14 days covered every case seen; that re-upload was
caught by the file hash instead.

## Read when

- dedupe is slow
- choosing dedupe.window_days for a source
