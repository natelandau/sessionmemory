---
title: Incremental pulls start at the watermark minus watermark.overlap, which defaults to 10 minutes
uuid: 0bba372b-2eba-469c-b356-669609e6e522
summary: The partner makes some orders visible minutes after their updated_at, so each pull reaches
  back 10 minutes before the stored watermark and relies on dedupe to drop the rows it already
  has.
created: '2026-02-27T14:30:55Z'
updated: '2026-02-27T14:30:55Z'
---
The watermark for `orders` is the largest `updated_at` the last successful load saw.
The next pull asks for:

```
updated_since = watermark - watermark.overlap
```

with `watermark.overlap = "10m"` by default, set per source:

```toml
[sources.orders.watermark]
column = "updated_at"
overlap = "10m"
```

The partner stamps `updated_at` when an order changes, but its read replica can serve
the change up to several minutes later. A pull that starts exactly at the watermark
never sees an order stamped before the watermark that became visible after it. The
longest lag measured in an hour around the 02:00 run was 6 minutes 40 seconds; 10
minutes leaves room.

Overlap re-fetches a few hundred orders per run. The dedupe stage drops them by
`(order_id, updated_at)`, so nothing is loaded twice.

The overlap must be at least the precision of the watermark column, or ties in the
watermark's own second could be skipped. `overlap = "0s"` on `updated_at` is refused:
`config: sources.orders.watermark.overlap 0s is below the 1s precision of updated_at`.

## Read when

- orders are missing from the warehouse but exist in the partner system
- changing how far back an incremental pull reaches
