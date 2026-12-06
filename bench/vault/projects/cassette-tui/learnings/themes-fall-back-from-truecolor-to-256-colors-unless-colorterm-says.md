---
title: Themes fall back from truecolor to 256 colors unless COLORTERM says truecolor
uuid: 78ad8549-325e-44c6-9508-1262bc684bdd
summary: Theme files in ~/.config/cassette/themes/*.toml use hex colors, which cassette sends
  as 24-bit only when COLORTERM is truecolor or 24bit; otherwise it maps each to the nearest
  of the 256-color palette.
created: '2026-12-02T10:36:44Z'
updated: '2026-12-02T10:36:44Z'
---
`[ui] theme` names a built-in theme (`"amber"`, the default, `"paper"`, `"night"`) or a
file in `~/.config/cassette/themes/<name>.toml`. Theme files give colors as hex
strings, such as `accent = "#e8a33d"`.

24-bit escape sequences are sent only when `COLORTERM` is `truecolor` or `24bit`.
Otherwise each color is mapped to the nearest entry of the xterm 256-color cube by
Euclidean distance in RGB. Inside tmux, `COLORTERM` is often unset even when the
outer terminal supports truecolor, which is why themes look duller there.

`[ui] color_mode = "truecolor"` forces 24-bit output; `"256"` and `"16"` force the
smaller palettes.

## Read when

- a theme looks wrong or dull in one terminal only
- adding a theme or color setting
