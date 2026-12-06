---
title: Resume replays at most resume.max_replay missed messages and a larger gap returns resync_required
uuid: c31b24ee-4d06-4aab-8ab5-9137ff1802cb
summary: A reconnecting client passes resume_from with the last message id it saw per room;
  the server replays up to 500 messages per room from Postgres, and beyond that or after 24
  hours (resume.max_gap_s) it sends resync_required so the client reloads history.
created: '2026-08-07T12:49:15Z'
updated: '2026-08-07T12:49:15Z'
---
On reconnect the client joins with:

```json
{"op": "join", "room": "r_7Hq2", "resume_from": "184467301298176"}
```

The room process counts messages with `id > resume_from`. If the count is at most
`resume.max_replay` (default 500) and the id is younger than `resume.max_gap_s`
(default 86400), it sends them as ordinary `msg` frames, oldest first, followed by
`{"op": "resumed", "room": "r_7Hq2", "replayed": 37}`. Live messages that arrive
during the replay are held in the socket's queue and sent after it, so order holds.

Otherwise:

```json
{"op": "resync_required", "room": "r_7Hq2", "reason": "gap_too_large"}
```

with reason `gap_too_large` or `too_old`. The client drops its cached messages for
the room and loads the newest history page.

500 is about where replay over the socket becomes slower than a history fetch plus
render, measured on a mid-range Android phone.

Replay includes edits and deletes since `resume_from` as `edit` and `delete` frames,
because the replay query reads the `message_events` log, not only `messages`.

## Read when

- a client shows gaps after reconnecting
- tuning replay limits
