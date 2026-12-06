---
title: ReplayGain volume normalization
summary: Apply track or album gain from existing ReplayGain tags, lowered when needed so the
  peak never clips, and show the applied gain in the interface.
created: '2026-07-01T09:30:00Z'
updated: '2026-07-15T10:30:00Z'
status: shipped
---
# ReplayGain volume normalization

Play tracks from different albums at similar loudness by applying the ReplayGain
values stored in their tags, without clipping and without changing the files.

## Goals

- Apply track or album gain from existing tags in FLAC, Vorbis, and MP3.
- Never clip because of a positive gain.
- Show the applied gain so users understand why a track is quieter.

## Non-goals

- Computing ReplayGain values. cassette reads tags written by other tools.
- EBU R128 tags (`R128_TRACK_GAIN` in Opus). Opus is not a supported format.
- Dynamic range compression or a limiter.

## Design

Tags read, case-insensitively (keys are lowercased by `vellumdec::tags`):
`replaygain_track_gain`, `replaygain_track_peak`, `replaygain_album_gain`,
`replaygain_album_peak`. Values look like `-6.48 dB` and `0.988525`; the parser
accepts the unit with or without a space and with or without `dB`.

`[playback] replaygain` is `"off"`, `"track"` (default), or `"album"`. In album mode a
file without album gain falls back to track gain. A file with no gain tags plays at
unity.

The factor is computed once per track when it starts:

```
gain_db = selected_gain + preamp_db
factor  = min(10 ^ (gain_db / 20), 1 / selected_peak)   # peak limit only when a peak tag exists
```

`[playback] preamp_db` defaults to 0.0, is clamped to -15..15 with a warning, and also
applies when ReplayGain is off. The factor is applied in the same loop as the volume
multiply, after resampling.

With gapless joins, the factor for the next track takes effect exactly at the
`TrackBoundary` marker: the worker writes the factor into the marker, and the output
callback swaps it when it consumes the marker.

The now-playing format line shows `RG -6.4 dB (album)`, or
`RG -2.1 dB (track, no album gain)` when album mode fell back.

## Testing

- Parsing table: `-6.48 dB`, `-6.48dB`, `+1.2 dB`, `-6.48`, and garbage values (which
  are ignored with a debug log).
- Mode table: each combination of present and missing track and album tags in each
  mode, asserting the selected gain and the fallback label.
- Peak limit: gain +6 dB with peak 0.9 gives a factor of 1/0.9, not 2.0.
- Gapless boundary: two tracks with different gains in the `null` backend capture;
  the factor changes at the boundary sample and not before.
