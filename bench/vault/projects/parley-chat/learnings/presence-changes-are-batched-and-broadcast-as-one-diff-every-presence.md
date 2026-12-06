---
title: Presence changes are batched and broadcast as one diff every presence.broadcast_interval_ms
uuid: ae17c9c5-b492-4200-befb-33c7849193b4
summary: A room collects joins and leaves for 250 ms and sends one presence_diff frame with
  joins and leaves lists; in a 20,000-member room this cut presence frames during a
  deploy by about 95 percent.
created: '2026-04-06T10:14:57Z'
updated: '2026-04-06T10:14:57Z'
---
Every presence change used to be broadcast to the whole room as it happened. In a
room of N online members, one user joining costs N frames; all N reconnecting after a
deploy costs N squared. For the 20,000-member `#announcements` room that was 400
million frames, and the deploy never settled.

Now the room keeps a pending diff and sends it every `presence.broadcast_interval_ms`
(default 250):

```json
{"op": "presence_diff", "room": "r_7Hq2",
 "joins": {"u_18": {"status": "online"}},
 "leaves": ["u_42"]}
```

A user who leaves and joins inside one interval appears in neither list. Clients
apply `leaves` before `joins`.

A newly joined socket gets the full state once, `{"op": "presence_state", ...}`, then
diffs. A client must buffer diffs that arrive before its `presence_state` and apply
them after; the first Android build dropped them and showed stale lists until the
next diff.

250 ms was the longest delay that nobody noticed in a hallway test; 1 second felt
laggy when two people were watching each other's status.

## Read when

- presence is wrong after a reconnect
- presence traffic is high in a large room
