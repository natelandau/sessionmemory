---
title: A tile pack covering more than map.pack_max_tiles (60000) tiles is refused when the region is drawn
uuid: ce594f32-62d4-4f03-b574-c5b0835d4dc1
summary: The region picker counts tiles for zoom 10 to 17 before requesting a pack and blocks
  the request above 60000, which at zoom 17 is roughly 45 square kilometers, with a message
  telling the surveyor to draw a smaller area.
created: '2026-05-07T15:02:18Z'
updated: '2026-05-07T15:02:18Z'
---
Besides the server's prepared packs, a surveyor can draw a custom region on the map.
`RegionPicker` counts the tiles the region needs for every zoom from `map.min_zoom`
(10) to `map.max_zoom` (17) as the rectangle is dragged, and shows the count and an
estimated size (counted tiles times 12 KB).

Above `map.pack_max_tiles` (default `60000`) the Download button is disabled with
"This area needs 84,210 map tiles. The limit is 60,000. Draw a smaller area." The
server enforces the same number and answers
`422 {"error": "pack_too_large", "tiles": 84210, "max": 60000}`.

Zoom 17 dominates: it holds about three quarters of the tiles. 60,000 tiles is roughly
45 km2 at mid latitudes, which covers every survey area in the current contracts.

The limit exists because the server renders custom packs on demand and a 500 km2
request tied up a render worker for 40 minutes.

## Read when

- a custom map region cannot be downloaded
- changing the zoom range of offline maps
