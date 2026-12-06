---
title: ui.tick_ms is clamped to at least 16 because lower values peg a CPU core
uuid: b8134e77-a4c9-427d-af6c-72f9b192e0d9
summary: A tick below 16 ms made gridquill flush stdout so often that the terminal process
  used a whole core on macOS, so cassette clamps ui.tick_ms to 16..1000 and warns.
created: '2026-03-25T20:08:59Z'
updated: '2026-03-25T20:08:59Z'
---
`[ui] tick_ms` is how often the UI loop redraws (default 50). Someone set it to 5 to
make the spectrum smoother. cassette itself stayed under 10% CPU, but the terminal
emulator went to 100% of one core, because every tick ends with a `gridquill` flush
and the terminal re-parses and repaints each time.

Values are clamped to 16..1000 at config load, with the warning:

```
config: ui.tick_ms 5 below minimum 16, using 16
```

16 ms is roughly one frame at 60 Hz; faster ticks are not visible anyway. When
paused and with the spectrum hidden, the loop sleeps until input or a playback event
instead of ticking.

## Read when

- the terminal uses a lot of CPU while cassette runs
- changing the UI loop timing
