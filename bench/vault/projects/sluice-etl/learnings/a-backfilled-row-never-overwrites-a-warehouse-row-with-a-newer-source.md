---
title: A backfilled row never overwrites a warehouse row with a newer _source_updated_at
uuid: cf60a8b6-b466-4c26-bd5c-1ded296d421d
summary: The upsert only updates when the incoming _source_updated_at is at least the stored one,
  so a backfill of January running beside the nightly load cannot replace an order's current
  state with an older one.
created: '2026-07-08T16:05:30Z'
updated: '2026-07-08T16:05:30Z'
---
Every mart table carries `_source_updated_at`: `updated_at` for API sources, and the
file's own timestamp column (or file mtime) for SFTP sources.

The upsert in every load:

```sql
ON CONFLICT (order_id) DO UPDATE SET ...
WHERE excluded._source_updated_at >= t._source_updated_at;
```

A backfill of 2026-01 re-pulls an order as it was when the API returns it now, which
is usually its newest state. But for SFTP sources a backfill replays an old file, and
without the condition an old price would replace the current one.

The comparison is `>=`, not `>`. An equal timestamp still updates, which lets a
backfill after a contract fix rewrite rows whose source did not change.

Rows skipped by the condition are counted in the load log:
`load fact_vendor_prices: 18,220 rows kept (newer in warehouse)`.

Backfills and nightly runs can therefore run at the same time. They still share the
API rate limit, which is why `backfill.max_parallel` defaults to `2`.

## Read when

- a backfill seems to have reverted data
- running a backfill during the nightly window
