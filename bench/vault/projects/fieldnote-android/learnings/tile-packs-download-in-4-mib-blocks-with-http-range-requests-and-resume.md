---
title: Tile packs download in 4 MiB blocks with HTTP Range requests and resume from the last verified block
uuid: cf89f420-744d-45e7-83be-88a7a371c545
summary: tilecairn fetches a .cairn pack as a sequence of Range requests, checks each block
  against the sha256 list in the pack manifest, and after a dropped connection restarts at
  the first block that is not yet verified.
created: '2026-05-07T13:25:40Z'
updated: '2026-05-07T13:25:40Z'
---
A map region is offered as a tile pack: one `.cairn` file (a SQLite database of
256 px raster tiles) plus a manifest from `GET /v2/tilepacks/{packId}/manifest`:

```json
{"pack_id": "north-fen-z10-17", "bytes": 734003200, "block_bytes": 4194304,
 "blocks": ["9f2c...", "41ab...", "..."]}
```

`TilePackDownloader` writes to `tiles/<packId>.cairn.part` and requests one block at a
time with `Range: bytes=<start>-<end>`. Each block is hashed and compared with
`blocks[i]` before the next request; `tile_packs.verified_blocks` records progress
after every block.

After a lost connection, an app restart, or a reboot, the download continues at the
first unverified block. A hash mismatch re-downloads that block up to 3 times, then
fails the pack with `tilecairn: block 117 of north-fen-z10-17 failed verification 3 times`.

The worker runs as a foreground `dataSync` job with a notification showing percent
and the pack name, since a 700 MB pack on a field hotspot can take over an hour.

## Read when

- a map download stalls or restarts from zero
- the tile server or CDN changes
