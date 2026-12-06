---
title: gridquill's diff renderer needs Frame::invalidate after a terminal resize
uuid: d8aaa1f6-d2b6-41ba-9e97-f5f843c901ee
summary: After SIGWINCH the gridquill renderer kept diffing against the old cell grid and
  left stale characters on screen; the resize handler now calls Frame::invalidate to force
  a full redraw.
created: '2026-02-24T13:17:32Z'
updated: '2026-02-24T13:17:32Z'
---
`gridquill` only writes the cells that changed since the last frame. It keeps the
previous frame's grid to diff against. When the terminal is resized, that grid no
longer matches what the terminal shows: the terminal reflows or clears some cells
on its own. The symptom was fragments of the old track list left at the right edge
after making the window narrower.

The `SIGWINCH` handler sets a flag; the UI loop sees it on the next tick, calls
`Frame::resize(cols, rows)` and then `Frame::invalidate()`, which makes the next
draw a full repaint. `resize` alone is not enough, because it keeps the overlapping
part of the old grid.

Source: `crates/cassette-ui/src/terminal.rs`, `handle_resize`.

## Read when

- seeing leftover characters after resizing the terminal
- adding a new screen that caches layout
