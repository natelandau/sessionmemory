---
title: vellumdec hands 24-bit audio over as packed S24_3LE; convert to f32 before the ring
  buffer
uuid: f41fcb28-e1ec-4229-9aa5-148c01a8c3f5
summary: The vellumdec decoder returns 24-bit samples packed in three bytes (S24_3LE), and
  cassette-decode must widen them to f32 itself or playback fails with "unsupported sample
  format".
created: '2026-01-12T12:59:43Z'
updated: '2026-01-12T12:59:43Z'
---
`vellumdec::Decoder::next_packet` returns samples in whatever layout the file stores.
For most 24-bit FLAC and WAV files that is `SampleFormat::S24_3LE`: three bytes per
sample, little endian, no padding byte. Everything downstream of the decoder
(`tapeloop`, the resampler, the volume stage) works in interleaved `f32`.

Before `convert::to_f32` learned the packed layout, opening such a file failed with:

```
decode: unsupported sample format S24_3LE in /music/Album/01 Track.flac
```

The conversion sign-extends the 24-bit value into an `i32` and divides by
`8_388_608.0` (2^23). Dividing by `i32::MAX` instead, which was tried first, makes
24-bit tracks play about 48 dB too quiet.

Source: `crates/cassette-decode/src/convert.rs`.

## Read when

- adding a sample format to `convert.rs`
- a 24-bit file plays silently or very quietly
