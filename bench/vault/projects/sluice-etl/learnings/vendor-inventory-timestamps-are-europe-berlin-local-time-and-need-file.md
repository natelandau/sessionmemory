---
title: vendor_inventory timestamps are Europe/Berlin local time and need file_tz in the source config
uuid: 559ef9c9-c2ee-4ec3-8034-76739f4e33a9
summary: The inventory file's snapshot_at column has no offset and is written in Berlin local time;
  with file_tz set, ingest converts it to UTC, which moved every snapshot by one or two hours
  depending on the season.
created: '2026-08-19T12:10:14Z'
updated: '2026-08-19T12:10:14Z'
---
`snapshot_at` in inventory files looks like `2026-08-18 23:30:00`. It was loaded as if
it were UTC. In summer that placed each snapshot two hours late, and the evening
snapshot fell on the next `snapshot_date`.

```toml
[sources.vendor_inventory]
file_tz = "Europe/Berlin"
```

Ingest attaches the zone with `zoneinfo` and converts to UTC before validation.
Columns of type `timestamp` in the contract are converted; `date` columns are not.

The default is `file_tz = "UTC"`. A value that `zoneinfo` cannot find fails config
validation: `config: sources.vendor_inventory.file_tz 'CET+1' is not a known time zone`.

Timestamps that carry an offset (`2026-08-18T23:30:00+02:00`) ignore `file_tz`.

The fix needed a backfill of `vendor_inventory` from the first file on
2026-03-18, using the landing bucket.

## Read when

- snapshots appear on the wrong day
- adding a vendor that writes local times
