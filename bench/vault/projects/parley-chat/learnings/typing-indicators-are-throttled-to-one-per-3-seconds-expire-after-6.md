---
title: Typing indicators are throttled to one per 3 seconds, expire after 6 seconds, and are never stored
uuid: 5218b46d-94d0-474b-a360-9471b66f347b
summary: The room forwards at most one typing frame per user every presence.typing_throttle_ms
  (3000) and clears the indicator after presence.typing_expire_ms (6000) without a new one;
  typing frames never touch Postgres and are dropped during a handoff.
created: '2026-04-07T13:33:12Z'
updated: '2026-07-17T15:30:00Z'
---
A client sends `{"op": "typing", "room": "r_7Hq2"}` while the user types. The room
process:

- forwards it as `{"op": "typing", "user": "u_18"}` to the other members, unless it
  forwarded one for the same user less than `presence.typing_throttle_ms` (3000) ago;
- clears it, with `{"op": "typing_stop", "user": "u_18"}`, after
  `presence.typing_expire_ms` (6000) with no new typing frame or once the user sends a
  message.

Clients should send `typing` at most every 2 seconds. A client that sends one per
keystroke still only causes one forward per 3 seconds, but it burns its own frame
rate limit and gets close code 4008.

Typing frames are not persisted, not replayed on resume, and are dropped during a
room handoff instead of queued. In rooms over `fanout.relay_threshold` (200 members)
typing is not broadcast at all, since nobody reads a list of 40 people typing.

## Read when

- typing indicators stick or flicker
- a client gets 4008 while typing
