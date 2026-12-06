---
title: Session resume after reconnect
summary: Let a reconnecting client send resume_from for each room, so the room replays the
  messages, edits, and deletes it missed before live traffic, or tells it to resync when the
  gap is too large.
created: '2026-08-04T09:30:00Z'
updated: '2026-08-14T16:00:00Z'
status: shipped
---
# Session resume after reconnect

When a client reconnects after a short drop, send it exactly the messages it missed
in each room, in order, before any new live messages, so the conversation looks
unbroken without reloading history.

## Background

Until now a reconnecting client rejoined each room and fetched the newest history
page, then merged by id. Two problems showed up in July:

- A client offline for 90 seconds in a busy room missed more than 50 messages, so the
  newest page did not reach back to what it had, and the gap was silent. Users read
  replies to questions they never saw.
- Every reconnect cost one history query per visible room. After a node drain, 7,000
  clients reconnected within a few seconds and sent about 40,000 history queries,
  which pushed the replica's p99 past one second.

## Goals

- No silent gaps: a client either gets every missed message or is told it must
  resync.
- Replayed messages arrive before live messages for the same room, in id order.
- Missed edits and deletes are replayed too.
- Reconnect after a node drain costs Postgres no more than one query per room
  process, not one per client.

## Non-goals

- Replaying presence or typing. Presence comes from a fresh `presence_state`.
- Resume across days. A client offline for a day reloads.
- A server-side per-client cursor. The client says where it was.

## Design

### Protocol

`join` gains an optional `resume_from`: the highest message id the client has for
that room.

```json
{"op": "join", "ref": 5, "room": "r_7Hq2", "resume_from": "184467301298176"}
```

The room replies `joined` as before, then either replays and ends with:

```json
{"op": "resumed", "room": "r_7Hq2", "replayed": 37}
```

or sends:

```json
{"op": "resync_required", "room": "r_7Hq2", "reason": "gap_too_large"}
```

with reason `gap_too_large` (more than `resume.max_replay` messages) or `too_old`
(`resume_from` older than `resume.max_gap_s`). On `resync_required` the client drops
its cached messages for the room and loads the newest history page.

### Limits

- `resume.max_replay` (500): above this, replaying over the socket was slower than a
  history fetch and render on a mid-range Android phone in testing (1.4 s against
  0.9 s at 500 messages).
- `resume.max_gap_s` (86400): the age of `resume_from`, computed from the id's
  timestamp, so no lookup is needed.

### What is replayed

Since edits and deletes exist, a message id alone does not capture what changed. The
`message_events` table, added with edits and deletes, records every `created`,
`edited`, and `deleted` event per room with its own `ringmoss` event id. Resume
reads events with `message_id > resume_from` for creates and `event_id >
resume_from` for edits and deletes, merges them in event order, and sends `msg`,
`edit`, and `delete` frames.

Held messages are replayed only to their sender and moderators, the same rule as
history.

### Ordering against live traffic

The socket process sets the room to `:resuming` in its own state when it sends the
join. Live frames for that room that arrive meanwhile go to a per-room buffer in the
socket, capped at 1,000 frames. After `resumed`, the socket drops buffered frames
whose id is at or below the last replayed id and sends the rest. If the buffer fills,
the socket sends `resync_required` with reason `buffer_overflow` and discards it.

### Shared replay reads

After a node drain, many clients resume the same room at nearly the same time with
similar `resume_from` values. The room process keeps the result of its last replay
query for 5 seconds and answers any resume whose `resume_from` falls inside the
cached range from it, querying only the part not covered. In the drain test this cut
replay queries for the largest room from 3,100 to 4.

### Client storage

Clients keep the highest id per room in local storage, written when a `msg` is
rendered, not when received, so a crash between receipt and render resumes from the
right place. The web client keeps it in `IndexedDB`, the mobile clients in their
local database.

### Client algorithm

On every reconnect, for each room the client has open or cached:

1. Fetch a new ticket and open the socket.
2. Send `join` with `resume_from` set to the stored highest id, or without it if the
   room has no cached messages.
3. Render `msg`, `edit`, and `delete` frames as they come, keyed by id, exactly as for
   live traffic. No special replay path in the UI.
4. On `resumed`, clear the room's "reconnecting" banner.
5. On `resync_required`, clear the room's cache, show a short "Loading" state, and
   call `history` without `before`.
6. If neither arrives within 10 seconds of `joined`, treat it as `resync_required`.

Rooms the user has not opened since the app started are joined without
`resume_from`. Their unread badge comes from `GET /api/unread`, and their messages
load when opened. This keeps a reconnect for a user in 300 rooms down to a handful of
replays.

### Error cases

- `resume_from` that is not a valid id, or is in the future by more than 5 seconds of
  id time: the room replies `error` with `bad_resume_from` and treats the join as a
  plain join. A future id has only been seen from a client with a corrupted store.
- The room restarts during a replay (crash or ring change): the socket gets `rejoin`,
  discards its buffer, and the client resumes again from its stored id, which has
  only moved forward.
- The replay query times out after 2 seconds: `resync_required` with reason
  `store_timeout`.

## Alternatives considered

- **Server-side cursor per device**: the server would track what each device has
  seen. It needs a device registry and a write on every delivered message, which is
  the cost the receipts design avoided.
- **Bigger first history page after reconnect**: still has a silent gap past the page
  size, and does not cover edits.
- **Unlimited replay**: a client away for hours in a busy room would hold the socket
  in replay for a minute, with every live frame buffered behind it.

## Testing

- `ResumeTest`: a client misses 37 messages, 2 edits, and 1 delete; on resume it gets
  exactly those frames in event order, then `resumed`, then live traffic.
- Overflow: 501 missed messages give `resync_required` with `gap_too_large`.
- Age: a `resume_from` 25 hours old gives `too_old` without querying.
- Ordering under load: 50 messages per second of live traffic during a 400-message
  replay; assert the client's final list equals history, with no duplicate ids.
- Drain (tag `cluster`): drain one of three nodes with 3,000 sockets in one room while
  a sender posts 20 per second; every client ends with the same message list as
  history, and replay queries for the room stay under 10.
- Held messages: a member who is not the sender never gets a held message in replay.

## Operations

- `parley_resume_total{result}` with `resumed`, `gap_too_large`, `too_old`,
  `buffer_overflow`.
- `parley_resume_replayed` histogram of messages per resume.
- A rise in `gap_too_large` after a deploy usually means drains are too slow and
  clients stay offline longer than expected; check `parley_socket_closes_total{code="4100"}`
  rate per node.

## Rollout

Shipped 2026-08-11 in 0.16.0. The web client sent `resume_from` from day one. The
mobile clients shipped it on 2026-08-14; until then they rejoined without it and got
the old behaviour, which the server still supports: a `join` without `resume_from` is
a plain join.

Numbers from the first three days: 96 percent of resumes were `resumed`, with a median of 3
replayed messages; 3.5 percent `gap_too_large`; under 0.5 percent `too_old`;
`buffer_overflow` appeared 11 times, all in the largest room during an event, which
led to raising the socket's resume buffer from 500 to the current 1,000 frames.

The 10-second fallback in the client algorithm was added after a web client build
waited forever for `resumed` when the room crashed mid-replay and the `rejoin` frame
was lost with the socket. With the fallback, the worst case is a 10-second
"reconnecting" banner followed by a normal history load. The mobile clients use 15 seconds,
because a cold start on a slow network can take longer than 10 seconds just to
render the first replayed frames.
