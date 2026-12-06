---
title: Backfills
summary: Reload a past date range of one source in chunks through the normal stages with sluice
  backfill, under its own watermark namespace, so the nightly run never moves and older rows
  never replace newer ones.
created: '2026-07-13T09:00:00Z'
updated: '2026-07-20T11:00:00Z'
status: shipped
---
# Backfills

Reload a past date range of one source through the normal validate, dedupe, and load
stages, in chunks, without touching the watermark the nightly run uses and without
letting old data replace newer rows. Replaces an ad hoc script that, on 2026-07-06,
wrote the live orders watermark and made the next nightly run pull five months of
orders for 9 hours.

## Goals

- One command reloads any range of one source.
- A backfill never changes where the nightly run starts.
- A backfill can run during the nightly window without corrupting either.
- A failed backfill resumes from its last finished chunk.
- SFTP sources can be backfilled for as long as raw files are kept, regardless of how
  long vendors keep them.

## Non-goals

- Backfilling several sources in one command. Run one per source.
- Recomputing derived tables. `publish` refreshes the materialized views as usual.
- Changing history on purpose (deleting rows a source no longer has). A backfill only
  inserts and updates.

## Design

### Command

```
sluice backfill <source> --from <date> --to <date>
                [--chunk-days N] [--parallel N] [--dry-run]
sluice backfill --resume <backfill_id>
sluice backfill --list
```

`--from` and `--to` are inclusive dates in UTC. Defaults: `backfill.chunk_days = 7`,
`backfill.max_parallel = 2`.

```
$ sluice backfill orders --from 2026-01-01 --to 2026-01-31
backfill bf-0007: orders 2026-01-01 .. 2026-01-31, 5 chunks of 7 days
chunk 1/5 2026-01-01 .. 2026-01-07: 61,204 rows, 58,990 updated, 2,214 kept
...
```

Ids are `bf-` and a sequence number, stored in `sluice_meta.backfills (backfill_id,
source, range_from, range_to, chunk_days, state, started_at, finished_at, reason)`.
`--reason` is optional and shown in `--list`.

### Chunks

The range is split into chunks of `chunk_days`. Each chunk runs ingest, validate,
dedupe, and load for the source as a small DAG, with its own run id
`bf-0007-c03`. Up to `--parallel` chunks run at once.

Chunk size trades the API's cursor and rate limits against overhead. 7 days of orders
is about 60,000 rows, 120 pages, about one minute of the 120 requests per minute
budget, and well inside the 15 minute cursor life even with 429 waits. 30-day chunks
ran into cursor expiry in testing.

### Watermarks

A backfill writes only the namespace `backfill:<id>` in `sluice_meta.watermarks`,
recording the end of the last finished chunk. The watermark module refuses a write to
`live` from backfill code:

```
watermark: backfill bf-0007 may not write namespace live
```

`--resume bf-0007` starts with the first chunk after that value.

### Sources

- API sources (`orders`, `returns`): each chunk requests
  `updated_since = chunk start` and stops at rows past the chunk end. The partner keeps
  full history.
- SFTP sources: each chunk lists `raw/<source>/<date>/` in the landing bucket for its
  dates, never the vendor server. Vendors keep 30 days; the bucket keeps 400. A range
  starting before the bucket's oldest date fails at start:

  ```
  backfill: vendor_prices has no raw files before 2025-06-03 (landing retention 400 days)
  ```

  The file manifest is not consulted for skipping, since reloading known files is the
  point. Files are still recorded with the backfill's run id.

### Never overwrite newer rows

Every upsert carries:

```sql
ON CONFLICT (key) DO UPDATE SET ...
WHERE excluded._source_updated_at >= t._source_updated_at
```

A replayed March price file cannot replace the price a SKU has today. Rows kept this
way are counted and printed per chunk (`kept`). The comparison is `>=` so that a
backfill after a contract fix still rewrites rows whose source version is unchanged.

This guard applies to nightly loads too; it costs nothing there.

### Quality and publish

Chunks skip `row_count` (a chunk is not comparable to a night) but run `null_rate`,
`unique`, and `range` on their rows, at the severity in the check file. A blocking
failure fails the chunk and stops the backfill. Backfills never run `publish`; the next
nightly run refreshes the views.

### Interaction with the nightly run

Backfills and the nightly run share the warehouse and the API rate limit. The rate
limiter is per process, so two processes could together exceed 120 requests per
minute. With `max_parallel = 2`, a backfill uses at most 2 of the 4 concurrent request
slots the partner allows per token, and its token bucket is set to 60 per minute.

A backfill does not take the DAG guard, so the nightly run is never blocked by one.

### Alternatives considered

- **Move the live watermark back and let the nightly run catch up.** This is what the
  ad hoc script amounted to. It ties up the nightly run for hours, hits the rate limit,
  and delays every other source behind it in the DAG.
- **Separate backfill tables, merged by hand.** Avoids touching `mart` until someone
  checks, but doubles the load code and the merge is where the newer-row problem would
  reappear.
- **One chunk for the whole range.** Simplest. Fails on cursor expiry for API sources
  beyond about 20 days, and a failure at the end repeats everything.
- **Backfilling SFTP sources from the vendor server.** Works only for the last 30 days,
  and puts load on the vendor's server in the daytime. The landing bucket already holds
  every file.

## Testing

- Chunking: 2026-01-01 to 2026-01-31 with 7 days gives 5 chunks, the last of 3 days;
  `--chunk-days 31` gives 1.
- Namespace guard: a backfill writing `live` raises; after a backfill the `live` row is
  byte-for-byte unchanged.
- Resume: fail chunk 3 of 5 with a stub; `--resume` runs chunks 3 to 5 only.
- SFTP sources read from a fake bucket and never open an SFTP connection (the test's
  `MemoryDrop` fails on connect).
- Newer-row guard: load a row with `_source_updated_at` June, backfill the same key from
  March; the June row remains and the chunk reports 1 kept.
- Retention: a range before the bucket's oldest object fails with the date in the
  message.

## Rollout

- 2026-07-06: the ad hoc script wrote `live`; the 2026-07-07 nightly run took 9 hours
  12 minutes. Watermark reset by hand with a reason.
- 2026-07-07: `sluice backfill` with namespaces; January orders reloaded as `bf-0007`.
- 2026-07-08: SFTP backfills from the landing bucket and the newer-row guard, after a
  March prices backfill in staging overwrote 18,220 current prices.
- 2026-07-13: this spec.
- 2026-07-20: per-chunk quality checks and the backfill's own 60 per minute token bucket,
  after a backfill beside the nightly ingest drew 429s for both.

## Operational notes

- Estimating a backfill: `--dry-run` prints chunks, the number of raw files per chunk
  for SFTP sources, and for API sources an estimate of pages from the last 30 days of
  nightly volumes. It touches nothing.
- Backfills of `vendor_inventory` read 48 half-hourly files per day from the bucket.
  A 7-day chunk is 336 files, ingested in name order; the chunk's stage output lists
  them all, which is close to the 64 KiB outputs limit, so inventory backfills use
  `--chunk-days 3` (144 files per chunk).
- A backfill holds a staging table per running chunk, named `stg.<table>_bf_0007_c03`.
  A swap-loaded table cannot be backfilled while a chunk's staging table exists for
  the same nightly table name; dimensions are full snapshots and are never backfilled.
- `sluice backfill --list` shows state, chunks done, and rows per backfill.
  Backfill records are kept indefinitely; they are small and answer "when was this
  range last reloaded".
- After a backfill, check `dropped_existing` and `kept` counts. A backfill with nearly
  every row `kept` reloaded data that was already current, which is usually fine but
  sometimes means the wrong range.
- Deleting a backfill's namespace row after it finished is safe and is what
  `sluice backfill --forget bf-0007` does; the `backfills` row stays. Deleting the `live`
  row is refused by a trigger.
- A backfill started with `--from` later than `--to` is
  refused before any chunk is created:
  `backfill: range 2026-07-31 .. 2026-07-01 is empty`.
- A range ending today or later is cut at yesterday, with a notice. Today's data
  belongs to the nightly run, and a backfill that loaded it would leave `live` behind
  rows already in the warehouse, which the overlap then re-pulls for nothing.
- Backfill chunks are recorded in `sluice_meta.runs` with `dag = 'backfill:orders'`, so
  the one-running-run guard applies per source: a second backfill of `orders` while
  `bf-0007` runs exits with code 3, while a backfill of `vendor_prices` can run beside
  it. Separate backfills of one source would otherwise race on the same mart rows with
  no defined winner beyond the newer-row guard.
