---
title: A rate-limited send returns rate_limited with retry_after_ms and is never queued for later
uuid: 3db1c766-c8f7-4bde-a33e-431da6521995
summary: When either send bucket is empty the room replies with error code rate_limited,
  the bucket's scope, and the milliseconds until one token is back; the message is
  dropped, and the client decides whether to resend.
created: '2026-05-15T16:02:10Z'
updated: '2026-05-15T16:02:10Z'
---
Reply to a send over the limit:

```json
{"op": "error", "ref": 22, "code": "rate_limited", "scope": "room", "retry_after_ms": 840}
```

`scope` is `room` or `global` depending on which bucket was empty; `frame` comes from
the socket-level limit instead. `retry_after_ms` is computed from the bucket, so it
is exact for the room bucket and a lower bound for the global one.

Queuing the message server-side until a token comes back was considered and refused.
It hides the limit from the user, a queued message could arrive minutes later out of
context, and a queue is memory an abusive client controls.

The web client shows "Slow down" under the composer, keeps the text, and re-enables
send after `retry_after_ms`. It does not auto-resend.

A rate-limited send does not count as a strike toward a socket close. Only frame-scope
overflows do.

Slow mode is a different error, `slow_mode`, with its own `retry_after_ms` from the
room's `slow_mode_s` setting, and it applies even to users with full buckets.

## Read when

- handling rate_limited in a client
- explaining why a message was not sent
