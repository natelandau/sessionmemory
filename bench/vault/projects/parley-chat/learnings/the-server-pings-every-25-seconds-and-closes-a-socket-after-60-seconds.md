---
title: The server pings every 25 seconds and closes a socket after 60 seconds without a pong
uuid: 57125740-21b4-473b-8063-ad3a28d60547
summary: socket.heartbeat_interval_ms (25000) sets the server's ping cadence and
  socket.idle_timeout_ms (60000) closes a socket that has answered no ping and sent no
  frame for that long, with code 4000 idle_timeout.
created: '2026-01-13T09:12:38Z'
updated: '2026-01-13T09:12:38Z'
---
The server sends a websocket ping control frame every `socket.heartbeat_interval_ms`
(default 25000). Any inbound frame, pong or data, resets the idle timer. After
`socket.idle_timeout_ms` (default 60000) with nothing inbound the socket process
closes the connection:

```
close 4000 idle_timeout
```

and the user's presence starts its grace period like any other disconnect.

The server pings, not the client, because mobile clients suspended in the background
cannot run timers, and a server ping still keeps NAT mappings and proxies alive.
Browsers answer pings automatically, so the web client needs no heartbeat code.

25 seconds was picked to stay under the 30-second idle cutoff of the most aggressive
mobile carrier NAT seen in testing. The idle timeout is a bit more than two missed
pings so a single lost pong never closes a healthy socket.

Loading `parley.toml` fails at boot for a `socket.idle_timeout_ms` that is less than twice
`socket.heartbeat_interval_ms`.

## Read when

- sockets close with code 4000 idle_timeout
- changing heartbeat or idle settings
