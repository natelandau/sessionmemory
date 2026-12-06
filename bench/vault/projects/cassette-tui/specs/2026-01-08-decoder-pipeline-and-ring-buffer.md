---
title: Decoder pipeline and ring buffer
summary: Decode on a worker thread into a ring buffer of 4096 frames that the realtime audio
  callback reads without locks, so a slow disk read never causes an underrun.
created: '2026-01-08T10:15:00Z'
updated: '2026-01-13T09:02:00Z'
status: shipped
---
# Decoder pipeline and ring buffer

This spec defines how cassette turns a file on disk into sound: which threads exist,
what crosses between them, and how the buffer between decoding and output is sized. It
is the foundation for gapless playback, ReplayGain, and the spectrum, which all hook
into the stages defined here.

## Goals

- Play FLAC, WAV, Ogg Vorbis, and MP3 files from local disks and network mounts
  without audible dropouts on a 2020 laptop and on a Raspberry Pi 4.
- Keep the realtime audio callback free of locks, allocation, and logging.
- Respond to pause within 100 ms and to seek within 250 ms at 44.1 kHz.
- Let one config key, `[playback] buffer_frames`, trade latency against robustness.
- Keep the UI thread unaware of decoding: it sends commands and receives events.

## Non-goals

- Gapless playback. The pipeline must allow it later, but this spec ends tracks with
  a short gap. A separate spec covers joining tracks.
- Streaming from network URLs. Files only; a URL in the queue is rejected with
  `decode: not a local file: https://...`.
- DSP effects (equalizer, crossfade). The design leaves a slot for a processing
  stage, nothing more.
- AAC, Opus, and ALAC. `vellumdec` can decode some of them, but they are not tested and
  not promised.

## Background

cassette is a terminal music player written in Rust. The workspace has the binary
crate `cassette` and library crates `cassette-core` (player state and output),
`cassette-decode` (file decoding), `cassette-ui` (terminal interface), and, later,
`cassette-store`. Three third-party building blocks are used:

- `vellumdec`, a pure-Rust decoder library with a packet-based API
  (`Decoder::next_packet() -> Result<Packet, DecodeError>`) and tag reading under
  `vellumdec::tags`.
- `tapeloop`, a single-producer single-consumer lock-free ring buffer of `f32`.
- `sinkhole`, a thin abstraction over the platform audio APIs with backends `alsa`,
  `coreaudio`, and `null`. It calls a user callback with a mutable slice to fill.

## Design

### Threads

There are exactly three long-lived threads involved in playback:

1. **UI thread.** Owns the terminal and the queue. Sends `PlayerCommand`s on a
   bounded channel (capacity 64) and receives `PlayerEvent`s on another.
2. **Decode worker** (`decode-worker`). Owns the `vellumdec::Decoder` for the current
   track and the producer side of the ring buffer. Converts every packet to
   interleaved `f32` and pushes it.
3. **Output callback.** Not a thread cassette creates: the operating system's audio
   thread, which `sinkhole` calls with a buffer to fill. It owns the consumer side of
   the ring buffer.

### Commands and events

`PlayerCommand` is `Play(PathBuf)`, `Pause`, `Resume`, `Stop`, `Seek(u64 /* ms */)`,
and `SetVolume(f32)`. `PlayerEvent` is `Started { format }`, `Position { ms }` (sent
at most 10 times a second), `TrackEnded`, and `Error(String)`.

### Sample format

Everything after the decoder is interleaved `f32` in -1.0..1.0. `convert::to_f32`
handles `S16LE`, `S24_3LE` (packed three-byte), `S24LE` in four bytes, `S32LE`, and
`F32LE`. 24-bit values are scaled by 2^23, 32-bit by 2^31. An unknown format fails the
track with `decode: unsupported sample format <name> in <path>` and the queue moves on.

### The ring buffer

The ring buffer is a `tapeloop::TapeLoop<f32>`. Its capacity in samples is
`buffer_frames.next_power_of_two() * channels`, because `tapeloop` requires a power of
two. `buffer_frames` defaults to 4096 and must be at least 1024.

Sizing rationale: the buffer must hold at least one decoder packet (FLAC packets are
up to 4608 frames, MP3 1152) plus one output callback period (512 to 2048 frames
across the measured backends), or the worker idles waiting for space at the moment the
output is hungriest. 4096 frames satisfies that for every tested combination except
192 kHz on the Pi, which is out of scope. Latency is `buffer_frames / rate`: 93 ms at
44.1 kHz, 43 ms at 96 kHz.

The decode worker never sleeps on a timer. It blocks on `TapeLoop::wait_for_space(n)`
where `n` is the size of the packet it holds.

### Control markers

Anything the callback must act on at a precise sample goes through the ring buffer as
a marker, interleaved with samples: `Marker::Flush` (drop everything before it; used
by seek), and `Marker::Format(StreamFormat)` (the following samples have a new rate or
channel count; the callback stops and the output stage reopens the stream). Markers
are encoded as a NaN payload in the sample stream, which no decoder produces, with the
marker id in the payload bits.

### Volume and pause

Volume is an `AtomicU32` holding `f32::to_bits`. Pause is an `AtomicBool`. The
callback reads both with relaxed ordering once per call. When paused, it fills the
buffer with zeros and does not consume from the ring.

### Seek

Seek sends `Seek(ms)` to the worker, which pushes `Marker::Flush`, asks the decoder to
seek to the packet containing the target, and discards decoded samples until the exact
target sample. FLAC seeks are exact. MP3 without a seek table lands up to one second
off, which is accepted.

### Underruns

If the callback finds fewer samples than it needs, it fills the rest with zeros and
increments an `AtomicU64`. The UI thread logs `sinkhole: N underruns in the last
second` when the counter moved. The callback never logs.

### Device selection and loss

`[playback] output_device` names a device as `<backend>:<name>`, default `"default"`.
`cassette --list-devices` prints the choices. If the device only accepts integer
samples, the output stage converts from `f32` itself.

A watchdog on the UI thread detects a lost device: no ring progress for 2 seconds while
playing pauses playback with `output: device <name> disappeared, paused`. There is no
automatic fallback to another device.

## Alternatives considered

**One thread for decode and output, using a blocking write API.** Simpler, and some
audio APIs offer it. Rejected because a slow `read` on a network mount would block the
write and cause an underrun at once; the separate worker plus buffer absorbs it.

**A `Mutex<VecDeque<f32>>` instead of a lock-free ring.** Measured on macOS: under UI
load the callback waited up to 3 ms for the lock, enough for clicks. Rejected.

**Sizing the buffer in milliseconds.** More intuitive for users, but packets and
callback periods are counted in frames, so the frame count is what decides whether the
worker can keep up. Kept frames; the docs give the millisecond equivalent at common
rates.

**Per-sample markers via a side channel.** A second ring of `(sample_index, Marker)`
would avoid the NaN encoding. Rejected because keeping two rings in step across a
flush is harder to get right than one stream that cannot get out of order.

## Error handling

| Situation                           | Behavior                                           |
| ----------------------------------- | -------------------------------------------------- |
| File cannot be opened               | `Error("decode: cannot open <path>: <io error>")`, next track |
| Corrupt packet mid-file             | skip packet, log once per file, continue           |
| 10 corrupt packets in a row         | give up on the track, `Error`, next track          |
| Output stream fails to open         | stop playback, show the backend's message          |
| Device lost                         | pause, show message, keep queue                    |

The "10 corrupt packets" limit exists because one damaged MP3 in the test library
produced thousands of bad frames and the worker spun at 100% CPU skipping them one at
a time while producing no sound. After 10 consecutive failures, the track is abandoned
with `decode: too many corrupt packets in <path>, skipping`.

## Testing

- Unit tests for `convert::to_f32` per format, including the sign extension of
  negative 24-bit values and full-scale values mapping to exactly -1.0 and just under
  1.0.
- Ring capacity: table test that `buffer_frames` values 1024, 3000, 4096, and 5000
  give 1024, 4096, 4096, and 8192 frames per channel.
- Pipeline tests on the `null` backend, which pulls on a timer thread and can capture
  output to a file through `CASSETTE_NULL_CAPTURE`. Each fixture is played to the end
  and the capture is compared with a reference decode of the same file.
- Underrun test: the `null` backend's `starve_after` option stops the worker after N
  packets; the test checks the counter increments and the callback output is zeros,
  not garbage.
- Seek tests on FLAC fixtures: seek to 0, to the middle, and to one second before the
  end, and assert the first emitted sample matches the reference at that position.
- Fixtures come from `scripts/fetch-fixtures.sh`; tests that need a missing fixture
  are ignored with a message instead of failing, except in CI.

The Pi 4 is tested by hand before each release: play the 24-bit/96 kHz fixture album
end to end with the default config and confirm the underrun counter stays at 0. With
`buffer_frames = 1024`, the same test produces about 40 underruns a minute on the Pi,
which is the regression signal to watch for if the default ever changes.

## Rollout

Shipped in the first usable build on 2026-01-13. The default of 4096 frames replaced
the original guess of 1024 on the day of implementation, after the underrun
investigation recorded in that day's session log.
