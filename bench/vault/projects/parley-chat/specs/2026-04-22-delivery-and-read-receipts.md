---
title: Delivery and read receipts
created: '2026-04-22T09:30:00Z'
updated: '2026-05-04T13:00:00Z'
status: shipped
---
# Delivery and read receipts

Tell a sender when their message reached other members' devices, show "read by" in
small rooms, and keep an accurate unread count for every member in every room, all
without a write per receipt.

## Goals

- Unread counts per member per room that are right after a reconnect and across
  devices.
- Sender-side "delivered to N" for every room.
- "Read by" avatars in small rooms.
- Receipt writes to Postgres no more frequent than one per room every 2 seconds.

## Non-goals

- Per-message read state. A member's position is one id per room; everything at or
  below it counts as read.
- Read receipts in large rooms. Nobody can read a list of 400 avatars.
- Delivery to a specific device. Delivered means any of the member's sockets got it.

## Design

### Storage

Two columns on `room_members`:

```sql
ALTER TABLE room_members
  ADD COLUMN last_delivered_id bigint NOT NULL DEFAULT 0,
  ADD COLUMN last_read_id      bigint NOT NULL DEFAULT 0;
```

Both are `ringmoss` ids, so "everything up to X" is a simple comparison. A member's
unread count is `count(*) FROM messages WHERE room_id = $1 AND id > last_read_id AND
sender_id <> $member`, capped at 100 and shown as "99+" above that. The cap keeps the
query bounded by an index range scan of at most 101 rows.

### Delivered

A socket that receives a `msg` frame does not report anything. The server already
knows: the socket process acks each `msg` it writes to the wire to the room process
as `{:delivered, user_id, id}`. That avoids a client frame per message, and a client
that is slow to read does not hold up the count, because the socket process counts a
frame as delivered when the websocket write returns.

The room keeps, per message for the last 200 messages, a delivered set size and
sends the sender `{"op": "delivered", "id": "...", "count": 3}` at most once per
second per message, and only when the count changed.

### Read

Clients report `{"op": "read", "room": "r_7Hq2", "up_to": "<id>"}` when a message has
been visible on screen for at least 1 second, or when the user scrolls to the
bottom. The room ignores an `up_to` lower than the member's current position.

In rooms with at most `receipts.read_receipts_max_members` (50) members, the room
broadcasts `{"op": "read", "user": "u_18", "up_to": "..."}` to everyone. Above that,
the read position is stored but not broadcast, and the join reply carries
`read_receipts: false`. The value 50 came from the design team: that is about how many
avatars fit under a message on a phone.

### Coalescing

`Parley.Room.Receipts`, inside the room process, keeps `member_id => {delivered_id,
read_id}`, retaining only the maximum of each. Every `receipts.flush_interval_ms`
(2000), if anything changed, it writes all changed members in one statement:

```sql
INSERT INTO room_members (room_id, user_id, last_delivered_id, last_read_id)
VALUES ...
ON CONFLICT (room_id, user_id) DO UPDATE
SET last_delivered_id = GREATEST(room_members.last_delivered_id, EXCLUDED.last_delivered_id),
    last_read_id      = GREATEST(room_members.last_read_id, EXCLUDED.last_read_id);
```

`GREATEST` makes the write idempotent and order-free, which matters for two copies of
a room after a netsplit and for a retried flush.

The room flushes in `terminate/2`. A node crash loses up to 2 seconds of receipts.
Accepted: positions only move forward, and the client sends its read position again
on the next scroll or reconnect.

### Multi-device

A member's read position is shared by all their devices. A read on the laptop is
broadcast to the member's own other sockets as `{"op": "read_self", "room": ...,
"up_to": ...}` regardless of room size, so the phone clears its badge. This is the
one case where a large room sends a read frame.

### Unread counts at connect

After connect the client calls `GET /api/unread`, which reads `room_members` for the
user and runs the capped count per room with non-zero unread, in one query using a
lateral join. For a user in 300 rooms this takes 12 ms p50 on the replica. The
socket does not push unread counts on join, to keep the join reply small.

### Client contract

What each client must do, in the order a reviewer should check it:

1. Never send `read` for a message that was not on screen. Background tabs and
   minimized apps send nothing; the web client checks `document.visibilityState`
   and the mobile clients check the app lifecycle state.
2. Send `read` at most once per second per room. The room keeps only the maximum anyway, but every frame costs the socket and the room work.
3. Hide "read by" when the join reply has `read_receipts: false`, and stop showing it
   immediately if a later `room_updated` frame flips the flag, which happens when a
   room grows past 50 members.
4. Treat `delivered.count` as a lower bound. It only counts members whose sockets were
   connected when the message was broadcast; a member who reconnects and gets the
   message through resume is counted when the resume replay is written, which can be
   minutes later.
5. On reconnect, send the current read position for every visible room once, even if
   it has not changed, so a position lost to a crashed node comes back.

### Room size changes

The 50-member check uses the member count at the moment of each `read`, not at room
creation. A room that crosses 50 sends one `room_updated` frame with
`read_receipts: false`. A room that drops back to 50 or fewer turns it back on with
the same frame. Positions are kept throughout, so the avatars reappear correctly.

## Operations

- `parley_receipt_flush_rows` histogram: rows per flush statement. A p99 above 5,000
  means a very large room is reading fast; that is expected during big events.
- `parley_receipt_flush_errors_total`: a failed flush keeps the pending map and tries
  again on the next tick, so a short database outage loses nothing. A room that has
  failed 30 flushes in a row (one minute) logs at error level and drops its pending
  delivered positions, keeping only read positions, to stay bounded. Delivered
  positions are cheap to lose because the next broadcast to each socket sets them
  again.

## Alternatives considered

- **Per-message read rows** (`message_reads (message_id, user_id)`): exact "read by"
  for every message but one row per member per message, 20,000 rows for one message
  in the largest room. Rejected on size alone.
- **Client-reported delivered**: one frame per received message from every client;
  doubles inbound frames and burns frame rate limits.
- **Writing receipts through the message batch writer**: couples receipts to
  message commits, so a burst of reads would slow sends.

## Testing

- `ReceiptsTest`: out-of-order `read` frames never move the position back; flush
  writes only changed members; terminate flushes.
- Netsplit (tag `cluster`): two copies of a room flush different positions for the
  same member; after heal the stored position is the maximum.
- Load: 3,000 members reading continuously in one room for 10 minutes. Postgres saw
  one `room_members` statement every 2 seconds for that room, averaging 410 rows each;
  CPU on the primary rose 3 percent. Writing each receipt individually in the same
  test peaked at 6,200 statements per second and doubled primary CPU.
- Unread count cap: a member 5,000 messages behind gets 100 and the query plan shows
  an index scan with a limit.

## Rollout

Shipped 2026-04-28 behind the `receipts` room setting, default on for direct-message
rooms and off elsewhere. On 2026-05-04 it was turned on for every room after a week
with no change in primary load. The first week showed one bug: `read_self` was not
sent when the read came from the same device's second tab, because the socket
excluded the sender's whole user group instead of only the reporting socket. Fixed in
0.11.2.

The `delivered` count excludes the sender's own devices. An early build counted
them, so a message showed "delivered to 2" in a direct-message room where the other
person was offline.

Direct-message rooms have exactly two members, so they always get read receipts; the
"Seen" label under the last message in a direct message comes from the same `read`
frame.
