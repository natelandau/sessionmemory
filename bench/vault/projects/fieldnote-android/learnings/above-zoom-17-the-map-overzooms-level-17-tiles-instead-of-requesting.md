---
title: Above zoom 17 the map overzooms level 17 tiles instead of requesting new ones
uuid: 7c69c143-ccd6-41cd-8752-b59282d48bfc
summary: Packs stop at map.max_zoom (17); zooming further scales the level 17 tile up to 2
  extra levels (zoom 19 at most) so the map stays usable offline at the cost of blurrier
  imagery.
created: '2026-05-27T11:47:30Z'
updated: '2026-05-27T11:47:30Z'
---
`CairnTileSource` serves tiles from installed packs. For a request at zoom `z` above
`map.max_zoom` (17), it loads the level 17 tile that contains the requested one and
returns the matching quarter (zoom 18) or sixteenth (zoom 19), scaled to 256 px with
bilinear filtering.

The map widget's max zoom is set to `map.max_zoom + 2`, so pinch zoom stops at 19.
Beyond that a level 17 tile is stretched 8 times and nothing on it is readable.

Before this, zooming past 17 offline showed the grey "no tile" pattern, and crews
reported the map as broken. Online, the app still requests real zoom 18 tiles from
the tile server when a connection exists and `map.online_tiles` is true, and caches
them in a separate 200 MB online cache that is not part of any pack.

Overzoomed tiles are generated on demand and kept in a 32-entry memory cache only.

## Read when

- the map looks blurry or grey when zoomed in
- changing the maximum zoom
