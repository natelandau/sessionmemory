---
title: Synced lyrics from LRC files
summary: Read .lrc files from the track's folder or a lyrics directory and highlight the current
  line in time with playback, behind the lyrics cargo feature. Nothing is downloaded.
created: '2026-12-04T09:10:00Z'
updated: '2026-12-04T09:10:00Z'
status: draft
---
# Synced lyrics from LRC files

Show the current line of a track's lyrics in the now-playing screen, highlighted in
time with the music, from `.lrc` files the user already has.

## Goals

- Find an `.lrc` file beside the track or in `[lyrics] dir`.
- Highlight the current line, scroll smoothly, and follow seeks.
- Behind the cargo feature `lyrics` until it is stable.

## Non-goals

- Downloading lyrics from any online service.
- Word-level timing (the enhanced LRC `<mm:ss.xx>` word stamps). Lines only.
- Unsynced lyrics from tags. Possibly later, shown without highlighting.

## Design

Lookup order: `<track stem>.lrc` in the track's folder, then
`<lyrics.dir>/<Artist> - <Title>.lrc` with characters that are not allowed in file names
replaced by `_`.

Parsing: each line may carry several stamps (`[00:12.00][01:30.50]Chorus line`). A
stamp's fraction may have 1, 2, or 3 digits and is scaled by its length, since both
centiseconds and milliseconds occur in real files. `[offset:+250]` shifts every line
by +250 ms earlier, as the format defines. Metadata tags (`[ar:]`, `[ti:]`, `[al:]`,
`[by:]`) are ignored.

The now-playing screen gets a lyrics pane below the tags when lyrics exist, showing
the current line in the accent color with two lines of context above and below. The
current line is found by binary search on the stamp list at each tick.

## Open questions

- Pane placement on terminals under 30 rows: replace the spectrum, or hide lyrics?
- Whether `[lyrics] offset_ms` should exist for a global user correction on top of the
  file's own offset.

## Testing

Parser table for stamp formats and offsets; a tick test that seeks into the middle of
a song and checks the highlighted line.
