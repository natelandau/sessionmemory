---
title: Spectrum visualizer
created: '2026-03-14T11:00:00Z'
updated: '2026-03-18T16:20:00Z'
status: shipped
---
# Spectrum visualizer

Show a live frequency spectrum of what is playing in the now-playing screen, cheaply
enough to run on the UI thread at the default tick.

## Goals

- A bar spectrum that moves with the music and reads well at 40 to 200 columns.
- No extra thread and under 1 ms per tick on the laptop.
- Works on the Linux console and in terminals without block glyphs.

## Non-goals

- Accuracy as a measuring tool. This is decoration.
- Waveform or oscilloscope views.
- A spectrum in screens other than now playing.

## Design

The output stage copies each block it passes to `sinkhole` into a tap: a 2048-frame
`tapeloop` that overwrites the oldest samples, so the realtime callback never waits for
the UI. At each tick, the UI reads the newest 1024 frames, mixes them to mono, applies
a Hann window, and runs a 1024-point real FFT.

Bins are folded into 32 bands spaced logarithmically from 40 Hz to 16 kHz. A band's
value is the maximum magnitude of its bins in decibels, mapped from -70..0 dBFS to the
bar height. Bars rise immediately and fall at most one cell per tick.

`[ui] show_spectrum` (default `true`) turns it off; then the tap is not read.
`[ui] spectrum_charset` is `"blocks"`, `"braille"`, or `"ascii"`, with `"ascii"`
picked automatically under `TERM=linux`. The gradient runs from the theme's
`spectrum_low` to `spectrum_high` color.

## Testing

- Feed a pure 1 kHz sine and assert the band containing 1 kHz is the maximum and
  bands two away are at least 30 dB lower.
- Silence gives all bars at zero height.
- Benchmark `spectrum` in `cassette-ui` and fail CI if it exceeds 1 ms on the runner
  (the runner is slower than the laptop; 0.38 ms there).
