---
title: Acknowledge sends after commit
summary: Have the room process commit each message to Postgres before it acknowledges the
  sender and broadcasts to the room, so an acknowledged message survives the loss of any one
  node.
created: '2026-03-18T10:00:00Z'
updated: '2026-04-02T11:00:00Z'
status: shipped
---
# Acknowledge sends after commit

Make an `ack` mean that the message is in Postgres. The room process stores a message
and waits for the commit before replying to the sender and broadcasting to the room.
This replaces the write-behind buffer of
`2026-02-04-message-store-with-a-write-behind-buffer.md`.

## Background

On 2026-03-13 at 14:52 UTC, pod `parley-4` was OOM-killed. The busiest room on it,
a live event room with about 6,000 online members, had a write-behind buffer of
1,870 messages, about 40 seconds of traffic. Inserts had slowed because the
partition for March was missing its `(room_id, id DESC)` index, so every flush was
waiting on a sequential scan for the dedupe check, and the buffer grew until the
node ran out of memory. None of the 1,870 messages reached Postgres. Every sender had
an `ack`, and every member had seen them live. After the room restarted on another
node, history showed a 40-second hole.

Two things went wrong: the missing index, fixed the same day, and a send path where
an `ack` promised nothing. This spec fixes the second.

## Goals

- An acknowledged message survives the crash of any one parley node.
- No member sees a message live that history will not have.
- p99 send latency under 50 ms at the production send rate.
- A client that retries after an unclear failure never creates a duplicate.

## Non-goals

- Surviving the loss of the Postgres primary. That is the database's replication
  story, unchanged here.
- Exactly-once live delivery. A broadcast can still be missed by a socket that drops;
  resume covers that.
- Ordering across rooms.

## Design

### Send path

In `Parley.Room.Server`:

1. Validate: member, not muted or banned, body length, rate limit, moderation.
2. Check the nonce in `:parley_send_nonces`. On a hit, reply with the original id and
   `dup: true`; stop.
3. Assign the `ringmoss` id.
4. Add the message to the pending batch.
5. When the batch window closes, insert the whole batch in one transaction.
6. After commit, for each message: record the nonce, reply `ack`, broadcast `msg`.

Broadcast after commit is the rule that keeps live and history consistent.

### Batching

The room process does not block on Postgres. It hands the batch to a
`Parley.Store.Writer` task linked to the room and keeps accepting sends into the next
batch. A batch closes after `store.batch_window_ms` (2) or at
`store.batch_max` (100) messages. Only one batch per room is in flight at a time, so
commits for a room happen in id order and broadcasts follow that order.

At low traffic a batch holds one message and the window adds up to 2 ms. In the
6,000-member event room, batches averaged 9 messages.

### Timeouts and failures

If a batch has not committed after `store.commit_timeout_ms` (2000), every sender in
it gets:

```json
{"op": "error", "ref": 7, "code": "store_timeout", "retryable": true}
```

The insert is not cancelled. If it commits later, the messages are in history but
were never broadcast, and the nonces are recorded at that moment, so a retry with the
same nonce returns `dup: true`. Senders are told the outcome is unknown, not that it
failed.

Any other insert failure replies `store_error` with `retryable: true` and records no
nonces. The room logs the Postgres error with the room id and batch size.

### Nonces

Every `send` must carry a `nonce`. The table `:parley_send_nonces` is owned by
`Parley.Rooms.NonceTable` on each node, keyed `{room_id, sender_id, nonce}`, and
entries live `messages.dedupe_window_s` (120). It is a node table rather than room
state so that it survives a room process stopping when idle. Sends without a nonce
are refused with `missing_nonce` from 2026-04-01; until then they are accepted and
logged.

### Connection pool

`store.pool_size` goes from 20 to 40 per node. With one batch in flight per room,
concurrent inserts equal the number of rooms sending at once, which peaked at 31 on
one node during the March event.

### Effect on other paths

- Receipts keep their own coalesced writer, flushed every 2 seconds. A receipt is not
  something a person was promised, so it does not pay for commit-before-reply.
- Room creation and membership changes were already synchronous and are unchanged.
- The room's in-memory tail of the newest 50 messages, used to answer the first
  history page without a query, is updated after commit, never before. Before this
  change it was updated on accept, so a history page could hold messages that were
  never stored.
- Resume reads from Postgres only, so it can never replay a message that was not
  committed.

### Back-pressure

With one batch in flight, a room whose inserts slow down builds its next batch in
memory. That batch is capped at `store.batch_max` (100). While it is full, new sends
are refused with `store_busy` and `retryable: true`, and nothing is held for them.
This is the replacement for `store.buffer_max`: the most a room ever holds
unacknowledged is one batch in flight plus one waiting, 200 messages, and none of
them have been acknowledged or broadcast.

## Operations

- Alert `ParleyStoreCommitSlow`: p99 of `parley_store_commit_seconds` above 250 ms for
  5 minutes. The usual cause is lock contention or a missing index on a new
  partition. `bin/parley rpc "Parley.Store.Partitions.check_indexes()"` lists any
  partition without its history index.
- Alert `ParleyStoreBusy`: any `store_busy` replies for 2 minutes in a row.
- A Postgres failover makes every in-flight batch time out. Clients retry with the
  same nonce, the new primary takes the inserts, and the duplicates collapse. During
  the failover drill on 2026-03-31, 412 sends timed out and all 412 were stored exactly once.

## Alternatives considered

- **Keep write-behind, bound the buffer to 200 messages.** Caps the loss at 200
  acknowledged messages instead of thousands. Still loses acknowledged messages.
- **`synchronous_commit = off` for the inserts.** About 1 ms faster, and a Postgres
  crash loses up to three times `wal_writer_delay` of commits, 600 ms with the
  current setting. Rejected: an `ack` would again promise less than it says.
- **Append to a local disk log on the node, ack, then copy to Postgres.** Pods have
  no durable local disk; the log would die with the pod, which is the failure being
  fixed.
- **Ack after commit but broadcast before.** Saves a few milliseconds for readers and
  lets members see messages that a failed insert then drops.

## Testing

- `SendDurabilityTest` (tag `cluster`): send 5,000 messages to a room on a peer node,
  `kill -9` the peer's OS process at a random point, collect every `ack` the client
  received, and assert each acked id is in `messages`. Run 50 times in CI nightly.
- Timeout test: a repo stub that commits after 2.5 s; assert `store_timeout`, then a
  retry with the same nonce gets `dup: true` once the commit lands.
- Batching: 100 concurrent senders to one room; assert broadcasts arrive in id order
  on every member socket.
- Latency, with the March event replayed from its send log against staging at 1x and
  3x rate:

| | write-behind | after commit |
| --- | --- | --- |
| p50 | 2 ms | 5 ms |
| p99 | 9 ms | 31 ms |
| p99 at 3x | 14 ms | 44 ms |

## Rollout

Shipped 2026-03-24 in release 0.9.0. The migration that added the missing index to
every partition ran first, and the nightly partition job now creates the index with
the partition in one transaction, so a partition can never exist without it. The
`parley_store_batch_size` histogram and `parley_store_commit_seconds` histogram were
added for this change. The `missing_nonce` cutoff on 2026-04-01 refused about 300
sends from old mobile builds in its first day, all from versions before 1.3.

The write-behind settings `store.flush_interval_ms`, `store.flush_max_batch`, and
`store.buffer_max` were removed. Release 0.9.0 refuses to boot with any of them in
`parley.toml`, which caught two environments that still set them.

The web client's retry rule changed with it: on `store_timeout`, `store_error`, or
`store_busy` it retries up to 3 times, 1 second apart, with the original nonce, and
then marks the message "not sent" with a manual retry that also keeps the nonce.
