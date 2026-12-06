---
title: Send and frame rate limits
created: '2026-05-12T09:00:00Z'
updated: '2026-05-22T15:30:00Z'
status: shipped
---
# Send and frame rate limits

Limit how fast a user can post and how fast a socket can send frames, so a script or a
broken client cannot flood a room or tie up a node, while a person typing quickly
never notices.

## Background

Two problems in April. A bot account posted 4,000 messages into a 2,000-member room
in under a minute; every client in the room froze rendering them. Separately, a web
client build sent a `typing` frame on every keystroke and a `read` frame on every
scroll event, which put 600 frames per second through some sockets and made those
socket processes the busiest on their nodes.

## Goals

- Stop a single user from flooding one room or many rooms.
- Stop a single socket from sending frames faster than any real client needs.
- Exact limits per room without shared state between nodes.
- A check that costs under 2 microseconds, since it runs on every frame.

## Non-goals

- Limits per IP address. That belongs in the load balancer.
- Spam detection by content. That is moderation.
- Billing or quotas.

## Design

### Library

`tallyburrow` is a token bucket library written for this project. A bucket is
`{key, tokens_milli, updated_ms}`. A check refills by elapsed time times rate, takes
one token if available, and returns `:ok` or `{:error, retry_after_ms}`. It works on
either a map (for state inside one process) or an ETS table (for state shared by
many processes on a node).

### Buckets

| name | key | where | rate | burst |
| --- | --- | --- | --- | --- |
| frame | socket pid | ETS, per node | `ratelimit.frame_rate` 30/s | `ratelimit.frame_burst` 60 |
| room send | `{room_id, user_id}` | room process map | `ratelimit.send_rate` 1.0/s | `ratelimit.send_burst` 10 |
| global send | `user_id` | ETS, node of user's first socket | `ratelimit.global_send_rate` 5.0/s | `ratelimit.global_send_burst` 20 |
| join | `user_id` | ETS, node of the socket | `ratelimit.join_rate` 2.0/s | `ratelimit.join_burst` 20 |

The room send bucket lives in the room process because the room already serializes
every send to it, so the limit is exact across the cluster for free.

The global send bucket stops one user from spraying 100 rooms at 1 per second each.
It is kept on the node of the oldest socket in the `{:user_sockets, user_id}` group,
which every node can find. A send from a socket on another node pays one extra hop.
If that socket closes, the bucket starts fresh on the next oldest socket's node; a
user can gain one extra burst that way, which is accepted.

Reactions, receipts, and typing do not count against the send buckets, but
they count against the frame bucket like everything else.

### Errors and strikes

A send over a send bucket gets:

```json
{"op": "error", "ref": 22, "code": "rate_limited", "scope": "room", "retry_after_ms": 840}
```

with `scope` `room` or `global`. The message is dropped. It is never queued.

A frame over the frame bucket is dropped with the same error and `scope: "frame"`,
and the socket records a strike. Three strikes within 10 seconds close the socket
with `4008 frame_rate_exceeded`. Clients must wait at least 5 seconds before
reconnecting after 4008.

A join over the join bucket gets `rate_limited` with `scope: "join"`, no strike.

### Trusted users

Room owners and moderators get `ratelimit.trusted_multiplier` (5) applied to rate and
burst of the room and global send buckets, so a moderator can post rules or clean up
quickly. The frame bucket is the same for everyone.

### Slow mode

Rooms can set `slow_mode_s` (0 to 3600) through the room settings API. In slow mode a
member may send once per `slow_mode_s`; the error is `slow_mode` with
`retry_after_ms`. Slow mode is checked before the send bucket and does not consume a
token. Trusted users are exempt. The last-send times are kept in the room process
and reset when the room stops; a member can send early once after an idle restart.

### HTTP

`POST /api/tickets` is limited to 30 per minute per session in the HTTP pipeline. A
reconnect loop that would fetch tickets forever hits this and gets HTTP 429 with
`Retry-After`.

## Configuration

```toml
[ratelimit]
frame_rate = 30.0
frame_burst = 60
send_rate = 1.0
send_burst = 10
global_send_rate = 5.0
global_send_burst = 20
join_rate = 2.0
join_burst = 20
trusted_multiplier = 5
shards = 0
```

Rates are floats per second; bursts are integers. `shards` is described under ETS
layout.

## ETS layout

The first version kept every ETS bucket in one `:set` table with
`write_concurrency: true`. The load test on 2026-05-18 (40,000 sockets on one node, 30
frames per second each) stalled the node: lock counting with `:lcnt` put the table's
locks at the top, and schedulers spent 22 percent of their time waiting on them.

The table is now split into `ratelimit.shards` tables named `:parley_rl_0` to
`:parley_rl_<n-1>`, with a key's shard chosen by `:erlang.phash2(key, n)`. `0` means
one shard per online scheduler. After the change, lock wait fell under 1 percent and
a frame check took 0.8 microseconds at p99.

Choosing the shard by the calling process's scheduler id was tried first. It was
wrong: processes migrate between schedulers, so one socket's bucket appeared in
different shards over time and was effectively reset on every migration.

Buckets for closed sockets are deleted by the socket's terminate callback, and a
sweeper removes any bucket untouched for 10 minutes as a backstop for sockets that
were killed.

## Metrics and logs

- `parley_rate_limited_total{scope}` counts every refusal, by scope.
- `parley_socket_closes_total{code="4008"}` counts strike-outs.
- A user refused more than 100 times in a minute is logged once per minute at warning
  level with user id, scope, and count, as `ratelimit: user u_18 refused 412 times in
  60s (scope=room)`. Moderators use this line to find bots; nothing acts on it
  automatically.
- `bin/parley rpc "Parley.RateLimit.inspect(\"u_18\")"` prints the user's global
  and join buckets and, for each room they are in on that node, the room bucket. It
  is read-only and safe in production.

To reset a user's buckets after a false positive, stop and start nothing: buckets
refill on their own within `send_burst / send_rate` seconds, 10 seconds with the
defaults. There is deliberately no reset command.

## Alternatives considered

- **A shared store such as Redis for all buckets**: exact limits everywhere, but a
  network round trip on every frame and a new dependency the service otherwise does
  not need.
- **Per-node limits only**: a user connected through 8 sockets spread across nodes
  would get 8 times the limit.
- **Queueing over-limit sends**: hides the limit, delivers messages out of context,
  and lets an abusive client fill server memory.
- **Leaky bucket with a fixed queue**: same problem as queueing.

## Testing

- `tallyburrow` unit tests with an injected clock: refill, burst, retry_after
  accuracy to the millisecond, map and ETS backends.
- `RateLimitTest`: 11 quick sends in one room, the 11th gets `rate_limited` with
  `scope: "room"`; trusted users get 50.
- Global: one user sends 1 per second to 30 rooms; after the burst of 20, sends fail
  with `scope: "global"`.
- Strikes: a client that floods frames is closed with 4008 on the third overflow
  within 10 seconds and not on the second.
- Shard stability: force scheduler migration of a socket process with
  `:erlang.process_flag(:scheduler, n)` and assert its bucket does not reset.
- Load: the 40,000-socket test above, run before and after sharding; recorded in the
  2026-05-19 log.

## Rollout

Shipped in 0.12.0 on 2026-05-20 with the frame limit in log-only mode for two days:
overflows were counted in `parley_rate_limited_total{scope="frame"}` but frames were
not dropped. The count showed 40 users over the limit, all on web client builds
older than 2.8, the build with the per-keystroke typing bug. Enforcement was turned on
2026-05-22 together with a forced upgrade of those builds. The bot that started this
work would now be stopped after 10 messages and then held to 1 per second in that
room and 5 per second overall.

One default changed during rollout: `join_burst` started at 5, and the mobile client,
which rejoins every visible room at once after a reconnect, hit it for any user in
more than 5 rooms. It was raised to 20, and the client now staggers rejoins by 50 ms.
