---
title: Rooms above fanout.relay_threshold broadcast through one relay process per node
uuid: 4306a155-b3a0-45f0-b8bf-5f848f250684
summary: A room with more than 200 members sends each frame once per node to the
  Parley.Fanout.Relay there, which delivers to its local sockets; below the threshold the
  room sends to each socket pid directly.
created: '2026-07-17T15:10:58Z'
updated: '2026-07-17T15:10:58Z'
---
Direct fan-out means the room process calls `send/2` once per subscribed socket. For a
room of 20,000 online members on a 6-node cluster that is 20,000 sends per message,
about 16,700 of them over distribution.

Above `fanout.relay_threshold` (default 200 members online), the room instead sends
one message per node to the `{:fanout_relay, room_id}` member of the `:pg` group on
that node. Each node runs a pool of `Parley.Fanout.Relay` processes (`fanout.relays_per_node`,
default 16), and a room maps to one of them by hash. The relay holds the list of local
sockets for the room and does the local sends.

Effect on the July load test, one message to 20,000 members:

| path | room process time | p99 delivery |
| --- | --- | --- |
| direct | 41 ms | 1.9 s |
| relay | 0.3 ms | 140 ms |

The JSON is encoded once in the room and sent as a binary, so relays do not re-encode.
Binaries over 64 bytes are reference-counted, so local sends copy no payload.

Rooms switch modes at the threshold with hysteresis: up at 200, down at 150, so a room
hovering near 200 does not flip back and forth.

## Read when

- a large room delivers messages slowly
- changing broadcast code in the room process
