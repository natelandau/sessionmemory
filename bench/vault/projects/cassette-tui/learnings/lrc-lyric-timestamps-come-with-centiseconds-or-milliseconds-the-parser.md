---
title: LRC lyric timestamps come with centiseconds or milliseconds; the parser accepts both
uuid: 77a635ea-7bea-4505-ad66-b1e3bb27675e
summary: Most .lrc files use [mm:ss.xx] centiseconds but some write [mm:ss.xxx] milliseconds;
  reading the three-digit form as centiseconds put lyrics up to 9 s late.
created: '2026-11-25T21:40:16Z'
updated: '2026-11-25T21:40:16Z'
---
Synced lyrics are read from an `.lrc` file next to the track, or from
`[lyrics] dir` by `Artist - Title.lrc`. A line looks like `[01:23.45]Words`, where `.45`
is centiseconds.

Some tools write milliseconds: `[01:23.456]`. The first parser read the fraction as
an integer count of centiseconds, so `.456` became 4.56 s and lyrics drifted up to 9 s
late. `lrc::parse_stamp` now scales the fraction by its digit count (1, 2, or 3
digits).

A file with an `[offset:+250]` tag shifts every line by that many milliseconds; a
positive value shows lyrics earlier, as the format defines.

Synced lyrics are a draft feature behind `--features lyrics`.

## Read when

- lyrics are out of sync
- touching the LRC parser
