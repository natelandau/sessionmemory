---
title: Photo attachments with GPS tags
created: '2026-03-02T09:00:00Z'
updated: '2026-03-10T14:00:00Z'
status: shipped
---
# Photo attachments with GPS tags

Make photos a reliable part of a record: captured through any camera app, resized to a
size crews can afford to upload, tagged with the app's own location fix, stripped of
metadata that does not belong in a survey, and never lost between the shutter and the
database. Replaces the basic photo field from January, which stored whatever the camera
returned.

## Goals

- Every photo the camera reports as taken is attached, on every camera app in the test set.
- A photo's location comes from the app's fix at capture time, with its accuracy and age
  recorded, never from a camera app's cached guess.
- Photos are small enough that a day's work uploads over a site hotspot.
- No device serials, owner names, or maker notes leave the phone.
- A crash at any point between shutter and database leaves either a complete attachment or
  nothing, and no orphan files that grow forever.

## Non-goals

- Video and audio attachments.
- In-app camera UI. The system camera intent is used; crews already know their camera.
- Resumable or chunked upload. Photos are sent one request each for now.
- Editing or annotating photos.

## Design

### Capture

`PhotoCaptureContract` owns the camera round trip:

1. create an empty file at `filesDir/media/pending/<mediaId>.jpg`,
2. get its content URI from the `app.fieldnote.android.files` FileProvider (paths in
   `res/xml/file_paths.xml`, exposing only `media/pending/`),
3. launch `MediaStore.ACTION_IMAGE_CAPTURE` with the URI in `EXTRA_OUTPUT` and
   `FLAG_GRANT_WRITE_URI_PERMISSION`,
4. on `RESULT_OK`, ignore the returned intent and check that the file is non-empty.

Reading the photo from the result intent failed on two of six test phones, whose camera
apps return `RESULT_OK` with a null intent. A zero-byte file after `RESULT_OK` (seen on
one camera app that saved to its own gallery instead) deletes the file and shows "The
camera did not save the photo. Try again, or pick it from the gallery."

The gallery picker (`PickVisualMedia`, images only) copies the chosen image into the same
pending location and continues through the same pipeline.

`pendingPhotoUri` is kept in the capture screen's `SavedStateHandle`, so a result that
arrives after process death still attaches.

### Processing

`photoglean` 2.0 turns the pending file into the stored photo:

- decode with `inSampleSize` to the nearest power of two above the target, then scale to
  `media.max_long_edge_px` (default 2560) on the long edge; never upscale,
- encode JPEG at `media.jpeg_quality` (default 82),
- write a new EXIF block (see below),
- compute the sha256 of the final file.

On 120 pilot photos from three phones the median went from 12.4 MB to 1.1 MB. Quality 90
doubled the size with no difference reviewers could see at 100% zoom. A schema field may
ask for `"max_long_edge_px": 4000` for specimen close-ups; the app caps requests at 4096.

Write order:

1. write `media/<recordId>/<mediaId>.jpg.tmp`, fsync,
2. rename to `.jpg`,
3. insert the `media` row,
4. delete the pending original.

`MediaJanitor` runs at app start and after each capture and deletes any file under
`media/` with no row, and any pending file older than one hour.

### Metadata

The new EXIF block holds only:

- `Orientation`,
- `DateTimeOriginal` and `OffsetTimeOriginal`,
- `GPSLatitude`, `GPSLongitude`, `GPSAltitude`, `GPSHPositioningError`, `GPSDateStamp`,
  `GPSTimeStamp`, from the app's fix.

Everything the camera wrote is dropped, including its own GPS tags. Camera apps were seen
writing a location hours old when the phone had no fix, and one wrote the depot's
location from the last Wi-Fi connection. `BodySerialNumber`, `CameraOwnerName`, maker
notes, and thumbnails are dropped as personal or device data.

### Location

While a form with a photo field is open, the app requests high-accuracy updates every
`location.interval_ms` (default 5000) from the fused location provider. When the camera
is launched, the newest fix is classified:

| `gps_status` | Rule |
| --- | --- |
| `ok` | age at most `media.gps_fix_max_age_s` (30) and accuracy at most `media.gps_min_accuracy_m` (25) |
| `coarse` | fresh, but accuracy worse than 25 m |
| `stale` | older than 30 s, or no fix |

`ok` and `coarse` fixes go into EXIF and into `media.lat`, `media.lon`, `media.accuracy_m`;
the server reads the columns, never the EXIF. A `stale` photo has no location and the
field shows "No recent location for this photo".

The photo is always kept. Refusing it on a stale fix was tried with the pilot crew and
dropped the same day: under canopy, fixes stay above 25 m for minutes and crews switched to
a second phone, losing the link to the record. A schema field can set
`"require_gps": true`, which blocks Submit until each of its photos is `ok`.

Location permission is requested when a form with a photo or geopoint field is first
opened, with a one-screen explanation. Without it every photo is `stale`.

### Database

Version 2 adds to `media`: `sha256`, `lat`, `lon`, `accuracy_m`, `fix_time`,
`gps_status`, `upload_state` (`pending`, `uploaded`), `bytes`, `width`, `height`.
Existing basic photos migrate with `gps_status = 'stale'` and their sha256 computed at
first start.

### Limits

| Key | Default | Meaning |
| --- | --- | --- |
| `media.max_photos_per_field` | 20 | the add button hides at the limit |
| `media.max_long_edge_px` | 2560 | resize target |
| `media.jpeg_quality` | 82 | encode quality, range 50 to 95 |
| `media.gps_fix_max_age_s` | 30 | freshness for `ok` |
| `media.gps_min_accuracy_m` | 25 | accuracy for `ok` |
| `location.interval_ms` | 5000 | update interval while a photo form is open |

### Thumbnails

The record screen and the form show 320 px thumbnails generated on first display into
the cache directory, keyed by `mediaId`. They are disposable: Android may clear the cache
at any time and they are rebuilt. Thumbnails are never uploaded.

### Upload

Until a later design replaces it, each photo is sent once its record is accepted by the
server: `PUT /v2/media/{mediaId}` with the JPEG body and an `X-Fieldnote-Sha256` header.
The server answers 201 and the app sets `upload_state = 'uploaded'`. A failed upload is
retried on the next sync. A record can show on the server before its photos; the server
displays those photos as pending.

### Deleting photos

Removing a photo from a draft deletes its row and file immediately. Removing one from a
submitted record that is being corrected marks it `deleted` and sends a delete on the
next sync; the file is removed after the server confirms.

### Storage

The offline capture spec set `drafts.min_free_mb` to 200 and asked for a revisit once
photos were compressed. At 1.1 MB per photo, 200 MB is about 180 photos, which covers a
normal day; the value stays.

Photos get their own floor: the camera is not launched when free space is under
`media.min_free_mb` (default 100), with "Phone storage is almost full. Free up space to
take more photos." The check runs before launch rather than after, because a camera app
that runs out of space mid-save produces the zero-byte file case above with no reason
given.

`photoglean` needs the pending original and the resized copy on disk at once for a moment,
so the check also requires twice the size of the largest pending original, which in
practice is about 25 MB.

### Messages

| Situation | Shown to the surveyor |
| --- | --- |
| camera returned nothing | "The camera did not save the photo. Try again, or pick it from the gallery." |
| no fresh location | "No recent location for this photo" on the thumbnail |
| coarse location | "Location accurate to 40 m" on the thumbnail, with the real figure |
| `require_gps` not met at Submit | "Retake 2 photos in Tree condition with a good location" |
| storage low | "Phone storage is almost full. Free up space to take more photos." |
| field at its photo limit | add button hidden, "20 of 20 photos" under the field |
| location permission denied | "Fieldnote can't add locations to photos" with a Settings link |

All messages name the next step, since crews read them standing in a field and support is
hours away.

## Testing

- The six-phone test set (three manufacturers, Android 10 to 15, four different camera
  apps) runs the manual capture checklist each release: camera photo, gallery photo,
  process death during capture (background process limit set to none), airplane mode,
  location off.
- `PhotogleanPipelineTest` (JVM, fixtures in `core/media/src/test/resources/jpeg/`):
  resize targets, no upscale, EXIF tags kept and dropped, sha256 matches the file.
- `GpsClassifierTest`: one table of fix ages and accuracies against expected status.
- `MediaJanitorTest`: crash points 1 to 4 above, simulated by stopping the pipeline at each
  step, and checks that the janitor leaves either a complete attachment or nothing.

## Rollout

Ships in 1.1.0 to the pilot crew and the wetland crew. Watch the server's share of photos
with `gps_status = 'stale'` per crew; above 20% for a week means the location rules or the
permission flow need another look.
