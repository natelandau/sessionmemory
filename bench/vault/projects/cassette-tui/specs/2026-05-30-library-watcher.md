---
title: Library watcher
created: '2026-05-30T10:05:00Z'
updated: '2026-06-24T14:00:00Z'
status: shipped
---
# Library watcher

Keep the library in step with the files on disk while cassette runs, so albums copied
in, tags edited in another program, and files moved or deleted show up without a
restart or a manual rescan. This spec covers the watcher, how its events reach the
scanner, and what happens when the operating system cannot watch everything.

## Goals

- New, changed, moved, and removed files appear in the library within a few seconds.
- Moving or renaming a file keeps its play count, rating, and playlist entries.
- Large libraries (100,000 files, 10,000 folders) work, degrading to periodic polling
  when the OS watch limit is reached rather than half-working.
- A half-written file is never scanned.

## Non-goals

- Watching network filesystems. NFS and SMB do not deliver change events reliably;
  roots on them use polling (detected by filesystem type) and the docs say so.
- Detecting changes made while cassette is not running. The startup scan handles that.
- Watching anything outside `[library] roots`.

## Background

`nookwatch` is the filesystem watching library. On Linux it uses inotify, one watch
per directory. On macOS it uses FSEvents, which watches a tree with one stream but
reports some changes coarsely. It delivers events in batches.

The scanner (`cassette-store/src/scan.rs`) reads tags with `vellumdec::tags` and writes
tracks in batches of 500 per transaction.

## Design

### Configuration

| Key                          | Default | Meaning                                         |
| ---------------------------- | ------- | ----------------------------------------------- |
| `library.roots`              | `[]`    | folders to index                                |
| `library.watch`              | `true`  | watch roots while running                       |
| `library.watch_debounce_ms`  | `750`   | quiet time per path before rescanning it        |
| `library.poll_interval_s`    | `300`   | poll period when watching is unavailable, min 30 |
| `library.follow_symlinks`    | `false` | follow directory symlinks while walking         |
| `library.max_depth`          | `12`    | maximum folder depth under a root               |
| `library.scan_on_start`      | `true`  | metadata rescan at startup                      |

### Event flow

1. `nookwatch` delivers a batch of raw events.
2. The watcher normalizes them into `Created(path)`, `Modified(path)`,
   `Removed(path)`, and `Renamed { from, to }`, dropping paths that are not audio
   files or cue sheets (by extension) and paths under hidden folders.
3. Each normalized event resets a per-path timer of `watch_debounce_ms`.
4. When a path's timer expires, its latest event goes to the scanner.

Debouncing is per path, so a large copy does not wait for the whole copy to finish;
each file is scanned when it has been quiet for 750 ms. The value came from timing
three common tag editors: each saves in two or three writes, the slowest finishing
420 ms after its first write. Without debouncing, the first rescan read half-written
files and logged `scan: vellumdec: unexpected end of stream`.

### Renames

Linux delivers renames as one event with both paths. macOS delivers a `Removed` and a
`Created` in the same batch with nothing linking them. The scanner holds removed paths
until the end of the batch and pairs a created path with a removed one when inode and
size match. A pair is applied as a rename: the row's `path` changes and its id, play
count, rating, and playlist entries stay. Unpaired removals delete the row (or mark it
missing if a playlist references it).

Moves across volumes change the inode and therefore lose history. Accepted.

### Running out of watches

On Linux, inotify watches are limited per user by `fs.inotify.max_user_watches`, which
is 8192 on many systems and shared with every other program. When `nookwatch` returns
`ENOSPC` on adding a watch:

1. All watches are removed. A partial set, where some folders are watched and others
   silently are not, is worse than none.
2. The watcher switches to polling: a metadata-only rescan (directory listings and
   `stat`, tags only for changed files) every `poll_interval_s` seconds.
3. The status line shows `watch: polling`, and the log says
   `watch: ENOSPC adding watch for <dir> (inotify watch limit reached); polling every
   300 s. Raise fs.inotify.max_user_watches or set library.watch = false`.
4. The next start tries inotify again.

A metadata pass over 9,000 folders takes 1.4 s warm and 11 s cold on a spinning disk,
which is why polling more often than every 30 s is not allowed.

### Directory walking

The walker does not follow directory symlinks by default, after a link pointing at its
own parent made a scan run forever. With `follow_symlinks = true`, it records each
directory's `(st_dev, st_ino)` and skips one it has visited, logging
`scan: skipping symlink loop at <path>`. `max_depth` applies in both modes. Symlinked
files are always read.

When `follow_symlinks = true`, the watcher also watches the targets of directory
symlinks, which may be outside the roots. Events from those targets are mapped back to
the path under the root through the link, so the library stores the path the user
sees, not the target's real path.

### Filesystem types

At startup each root's filesystem type is read (`statfs` on Linux, `statfs` with
`f_fstypename` on macOS). Roots on `nfs`, `nfs4`, `cifs`, `smbfs`, `fuse.sshfs`, and
`9p` are polled from the start without trying to watch them, logging
`watch: /mnt/nas/music is on nfs4, polling every 300 s`. Roots on `exfat`, `vfat`, and
`msdos` are watched normally but rescans also compare the edge hash, since their
modification times have 2-second resolution.

## Alternatives considered

**Always poll.** Simple and reliable, but a 300 s delay before a newly copied album
appears was the main complaint that started this spec.

**Watch only root folders non-recursively and rescan the subtree on any event.**
inotify does not report events in subfolders to a parent watch, so this misses almost
everything on Linux.

**Raise the inotify limit automatically.** Requires root and changes a system-wide
setting. cassette only tells the user how.

**Use fanotify on Linux.** Can watch a whole mount with one mark, but needs
`CAP_SYS_ADMIN` for the useful modes. Rejected for a user-level program.

## Testing

- Unit tests of event normalization from recorded `nookwatch` batches for Linux and
  macOS, including a macOS rename recorded as remove plus create.
- Debounce test with a fake clock: three writes 100 ms apart produce one scan 750 ms
  after the last.
- ENOSPC test in a Linux container with `fs.inotify.max_user_watches=8192` and a
  9,000-folder synthetic library made by `cargo xtask make-library --folders 9000
  --empty`; asserts no watch remains after the switch and that polling picks up an
  added, a changed, and a removed file when the fake clock advances.
- Symlink loop test: a tree with `all -> ..`, with `follow_symlinks` on and off;
  the scan must finish and list each real file once.
- Filesystem type detection is tested through an injected `FsTypeProbe` trait object;
  real NFS is tested by hand before releases.

## Rollout

The watcher shipped on 2026-06-10 with debouncing. The ENOSPC fallback came first, on
2026-06-03, because the report that started it was already open. macOS rename pairing
shipped on 2026-06-17 and the symlink default change on 2026-06-24.

One behavior changed late: in the first release, `library.watch = false` also turned
off polling, so a user who disabled watching for the inotify problem got no updates at
all until restart. Now `watch = false` means polling at `poll_interval_s`, and setting
`poll_interval_s = 0` disables both, logging `watch: disabled, library updates at start
only`. The status line then shows `watch: off`.

## Known limits

- A file replaced in place by a program that writes a new file and renames it over the
  old one (common for tag editors that rewrite the whole file) gets a new inode on
  Linux. The scanner treats the same path with a new inode as a modification, not a
  remove and create, so history is kept; only cross-path moves rely on inode pairing.
- FSEvents on macOS can coalesce events after the system wakes from sleep and report
  only `MustScanSubDirs` for a root. The watcher answers that with a metadata rescan of
  that root, logged as `watch: FSEvents asked for a rescan of /Users/me/Music`.
- Deleting a whole root folder while cassette runs leaves the library showing its
  tracks as missing until the next start, when the startup scan removes them.
