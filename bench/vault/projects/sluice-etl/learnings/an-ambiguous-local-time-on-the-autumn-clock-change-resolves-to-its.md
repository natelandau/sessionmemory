---
title: An ambiguous local time on the autumn clock change resolves to its earlier instant
uuid: 9fb5048a-c9fb-412a-b1b5-f668c7c139f1
summary: When clocks fall back, 02:00 to 03:00 local happens twice; sluice resolves an ambiguous
  file time with fold=0, the first occurrence, unless the source sets ambiguous_time to latest
  or reject.
created: '2026-08-19T15:35:47Z'
updated: '2026-08-19T15:35:47Z'
---
On the last Sunday of October, Europe/Berlin goes from 03:00 back to 02:00, so
`02:30` local exists twice: 00:30 UTC and 01:30 UTC.

```toml
[sources.vendor_inventory]
file_tz = "Europe/Berlin"
ambiguous_time = "earliest"   # or "latest", "reject"
```

`earliest` (default) uses `fold=0`. `latest` uses `fold=1`. `reject` sends the row to
quarantine with `snapshot_at: ambiguous local time 2026-10-25 02:30 in Europe/Berlin`.

For spring forward, `02:30` local does not exist. The time is moved forward by the
gap, to 03:30 local (01:30 UTC), and a warning is logged per file, not per row.

The inventory vendor writes a snapshot every 30 minutes. With `earliest`, the two
02:30 snapshots map to one instant, and dedupe keeps the later file. The other choice
would drop the earlier one instead. Either loses one snapshot; `earliest` matches what
the vendor's own reports show.

## Read when

- a file has times in the hour after a clock change
- choosing ambiguous_time for a source
