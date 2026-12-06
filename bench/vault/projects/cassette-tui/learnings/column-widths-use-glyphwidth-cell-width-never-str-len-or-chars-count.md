---
title: Column widths use glyphwidth::cell_width, never str::len or chars().count()
uuid: 54dc7651-89f8-46dc-9f93-26be5a7eff0d
summary: CJK and emoji titles broke track list alignment until column padding switched to
  glyphwidth::cell_width, which counts double-width cells and VS16 emoji as two columns.
created: '2026-03-05T17:44:22Z'
updated: '2026-03-05T17:44:22Z'
---
The track list pads title, artist, and album columns to fixed widths. Padding used
`chars().count()`, which treats every character as one column. A CJK character
takes two terminal cells, so rows with Japanese or Chinese titles pushed the duration
column right and broke the grid.

All width math goes through `glyphwidth::cell_width(&str)` now. Truncation uses
`glyphwidth::truncate_to(&str, cols)`, which never splits a wide character and adds
`…` when it cuts.

An emoji followed by the variation selector U+FE0F (VS16) renders two cells wide in
most terminals; `cell_width` counts it as 2. A few terminals still draw it one cell
wide, so a single stray space after such titles is expected and not a bug.

## Read when

- alignment breaks for non-Latin titles
- adding a new column or truncating any text in the UI
