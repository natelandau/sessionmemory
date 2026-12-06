---
title: Spectrum uses a 1024-point FFT folded into 32 log-spaced bands
uuid: 31146644-0f9e-4cd3-a7aa-e4a6ac9448a7
summary: The visualizer runs a 1024-point FFT (about 43 Hz bins at 44.1 kHz) on the UI thread
  and folds it into 32 log-spaced bands from 40 Hz to 16 kHz, costing about 0.4 ms per tick.
created: '2026-03-18T16:08:20Z'
updated: '2026-03-18T16:08:20Z'
---
The spectrum taps the last 1024 frames written to the output, mixes them to mono,
applies a Hann window, and runs a 1024-point real FFT. At 44.1 kHz each bin is about
43 Hz wide, which is too coarse below 200 Hz but fine for a bar display.

The bins are folded into **32 bands**, spaced logarithmically between 40 Hz and
16 kHz. Each band shows the maximum, not the mean, of its bins; the mean made the
bass bands look flat. Bars fall at most 1 cell per tick so they decay smoothly.

It runs on the UI thread at every tick. Measured cost is about 0.4 ms per tick on a
2020 laptop, so it was never moved to its own thread. With `show_spectrum = false`
the tap is not even read.

## Read when

- changing the spectrum's band count or frequency range
- profiling UI thread time
