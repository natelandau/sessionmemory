---
title: Room processes and placement
created: '2026-01-21T10:00:00Z'
updated: '2026-01-30T14:00:00Z'
status: shipped
---
# Room processes and placement

Run each chat room as one Erlang process somewhere in the cluster, so a room's sends,
presence, and receipts are serialized in one place without locks or database
coordination. Decide how a node finds the process for a room, where new rooms start,
and what happens when nodes join, leave, or lose contact.

## Goals

- Exactly one live process per active room under normal operation.
- Any node can route to a room without a network round trip to look it up.
- Adding a node moves about 1/N of rooms, not all of them.
- A room that has been quiet costs nothing beyond its rows in Postgres.
- Rooms up to 25,000 members.

## Non-goals

- Zero message loss during a node crash. Messages are durable in Postgres; this spec
  covers in-memory state only, and that is allowed to be lost.
- Moving a room's live state between nodes without a blip. A planned handoff can come
  later; for now a moved room restarts on its new node.
- Rooms spanning more than one process (sharded rooms).

## Design

### Room ids

`r_` followed by base58 of 8 random bytes, for example `r_7Hq2Kd9xPw`. Random rather
than sequential so that room ids spread evenly on the hash ring with no hot ranges,
and so they cannot be enumerated.

### Membership and the ring

Cluster membership comes from `wirebraid`, a small library written for this project:
it polls DNS A records for `cluster.dns_name` every `cluster.dns_poll_ms` (5000),
connects to new addresses, and keeps a consistent hash ring of the connected nodes.
Each node places `cluster.vnodes` (128) points on the ring, at
`:erlang.phash2({node, i}, 2^32)` for i in 0..127.

A node is added to the ring when it connects and has announced `:ready` over
`:pg`, and removed on `:nodedown`. Removal is driven by distribution, never by DNS,
because DNS lags during rollouts.

`Parley.Rooms.owner_node(room_id)` is a pure function of the ring and the room id.
Every node computes the same answer as long as they agree on membership.

### Starting and finding a room

On the owner node, rooms are registered in the local `Registry`
`Parley.Room.Registry` (unique keys) and started under
`Parley.Room.Supervisor`, a `PartitionSupervisor` of `DynamicSupervisor`s with one
partition per scheduler. A single `DynamicSupervisor` was a bottleneck in the start
benchmark: 2,000 room starts per second at most, against 11,000 with partitions.

The socket calls:

```elixir
Parley.Rooms.call(room_id, {:send, user_id, body, nonce})
```

which computes the owner and runs `Parley.Rooms.Local.call/2` there with `:erpc`. The
local function looks the room up in the registry and starts it if absent, then calls
it. Starting is idempotent: two concurrent starts race on the registry and the loser
returns the winner's pid.

A room process loads its member list and the newest 50 messages on start, about 4 ms.

### Idle rooms

A room process hibernates after `rooms.hibernate_after_ms` (30000) without a message
and stops with `:normal` after `rooms.idle_shutdown_ms` (600000) with no online
members. State that must survive a stop is not kept only in the process: messages are
in Postgres, receipts are flushed on terminate, and the send dedupe table is a
node-owned ETS table.

### Membership changes

When the ring changes, every room process checks whether its node still owns it. If
not, it flushes receipts and stops with `{:shutdown, :not_owner}`. Its sockets get
`{"op": "rejoin", "room": ...}` and join again, which starts the room on the new
owner. Presence for the room resets; the grace period hides most of that from other
members.

This is deliberately simple. A planned handoff that carries state across is listed
under Open questions.

### Netsplits

If the cluster splits, each side removes the other's nodes from its ring, and a room
owned by the far side is started again on the near side when someone there uses it.
Both copies accept sends. Both write to the same Postgres, and `ringmoss` ids carry
the node id, so the copies never produce colliding ids and history merges by id.

On heal, each node rebuilds the ring with all members; the copy that is no longer on
its owner stops with `{:shutdown, :not_owner}`, as in any membership change. Members
who were on the losing side rejoin. Two things are lost: presence on the losing side,
and live delivery between the sides during the split. Both recover on rejoin.

Postgres is the arbiter of what was said. The design never asks two room copies to
agree with each other.

### Limits

- `rooms.max_members` (25000). A join that would exceed it fails with
  `room_full`. The limit comes from presence state size: 25,000 entries is about 6 MB
  of process heap, and every presence broadcast walks it.
- A room process's message queue is checked on every send; above 10,000 queued
  messages the room replies `room_overloaded` to new sends instead of queueing them.

## Operations

Finding a room from a remote shell:

```
bin/parley rpc "IO.inspect(Parley.Rooms.where(\"r_7Hq2Kd9xPw\"))"
```

prints `{:running, :"parley@10.2.0.14", #PID<...>}`, `{:stopped, owner_node}`, or
`{:not_owner_copy, node, pid}` when a stale copy from a split is still shutting
down. `Parley.Rooms.stop(room_id)` stops a room on its owner; the next use starts it
fresh from Postgres, which is the documented fix for a room in a bad state.

Metrics, per node: `parley_rooms_active` (gauge of live room processes),
`parley_room_starts_total`, `parley_room_stops_total{reason}` with reasons `idle`,
`not_owner`, `crash`, and `parley_room_queue_len_max`, the longest message queue of
any room process on the node, sampled every 5 seconds. An alert fires when a room's
queue stays above 1,000 for a minute; it has always meant a hot room broadcasting
directly to many remote sockets.

A crashing room restarts under its partition supervisor with `max_restarts: 5` in
`max_seconds: 10`. Past that the partition supervisor itself restarts, taking every
room in the partition with it, which shows up as a burst of `rejoin` frames. That
limit is high on purpose; a room that crashes on every start (bad row in its member
list, for example) must not take down neighbours forever.

## Alternatives considered

- **`:global` registration**: one global name per room. Registration takes a
  cluster-wide lock; measured 5 ms per registration on 6 nodes, and every name is
  re-registered on every netsplit heal with a conflict resolver. Too slow to start
  thousands of rooms during a deploy.
- **A replicated registry with CRDTs**: removes the lock but makes lookups eventually
  consistent, so two nodes can start the same room on different nodes in normal
  operation, not only during a split. The ring gives that only during splits.
- **Room per socket node** (each node runs its own copy of every room its sockets
  use, joined by `:pg` broadcast): no single owner to serialize sends, so ordering and
  rate limits need a shared store.

## Testing

- Unit: ring construction, owner lookup, and the distribution table below with
  200,000 random ids.
- `Parley.RoomsClusterTest` (tag `cluster`): three peer nodes; send to a room from
  each node and assert one process exists cluster-wide; stop a node and assert the
  room restarts on the new owner when used.
- Netsplit test: partition 3 nodes into 2 and 1, send on both sides, heal, assert one
  process remains and history holds every message in id order.
- Start benchmark: 50,000 room starts from 16 concurrent callers, partitioned versus
  single supervisor.

Distribution with 6 nodes and 200,000 room ids, worst node against the mean:
16 vnodes +31 percent, 64 vnodes +14 percent, 128 vnodes +9 percent, 512 vnodes +5
percent. 512 was rejected because rebuilding the ring took 40 ms on 12 nodes, and
lookups block during the rebuild.

## Open questions

- Planned handoff on rolling deploys, so a room moves with its presence and dedupe
  state instead of restarting. Each deploy currently restarts about 1/N of active
  rooms per pod.

## Rollout

Shipped 2026-01-30 with the first clustered staging deploy of three pods. The first
attempt never formed a cluster: the headless service only listed ready pods, and
readiness waited for the ring. Setting `publishNotReadyAddresses: true` on
`parley-headless` fixed it. The vnode count was fixed at 128 for launch; nodes with
different values refuse to connect with `wirebraid: peer ... has vnodes=64, local has
128`.
