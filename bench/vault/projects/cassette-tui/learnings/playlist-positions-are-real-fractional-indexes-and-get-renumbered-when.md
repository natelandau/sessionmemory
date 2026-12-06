---
title: Playlist positions are REAL fractional indexes and get renumbered when the gap runs
  out
uuid: abda62a8-5732-41ef-8c00-31d8dc083c34
summary: The playlist_items.position column is a REAL midpoint between neighbours, so about
  50 inserts at one spot exhaust f64 precision; the store renumbers the playlist when a gap
  falls below 1e-9.
created: '2026-04-02T12:27:05Z'
updated: '2026-04-02T12:27:05Z'
---
In the SQLite store, `playlist_items.position` is a `REAL`. Moving or inserting a
track sets its position to the midpoint of its two neighbours, so a reorder is one
`UPDATE` instead of rewriting every row after it.

Halving a gap repeatedly runs out of `f64` precision after roughly 50 inserts at the
same spot; two rows then get equal positions and their order flips between loads.
`PlaylistStore::insert_between` checks the gap first. If it is under `1e-9`, it calls
`renumber_playlist(id)`, which rewrites positions as `1024.0, 2048.0, ...` in one
transaction, then inserts.

Never compare positions for equality in tests; assert on the order returned by
`ORDER BY position, rowid`.

## Read when

- touching playlist reordering or insertion
- two tracks swap places in a playlist after restart
