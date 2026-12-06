---
title: Gapless MP3 needs the LAME header's encoder delay and padding, else a 1105-sample click
uuid: fa50dad1-f12a-41f0-9a18-19980e199f78
summary: MP3 files carry encoder delay and padding in the LAME/Info header; without trimming
  them, gapless transitions leave a gap of about 1105 samples, so cassette reads vellumdec::tags::LameInfo.
created: '2026-05-06T22:36:29Z'
updated: '2026-05-06T22:36:29Z'
---
Gapless playback pre-decodes the next track `gapless_lookahead_ms` (default 2000)
before the current one ends and joins the two streams in the ring buffer. FLAC and
Vorbis joined cleanly. MP3 left an audible tick between tracks of a live album.

MP3 encoders add silent samples at the start (encoder delay) and the end (padding).
The LAME extension of the Xing or Info frame records both. `vellumdec::tags::LameInfo`
exposes them as `delay` and `padding`; the decoder now drops that many samples from
the start and end of each MP3.

When the header is missing, cassette assumes the common default of 576 + 529 = 1105
samples of delay and no padding, which removes most of the tick.

## Read when

- a gap or click appears between MP3 tracks only
- adding gapless support for another lossy format
