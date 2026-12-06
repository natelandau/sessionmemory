---
title: Terminal renderer
created: '2026-02-16T09:40:00Z'
updated: '2026-03-26T08:15:00Z'
status: shipped
---
# Terminal renderer

This spec covers how cassette draws its interface: the layout of the screens, how a
frame is produced and written to the terminal, how often, and what the renderer
assumes about the terminal it runs in. It is the contract every view in `cassette-ui`
follows.

## Goals

- Draw a responsive interface at a steady rate without flicker, in local terminals,
  in tmux, and over SSH.
- Write only what changed, so a 200x60 terminal over a slow link stays usable.
- Handle resize, wide characters, and terminals with limited glyphs or colors.
- Keep rendering cost low enough that the UI thread can also run the spectrum.

## Non-goals

- Mouse support beyond scrolling. `[ui] mouse` exists but only enables the wheel.
- Inline album art. Image protocols differ between terminals and are left for later.
- A plugin or scripting API for custom views.
- Windows console support. cassette builds for Linux and macOS only.

## Background

`gridquill` is the terminal drawing library. It keeps a grid of cells (a character plus
style) for the current frame, diffs it against the previous frame, and emits the
minimal escape sequences. It has no widgets; cassette implements its own list, table,
progress bar, and status line in `cassette-ui/src/widgets/`.

## Design

### Screens

There are four screens, switched with the number keys:

1. **Library**: three columns, artist, album, track, navigated left to right.
2. **Queue**: the play queue as a table of title, artist, album, and duration.
3. **Playlists**: saved playlists on the left, the selected one's tracks on the right.
4. **Now playing**: the current track's tags, format line, progress, and spectrum.

A status line at the bottom is shared by all screens: playback state, position,
volume, the watcher state (`watch: live` or `watch: polling`), and the last message.
Messages fade after 5 seconds.

### Keymap

`[ui] keymap` is `"default"` or `"vim"`. The vim map adds `hjkl`, `gg`, `G`, and `/`
search. Every binding can be overridden in `[keys]` with `action = "key"` pairs, for
example `next = "n"`. An unknown action name is a config error.

### The frame loop

The UI loop runs on one thread. Each iteration:

1. Drains input events and player events without blocking.
2. Updates state.
3. If anything visible changed, or the spectrum is shown and playing, builds a new
   frame and calls `gridquill::Terminal::draw`.
4. Sleeps until the next tick, or until input or a player event arrives, whichever is
   first.

`[ui] tick_ms` sets the tick, default 50, clamped to 16..1000. Values below 16 were
tested and made the terminal emulator itself use a full CPU core, since every tick
ends in a flush that the terminal re-parses. When paused with the spectrum hidden,
the loop does not tick at all and wakes only on input or events.

### Synchronized output

Each frame is wrapped in synchronized output (DEC private mode 2026), so the terminal
paints it atomically. `[ui] sync_output` is `"auto"`, `"on"`, or `"off"`. In `"auto"`
mode cassette sends DECRQM for mode 2026 at start and waits up to 100 ms for the
DECRPM reply; a reply value of 1 or 2 turns it on. Bytes read while waiting that are
not part of the reply are returned to the input queue.

### Resize

`SIGWINCH` sets an atomic flag. The next loop iteration reads the new size, calls
`Frame::resize` and then `Frame::invalidate`, and recomputes the layout. `invalidate`
is required because `gridquill` otherwise diffs against cells that the terminal has
already reflowed, leaving stale fragments.

Below 40 columns or 10 rows, the screens are replaced by a single line:
`cassette: terminal too small (needs 40x10)`. Playback continues.

### Text width

All width calculations go through `glyphwidth::cell_width`, and all truncation through
`glyphwidth::truncate_to`, which never splits a wide character and appends `…` when it
cuts. `str::len` and `chars().count()` are forbidden in `cassette-ui` for anything
that becomes a column width; a lint test greps the crate for `.chars().count()` near
`width` and fails if it appears.

### Glyphs

The renderer uses box-drawing characters for borders and eighth blocks for the progress
bar and spectrum. `[ui] spectrum_charset` selects `"blocks"`, `"braille"`, or
`"ascii"`. When unset and `TERM=linux`, `"ascii"` is used. Borders fall back to `+`,
`-`, and `|` under the same condition. `[ui] ascii = true` forces every fallback in any
terminal.

### Colors

Built-in theme `"amber"` uses 16 named colors only, so it works everywhere. Richer
themes are a separate spec. The renderer never assumes a dark background: every color
pair sets both foreground and background.

## Performance budget

Measured on the 2020 laptop in a 200x60 terminal:

| Work                                   | Cost per frame |
| -------------------------------------- | -------------- |
| Build library screen, 42,000 tracks    | 0.9 ms         |
| Build queue screen, 500 entries        | 0.3 ms         |
| Spectrum (when shown)                  | 0.4 ms         |
| `gridquill` diff and write, typical      | 0.2 ms         |
| `gridquill` full repaint                 | 2.1 ms         |

The library screen only lays out visible rows; the 0.9 ms is dominated by the sorted
index lookup, not drawing. A frame over 8 ms logs `ui: slow frame 11.3 ms (library)`
at debug level.

Over SSH with 80 ms round trip, a typical frame writes 300 to 900 bytes, mostly the
progress bar and spectrum. With the spectrum hidden, an idle playing frame is under
100 bytes (the position counter).

## Alternatives considered

**A widget library on top of the cell grid.** Would have saved writing a table widget.
Rejected because the available designs redraw the whole screen each frame and the diff
layer then has more work; cassette's views are few enough to write by hand.

**Redraw on events only, no tick.** Works for everything except the position counter
and the spectrum. A tick is simpler than timers per element.

**Detect synchronized output by terminal name.** tmux reports the same `TERM`
regardless of version, so names cannot tell supporting versions apart. DECRQM asks the
terminal itself.

## Testing

- Snapshot tests render each screen into an in-memory `gridquill` backend at 80x24 and
  120x40 and compare the cell grid with a stored text snapshot. Snapshots are updated
  with `CASSETTE_UPDATE_SNAPSHOTS=1 cargo test -p cassette-ui`.
- Width tests: a table of titles in Latin, CJK, Hangul, combining accents, and emoji
  with and without VS16, asserting the right column of the queue table stays aligned.
- Resize test: draw at 120x40, resize to 80x24, draw, and assert no cell outside the
  new frame's content differs from blank.
- Synchronized output probe: a fake terminal that answers DECRPM with each of 0, 1,
  2, 3, 4, and no answer, checking the resulting mode, and one that sends a keystroke
  before the reply, checking the key is still delivered.
- The `TERM=linux` fallback is tested by setting the variable in the test and
  checking the spectrum and border characters.

Manual check before release: run inside tmux, inside tmux over SSH, and on the Linux
console, switch every screen, resize twice, and watch for flicker or leftovers.

## Rollout

Shipped in stages: screens and the frame loop in February, the synchronized output
probe and resize fix on 2026-02-24, the ASCII fallback with the spectrum in March, and
the `tick_ms` clamp on 2026-03-25. The terminal-too-small line was the last change, after
a report of a panic when a tmux pane was shrunk to 3 rows: the table widget computed a
negative height. It now refuses to lay out below the minimum instead.

## Known limits

- Terminals without DECRQM support and without synchronized output still flicker on
  full repaints. The only full repaints are resize, screen switch, and theme change,
  so this is rare.
- Right-to-left titles (Arabic, Hebrew) are drawn in logical order. The terminal's own
  bidi handling, if any, decides the result; most terminals show them reversed.
  cassette does not reorder text, because doing so breaks terminals that do apply
  bidi.
- `[ui] reduce_motion = true` stops the spectrum's decay animation and the scrolling of
  long titles in the status line; the title is truncated instead. It is not detected
  from the environment, since terminals expose no such preference.
- Screen readers in a terminal read the whole screen at each change. Setting
  `show_spectrum = false` and `reduce_motion = true` makes cassette change the screen
  only on real events, which is the recommended setup and is documented on the
  accessibility page.
