---
title: Tile pack delta updates
summary: Update an installed tile pack by downloading only the tiles whose hashes changed,
  so an interrupted update leaves the old revision usable. Packs too far behind fall back
  to a full download.
created: '2026-12-01T09:00:00Z'
updated: '2026-12-03T14:00:00Z'
status: draft
---
# Tile pack delta updates

Update an installed tile pack to a new revision by downloading only the tiles that
changed. Today a basemap refresh means every crew re-downloads each pack in full, about
700 MB for the larger survey areas, a few times a year.

## Goals

- A pack update costs roughly the size of the changed tiles.
- An update interrupted at any point leaves the installed pack usable at its old revision.
- Packs too far behind, or without hash tables, fall back to a full download.

## Non-goals

- Updating packs from another phone.
- Changing the zoom range of an installed pack through an update.

## Design

### Why not blocks

The manifest already lists a sha256 per 4 MiB block, and the downloader can fetch single
blocks. Measured on `north-fen-z10-17` re-rendered after a basemap update that touched 4%
of tiles: 9% of blocks identical, 61% with inserts sorted by `(z, x, y)`. Tile order and
page layout inside the SQLite file shift with every change. Block diffs cannot work for
this format.

### Tile hashes

From revision 4, every pack carries `tile_hashes(z, x, y, sha1_8)`, the first 8 bytes of
each tile's SHA-1. About 1.2 MB for a 60,000-tile pack.

### Delta packs

`GET /v2/tilepacks/{packId}/delta?from=<revision>` returns a delta pack: a small `.cairn`
with the changed and new tiles in `tiles`, the removed ones in `deleted_tiles(z, x, y)`, and
new `tile_hashes` rows. For the October basemap update: 2,380 changed tiles, a 31 MB delta.

The server keeps deltas from the last 3 revisions. Older, or a pack without
`tile_hashes`: `409 delta_unavailable`, and the app offers a full download.

### Applying

`tilecairn` applies a delta inside one SQLite transaction on the installed pack, then
updates `metadata.revision`. A crash before commit leaves the old revision intact. Storage
check: delta size times 2 plus the 500 MB margin.

Applied only when the pack is not open on the map; otherwise queued until the map screen
closes.

## Open questions

- Whether to verify each tile in a delta against its new hash on the device (cost on old
  phones not measured yet).
- Whether delta updates should run automatically on Wi-Fi or always wait for the crew to
  tap Update.

## Testing

- `DeltaApplyTest`: apply, crash before commit, and apply on a pack opened mid-way.
- Compare a pack updated by delta with a freshly downloaded pack of the same revision,
  tile by tile.
