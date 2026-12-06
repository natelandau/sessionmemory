---
title: Themes and color modes
created: '2026-11-28T14:00:00Z'
updated: '2026-12-02T10:45:00Z'
status: draft
---
# Themes and color modes

Let users choose and write color themes for cassette's interface, render them
faithfully in terminals with 24-bit color and acceptably in terminals with 256 or 16
colors, and change them without restarting. Today there is one built-in theme,
`"amber"`, which uses the 16 named colors only.

## Goals

- Three built-in themes: `"amber"` (default), `"paper"` (light background), and
  `"night"` (low-contrast dark).
- User theme files in `~/.config/cassette/themes/<name>.toml`, selected with
  `[ui] theme = "<name>"`.
- Correct color depth detection with a manual override.
- Live reload: saving a theme file updates the running player within a second.
- Every theme meets a minimum contrast for the main text.

## Non-goals

- Per-screen themes.
- Fonts, glyph sets, or layout in themes. Glyph choice stays in `spectrum_charset`
  and `ascii`.
- Reading terminal color schemes from the terminal itself (OSC 10/11 queries). Proposed
  for later as a way to pick `"paper"` or `"amber"` automatically.
- Background images or transparency.

## Background

Color keys used across `cassette-ui` today, all hard-coded in `theme.rs` as named
ANSI colors: foreground, background, accent (selected column header, progress bar),
dim (secondary text such as album years and durations), selection foreground and
background, the playing marker, errors, and the spectrum's low and high ends.

`ui.colors` was the original key, a choice between `"default"` and `"mono"`. It was
renamed to `ui.theme` in June; `colors` remains an accepted alias until 1.0, and
`"mono"` maps to a built-in theme of the same name that uses only bold and reverse.

## Design

### Theme file format

```toml
# ~/.config/cassette/themes/harbor.toml
inherits = "night"

[colors]
fg = "#d8dee9"
bg = "#1b1f27"
accent = "#e8a33d"
dim = "#6b7385"
selection_fg = "#1b1f27"
selection_bg = "#88c0d0"
playing = "#a3be8c"
error = "#e06c75"
spectrum_low = "#3b6e8f"
spectrum_high = "#e8a33d"
```

- Values are `#rrggbb` hex strings, or one of the 16 ANSI names (`"red"`,
  `"bright-black"`, ...), or `"default"` for the terminal's own color.
- `inherits` names a built-in or another user theme; missing keys come from it. Without
  `inherits`, missing keys come from `"amber"`. Inheritance chains longer than 4 or
  that loop are rejected with `theme: inheritance loop harbor -> night -> harbor`.
- Unknown keys are errors with line numbers, like the main config.

### Color depth

`[ui] color_mode` is `"auto"` (default), `"truecolor"`, `"256"`, or `"16"`.

In `"auto"`: truecolor when `COLORTERM` is `truecolor` or `24bit`; 256 when `TERM`
contains `256color`; else 16.

Downsampling to 256 colors maps each hex color to the nearest entry of the xterm
6x6x6 cube or the 24-step grey ramp by squared RGB distance. A perceptual metric
(CIE76 in Lab) was tried: it picked better greys but turned `"amber"`'s orange into a
brown, so RGB distance stays. Each theme may provide explicit fallbacks per key in a
`[colors.256]` table, which win over the computed match.

Downsampling to 16 colors uses `[colors.16]` if present, else the nearest of the 16
ANSI colors using the xterm default palette values, which is a guess since every
terminal defines those 16 differently. Built-in themes all ship a `[colors.16]` table.

tmux often runs with `COLORTERM` unset even inside a truecolor terminal, so themes look
duller there; the docs recommend `color_mode = "truecolor"` for tmux users whose outer
terminal supports it.

### Contrast check

At load, the contrast ratio of `fg` on `bg` and `selection_fg` on `selection_bg` is
computed with the WCAG relative luminance formula. Below 4.5:1 the theme still loads
but the status line shows
`theme: harbor has low contrast fg/bg (3.1:1, recommended 4.5:1)` for 10 seconds, and
`cassette config check` reports it as a warning. Built-in themes are tested to meet 7:1
for `fg`/`bg`.

`"default"` colors are skipped in the check, since their real values are unknown.

### Live reload

The theme directory and the main config file are watched with `nookwatch`, separately
from the library watcher, with a 200 ms debounce. A change to the active theme file or
any theme it inherits from reloads it and triggers a full repaint (which is
synchronized-output wrapped, so no flicker in supporting terminals). A theme with an
error does not replace the current one; the status line shows the error with its line
number.

On Linux, the theme watcher adds at most 2 inotify watches (the themes folder and the
config folder). If the library watcher has already exhausted the user's watches, theme
reload falls back to checking modification times at each `tick_ms` multiple of 1000 ms,
since polling two files is cheap.

### Built-in themes

| Theme   | Background | Notes                                                    |
| ------- | ---------- | -------------------------------------------------------- |
| `amber` | terminal default | orange accent, the look since the first release   |
| `paper` | `#f7f3ea`  | for light terminals; dim text darkened to keep 4.5:1     |
| `night` | `#14161b`  | low-contrast accents, high-contrast text                 |
| `mono`  | terminal default | bold and reverse only, for monochrome terminals    |

`amber` keeps `bg = "default"` so it inherits a user's terminal background, which is
what existing users see today.

## Alternatives considered

**Themes in the main config file.** One file is simpler, but sharing a theme means
sharing a whole config. Separate files can be copied into the themes folder.

**Base16 scheme files.** Many terminal users already have them. Their 16 slots do not
map cleanly to cassette's roles (which slot is "playing"?), so a mapping table would be
needed anyway. Proposed as an import command, `cassette theme import-base16 <file>`,
that writes a cassette theme with a mapping the user can then edit. Not in this spec's
first version.

**Detecting the background color with an OSC 11 query.** Would let cassette choose
`"paper"` on light terminals automatically. Several terminals answer slowly or not at
all over SSH, and the startup probe for synchronized output already costs up to
100 ms. Left as a non-goal.

## Testing

- Theme parsing table: hex values, ANSI names, `"default"`, invalid hex
  (`#12345`), unknown key, inheritance from a built-in, inheritance loop.
- Downsampling: a table of hex colors with their expected 256-color index, including
  pure greys that must map to the grey ramp rather than the cube.
- Contrast: built-in themes meet 7:1; a test theme at 3:1 loads with the warning.
- Live reload: write a theme file, change `accent`, and assert the next frame uses the
  new color; write an invalid file and assert the old theme stays.
- Snapshot tests of each screen under each built-in theme at 256 colors, stored as text
  with style codes.

## Rollout plan

1. Theme files and color modes (done on 2026-12-02, behind no flag).
2. Contrast check and `config check` warning.
3. Live reload.
4. `paper` and `night` built-ins.
5. Base16 import, if requested after release.

Until step 3 ships, changing a theme requires a restart or `cassette ctl reload`, a
command that rereads the config and theme without restarting playback. `reload` keeps
the queue, position, and output stream open; only the UI rebuilds. It refuses to apply
a config whose `[playback]` table changed in a way that needs a new stream (such as
`output_device` or `buffer_frames`) and answers
`reload: playback.buffer_frames changed, restart cassette to apply` while applying the
rest.

## Migration for existing users

Nothing changes for a user who never set `ui.theme` or `ui.colors`: they get `"amber"`
with the terminal's own background, as before. A user with `ui.colors = "mono"` gets
the `"mono"` theme and the deprecation warning. A theme file that exists in the themes
folder but is not selected is never parsed, so a broken file there cannot stop startup;
`cassette config check --themes` parses every file in the folder and reports each
error, for people who keep a collection of themes in a dotfiles repository.

Theme names are file stems, compared case-sensitively, and may not shadow a built-in:
a file named `amber.toml` in the themes folder is ignored with
`theme: amber.toml shadows a built-in theme, rename it`, so that a bug report naming a
built-in theme always means the same colors.
