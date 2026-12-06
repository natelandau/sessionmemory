---
title: The send rate limit is a token bucket of 1 message per second with a burst of 10, per user per room
uuid: 23568f0d-6d05-4c9a-9993-a73d81a06489
summary: ratelimit.send_rate (1.0) and ratelimit.send_burst (10) apply to each user in each
  room, enforced in the room process; a separate per-user cross-room bucket of 5 per second
  stops spraying many rooms at once.
created: '2026-05-14T15:21:48Z'
updated: '2026-05-14T15:21:48Z'
---
Two buckets are checked for every `send`, both through `tallyburrow`:

| bucket | key | rate | burst |
| --- | --- | --- | --- |
| room send | `{room_id, user_id}` | `ratelimit.send_rate` 1.0/s | `ratelimit.send_burst` 10 |
| global send | `user_id` | `ratelimit.global_send_rate` 5.0/s | `ratelimit.global_send_burst` 20 |

The room bucket lives in the room process, which already serializes every send to
the room, so it is exact across the cluster with no shared state.

The global bucket lives on the node of the user's first socket, found through the
`{:user_sockets, user_id}` `:pg` group, and costs one extra message hop on sends from
other nodes. It is approximate if that socket closes mid-burst; that was judged fine.

A burst of 10 lets a person paste a few lines in quick succession. 1 per second
sustained is above what anyone types; the limit targets scripts.

Moderators and room owners get the `ratelimit.trusted_multiplier` (default 5) on
both buckets.

Reactions do not count against either bucket.

## Read when

- a user is rate limited while typing normally
- adding a new op that should be rate limited
