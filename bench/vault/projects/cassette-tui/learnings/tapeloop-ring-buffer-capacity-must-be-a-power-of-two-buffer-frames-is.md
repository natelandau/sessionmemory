---
title: tapeloop ring buffer capacity must be a power of two; buffer_frames is rounded up
uuid: b7b3ff7b-623d-48df-8cd5-8cc6f137bdc5
summary: tapeloop::TapeLoop::with_capacity panics unless the capacity is a power of two, so
  cassette rounds playback.buffer_frames up to the next power of two before building the buffer.
created: '2026-01-12T13:00:20Z'
updated: '2026-01-12T13:00:20Z'
---
`tapeloop` indexes its slots with a bit mask instead of a modulo, so
`TapeLoop::with_capacity(n)` panics with `capacity must be a power of two` for any
other `n`. A user who set `buffer_frames = 3000` crashed the player at start.

`PlaybackConfig::ring_capacity()` now returns `buffer_frames.next_power_of_two()`
times the channel count, so 3000 becomes 4096 frames. The config value is not
rewritten; only the buffer is larger than asked. The debug log line
`ring buffer: 4096 frames x 2 channels` shows the size actually used.

The capacity is counted in samples, not frames. Passing the frame count alone gave
stereo files half the intended buffer, which made the first underrun measurements look
worse than the math predicted.

## Read when

- touching `PlaybackConfig` or `TapeLoop` construction
- a crash at startup mentions `capacity must be a power of two`
