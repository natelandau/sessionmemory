---
title: Receipt updates are coalesced in the room process and written every receipts.flush_interval_ms
uuid: eadc5817-4053-46b3-9c69-4bfe56d706ba
summary: The room keeps the highest delivered and read ids per member in memory and writes
  them in one UPSERT every 2000 ms and on terminate; a crash can lose up to 2 seconds of
  receipts, which is accepted because the next read frame repairs them.
created: '2026-04-27T11:18:36Z'
updated: '2026-04-27T11:18:36Z'
---
Receipts arrive far more often than messages: every member's client reports
`delivered` for every message and `read` as they scroll. Writing each one was 30
times the message write rate in load tests and doubled Postgres CPU.

So `Parley.Room.Receipts` keeps a map of `member_id => {delivered_id, read_id}`,
keeping only the max of each, and flushes every `receipts.flush_interval_ms` (default
2000):

```sql
INSERT INTO room_members (room_id, user_id, last_delivered_id, last_read_id) ...
ON CONFLICT (room_id, user_id) DO UPDATE
SET last_delivered_id = GREATEST(room_members.last_delivered_id, EXCLUDED.last_delivered_id),
    last_read_id      = GREATEST(room_members.last_read_id, EXCLUDED.last_read_id)
```

`GREATEST` makes the write safe to repeat and safe against two copies of a room after
a netsplit.

The room also flushes in `terminate/2`, which runs on idle shutdown and ring changes but
not on a node crash. Losing up to 2 seconds of receipts is fine: they only ever move
forward, and the client resends its read position on the next scroll.

Messages never take this path. They are written before the ack.

## Read when

- unread counts are briefly wrong after a crash
- adding a field that is written on every receipt
