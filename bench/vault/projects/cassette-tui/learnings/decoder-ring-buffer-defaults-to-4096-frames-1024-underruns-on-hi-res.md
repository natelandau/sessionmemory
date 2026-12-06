---
title: Decoder ring buffer defaults to 4096 frames; 1024 underruns on hi-res FLAC
uuid: f5057fee-4c3e-4459-82dd-21250b729601
summary: 'playback.buffer_frames defaults to 4096 because the original 1024 starved the output
  callback on 24-bit/96 kHz FLAC, logging "sinkhole: underrun".'
created: '2026-01-12T12:59:06Z'
updated: '2026-01-12T12:59:06Z'
---
The decode worker in `cassette-decode` fills a `tapeloop` ring buffer that the
`sinkhole` output callback drains. The size of that buffer is
`[playback] buffer_frames` in `cassette.toml`, and the default is **4096 frames**.

The first cut used 1024. On 24-bit/96 kHz FLAC the decode worker sometimes took
longer than one callback period to refill, and the log filled with lines like:

```
sinkhole: underrun (wanted 1024 frames, had 312)
```

Each underrun is an audible click. At 4096 frames there were zero underruns over a
full album on the test laptop, at the cost of about 43 ms extra latency at 96 kHz,
which only matters for the seek and pause response, not for playback.

Values below 1024 are rejected at config load with
`config: playback.buffer_frames must be at least 1024 (got 512)`.

## Read when

- hearing clicks or seeing `sinkhole: underrun` in the log
- changing `buffer_frames` or the decode worker's refill loop
