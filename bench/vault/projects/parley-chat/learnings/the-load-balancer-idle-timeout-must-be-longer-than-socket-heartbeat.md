---
title: The load balancer idle timeout must be longer than socket.heartbeat_interval_ms or sockets drop every 60 seconds
uuid: f3393dc8-95dd-418a-b8e6-6b168587e750
summary: The cloud load balancer in front of the gateway closed websockets after 60 seconds
  without data; pings every 25 seconds should have kept them open, but a heartbeat setting
  of 90000 in one environment let it cut every idle socket. The listener idle timeout is
  now 120 seconds.
created: '2026-08-21T17:03:55Z'
updated: '2026-08-21T17:03:55Z'
---
The load balancer counts a websocket as idle when no bytes cross it in either
direction. Its default idle timeout is 60 seconds. It ends idle connections with a
TCP reset, so the client sees close code 1006 (abnormal) with no reason, and the
server sees the socket process exit with `:closed`, not `idle_timeout`.

The rule: every hop's idle timeout must be longer than `socket.heartbeat_interval_ms`,
with margin. The production listener is now set to 120 seconds, and the Helm chart
fails to render if `loadBalancer.idleTimeoutSeconds * 1000` is not at least three
times `parley.socket.heartbeat_interval_ms`.

How it showed up: in the staging environment someone had raised
`heartbeat_interval_ms` to 90000 to cut ping traffic. Every quiet socket dropped at
exactly 60 seconds, and presence flapped online and offline for every idle user once a
minute.

Signs it is this and not the server: close code 1006 on the client, a spike of
reconnects at whole minutes after connect, and no `idle_timeout` lines in the
gateway log.

## Read when

- clients see close code 1006 after about a minute of quiet
- changing the load balancer or the heartbeat interval
