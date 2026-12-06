---
title: The sinkhole output callback must never take a lock; volume is an AtomicU32
uuid: e52fec14-2d75-4a6a-8584-0f4ce50ee168
summary: Taking a Mutex inside the realtime sinkhole callback caused clicks on macOS when
  the UI thread held it, so volume and pause state cross threads as atomics.
created: '2026-01-12T13:00:57Z'
updated: '2026-01-12T13:00:57Z'
---
The `sinkhole` output callback runs on the operating system's realtime audio thread.
Any blocking call there can miss the deadline. Volume used to live in a
`Mutex<f32>` shared with the UI; holding the volume key made the UI thread take the
lock 20 times a second, and on macOS each contended lock produced a click.

Volume is now an `AtomicU32` holding `f32::to_bits`, read with `Ordering::Relaxed`.
Pause is an `AtomicBool`. Anything larger that the callback needs (a new track's
format, a seek) goes through the `tapeloop` buffer as a control marker, never
through shared state.

`clippy::await_holding_lock` does not catch this. The rule is enforced by review
and by the comment at the top of `crates/cassette-core/src/output.rs`.

## Read when

- adding state the output callback reads
- hearing clicks only while pressing keys
