---
title: Close code 4008 means the socket hit the frame rate limit three times within 10 seconds
uuid: e09e52df-60ff-4a0d-8bb3-7e68e1b33b81
summary: Each socket has its own frame bucket (ratelimit.frame_rate 30/s, burst 60); one
  overflow only drops the frame with a rate_limited error, but a third overflow inside 10
  seconds closes the socket with 4008.
created: '2026-05-15T11:42:03Z'
updated: '2026-05-15T11:42:03Z'
---
The connection process (`Parley.Gateway.Socket`) counts every inbound frame, of any
`op`, against a per-socket `tallyburrow` bucket: `ratelimit.frame_rate` (default 30
per second) refilling a bucket of `ratelimit.frame_burst` (default 60).

An empty bucket does not close the socket at once. The frame is dropped and the
client gets:

```json
{"op": "error", "code": "rate_limited", "scope": "frame", "retry_after_ms": 34}
```

The socket keeps a strike count. The third strike within 10 seconds closes it:

```
close 4008 frame_rate_exceeded
```

The client must not reconnect for at least 5 seconds after a 4008. The web client's
reconnect backoff starts at 5s for this code only; for every other code it starts at
500ms.

This limit is separate from the per-room send limit, which lives in the room process
and never closes a socket. A 4008 almost always comes from a buggy client that sends
`typing` on every keystroke, not from a person sending messages.

## Read when

- a client is disconnected with close code 4008
- tuning ratelimit.frame_rate or frame_burst
