---
title: The Linux console lacks block glyphs; the spectrum falls back to ASCII bars
uuid: dd75ef1b-a557-4e75-83c8-396ebe77367b
summary: Under TERM=linux the eighth-block characters render as boxes, so the spectrum uses
  ui.spectrum_charset = "ascii" there automatically; "blocks" and "braille" are the other
  values.
created: '2026-03-18T16:08:57Z'
updated: '2026-03-18T16:08:57Z'
---
The spectrum draws each bar with the eighth-block characters U+2581 to U+2588. The
Linux virtual console font has none of them and shows a box for each.

`[ui] spectrum_charset` accepts `"blocks"` (default), `"braille"`, and `"ascii"`.
When the key is unset and `TERM` is `linux`, cassette picks `"ascii"`, which draws
bars with `.`, `:`, and `|` at a third of the vertical resolution. An explicit value
always wins over the detection.

`"braille"` doubles horizontal resolution but needs a font with the Braille
Patterns block; it is never chosen automatically.

## Read when

- the spectrum shows boxes or question marks
- adding a new character set for the visualizer
