---
title: Cue sheet support
created: '2026-11-10T11:20:00Z'
updated: '2026-11-17T16:10:00Z'
status: shipped
---
# Cue sheet support

Show and play single-file album images (one FLAC or WAV holding a whole CD) as
separate tracks, using the `.cue` sheet stored next to them.

## Goals

- A cue sheet next to an image turns the image into one library row per track, with
  titles and performers from the sheet.
- Seek, gapless joins, ReplayGain, and listen history work for cue tracks as for
  files.
- The image itself is hidden from the library when its cue sheet is valid.

## Non-goals

- Writing or editing cue sheets.
- Cue sheets that reference more than one audio file. These are read only for their
  first `FILE`, and the scanner logs `cue: album.cue has 2 FILE entries, using the
  first`.
- Embedded cue sheets in FLAC `CUESHEET` blocks. Possible later; few files in the test
  libraries had them.

## Design

The scanner looks for `<stem>.cue` beside every audio file and, failing that, any
single `.cue` in the folder whose `FILE` line names the audio file. It parses `TITLE`,
`PERFORMER`, `TRACK nn AUDIO`, and `INDEX 01`. Each track becomes a row in `tracks`
with the image's path and `cue_start` / `cue_end` in samples (`cue_end` of the last
track is the image length). Migration `0004_cue.sql` added the two columns.

Time conversion: `INDEX 01 mm:ss:ff` is in CD frames of 1/75 second:
`frames = (mm * 60 + ss) * 75 + ff`, `samples = frames * rate / 75`, all integer math.
Reading `ff` as sixtieths started tracks up to 250 ms early. `INDEX 00` (pregap) is
parsed and ignored.

The decoder opens the image, seeks to `cue_start`, and reports end of track at
`cue_end`. Consecutive cue tracks are the same stream, so the gapless join is a
`TrackBoundary` marker with no decoder change at all.

Encoding: UTF-8 first, then Windows-1252 with a log line. Other legacy codepages are a
known limit; titles may show the wrong characters.

A cue sheet naming a missing file (often `album.wav` after the image was converted to
FLAC) is ignored, and the image shows as one track:
`cue: album.cue names missing file album.wav`. Setting `[library] cue_match_stem = true`
makes the scanner accept a cue sheet whose `FILE` differs from the image only by
extension. It is off by default because some folders hold both a WAV and a FLAC image
with one cue sheet.

## Testing

- Parser table: valid sheets, sheets with BOM, Windows-1252 titles, missing `INDEX 01`,
  two `FILE` entries.
- Conversion: `00:00:74` is 74 frames, `01:00:00` is 4500 frames, at 44.1 kHz frame 75
  is sample 44100.
- Gapless capture of a cue image against the same image played whole: identical.
- Scanner: an image with a cue sheet produces N rows and no row for the image itself.
