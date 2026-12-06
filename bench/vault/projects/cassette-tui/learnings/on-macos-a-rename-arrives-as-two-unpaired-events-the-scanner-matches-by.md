---
title: On macOS a rename arrives as two unpaired events; the scanner matches by inode and
  size
uuid: e06b6ca7-cc90-4e10-9a66-c6ae7e790030
summary: nookwatch on macOS reports a moved file as a delete and a create with no link between
  them, so the scanner pairs them by inode and size within one batch to keep play counts and
  ratings.
created: '2026-06-17T08:36:27Z'
updated: '2026-06-17T08:36:27Z'
---
On Linux, `nookwatch` gives a rename as one `Renamed { from, to }` event. On macOS it
arrives as `Removed(from)` and `Created(to)` in the same batch, with no shared cookie.
Handled naively, the scanner deletes the track row (losing its play count, rating, and
playlist entries) and inserts a new one.

`Scanner::apply_batch` now holds removed paths until the end of the batch. A created
path whose inode and size match a removed one in the same batch is treated as a
rename: the row's `path` is updated and its id is kept. Removed paths with no match
are deleted.

A move across volumes changes the inode, so it still loses history. That is accepted.

## Read when

- play counts or ratings reset after renaming files on macOS
- changing how the scanner applies watcher batches
