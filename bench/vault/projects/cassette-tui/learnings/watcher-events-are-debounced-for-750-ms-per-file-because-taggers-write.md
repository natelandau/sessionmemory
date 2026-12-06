---
title: Watcher events are debounced for 750 ms per file because taggers write several times
uuid: 54920444-b948-4159-a8ce-b6fbfc188d19
summary: External tag editors save a file in two or three writes, so the library watcher waits
  750 ms after the last event for a path before rescanning it (library.watch_debounce_ms).
created: '2026-06-10T19:03:12Z'
updated: '2026-06-10T19:03:12Z'
---
Saving tags in an external tag editor produced two or three modify events for the
same file within about 300 ms (truncate, write, rename, or write, chmod). Each event
started a rescan, and the first rescan sometimes read a half-written file and logged
`scan: vellumdec: unexpected end of stream in 03 Song.flac`.

Events are now collected per path and a rescan starts only after
`[library] watch_debounce_ms` (default 750) passes with no new event for that path.
Different paths debounce independently, so copying an album in does not wait for
the whole copy, only for each file to settle.

750 ms came from timing three common tag editors; the slowest finished its last
write 420 ms after its first.

## Read when

- a tag edit shows the old tags or a scan error
- changing how watcher events reach the scanner
