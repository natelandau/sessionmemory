---
title: Photos are downscaled to a 2560 pixel long edge at JPEG quality 82 before they are stored
uuid: 36ca7a49-e786-4e1b-b94e-002d00cd388d
summary: media.max_long_edge_px (2560) and media.jpeg_quality (82) cut a typical 12 MB camera
  photo to about 1.1 MB; the original is deleted once the resized copy is written and
  fsynced.
created: '2026-03-05T16:20:31Z'
updated: '2026-03-05T16:20:31Z'
---
`photoglean` decodes the camera file with `inSampleSize` to the nearest power of two
above the target, then scales to exactly `media.max_long_edge_px` (default `2560`) on
the long edge and encodes at `media.jpeg_quality` (default `82`).

Measured on 120 field photos from three phones: median 12.4 MB in, 1.1 MB out. At
quality 90 the median was 2.3 MB with no difference the survey reviewers could see
at 100% zoom on bark and lichen close-ups.

Order matters for crash safety:

1. write `media/<recordId>/<mediaId>.jpg.tmp`,
2. `fsync` it, rename to `.jpg`,
3. insert the `media` row,
4. delete the camera's original in `media/pending/`.

A crash before step 3 leaves an orphan file that `MediaJanitor` deletes on the next
start; a crash after it leaves the original, which the janitor also removes.

Photos smaller than the target are re-encoded but never upscaled. A server field can
request `"max_long_edge_px": 4000` for close-up specimen photos; the app caps any
request at 4096.

## Read when

- users complain about photo storage or upload size
- photos look too soft for identification
