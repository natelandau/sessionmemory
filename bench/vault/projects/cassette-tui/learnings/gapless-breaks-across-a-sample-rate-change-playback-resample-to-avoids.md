---
title: Gapless breaks across a sample rate change; playback.resample_to avoids it
uuid: 657bf824-c301-4403-be88-c45db5a0e105
summary: When consecutive tracks have different sample rates the sinkhole stream must be reopened,
  leaving a 30 to 80 ms gap, unless playback.resample_to pins one output rate.
created: '2026-05-13T11:58:20Z'
updated: '2026-05-13T11:58:20Z'
---
`sinkhole` streams have a fixed sample rate. When track B's rate differs from track
A's (44.1 kHz then 48 kHz is common in mixed libraries), the pipeline drains the
ring buffer, closes the stream, and opens a new one. That takes 30 to 80 ms
depending on the backend, and gapless is lost at that boundary.

`[playback] resample_to = 48000` keeps one stream open at a fixed rate and runs every
track through the `stepdown` resampler. The default is unset (play each track at its
own rate), because resampling is not bit-perfect and some users care.

The debug log shows `output: reopening stream 44100 -> 48000 Hz (gapless lost)` at
each such boundary.

## Read when

- a gap remains between tracks with gapless on
- changing how output streams are opened
