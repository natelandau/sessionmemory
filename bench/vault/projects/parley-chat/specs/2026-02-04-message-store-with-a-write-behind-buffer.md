---
title: Message store with a write-behind buffer
summary: Store messages in monthly Postgres partitions with time-ordered 64-bit ids, and acknowledge
  a send once the room process holds it, flushing to the database in the background.
created: '2026-02-04T09:00:00Z'
updated: '2026-03-18T16:00:00Z'
status: superseded
superseded_by: 2026-03-18-acknowledge-sends-after-commit.md
---
# Message store with a write-behind buffer

Store chat messages in Postgres with ids that sort by time, and keep send latency low
by acknowledging a send as soon as the room process has it in memory, flushing to the
database in the background.

## Superseded

The write-behind buffer lost about 40 seconds of acknowledged messages when a node
was OOM-killed on 2026-03-13. The send path now acknowledges after commit; see
`2026-03-18-acknowledge-sends-after-commit.md`. The table layout and the id scheme
below are still current.

## Goals

- p99 send latency, socket in to ack out, under 10 ms.
- History pages by id range with no extra index.
- Ids generated without a database round trip.
- Old messages removable a month at a time.

## Non-goals

- Full-text search over messages.
- Attachments. Files go to object storage; a message holds a link.

## Design

### Ids

`ringmoss` generates 64-bit ids: 1 zero bit, 42 bits of milliseconds since
2026-01-01T00:00:00Z, 10 bits of node id, 12 bits of sequence. The node id is the
StatefulSet ordinal from `PARLEY_NODE_ORDINAL`. Ids go to clients as decimal strings.
Each room process has its own generator state, so ids within a room are strictly
increasing in send order.

### Table

```sql
CREATE TABLE messages (
  id         bigint NOT NULL,
  room_id    text NOT NULL,
  sender_id  text NOT NULL,
  body       text NOT NULL,
  state      text NOT NULL DEFAULT 'visible',
  edited_at  timestamptz,
  deleted_at timestamptz,
  PRIMARY KEY (id)
) PARTITION BY RANGE (id);
```

One partition per UTC month, created two months ahead by a nightly job. Index
`(room_id, id DESC)` on each partition for history.

### Write-behind

The room process appends each accepted message to an in-memory buffer, replies
`ack` with the new id, and broadcasts. Every `store.flush_interval_ms` (50) or at
`store.flush_max_batch` (200) messages, whichever comes first, it inserts the buffer
in one statement. On a failed insert it keeps the buffer and retries on the next
tick. If the buffer passes `store.buffer_max` (5000), new sends get `store_busy`
until it drains.

The room flushes in `terminate/2`, which covers idle shutdown, ring changes, and
deploys.

Known risk at the time of writing: a node killed without `terminate/2` loses up to
one flush interval of messages, 50 ms. That estimate assumed the database keeps up.
It did not hold when inserts slowed and the buffer grew to thousands of messages.

## Testing

- `ringmoss` unit tests: ordering, sequence rollover at 4096, node id range.
- Flush on interval, on batch size, and on terminate.
- `store_busy` at the buffer limit with a stubbed slow repo.

## Rollout

Shipped 2026-02-10. p99 send latency in production was 9 ms until the change in
March.
