---
title: Row deduplication
created: '2026-04-13T09:00:00Z'
updated: '2026-10-12T14:00:00Z'
status: shipped
---
# Row deduplication

Add a dedupe stage between validate and load for every source, and a file hash
manifest in ingest, so that repeated files, repeated rows within a file, and rows
re-pulled by the watermark overlap are dropped before the load.

## Goals

- A file the pipeline has already loaded is never parsed again, whatever its name.
- Within one batch, each key appears once, and the right copy wins.
- Rows that match what the warehouse already holds are not written again.
- The stage finishes in minutes on the largest table.
- Duplicates that slip past the stage are harmless at the load.

## Non-goals

- Fuzzy matching (similar names, near-equal prices).
- Cleaning duplicates already in `mart` tables. Done once by hand per table when the
  stage was introduced.
- Dedupe across sources. Two vendors listing the same product are two facts.

## Design

### File manifest

```sql
CREATE TABLE sluice_meta.ingested_files (
  source      text NOT NULL,
  file_name   text NOT NULL,
  sha256      bytea NOT NULL,
  size_bytes  bigint NOT NULL,
  ingested_at timestamptz NOT NULL DEFAULT now(),
  run_id      text NOT NULL,
  UNIQUE (source, sha256)
);
```

The SFTP ingest computes the sha256 while uploading the file to the landing bucket. A
file whose hash exists for the same source is archived without being parsed and logged
with the original name and run. The name is never compared: vendors rename and
re-send.

`sluice ingested forget --source <s> --sha256 <hex>` removes an entry so the file can
be loaded again.

### Keys

Each source names its key columns and an order for choosing a winner:

```toml
[sources.vendor_prices.dedupe]
key = ["vendor_sku", "price_date"]
normalize = { vendor_sku = ["strip", "strip_leading_zeros", "casefold"] }
order_by = "_file_mtime"
window_days = 14
```

| Source | Key | order_by |
| --- | --- | --- |
| `vendor_prices` | `vendor_sku`, `price_date` | `_file_mtime` |
| `vendor_inventory` | `location_id`, `vendor_sku`, `snapshot_at` | `_file_mtime` |
| `orders` | `order_id`, `updated_at` | (none: identical) |
| `returns` | `return_id`, `updated_at` | (none: identical) |

The key hash is `blake2b` with a 16-byte digest over the normalized key values joined
by `\x1f` (unit separator). Normalizations: `strip`, `casefold`, `strip_leading_zeros`
(keeps a single `0`), `collapse_spaces`.

Normalization only feeds the hash. The stored value is the winning row's original
value. The mart table stores the normalized key in a `*_key` column (`sku_key`) with
its own unique index, so the warehouse key and the dedupe key agree.

### Within the batch

Rows with the same key hash: the row with the largest `order_by` wins, then the
largest line number. `_file_mtime` is the vendor's file time, so a corrected file sent
later wins over the original.

Implementation (since 2026-10-12): a temporary table per file, in the same session
as the staging COPYs.

```sql
CREATE TEMP TABLE dedupe_keys (
  key_hash bytea PRIMARY KEY,
  line_no  bigint NOT NULL
) ON COMMIT DROP;
```

Keys go in per chunk with `ON CONFLICT (key_hash) DO UPDATE ... WHERE excluded.line_no
> dedupe_keys.line_no`. At the end, losing staging rows are deleted. Before
2026-10-12 the stage kept a Python `set`, which took 5.8 GB for the 61 million rows of
an inventory snapshot.

### Against the warehouse

After the batch is unique, rows whose key hash and content hash both match a mart row
with `_loaded_at` in the last `window_days` are dropped. The content hash covers every
non-key contract field. A key match with different content is an update and passes.

The window bounds the lookup: the full table scan on `mart.fact_vendor_prices` (180
million rows) took 22 minutes; 14 days takes about 40 seconds through an index on
`_loaded_at` (see the operational notes).

`dedupe.against_warehouse = false` skips this step for a source. `vendor_inventory`
uses it since its full daily snapshot is insert-only per `snapshot_date`.

### Older duplicates

A duplicate older than the window passes to the load. The load's upsert on the mart
key turns it into an update with the same values. That is a wasted write, not a wrong
row. The window must cover the usual re-send distance; whole-file re-sends of any age
are covered by the manifest.

### Stage outputs

```json
{"rows_in": 412880, "dropped_in_batch": 1204, "dropped_existing": 287,
 "rows_out": 411389}
```

These counts appear in `sluice runs show` and feed the run lineage draft.

### Alternatives considered

- **Dedupe in the load only.** The upsert already prevents duplicate keys in `mart`.
  But it cannot tell a repeat from an update, so every repeated row is written, logged
  in WAL, and counted as a change in lineage. On the 31-day re-send that would have been
  about 4 million wasted writes. It also does nothing for SFTP sources whose mart table
  is insert-only.
- **A unique index on the staging table.** Rejects the second copy, not the older one,
  and a COPY fails as a whole on the first conflict. Choosing the winner needs the
  `order_by` rule.
- **Hashing whole rows instead of keys.** Catches exact repeats only. The leading zero
  case and corrected files (same key, new value) need the key.
- **Name-based file tracking.** Simpler, and wrong for every re-send seen so far: the
  re-upload renamed files with `_r`, and the inventory vendor's cleanup renames files
  back after archiving.
- **SHA-1 or MD5 for the manifest.** Equally fast here, since the hash is computed
  while uploading. sha256 matches what the landing bucket stores as its checksum, so
  one value serves both.
- **A 64-bit key hash.** At 180 million rows in the window table, the chance of any
  collision with 64 bits is roughly 1 in 1,100 per full scan. A collision would drop a
  real row silently. 128 bits makes that negligible for the life of the warehouse, at
  8 extra bytes per row in the index.

## Testing

- Hash tests: one table of key values and normalizations, including `00417` vs `417`,
  `" ABC-1 "` vs `abc-1`, and a SKU of `000`, which normalizes to `0`.
- Within-batch winner: three rows of one key across two files with different mtimes;
  the latest file's last line wins.
- Against the warehouse: same key and content dropped; same key, new price passes; same
  key and content but `_loaded_at` 15 days ago passes and the load updates in place.
- Manifest: same bytes under a new name are skipped; the same name with new bytes is
  ingested; `forget` makes a skipped file load.
- Temp table path (since 2026-10-12): a generated file of 2 million rows with 10
  percent repeats, run under a 256 MiB memory limit; result equals the in-memory
  reference implementation kept in the test.

## Rollout

- 2026-04-13: shipped for all four sources, together with the manifest.
- 2026-04-14: the prices vendor re-uploaded 31 days of files with an `_r` suffix after
  a server move. All 31 were skipped by the manifest; 17 were older than the 14-day
  row window and would otherwise have been loaded as updates. The same check found 214
  SKU pairs split by lost leading zeros, which led to `strip_leading_zeros` and the
  `sku_key` column.
- 2026-10-12: temporary table for in-file dedupe and `against_warehouse = false` for
  `vendor_inventory`, after the full daily snapshot exhausted pod memory.

## Operational notes

- A sudden rise in `dropped_existing` usually means a watermark moved back or a vendor
  re-sent data; a rise in `dropped_in_batch` usually means a vendor's export duplicated
  rows. Both are visible per run in `sluice runs show <id> --stage dedupe_<source>`.
- The temporary table for one inventory snapshot reaches about 4.1 GB on the warehouse's
  temp disk. `temp_file_limit` for `sluice_loader` is 20 GB.
- Changing a source's `key` or `normalize` changes every key hash. Before such a change,
  run `sluice dedupe rekey <table>` to recompute `key_hash` and the `*_key` column for
  the rows in the window, or the first run afterwards will treat every recent row as
  new and the load will upsert them all.
- The orders key includes `updated_at`, so the same order at two versions is two keys
  in dedupe and one key (`order_id`) in the mart table. That is intended: dedupe only
  removes exact repeats, and the upsert's `_source_updated_at` guard picks the newer
  version.
- The `_loaded_at` index used by the window lookup is a BRIN index on the large fact
  tables (`fact_vendor_prices`, `fact_inventory_snapshots`), since `_loaded_at` grows
  with insertion order. It is about 200 KB against 5.6 GB for the B-tree it replaced,
  and the 14-day lookup time did not change measurably. Upserted rows break the
  ordering a little; `brin_summarize_new_values` runs in the `sweep_staging` stage.
