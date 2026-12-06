---
title: ReplayGain tag keys are matched case-insensitively; album mode falls back to track
  gain
uuid: 085f4bc0-2132-4f32-9747-d1dfafee2375
summary: ID3 TXXX frames spell REPLAYGAIN_TRACK_GAIN in any case, so vellumdec lowercases
  tag keys, and playback.replaygain = "album" uses the track gain when a file has no album
  gain.
created: '2026-07-08T21:40:21Z'
updated: '2026-07-08T21:40:21Z'
---
Vorbis comments use `REPLAYGAIN_TRACK_GAIN`, `REPLAYGAIN_ALBUM_GAIN`, and the matching
`_PEAK` keys. MP3 files store them in ID3 `TXXX` frames, and taggers disagree on case
(`replaygain_track_gain` is common). `vellumdec::tags` lowercases every key, so the
lookup in `cassette-core/src/gain.rs` uses lowercase only.

`[playback] replaygain` takes `"off"`, `"track"` (default), or `"album"`. In album
mode a file with no album gain uses its track gain and logs once per file at debug
level. A file with neither plays unchanged.

Clipping prevention: the applied gain is reduced so that `peak * gain` stays at or
below 1.0, using the peak tag that matches the mode.

## Read when

- ReplayGain seems to have no effect on MP3 files
- changing gain computation
