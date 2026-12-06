---
title: stepdown resampler presets are 2, 16, and 64 taps; high costs 9% CPU on a Raspberry
  Pi 4
uuid: 047e2168-6e50-4ddc-ace8-8f9bcedc842f
summary: playback.resample_quality "fast" is linear, "medium" a 16-tap windowed sinc, and
  "high" a 64-tap sinc that takes about 9% of one Pi 4 core at 96 kHz to 48 kHz.
created: '2026-05-27T07:41:33Z'
updated: '2026-05-27T07:41:33Z'
---
`stepdown` is the in-house resampler crate under `crates/stepdown`. It has three
presets, chosen with `[playback] resample_quality`:

| Value      | Filter                   | Pi 4 CPU, 96k to 48k stereo |
| ---------- | ------------------------ | --------------------------- |
| `"fast"`   | linear interpolation     | under 1%                    |
| `"medium"` | 16-tap Kaiser-windowed sinc | about 3%                 |
| `"high"`   | 64-tap Kaiser-windowed sinc | about 9%                 |

The default is `"medium"`. `"fast"` has audible aliasing on cymbals when going down
from 96 kHz and exists for very slow boards. The numbers come from
`cargo bench -p stepdown --bench presets` on a Pi 4 at stock clocks.

The resampler only runs when the track rate differs from the output rate.

## Read when

- a user on a single-board computer reports stutter with resampling on
- adding a resampler preset
