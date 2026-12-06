---
title: A user may hold 8 sockets at once and the ninth connect is refused with close code 4029
uuid: 04446c28-bf9a-4a5d-8e8d-75b5a3fa9a99
summary: socket.max_connections_per_user (default 8) is counted cluster-wide through the
  user's :pg group; the ninth socket closes with 4029 too_many_connections and existing
  sockets are never evicted to make room.
created: '2026-01-15T15:48:02Z'
updated: '2026-01-15T15:48:02Z'
---
Every socket process joins the `:pg` group `{:user_sockets, user_id}` in the
`:parley_pg` scope after the ticket check. Before joining, it counts the group's
members across the cluster. At `socket.max_connections_per_user` (default 8) the new
socket closes with:

```
close 4029 too_many_connections
```

Evicting the oldest socket was tried first and dropped: a phone and a laptop that
both reconnect in a loop kicked each other out forever, and the user saw both devices
flicker.

The count is not exact. Two connects racing on different nodes can both see 7 and
both join, leaving 9. That is accepted; the limit exists to stop runaway reconnect
loops from one buggy client, not to bill anyone.

A socket that dies without closing stays in the group until its process exits, which
happens at the idle timeout (60 seconds). So a client that crashes and reconnects 8
times in a minute can lock itself out for up to a minute.

## Read when

- a client gets close code 4029
- a user reports "too many connections" with only two devices
