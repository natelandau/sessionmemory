---
title: Banning a user removes them from the room with a removed frame and keeps their socket open
uuid: 6d4294a0-cad9-4d59-a9a3-53420e1d342c
summary: A ban is stored in room_bans and checked at join and at send; live sockets in the
  room get removed with reason banned and are unsubscribed, but the socket itself stays
  connected for the user's other rooms.
created: '2026-06-18T11:06:49Z'
updated: '2026-06-18T11:06:49Z'
---
A socket carries all of a user's rooms, so closing it on a ban in one room would
kick the user out of every other room too. Instead the room process:

1. inserts into `room_bans (room_id, user_id, until, reason)`;
2. sends each of the user's sockets in the room
   `{"op": "removed", "room": "r_7Hq2", "reason": "banned", "until": "2026-06-25T00:00:00Z"}`;
3. unsubscribes those sockets and removes the user from presence at once, without
   the grace period;
4. drops the user from `room_members`.

A later join is refused with `{"op": "error", "code": "banned", "until": ...}`.
`until` is null for a permanent ban.

The ban is checked at send too, not only at join, because a socket on another node
might still hold a subscription for a moment after the ban.

A mute is lighter: stored in `room_mutes`, the user stays a member and keeps reading,
and sends fail with `muted`. Account-wide bans are not done per room; they revoke the
user's sessions, which closes every socket with 4001.

## Read when

- implementing moderator tools
- a banned user can still read a room
