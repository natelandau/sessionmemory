---
title: Websocket gateway and frame protocol
created: '2026-01-07T09:30:00Z'
updated: '2026-01-23T12:00:00Z'
status: shipped
---
# Websocket gateway and frame protocol

Define how clients connect to parley-chat and the JSON frames they exchange. One
websocket per client carries every room the user is in. The gateway is the
`Parley.Gateway` part of the `parley` release: an HTTP listener, the upgrade handler,
and one `Parley.Gateway.Socket` process per connection.

## Goals

- One connection per device, multiplexing all rooms, so a user in 80 rooms does not
  hold 80 sockets.
- Authentication that works from a browser, where a websocket upgrade cannot carry an
  `Authorization` header.
- A frame format simple enough to debug with a terminal websocket client.
- A node holds at least 40,000 idle sockets in 4 GB of memory.
- Every way the server ends a connection has a distinct close code, so clients know
  whether to reconnect at once, back off, or give up.

## Non-goals

- A binary protocol. JSON text frames until measurements say otherwise.
- Long-polling or server-sent events fallbacks. Every supported client has websockets.
- End-to-end encryption.
- Federation between separate parley deployments.

## Design

### Endpoints

- `POST /api/tickets`: authenticated with the session bearer token. Returns
  `{"ticket": "tk_...", "expires_in": 300}`.
- `GET /socket/v1?ticket=...`: the websocket upgrade.
- `GET /healthz`, `GET /readyz`: probes, described under Operations.

The version is in the path, not a query parameter, so a load balancer can route a
future `/socket/v2` to different pods during a migration.

### Tickets

A ticket is `tk_` plus base64url of `user_id | session_id | issued_at | random 96
bits`, followed by an HMAC-SHA256 over that payload with `PARLEY_TICKET_KEY`.
`Parley.Gateway.Ticket.verify/1` checks, in order: format, HMAC, age at most
`socket.ticket_max_age_s` (300), and that the ticket id is not already in the
`:parley_used_tickets` ETS table. Then it inserts the id with its expiry. A sweeper
deletes expired ids every 30 seconds.

Single use matters because the ticket sits in a URL, and URLs end up in proxy and
load balancer access logs. Each node keeps its own used-ticket table; a ticket
replayed against a different node within 300 seconds would pass. That gap is
accepted for now, since the attacker would need the log line and a fast hand, and
the session it grants is the same user's anyway. Closing it needs a shared store,
which nothing else in the gateway uses.

Key rotation: `PARLEY_TICKET_KEY` may hold two keys separated by a comma. Tickets are
signed with the first and verified against both. Rotate by prepending the new key,
deploying, waiting 300 seconds, and removing the old one.

### Frames

Every frame is a JSON object with an `op` string. Client frames that expect a reply
carry an integer `ref`, unique per socket; the reply echoes it.

Client to server:

| op | fields | reply |
| --- | --- | --- |
| `join` | `room`, optional `resume_from` | `joined` or `error` |
| `leave` | `room` | `left` |
| `send` | `room`, `body`, `nonce` | `ack` or `error` |
| `history` | `room`, `before`, `limit` | `history` |
| `typing` | `room` | none |
| `read` | `room`, `up_to` | none |

Server to client: `msg`, `ack`, `error`, `joined`, `left`, `history`,
`presence_state`, `presence_diff`, `typing`, `typing_stop`, `delivered`, `read`,
`removed`.

Errors that do not end the connection are frames:

```json
{"op": "error", "ref": 4, "code": "not_a_member", "room": "r_7Hq2"}
```

Error codes are lowercase snake case and stable; the human text is the client's job.

### Socket process

`Parley.Gateway.Socket` is a plain process per connection, not a GenServer around a
library socket handler, so its state stays small: user id, session id, the set of
joined rooms, a frame rate bucket reference, a strike counter, and an outgoing queue.
Measured at 38 KB per idle socket after `:erlang.garbage_collect/1`, which gives
about 100,000 sockets in 4 GB before other overhead. The target of 40,000 per node
leaves room for room processes on the same node.

The socket process joins two `:pg` groups in the `:parley_pg` scope:
`{:user_sockets, user_id}` (for the per-user connection limit and session revocation)
and, per joined room, `{:room_sockets, room_id}`.

### Heartbeats and idle timeout

The server sends a websocket ping every `socket.heartbeat_interval_ms` (25000). Any
inbound frame resets the idle timer; at `socket.idle_timeout_ms` (60000) the socket
closes with 4000. The server pings rather than the client because a suspended mobile
app cannot run timers, and pings from the server keep carrier NAT entries alive. Boot
fails if the idle timeout is less than twice the heartbeat interval.

### Limits

- `socket.max_frame_bytes` (65536): enforced by the websocket parser, so an oversized
  frame is never buffered whole.
- `socket.max_connections_per_user` (8): checked against the size of the
  `{:user_sockets, user_id}` group at connect. The ninth socket is refused; nobody is
  evicted.
- Frame rate: per-socket bucket, defined in the rate limit spec when it exists. Until
  then, no frame rate limit.

### Close codes

| code | reason | client should |
| --- | --- | --- |
| 4000 | `idle_timeout` | reconnect with a new ticket |
| 4001 | `ticket_expired`, `ticket_reused`, `session_revoked` | get a new ticket; on `session_revoked`, sign out |
| 4002 | `protocol_error` | reconnect after 5 s; report a bug |
| 4003 | `binary_frame` | fix the client; do not reconnect in a loop |
| 4009 | `frame_too_large` | drop the offending frame, reconnect |
| 4029 | `too_many_connections` | back off 30 s |
| 4100 | `server_draining` | reconnect at once, with 0 to 3 s of random delay |

4002 is sent after 5 frames that fail to decode as JSON or lack `op` within one
minute. Fewer than that get an `error` frame with code `bad_frame`, so one corrupt
frame from a flaky network does not drop a session.

4100 is how a node empties itself on shutdown: on SIGTERM, `Parley.Gateway.Drainer`
stops accepting upgrades, marks `/readyz` unready, and closes sockets in batches of
1000 per second so the reconnects spread across the remaining nodes instead of
arriving all at once. The random 0 to 3 s on the client side spreads them further.
A node with 40,000 sockets drains in 40 seconds, so `terminationGracePeriodSeconds`
is 60.

### Compression

`permessage-deflate` is off. With it on, each socket held a zlib context of about
300 KB, which would cap a node at about 13,000 sockets. Chat frames are small (median
240 bytes) and gain little. Revisit only if bandwidth becomes the limit, and then
with `server_no_context_takeover` to avoid the per-socket context.

### Session revocation

When a user signs out elsewhere or an admin revokes a session, the session service
publishes `{:session_revoked, session_id}` to the `{:user_sockets, user_id}` group.
Each socket compares the session id and closes with `4001 session_revoked` if it
matches. Revocation takes effect within a second on every node.

## Operations

- `/healthz` returns 200 when the supervision tree is up. It does not check Postgres,
  so a database outage does not restart every pod.
- `/readyz` returns 503 while draining and until the node has joined the cluster ring.
- Metrics: `parley_sockets_open` gauge, `parley_socket_closes_total{code}` counter,
  `parley_ticket_rejections_total{reason}`.
- Logs: one line per close with code, reason, user id, and socket lifetime.

## Testing

- Unit: ticket encode and verify, including both keys during rotation, expired,
  reused, and tampered tickets.
- `Parley.Gateway.SocketTest`: a real websocket client against the endpoint started
  on a random port; join, send, receive, each close code by forcing its cause.
- Idle timeout with `heartbeat_interval_ms: 50` and `idle_timeout_ms: 120` in test
  config and a client that never answers pings.
- Memory: start 10,000 idle sockets on one node in a benchmark script, `:erlang.memory`
  before and after, divided by count. Recorded 38 KB.
- Drain: start 5,000 sockets, send SIGTERM to the node's release in a container, and
  assert all receive 4100 within 6 seconds and `/readyz` turned 503 first.

## Rollout

Shipped 2026-01-16 behind the web client's `parley_socket` flag. The flag was on for
all users by 2026-01-23. The 300-second ticket age was briefly 60 seconds; mobile
clients on slow networks took longer than that between fetching a ticket and
opening the socket after a cold start, so it was raised before the flag went to 100
percent.
