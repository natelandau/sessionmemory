---
title: photoglean writes EXIF GPS from the capture fix and strips every other tag except orientation and capture time
uuid: 1b99516e-b61f-4e74-9b2b-fea7c1f3630e
summary: Camera apps write device serials, owner names, and sometimes a stale location into
  EXIF; photoglean rewrites the metadata so a submitted photo carries only the app's own
  location fix, DateTimeOriginal, and Orientation.
created: '2026-03-05T14:02:51Z'
updated: '2026-03-05T14:02:51Z'
---
After the camera returns, `photoglean` reads the JPEG and writes a new one with a
fresh EXIF block. It keeps:

- `Orientation`, so the photo displays the right way up,
- `DateTimeOriginal` and `OffsetTimeOriginal`,
- `GPSLatitude`, `GPSLongitude`, `GPSAltitude`, `GPSHPositioningError`, and
  `GPSDateStamp`/`GPSTimeStamp`, all taken from the fix the app held when the
  shutter intent was launched, not from what the camera app wrote.

Everything else is dropped, including `BodySerialNumber`, `CameraOwnerName`, maker
notes, and embedded thumbnails.

The camera's own GPS tags are discarded on purpose: several camera apps cache a
location from hours earlier when the phone has no fix, and one wrote the location of
the depot where the phone was last on Wi-Fi.

The location used is also stored in `media.lat`, `media.lon`, and
`media.accuracy_m`, so the server never has to parse EXIF.

## Read when

- a photo's location is wrong or missing in the survey server
- privacy questions about what a photo file contains
