---
title: The offline tile cache is capped at map.tile_cache_max_mb and evicts whole packs, least recently opened first
uuid: 80c33bb3-634e-4680-8626-e5b4b36e6643
summary: tilecairn never evicts single tiles from a pack; when installed packs exceed
  map.tile_cache_max_mb (default 2048) it removes the pack whose map was opened longest ago,
  and a pinned pack is never removed.
created: '2026-05-27T16:05:12Z'
updated: '2026-05-27T16:05:12Z'
---
Installed packs are tracked in `tile_packs` with `bytes`, `last_opened_at`, and
`pinned`. After each install, and once per app start, `TileCacheBudget`
compares the total with `map.tile_cache_max_mb` (default `2048`).

Over budget, it removes packs in order of `last_opened_at`, oldest first, skipping
pinned ones, until the total fits. The surveyor sees a notification: "Removed offline
map North Fen to make room. You can download it again from Maps."

Whole packs, not tiles: an earlier build evicted the least recently drawn tiles across
all packs. A crew opened a map they had downloaded the week before and found holes at
zoom 16 and 17 exactly where they had not panned during the previous visit, with no
signal to fill them. A pack is either complete or absent.

If pinned packs alone exceed the budget, nothing is removed and the next download is
refused with "Offline maps are using 2.3 GB of 2.0 GB. Unpin or remove a map first."

`last_opened_at` updates when the map screen shows any tile from the pack, at most
once an hour.

## Read when

- offline maps disappear from a device
- changing the map storage budget
