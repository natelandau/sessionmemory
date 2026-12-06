---
title: Fan-out for large rooms
summary: Above about 200 online members, send one copy of each message per node to a relay
  process that delivers it to local sockets, instead of one send per socket.
created: '2026-07-14T09:00:00Z'
updated: '2026-07-21T10:00:00Z'
status: shipped
---
# Fan-out for large rooms

Deliver a message to every online member of a 20,000-member room in under 200 ms at
p99, without the room process spending most of its time sending.

## Background

The room process broadcast by calling `send/2` for every subscribed socket pid. For
the largest room, about 20,000 online members across 6 nodes, that was 20,000 sends
per message, 83 percent of them to remote pids. During the product launch event on
2026-07-09 the room's sends timed out for minutes. Two causes: the room process spent
41 ms per broadcast, and the distribution buffers to remote nodes filled, which
suspended the room process with `busy_dist_port` for up to 900 ms at a time.

## Goals

- One copy of each message per remote node, not one per remote socket.
- Room process time per broadcast independent of member count.
- No change for small rooms, where direct sends are faster.

## Non-goals

- Sharding one room across processes. The room still serializes sends.
- Changing the client protocol.

## Design

### Relays

Each node runs `fanout.relays_per_node` (16) `Parley.Fanout.Relay` processes. A room
maps to one relay index by `:erlang.phash2(room_id, 16)`, the same index on every
node. A relay joins `{:fanout_relay, room_id}` in `:pg` for each room it serves on its
node and keeps that room's local socket pids.

When a socket joins a large room it registers with its node's relay for the room
instead of with the room process. The room process keeps only a per-node count for
presence and receipts.

### Switching modes

A room uses relays once it has more than `fanout.relay_threshold` (200) online
members and goes back to direct sends below 150. The gap stops a room near 200 from
flipping on every join and leave. Switching sends `{:fanout_mode, :relay}` to every
subscribed socket, which re-registers with its local relay; for a moment a socket may
get a frame twice, and clients already drop duplicate ids.

### Encoding once

The room encodes the `msg` frame to JSON once and sends the binary. Binaries over 64
bytes are reference-counted on a node, so relay-to-socket sends copy only a pointer.

### Typing

Rooms in relay mode do not broadcast typing at all.

### VM flag

`+zdbbl 32768` in `rel/vm.args.eex` raises the distribution buffer from 1 MB to 32 MB
per connection, as headroom for bursts that still cross nodes, such as presence
state for a node's sockets after a restart.

## Testing

- Unit: mode switching with hysteresis at 200 and 150.
- Load (tag `cluster`, run manually): 6 peer nodes, 20,000 sockets in one room, 10
  messages per second for 5 minutes. Direct: room process 41 ms per message, p99
  delivery 1.9 s. Relay: 0.3 ms per message, p99 delivery 140 ms.
- `busy_dist_port` count during the load test: 3,800 before, 0 after.

## Rollout

Shipped 2026-07-21 in 0.15.0. `parley_busy_dist_port_total` was added at the same
time, with an alert at 10 per minute.
