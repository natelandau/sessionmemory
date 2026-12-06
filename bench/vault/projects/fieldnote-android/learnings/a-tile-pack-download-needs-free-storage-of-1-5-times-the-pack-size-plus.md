---
title: A tile pack download needs free storage of 1.5 times the pack size plus 500 MB
uuid: 4869e44c-c980-4bac-9406-7685790dcb95
summary: tilecairn writes the .part file and then builds an index during install, which briefly
  needs half the pack again; the 500 MB margin keeps space for photos so a map download can
  never stop a crew from capturing.
created: '2026-05-07T16:40:55Z'
updated: '2026-05-07T16:40:55Z'
---
Before the first block is requested, `TilePackDownloader` checks
`StatFs(filesDir).availableBytes` against

```
needed = pack_bytes * 1.5 + 500 MB
```

and refuses with "Not enough storage for this map. It needs 1.6 GB free; this phone
has 1.1 GB." It checks again every 50 blocks and pauses (not fails) the download if
free space drops below the 500 MB margin.

Why 1.5: installing a pack runs `CREATE INDEX` on the tiles table in place, and SQLite
needs temporary space of about half the table to build it. A test phone with exactly
the pack size free failed at install with `SQLiteFullException: database or disk is full`
after a 40 minute download.

Why 500 MB: at about 1.1 MB per photo that is over 400 photos, which is more than a
crew takes in a long day. Capture must never fail because a map filled the phone.

The margin is not configurable. The multiplier is `map.install_space_factor`, only
for the test suite.

## Read when

- a map download refuses to start on a nearly full phone
- SQLiteFullException while installing a pack
