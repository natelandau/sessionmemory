---
title: Cue sheet INDEX times count frames of 1/75 second, not 1/60
uuid: dc69c097-d76f-4676-980d-5af781dd4c8d
summary: A CUE INDEX like 03:15:42 is minutes, seconds, and CD frames at 75 per second; the
  first parser used 60 and started tracks up to 250 ms early.
created: '2026-11-17T16:01:23Z'
updated: '2026-11-17T16:01:23Z'
---
Cue sheets split one long audio file into tracks. Each `INDEX 01 mm:ss:ff` line marks a
track start where `ff` is a CD frame, and a CD has 75 frames per second. The first
parser read `ff` as a 1/60 fraction, so the start of track 2 on a 70-minute image
landed up to 250 ms early and played the end of track 1.

`cue::parse_index` converts with `(mm * 60 + ss) * 75 + ff` to frames, then to
samples with `frames * sample_rate / 75`. Integer math only; a float version gave
off-by-one samples on long images.

`INDEX 00` (pregap) is read but ignored for playback, matching how most players
treat it.

## Read when

- tracks from a cue sheet start early or late
- touching the cue parser
