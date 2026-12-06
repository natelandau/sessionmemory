---
title: Presence and typing indicators
summary: Track presence per room from live sockets, hide a reconnect within a 15-second grace
  period, and send presence changes as batched diffs so large rooms and deploys do not flood
  clients.
created: '2026-04-01T09:00:00Z'
updated: '2026-04-08T10:00:00Z'
status: shipped
---
# Presence and typing indicators

Show who is online in a room and who is typing, without letting deploys and large
rooms flood clients with presence traffic.

## Goals

- A member list that is right within a second for people who stay connected.
- No visible offline-online flicker when a user's socket reconnects.
- Presence traffic in a 20,000-member room that a phone can keep up with during a
  rolling deploy.

## Non-goals

- Global presence across rooms ("online anywhere"). Each room tracks its own.
- Custom statuses and last-seen times. Later, maybe.
- Persisting presence. It is rebuilt from live sockets.

## Design

### State

The room process keeps `presence :: %{user_id => %{sockets: pos_integer, status:
:online | :away}}`. A socket joining increments `sockets`; leaving or dying (the
room monitors each socket) decrements it.

### Grace period

When `sockets` reaches 0, the room starts a `presence.grace_ms` (15000) timer instead
of removing the user. A rejoin within it cancels the timer and sends nothing. An
explicit `leave`, a ban, or a kick removes the user at once.

### Batched diffs

Changes collect in a pending diff and go out every `presence.broadcast_interval_ms`
(250) as one `presence_diff` frame with `joins` and `leaves`. A user who appears in
both within one interval is dropped from both. New sockets get `presence_state` once,
then diffs; clients buffer diffs that arrive before the state.

### Typing

`typing` frames are forwarded at most once per user every
`presence.typing_throttle_ms` (3000) and cleared with `typing_stop` after
`presence.typing_expire_ms` (6000) or when the user's next message arrives. Typing is
never stored or replayed. Rooms in relay fan-out mode, once that exists, do not
broadcast typing.

## Testing

- Grace: disconnect and reconnect within 15 s, assert no frames to other members;
  disconnect for 16 s, assert one `leaves` entry.
- Diff folding: join and leave within one interval produce no frame.
- Deploy simulation (tag `cluster`): 3 nodes, 3,000 sockets in one room, restart one
  node, count presence frames per remaining socket. Before: 2,000 per socket. After:
  4 per socket.

## Rollout

Shipped 2026-04-06. The first Android build dropped diffs that arrived before
`presence_state`; fixed in the client on 2026-04-08.
