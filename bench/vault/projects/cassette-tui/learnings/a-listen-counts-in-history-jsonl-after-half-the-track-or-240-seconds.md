---
title: A listen counts in history.jsonl after half the track or 240 seconds
uuid: 483a045e-569f-42a7-98fb-cb36633645b4
summary: cassette appends a line to history.jsonl once a track has played for 50% of its length
  or 240 s, whichever comes first; tracks under 30 s are never counted (history.min_listen_pct).
created: '2026-10-06T17:16:23Z'
updated: '2026-10-06T17:16:23Z'
---
Listening history goes to `~/.local/share/cassette/history.jsonl`, one JSON object per
listen: `{"ts": "...", "path": "...", "artist": "...", "title": "...", "secs": 211}`.

A listen counts when either threshold is reached first:

- `[history] min_listen_pct` of the track (default 50), or
- `[history] min_listen_secs` (default 240).

Tracks shorter than 30 s never count. Seeking does not cheat the rule: the counter
adds only time actually played, not the playhead position. Pausing keeps the counter.

The play count shown in the library is derived from this file at startup and then kept
in memory, so deleting lines from it lowers counts at the next start.

## Read when

- play counts look wrong
- adding scrobbling or anything that reads history.jsonl
