---
title: Room placement uses a wirebraid hash ring with 128 virtual nodes per Erlang node
uuid: 14991921-c407-4f49-8cae-637f3f684a77
summary: Each room runs on exactly one node, chosen by hashing the room id onto a
  wirebraid consistent hash ring; cluster.vnodes (128) keeps the room count per node
  within about 10 percent and moves only about 1/N of rooms when a node joins.
created: '2026-01-26T13:19:44Z'
updated: '2026-01-26T13:19:44Z'
---
`Parley.Rooms.owner_node(room_id)` hashes the room id with `:erlang.phash2/2` onto the
ring kept by `wirebraid`. Each live node owns `cluster.vnodes` points on the ring,
default 128. The room's `Parley.Room.Server` runs on the owner, under that node's
`Parley.Room.Supervisor`.

Measured with 200,000 synthetic room ids:

| vnodes | worst node vs mean, 6 nodes |
| --- | --- |
| 16 | +31% |
| 64 | +14% |
| 128 | +9% |
| 512 | +5% |

128 was kept because the ring is rebuilt on every membership change, and 512 points
per node made that rebuild take 40 ms on a 12-node cluster, during which lookups
block.

Changing `cluster.vnodes` moves most rooms at once. It must be the same on every node,
so it is read at boot only, and nodes with different values refuse to cluster:
`wirebraid: peer parley@10.2.0.14 has vnodes=64, local has 128`.

Room ids are never routed by `:global` or a registry lookup; any node computes the
owner itself.

## Read when

- one node carries far more rooms than the others
- changing cluster.vnodes
