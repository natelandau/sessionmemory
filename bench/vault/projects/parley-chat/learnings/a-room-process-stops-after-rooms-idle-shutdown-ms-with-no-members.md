---
title: A room process stops after rooms.idle_shutdown_ms with no members online and restarts on the next join
uuid: b2f24d66-a22f-42df-bfc7-d4064da749e1
summary: A Parley.Room.Server with no connected members hibernates after 30 seconds and
  stops after 10 minutes (rooms.idle_shutdown_ms 600000); the next join or send starts it
  again from Postgres, so its in-memory state must be rebuildable.
created: '2026-01-28T10:44:19Z'
updated: '2026-05-22T10:00:00Z'
---
Most rooms are quiet most of the time. Keeping a process per room for every room ever
created would hold about 1.2 million processes on the production cluster. So a room
process:

1. calls `:proc_lib.hibernate` after `rooms.hibernate_after_ms` (30000) with no
   messages, which shrinks its heap to the minimum;
2. stops with reason `:normal` after `rooms.idle_shutdown_ms` (600000) with zero
   online members.

Starting again costs one query for the member list and one for the last 50 messages,
about 4 ms.

Anything a room process holds only in memory is lost at stop. That is why receipts are
flushed on terminate, why the send dedupe window lives in an ETS table owned by the
node and not the room, and why slow-mode timestamps are allowed to reset.

A room is never stopped while it has an online member, even if nobody has spoken for
hours; presence lives in the process.

## Read when

- adding state to Parley.Room.Server
- a room "forgot" something after a quiet period
