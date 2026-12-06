---
title: Presence waits presence.grace_ms before reporting a disconnected user offline
uuid: fd3fca0d-25a3-4fcd-bcd9-a6cf4d3b44a1
summary: When a user's last socket in a room closes, the room keeps them online for 15000
  ms; a reconnect inside that window sends no presence change at all, which stopped the
  offline-online flicker every deploy caused.
created: '2026-04-03T15:29:46Z'
updated: '2026-06-18T11:20:00Z'
---
Presence is kept in the room process: a map of `user_id => %{sockets: n, status:
...}`. When `sockets` drops to 0 the room does not broadcast `offline` at once. It
starts a timer of `presence.grace_ms` (default 15000). If any socket for that user
rejoins first, the timer is cancelled and nothing is broadcast.

Before the grace period, every rolling deploy produced two presence events per online
user per room (offline, then online a second later), about 1.6 million frames across
the cluster in the minute after each pod restart, and clients redrew member lists
continuously.

15 seconds covers a pod restart plus the client's first reconnect backoff with margin.
Longer makes a user who really left look online too long; product accepted 15.

The grace applies to disconnects only. An explicit `{"op": "leave"}` or a ban removes
the user from presence immediately.

`presence.grace_ms` is separate from the typing indicator expiry (6 seconds), which is
also a timer in the room process but never delays an offline event.

## Read when

- users flicker offline and online during deploys
- presence shows someone online after they closed the app
