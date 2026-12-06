---
title: Re-rendering a tile pack changes almost every block hash even when few tiles changed
uuid: 2638d545-5b9d-436e-a73e-4a07d6dfaa80
summary: SQLite page layout in a .cairn file depends on insert order, so the 4 MiB block hashes in
  a new manifest match only about 9% of the old ones; block-level diffing cannot make pack
  updates small, which is why the delta draft diffs tiles instead.
created: '2026-12-02T13:44:19Z'
updated: '2026-12-02T13:44:19Z'
---
The first idea for cheaper pack updates was to reuse the manifest's per-block sha256
list: download only blocks whose hash changed.

Measured on the `north-fen-z10-17` pack re-rendered after a basemap update that
touched 4% of its tiles: 175 blocks, 16 identical to the previous manifest (9%).

Why: the server writes tiles with `INSERT` in render order, which depends on the
renderer's worker scheduling. The same tiles land on different SQLite pages each run,
and every page shift moves the bytes of every later block. `VACUUM` before upload made
it worse (2 of 175 identical).

Sorting inserts by `(z, x, y)` raised identical blocks to 61%, still far from the 96%
of tiles that did not change, because a changed tile's new size shifts the rest of its
page and the B-tree splits differently.

Conclusion recorded in the tile pack delta update draft: diff at the tile level, using
a per-tile hash table in the pack (`tile_hashes(z, x, y, sha1_8)`), and ship a delta as
a small `.cairn` of changed and deleted tiles.

## Read when

- designing tile pack updates
- comparing two versions of a pack
