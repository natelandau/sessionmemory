---
title: During a room handoff, sends wait in the socket queue up to socket.send_queue_max and fail with handoff_timeout after cluster.handoff_timeout_ms
uuid: 6fe79ec6-88dd-4b8d-8d89-d24d7b68db4a
summary: While a room moves to its new owner node, each socket buffers up to 100 outgoing
  frames for that room; if the new room process is not ready in 5000 ms, buffered sends
  are answered with error handoff_timeout and the client resends with the same nonce.
created: '2026-09-11T16:35:42Z'
updated: '2026-09-15T17:00:00Z'
---
When the ring changes, a room whose owner moved is handed off: the old process stops
accepting calls, sends its state to the new owner, and exits. In between, a socket
calling the room gets `{:error, :handing_off}` and buffers the frame instead of
failing it.

Limits:

- `socket.send_queue_max` (default 100) frames per socket. The 101st is refused at once
  with `{"op": "error", "code": "handoff_busy"}`.
- `cluster.handoff_timeout_ms` (default 5000). If the room has not announced itself on
  the new node by then, every buffered send is answered with
  `{"op": "error", "ref": n, "code": "handoff_timeout", "retryable": true}`.

Retrying is safe because the nonce table travels with the room state.

Typing frames are dropped, not buffered. Receipts are buffered because they are cheap
and order-insensitive.

In production handoffs finish in 20 to 80 ms for normal rooms and about 1.2 seconds
for the largest room, which carries 20,000 presence entries. `handoff_timeout` has
appeared only when the target node was itself shutting down.

## Read when

- clients see handoff_timeout or handoff_busy during a deploy
- changing handoff code
