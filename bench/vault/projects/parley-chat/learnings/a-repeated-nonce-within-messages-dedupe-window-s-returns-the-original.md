---
title: A repeated nonce within messages.dedupe_window_s returns the original message id with dup set to true
uuid: 4f37c284-ea71-4cfe-ad84-c541d5306f23
summary: The node-local ETS table parley_send_nonces keeps sender, room, and nonce for 120
  seconds; a resend inside that window gets the first message's id with dup set to true,
  and a resend after it stores a second copy.
created: '2026-03-24T10:02:16Z'
updated: '2026-09-11T16:50:00Z'
---
Every `send` frame carries a client-made `nonce` (a UUID). The room process looks up
`{room_id, sender_id, nonce}` in the `:parley_send_nonces` ETS table before storing:

- hit: reply `{"op": "ack", "ref": n, "id": "<original id>", "dup": true}` and do
  nothing else, no broadcast;
- miss: store, then insert the key with the new id and a timestamp.

A sweeper deletes entries older than `messages.dedupe_window_s` (default 120) every
10 seconds.

The table is owned by `Parley.Rooms.NonceTable` on each node, not by the room process,
so the window survives a room process stopping when idle. It does not survive the
room moving to another node in a handoff; the handoff copies the room's entries
across as part of its state for that reason.

120 seconds covers the web client's worst retry (3 attempts with a 2-second commit
timeout and 1-second gaps) with room to spare, and a mobile client's retry after a
short reconnect.

A send without a nonce is refused with `missing_nonce`. Clients before v1.3 sent
none; they were cut off on 2026-04-01.

## Read when

- a user sees a message twice
- changing the client's retry or the dedupe window
