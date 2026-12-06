---
title: Offline map tile packs
created: '2026-05-04T09:00:00Z'
updated: '2026-05-28T10:00:00Z'
status: shipped
---
# Offline map tile packs

Give crews a usable map with no signal: download a region's raster tiles ahead of time as
one pack file, show the crew's position and the site markers on it, and never let maps
crowd out the storage that capture needs.

## Goals

- A crew can download the map for a survey area at the depot and use it all week offline.
- A download survives dropped connections, app restarts, and reboots without starting over.
- A downloaded map is complete or absent; it never has holes the crew discovers on site.
- Maps never take the storage that photos and drafts need.
- Custom areas can be drawn, within limits the server can render.

## Non-goals

- Vector tiles and styling on the device. Packs are pre-rendered raster tiles.
- Routing or navigation.
- Updating a pack in place when the basemap changes. A crew re-downloads; incremental
  updates may come later.
- Sharing packs between phones over Bluetooth or USB.

## Design

### Pack format

A pack is a `.cairn` file: a SQLite database read with `tilecairn` 3.1, holding

| Table | Content |
| --- | --- |
| `tiles` | `z`, `x`, `y`, `data` (256 px PNG or JPEG) |
| `metadata` | `pack_id`, `name`, `bounds`, `min_zoom`, `max_zoom`, `revision`, `attribution` |

Zoom levels run from `map.min_zoom` (10) to `map.max_zoom` (17). Zoom 17 is about 1.2 m
per pixel at mid latitudes, enough to place a plot marker on the right side of a path.

Prepared packs for each survey area are listed by `GET /v2/tilepacks`, filtered to the
account's assigned sites. Each has a manifest at `GET /v2/tilepacks/{packId}/manifest`:

```json
{"pack_id": "north-fen-z10-17", "revision": 3, "bytes": 734003200,
 "block_bytes": 4194304, "blocks": ["9f2c...", "41ab...", "..."]}
```

### Download

`TilePackDownloader` writes `tiles/<packId>.cairn.part` one block at a time with
`Range: bytes=<start>-<end>` requests of `block_bytes` (4 MiB). Each block's sha256 is
compared with `blocks[i]` before the next request, and `tile_packs.verified_blocks` is
updated after every block. On restart, the download continues at the first unverified
block.

A block that fails verification is fetched again up to 3 times, then the pack fails:

```
tilecairn: block 117 of north-fen-z10-17 failed verification 3 times
```

The download runs as a foreground worker of type `dataSync` with a notification showing
the pack name and percentage. Without the foreground notification Android stopped the
work after 10 minutes in the background, and a 700 MB pack over a site hotspot takes over
an hour. Downloads use any network; maps are fetched at the depot by design, and the size
is shown before the crew confirms.

### Storage check

Before the first block:

```
needed = bytes * map.install_space_factor + 500 MB
```

with `map.install_space_factor` 1.5. The factor covers `CREATE INDEX` on the tiles table at
install, which needs scratch space of about half the table: a phone with exactly the pack
size free downloaded for 40 minutes and failed at install with
`SQLiteFullException: database or disk is full`. The 500 MB margin is for photos (over 400
at 1.1 MB each) and is fixed; capture must never fail because a map filled the phone. The
factor is configurable for tests only.

The check repeats every 50 blocks. Free space under the margin pauses the download with
"Download paused: phone storage is low" rather than failing it.

### Install

When all blocks verify, the file is renamed to `tiles/<packId>.cairn`, the
`(z, x, y)` index is built, and the pack's `tile_packs` row moves to `state = 'installed'`.
An older revision of the same pack is deleted after the new one installs, never before.

### Custom regions

`RegionPicker` lets a surveyor drag a rectangle. It counts tiles for every zoom from 10 to
17 while dragging and shows the count and an estimated size (12 KB per tile). Above
`map.pack_max_tiles` (60000) the Download button is disabled: "This area needs 84,210 map
tiles. The limit is 60,000. Draw a smaller area." The server renders custom packs on demand
and enforces the same limit with `422 pack_too_large`; a county-sized request had tied up a
render worker for 40 minutes. 60,000 tiles is about 45 km2 at mid latitudes.

### Cache budget

Installed packs are tracked in `tile_packs` (database version 4) with `bytes`,
`last_opened_at`, and `pinned`. Total installed size is capped at `map.tile_cache_max_mb`
(default 2048). After each install and at app start, if the total is over the budget,
whole packs are removed in order of `last_opened_at`, oldest first, skipping pinned packs,
with a notification naming the removed map.

The first build evicted individual least recently drawn tiles across all packs. Crews
found holes at zoom 16 and 17 in places they had not panned over yet, with no signal to fill
them. Whole-pack eviction replaced it on 2026-05-27.

If pinned packs alone exceed the budget, nothing is removed and new downloads are refused:
"Offline maps are using 2.3 GB of 2.0 GB. Unpin or remove a map first."

`last_opened_at` is updated when the map shows any tile from the pack, at most once an
hour.

### Rendering

`CairnTileSource` feeds the map widget from installed packs, newest revision first when
packs overlap. Above zoom 17 it overzooms: for zoom 18 and 19 it crops the containing level
17 tile and scales it to 256 px with bilinear filtering. The widget's max zoom is
`map.max_zoom + 2`. Overzoomed tiles live in a 32-entry memory cache.

Online, with `map.online_tiles` on (default true), tiles missing from packs and real zoom
18 tiles come from the tile server into a separate 200 MB online cache that is never part
of a pack and is evicted tile by tile, since it makes no completeness promise.

Site markers and the crew's position are drawn on top from the local database, so the map
is useful without any pack at all, just without a background.

### Managing maps

The Maps screen lists prepared packs for the account's areas and every installed pack,
each with size, revision, and state (`available`, `downloading`, `paused`, `installed`,
`update available`). Actions:

- Download, Pause, Resume, Cancel. Cancel deletes the `.part` file.
- Pin and Unpin. Pinned packs are never evicted. Pinning is per phone.
- Remove, which deletes the pack file at once after a confirmation that names the size.

`update available` appears when the server's `revision` for an installed pack is higher.
Updating downloads the new revision in full next to the old one, which stays usable until
the new one installs. The storage check counts both.

A pack whose area no longer contains any of the account's assigned sites is marked
"No longer assigned" but is not removed automatically; the crew may still be finishing
work there.

### Attribution

Basemap imagery comes from a licensed provider whose terms require attribution on every
map view. The attribution string is in each pack's `metadata.attribution` and is drawn in
the bottom corner of the map whenever a tile from that pack is visible. When tiles from two
packs with different attributions are on screen, both strings are shown.

The online tile cache carries the attribution in the tile server's response header, and
it is stored with the cached tiles.

### Failure states

| State | Cause | What the surveyor sees |
| --- | --- | --- |
| `paused` | storage under the margin | "Download paused: phone storage is low" |
| `paused` | no network for 10 minutes | "Download paused: waiting for a connection" |
| `failed` | a block failed verification 3 times | "Map download failed. Try again at the depot." |
| `failed` | server returned 404 for the pack | "This map is no longer offered" |
| `failed` | `SQLiteFullException` during install | "Not enough space to install this map" |

A failed pack keeps its `.part` file for 24 hours so a retry can resume from the verified
blocks; after that the file is deleted.

### Keys

| Key | Default |
| --- | --- |
| `map.min_zoom` | 10 |
| `map.max_zoom` | 17 |
| `map.pack_max_tiles` | 60000 |
| `map.tile_cache_max_mb` | 2048 |
| `map.online_tiles` | true |
| `map.install_space_factor` | 1.5 (tests only) |

## Testing

- `TilePackDownloaderTest` against a fake pack server with Range support: interrupted
  downloads resume at the right block, a corrupted block is refetched, three corruptions
  fail the pack, a server ignoring `Range` (answering 200 with the full body) fails with
  `tilecairn: server ignored Range for north-fen-z10-17` instead of writing a broken file.
- `TileCacheBudgetTest`: five 600 MB fake packs against a 2048 MB budget with one pinned;
  the two oldest unpinned packs are removed whole, and the remaining packs' tiles are
  untouched.
- `OverzoomTest`: a zoom 19 request returns the correct sixteenth of the level 17 tile.
- Manual at the depot each release: download a prepared pack over the office Wi-Fi, switch
  to airplane mode, and walk the yard with the map open at zoom 17 and 19.

## Rollout

Ships in 1.4.0. The server team prepares packs for every active survey area before the
release; the wetland and utility contracts get theirs first. The budget default of 2 GB
fits three typical packs on a 32 GB phone with room for a month of photos.
