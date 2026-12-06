---
title: Crossfade between tracks
summary: Add a crossfade_ms setting that mixes the end of one track into the next from a second
  decode worker with an equal-power curve, while albums played in order keep their gapless
  joins.
created: '2026-09-05T17:45:00Z'
updated: '2026-09-09T20:25:00Z'
status: draft
---
# Crossfade between tracks

Fade the end of one track into the start of the next for playlists of unrelated
tracks, without breaking gapless playback for albums that are meant to be continuous.

## Goals

- `[playback] crossfade_ms` (0 to 12000, default 0) fades between tracks with an
  equal-power curve.
- Albums played in order keep their gapless joins even with crossfade on.
- ReplayGain stays correct for both tracks during the fade.

## Non-goals

- Beat matching or tempo sync.
- Fades on manual skip (`next`). A skip cuts immediately.
- Per-playlist crossfade settings.

## Design

A second decode worker opens the next track `crossfade_ms` before the end of the
current one. A mixer stage before the ring buffer combines the two streams with gains
`cos(t * pi/2)` and `sin(t * pi/2)`, where `t` runs from 0 to 1 over the fade. When the
fade completes, the first worker stops and the second becomes primary.

Crossfade and the gapless lookahead share the same trigger. The rule proposed here:
when the current and next tracks share an album id and the next track number is the
current one plus 1 (or the next disc's first track), use the gapless join; otherwise
crossfade. The prototype on the `crossfade-proto` branch does not have this rule yet:
any `crossfade_ms > 0` disables gapless and logs
`playback: crossfade_ms=4000 disables gapless`.

ReplayGain moves from the single gain stage to each worker, so each stream is scaled
before mixing.

## Open questions

- Different sample rates during a fade require resampling one stream. Either force
  `resample_to` when crossfade is on, or resample only the incoming stream to the
  current rate. Undecided.
- Should the fade shorten for tracks shorter than twice `crossfade_ms`? Proposed: fade
  over at most a quarter of the shorter track.
- What `now` and MPRIS report during the fade: proposed, the incoming track from the
  fade's midpoint.

## Testing

Capture tests on the `null` backend: a fade between two sine fixtures at different
frequencies must show constant summed power within 0.5 dB across the fade, and an
in-order album with crossfade on must still pass the gapless capture tests.
