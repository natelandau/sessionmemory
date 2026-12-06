---
title: Source time zones
summary: Let each source declare file_tz for timestamps without an offset and convert them
  to UTC at ingest, with fixed rules for repeated and missing hours on clock-change nights.
created: '2026-08-17T09:00:00Z'
updated: '2026-10-27T10:00:00Z'
status: shipped
---
# Source time zones

Let each source declare the time zone its offset-less timestamps are written in, and
convert them to UTC at ingest, with fixed rules for the hour that repeats and the hour
that does not exist on clock-change nights.

## Goals

- Every `timestamp` column in `mart` is UTC.
- A source in local time is described by one setting, not by code.
- Clock-change nights produce a defined, documented result, never an exception.

## Non-goals

- Converting `date` columns. A business date stays the vendor's date.
- Showing local times in dashboards. That is the dashboard's job.

## Design

```toml
[sources.vendor_inventory]
file_tz = "Europe/Berlin"
ambiguous_time = "earliest"
```

- `file_tz`: an IANA zone name, default `"UTC"`. Unknown names fail config validation.
- Timestamps that carry an offset ignore `file_tz`.
- Conversion runs in ingest, before validation, using `zoneinfo`, so contracts and
  quarantine see UTC.

Ambiguous times (autumn, the hour that happens twice):

| `ambiguous_time` | Result |
| --- | --- |
| `earliest` (default) | first occurrence, `fold=0` |
| `latest` | second occurrence, `fold=1` |
| `reject` | row to quarantine |

Nonexistent times (spring, the skipped hour) move forward by the gap: `02:30` becomes
`03:30` local. One warning per file, not per row.

`earliest` matches the inventory vendor's own reports. With snapshots every 30
minutes, both `02:30` files map to one instant and dedupe keeps the later file's rows.

## Testing

One table over `Europe/Berlin`: a summer time, a winter time, `2026-10-25 02:30`
under each `ambiguous_time`, `2026-03-29 02:30` (nonexistent), and a value with an
explicit offset.

## Rollout

- 2026-08-19: `file_tz = "Europe/Berlin"` for `vendor_inventory`, after summer snapshots
  landed two hours late and the evening snapshot fell on the next `snapshot_date`.
  Backfilled from the source's first file on 2026-03-18 as `bf-0011`.
- 2026-10-25: first autumn change. 50 inventory files instead of 48, conversion as
  designed. The second `inventory_20261025_0230.csv.gz` had overwritten the first in the
  landing bucket under the same key; keys now carry a sha256 suffix (see the SFTP
  ingest spec).
