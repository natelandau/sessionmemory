---
title: Backfills write watermarks under a backfill namespace and never move the live watermark
uuid: 46cfc91e-052e-4db2-8fc0-0ba17411126a
summary: Each sluice backfill gets its own namespace, backfill:<id>, in sluice_meta.watermarks, so
  a backfill of January cannot reset where the nightly run pulls from.
created: '2026-07-07T21:15:42Z'
updated: '2026-07-07T21:15:42Z'
---
`sluice_meta.watermarks` is keyed by `(source, namespace)`. The nightly run uses
`namespace = 'live'`. A backfill gets an id when it starts and writes only
`backfill:<id>`:

```
$ sluice backfill orders --from 2026-01-01 --to 2026-01-31
backfill bf-0007: orders 2026-01-01 .. 2026-01-31, 5 chunks of 7 days
```

```
 source | namespace        | value
--------+------------------+----------------------
 orders | live             | 2026-07-07T01:59:40Z
 orders | backfill:bf-0007 | 2026-01-14T23:59:59Z
```

The backfill namespace records how far the backfill got, which is how
`sluice backfill --resume bf-0007` continues after a failure.

The first backfill script wrote to `live`. It set the orders watermark to
2026-01-31, and the next nightly run pulled five months of orders, ran into the rate
limit, and took 9 hours.

The live namespace refuses writes from backfill code:
`watermark: backfill bf-0007 may not write namespace live`.

## Read when

- a nightly run suddenly pulls months of data
- resuming a failed backfill
