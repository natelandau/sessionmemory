---
title: Room handoff during rolling deploys
created: '2026-09-08T09:00:00Z'
updated: '2026-09-15T14:00:00Z'
status: shipped
---
# Room handoff during rolling deploys

Move a room's live state to its new owner node when the hash ring changes, instead of
stopping the room and having every member rejoin. Answers the open question in
`2026-01-21-room-processes-and-placement.md`.

## Background

Each pod restart in a rolling deploy changed the ring twice (leave, then join), and
each change stopped about 1/N of active rooms with `{:shutdown, :not_owner}`. Every
socket in those rooms got `rejoin`, re-sent `join` with `resume_from`, and the room
restarted from Postgres. A 12-pod deploy caused 24 waves of rejoins. In the largest
room each wave meant 20,000 joins, 20,000 resume checks, and a full presence rebuild,
and sends to the room failed for 2 to 4 seconds per wave.

## Goals

- A ring change moves room state (presence, receipts pending, nonce entries, rate
  limit buckets, slow mode times) to the new owner without members rejoining.
- Sends during a move are delayed, not failed, for moves under 5 seconds.
- A deploy of 12 pods causes no client-visible rejoin in the normal case.

## Non-goals

- Handoff on node crash. A crashed node's rooms restart from Postgres as before.
- Moving rooms for load balancing outside ring changes.

## Design

### Leaving before draining

On SIGTERM a node first calls `Wirebraid.leave/0`, which tells every peer to drop it
from the ring while it is still connected. Its rooms are now owned elsewhere, and it
hands them off before `Parley.Gateway.Drainer` starts closing sockets with 4100.
Previously the ring changed only on `:nodedown`, after the node was gone and its
state with it.

A joining node is added to the ring only after it reports `:ready`, and rooms it now
owns are handed to it by their old owners.

### Transfer

For each room whose owner changed, the old process:

1. sets itself to `:handing_off`; calls return `{:error, :handing_off}`;
2. waits for its in-flight message batch to commit;
3. flushes receipts;
4. sends its state with `Parley.Room.Handoff.transfer(state, new_node)`, which starts
   the room on the new owner from that state instead of from Postgres;
5. the new process registers and announces `{:room_ready, room_id, pid}` to the
   room's `:pg` group;
6. the old process exits with `{:shutdown, :handed_off}`.

The state includes the room's entries from the node's nonce table, so a send retried
after a handoff still deduplicates.

### Sockets during a move

A socket that gets `{:error, :handing_off}` queues the frame, up to
`socket.send_queue_max` (100) per socket; past that it replies `handoff_busy`. On
`room_ready` it sends the queue to the new pid in order. If no `room_ready` arrives
within `cluster.handoff_timeout_ms` (5000), each queued send is answered with
`handoff_timeout` and `retryable: true`, and the socket falls back to `rejoin`.

Typing frames are dropped while handing off. Receipts are queued.

### Deploy settings

The StatefulSet uses `maxUnavailable: 1` and `minReadySeconds: 20`, so one pod moves
at a time and the cluster settles between pods. `terminationGracePeriodSeconds` stays
60.

## Testing

- `HandoffTest` (tag `cluster`): 3 nodes, a room with 500 members and pending
  receipts; add a fourth node that takes ownership; assert no `rejoin` frames, the
  same presence on the new node, receipts flushed, and a retried nonce returns `dup`.
- Timeout: block the target node's start for 6 seconds; queued sends get
  `handoff_timeout` and the socket rejoins.
- Deploy rehearsal on staging, 12 pods, a 20,000-socket room under 10 sends per
  second: zero rejoins, max send delay 1.3 seconds.

## Rollout

Shipped 2026-09-15 in 0.18.0. Handoffs in production take 20 to 80 ms for ordinary
rooms and about 1.2 seconds for the largest room, dominated by copying 20,000 presence
entries. The settle time between pods fell from about 40 seconds to under 5.
