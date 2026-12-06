---
title: Gapless playback
summary: Have the decode worker open the next track ahead of time and write its samples into
  the same ring buffer, so tracks with the same sample rate play with no gap. A change of
  sample rate still reopens the output stream.
created: '2026-04-28T13:20:00Z'
updated: '2026-08-06T09:15:00Z'
status: shipped
---
# Gapless playback

Play consecutive tracks with no silence between them when the audio was meant to run
continuously, as on live albums, DJ mixes, and classical works split into movements.
This spec changes the decoder pipeline so the next track's samples follow the current
track's samples in the same ring buffer.

## Goals

- No gap and no click between consecutive tracks with the same sample rate and
  channel count, for FLAC, WAV, Ogg Vorbis, and MP3.
- The now-playing display switches at the moment the new track is heard.
- Queue changes made shortly before a track ends still take effect.
- No new config needed for the common case; on by default.

## Non-goals

- Gapless across a change of sample rate without resampling. The output stream must
  be reopened, and that leaves a gap of 30 to 80 ms.
- AAC gapless. AAC in MP4 stores priming and padding in an `iTunSMPB` comment or an
  edit list, which `vellumdec` does not parse.
- Crossfade. It needs two decoders mixing at once and is a separate spec.

## Background

Before this spec, the decode worker finished a track and sent `TrackEnded` to the UI
thread, which chose the next track and sent `Play` back. The round trip, the decoder
open, and the output buffer refilling left 40 to 120 ms of silence.

## Design

### Lookahead

The UI sends `PlayerCommand::SetNext(Option<PathBuf>)` whenever the queue's next entry
changes (including shuffle, repeat modes, and edits). The decode worker remembers it.

When the current track has `gapless_lookahead_ms` of audio left to decode (default
2000, accepted 500..10000), the worker opens the next file and reads its format. If
rate and channel count match the current stream, the worker appends the next track's
samples right after the current track's last sample, separated by
`Marker::TrackBoundary { track_id }`. If they do not match, it waits for the current
track to end and uses the old path: drain, `Marker::Format`, reopen.

Until the worker actually starts appending, a new `SetNext` replaces the pending
next track: the opened decoder is dropped and the new path is opened. `next` from the
user during the window cancels the pending append and opens the track after it.

Why 2000 ms: the slowest file open measured was 900 ms on a network mount. The
lookahead must cover the open and the first packet, with margin. Shorter values made
joins silently fall back to the gapped path; much longer values made late queue
changes feel ignored.

### Boundary reporting

The output callback recognizes `TrackBoundary` when it consumes it and stores the
track id and the callback's sample counter in atomics. The UI thread polls them every
tick and emits `PlayerEvent::BoundaryPlayed { at_sample }`. The now-playing pane, the
listen counter, and MPRIS all switch on this event, not when the worker writes the
marker, which could be up to `buffer_frames` earlier.

### Encoder delay and padding

Lossy formats add samples that are not part of the music.

- **MP3**: The LAME extension of the Xing or Info header gives encoder delay and end
  padding in samples; `vellumdec::tags::LameInfo` exposes them. The decoder drops
  `delay` samples at the start and stops emitting at
  `total_frames * 1152 - delay - padding`. LAME's figure already includes the
  decoder's 529-sample delay. Without a LAME header, cassette assumes 1105 samples of
  start delay (576 + 529) and no padding.
- **Ogg Vorbis**: The granule position of the last page marks the true end; `vellumdec`
  already trims to it. Pre-skip is handled by the decoder.
- **FLAC, WAV**: Sample-exact by construction.

Seeking converts the target to the trimmed timeline, then adds `delay` back for the
decoder's own timeline, so seeking to 0 lands after the encoder delay.

### Sample rate changes

When rates differ, gapless is lost at that boundary and the debug log says
`output: reopening stream 44100 -> 48000 Hz (gapless lost)`. Users who want gapless
across mixed-rate libraries set `[playback] resample_to = 48000` (or any rate). The
output stream then stays open at that rate, every track goes through the `stepdown`
resampler, and all boundaries are format-compatible. This is off by default, because
resampling is not bit-perfect.

`stepdown` keeps its filter state across a `TrackBoundary` when the input rate does
not change, so there is no filter ringing at the join. When the input rate changes at
the boundary, the filter state is reset, which costs a filter-length transient (16 or
64 samples for the medium and high presets) that measured below -80 dBFS.

### Shuffle and repeat

The shuffle order is computed when a track starts, so the worker knows the next track
during the lookahead window. It is still one permutation of the queue, so no track
repeats until all have played. With `repeat = "one"`, the next track is the same file;
it is reopened and trimmed again.

### Config

| Key                               | Default | Meaning                                |
| --------------------------------- | ------- | -------------------------------------- |
| `playback.gapless`                | `true`  | join tracks when formats match         |
| `playback.gapless_lookahead_ms`   | `2000`  | how early to open the next file, 500..10000 |
| `playback.resample_to`            | unset   | fixed output rate, enables gapless across rates |

Out-of-range lookahead values are clamped with a warning.

### Memory and CPU

During the lookahead window two decoders exist. For FLAC that costs about 300 KiB
extra; MP3 and Vorbis less. CPU is unchanged, because the second decoder only runs
while the first is idle waiting for buffer space.

## Alternatives considered

**Pre-decode the whole next track into memory.** Simplest join, but a 20-minute
24-bit/96 kHz track is 460 MB of `f32`. Rejected.

**Two output streams overlapped by a few milliseconds.** Works on some backends,
but `sinkhole` cannot guarantee two streams start sample-aligned, so the join would be
a tiny crossfade, not gapless.

**Silence detection to trim MP3 padding when there is no LAME header.** Also trims
intentional silence, such as hidden-track lead-ins. Rejected in favor of the fixed
1105-sample assumption.

**Trigger lookahead by bytes remaining in the file instead of time.** Bitrate varies
too much for VBR files, and the decoder already reports frames decoded, which give
time directly.

## Testing

All gapless tests run on the `null` backend with `CASSETTE_NULL_CAPTURE` and compare
the capture with a one-file reference rendering of the same album using
`cargo xtask capture-diff`. A boundary passes if the largest difference is below
-90 dB. The pre-fix MP3 tick measured -31 dB.

- FLAC album, Vorbis album, and MP3 album with LAME headers: all boundaries pass.
- MP3 files without LAME headers: the start delay is trimmed; the test only asserts
  that no boundary is worse than -60 dB, since padding remains.
- Mixed rates without `resample_to`: the capture has a gap at the rate change and
  nowhere else. With `resample_to = 48000`: no gaps.
- Queue change 1.5 s before the end: the capture contains the new next track, never a
  fragment of the old one. Same for `next` pressed in the window.
- Seek to 0, middle, and the last second of MP3 fixtures with and without LAME
  headers, checking the first emitted sample against the trimmed reference.
- Boundary event timing: `BoundaryPlayed.at_sample` equals the sample index of the
  first sample of the new track in the capture.

The capture tests are ignored on macOS CI, where the `null` backend's timer drifts
under load, and run on Linux only. Length checks allow 1152 samples of difference (one
MP3 frame).

## Rollout

Shipped on 2026-05-07 with `gapless = true` by default. The sample-rate learning and
`resample_to` documentation were added on 2026-05-13 after a report of a remaining gap
on a mixed 44.1/48 kHz compilation. A follow-up worth knowing: when `resample_to`
equals a track's own rate, `stepdown` is bypassed for that track entirely, so a library
that is all 48 kHz loses nothing by setting `resample_to = 48000`; only tracks at other
rates are resampled.

The control socket, added in August, reports a `gapless` field in the `now` reply:
`"gapless": "joined"` when the current track started by a join, `"gapped"` when it
started after a stream reopen or a fallback, and `"off"` when `playback.gapless` is
false. It exists so that bug reports about gaps can include one line of evidence
instead of a capture.
