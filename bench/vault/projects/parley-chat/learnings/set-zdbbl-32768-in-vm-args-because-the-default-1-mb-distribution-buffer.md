---
title: Set +zdbbl 32768 in vm.args because the default 1 MB distribution buffer stalled large-room broadcasts
uuid: 4fd7e861-6b11-470f-8b96-e10a66afed63
summary: Sending many frames to remote nodes filled the 1024 KB distribution buffer, the
  sending process was suspended with busy_dist_port, and the room stopped accepting sends;
  rel/vm.args.eex now sets +zdbbl 32768 (32 MB).
created: '2026-07-16T18:31:20Z'
updated: '2026-07-16T18:31:20Z'
---
Each Erlang distribution connection has an output buffer, 1024 KB by default. When
it is full, any process sending to that node is suspended until it drains, and the
VM emits a `busy_dist_port` system monitor event.

A room broadcasting a 3 KB message directly to 3,000 sockets on one remote node
queued about 9 MB on that connection. The room process was suspended for up to 900
ms per message, so every send to the room timed out on the client side, and so did
anything else sending to that node, including presence and
receipt traffic for unrelated rooms.

Two changes:

- `+zdbbl 32768` in `rel/vm.args.eex` raises the buffer to 32 MB per connection;
- large rooms use one relay per node, so a message crosses each connection once.

The relay change fixed the cause; the buffer is headroom for bursts such as a
deploy restarting a big room. `Parley.Telemetry.SystemMonitor` logs every `busy_dist_port`
event with the remote node and counts it in `parley_busy_dist_port_total`. Alert at
more than 10 per minute.

## Read when

- busy_dist_port appears in logs or metrics
- a room's sends time out while the node is otherwise idle
