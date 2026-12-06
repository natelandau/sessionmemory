---
title: playback.preamp_db is clamped to -15..15 dB with a warning
uuid: 54ef6e27-2222-4d3c-ab6b-0eed339364f8
summary: 'A preamp above 15 dB clipped nearly every track even with peak protection, so cassette
  clamps playback.preamp_db to -15..15 and logs "replaygain: preamp 18.0 dB outside -15..15,
  clamped".'
created: '2026-07-08T21:40:58Z'
updated: '2026-07-08T21:40:58Z'
---
`[playback] preamp_db` is added to the ReplayGain value before it is applied (default
0.0). It also applies when `replaygain = "off"`, as a plain volume offset.

Peak-based clipping prevention keeps a single file from clipping, but a large preamp
combined with files that have no peak tags still clipped. Values are clamped at
config load:

```
replaygain: preamp 18.0 dB outside -15..15, clamped
```

The limit is in `GainConfig::PREAMP_RANGE`. The settings screen's slider uses the
same constant, so they cannot disagree.

## Read when

- a user reports distortion after raising the preamp
- changing gain config validation
