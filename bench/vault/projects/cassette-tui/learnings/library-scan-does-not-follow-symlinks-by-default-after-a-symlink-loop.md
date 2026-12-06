---
title: Library scan does not follow symlinks by default after a symlink loop hung it
uuid: 0b62aff1-f0a3-417a-aa8f-f4e9e1482dc5
summary: library.follow_symlinks defaults to false because a link pointing to its own parent
  made the scan walk forever; when enabled, the walk tracks visited (device, inode) pairs
  and stops at max_depth 12.
created: '2026-06-24T13:47:55Z'
updated: '2026-06-24T13:47:55Z'
---
A user's library contained `Music/Links/all -> ..`. With symlinks followed, the scan
walked the same tree forever, and the scan progress counter climbed past a million
files.

`[library] follow_symlinks` now defaults to `false`. When set to `true`, the walker
records the `(st_dev, st_ino)` of every directory it enters and skips one it has seen,
logging `scan: skipping symlink loop at /music/Links/all`. Independently,
`[library] max_depth` (default 12) caps directory depth in both modes.

Symlinked files (not directories) are always read, because they cannot loop.

## Read when

- a scan never finishes or reports far more files than exist
- changing the directory walker
