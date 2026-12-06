---
title: A photo is GPS-tagged only from a fix younger than 30 seconds and better than 25 meters
uuid: 0e48faaf-9a27-4790-be67-2ed43d76c1d6
summary: media.gps_fix_max_age_s (30) and media.gps_min_accuracy_m (25) decide whether a
  photo gets a location; otherwise it is saved with gps_status stale or coarse and the field
  shows a warning instead of blocking the surveyor.
created: '2026-03-05T15:38:14Z'
updated: '2026-03-05T15:38:14Z'
---
While a form with a photo field is open, the app requests location updates every
`location.interval_ms` (default `5000`) from the fused location provider at high
accuracy. When the shutter is launched it takes the newest fix and classifies it:

| `media.gps_status` | Condition |
| --- | --- |
| `ok` | age at most `media.gps_fix_max_age_s` (30) and accuracy at most `media.gps_min_accuracy_m` (25) |
| `coarse` | fresh but accuracy worse than 25 m |
| `stale` | older than 30 s, or no fix at all |

Only `ok` and `coarse` fixes are written to EXIF and the `media` row. A `stale` photo
has no location, and the field shows "No recent location for this photo".

Blocking the photo was tried in the first build and dropped the same day: under tree
cover the fix can stay above 25 m for minutes, and crews took photos with a second
phone instead, which lost the link to the record entirely.

The server can make `ok` mandatory per field with `"require_gps": true` in the schema;
then Submit is refused until each photo in that field is retaken with a good fix.

## Read when

- photos arrive at the server with no location
- tuning location accuracy rules for a survey
