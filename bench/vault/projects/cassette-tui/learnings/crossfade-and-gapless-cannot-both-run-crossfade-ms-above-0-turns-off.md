---
title: Crossfade and gapless cannot both run; crossfade_ms above 0 turns off gapless lookahead
uuid: 8a86387f-6757-4342-97d3-c89b151d1f66
summary: Crossfade needs two decoders mixing at once while gapless joins one stream, so in
  the prototype setting playback.crossfade_ms above 0 disables the gapless path and logs that
  it did.
created: '2026-09-09T20:16:18Z'
updated: '2026-09-09T20:16:18Z'
---
The gapless path decodes the next track into the same ring buffer right after the
current one, sample-exact. A crossfade needs both tracks decoding at the same time
and a mixer stage before the buffer. The two paths share the lookahead trigger and
cannot both own it.

In the crossfade prototype, `[playback] crossfade_ms` above 0 wins: gapless lookahead
is off, and startup logs
`playback: crossfade_ms=4000 disables gapless`. Albums marked as gapless still get a
crossfade, which is wrong for live albums; the draft spec proposes skipping the fade
between tracks of one album.

Crossfade is not in a release yet.

## Read when

- working on crossfade or the gapless lookahead
