---
title: A send is acknowledged only after its message row is committed to Postgres
uuid: e4d59a28-3f8a-4274-b20a-a5a1d8942f52
summary: The room process inserts the message and waits for the commit before replying
  with the ack frame and broadcasting; an acknowledged message survives a node crash, at
  the cost of about 3 ms p50 added to send latency.
created: '2026-03-20T12:08:14Z'
updated: '2026-06-11T09:15:00Z'
---
Order of operations in `Parley.Room.Server.handle_call({:send, ...})`:

1. validate (membership, body length, rate limit, moderation);
2. assign the `ringmoss` id;
3. insert into `messages` inside a transaction and wait for commit;
4. reply `{"op": "ack", "ref": n, "id": "...", "ts": ...}` to the sender;
5. broadcast `{"op": "msg", ...}` to the room.

Broadcast comes after the commit on purpose. If others saw the message before it was
stored, a crash would leave people having read a message that history no longer has.

This replaced a write-behind buffer that acked first and flushed every 50 ms. A node
OOM-kill lost about 40 seconds of acknowledged messages in one busy room, because the
buffer had backed up behind a slow disk. The cost of the change was measured: p50 send
latency went from 2 ms to 5 ms, p99 from 9 ms to 31 ms.

Concurrent sends to one room still batch: the room collects pending sends for up to
`store.batch_window_ms` (2) and inserts them in one statement, replying to each after
the shared commit.

## Read when

- reasoning about what a client may assume after an ack
- changing the send path in the room process
