---
title: MPRIS reports Position in microseconds; milliseconds made desktop widgets jump
uuid: d36173ae-83cb-4775-a04b-29c4e8a2c121
summary: The Linux-only mpris feature exposes org.mpris.MediaPlayer2.cassette on the session
  bus, and Position and Seek offsets must be microseconds, not the milliseconds the player
  uses internally.
created: '2026-08-26T18:21:57Z'
updated: '2026-08-26T18:21:57Z'
---
Media keys and desktop widgets on Linux reach cassette through MPRIS. It is behind the
cargo feature `mpris` (on by default in Linux release builds, absent on macOS) and
registers the bus name `org.mpris.MediaPlayer2.cassette`.

The MPRIS interface counts time in microseconds (`Position`, `Seek` offset,
`mpris:length`). The first version passed the player's internal milliseconds, and the
desktop's progress bar jumped to the end within a second. `mpris.rs` converts at the
boundary with `ms * 1000` and nowhere else.

Without a session bus (SSH, headless), registration fails and logs
`mpris: no session bus, media keys disabled` once; playback is unaffected.

## Read when

- media keys or desktop progress bars misbehave
- touching the mpris module
