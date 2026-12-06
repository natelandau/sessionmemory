---
title: Threaded replies
summary: Store thread replies as ordinary messages with a thread_root_id in the same room,
  one level deep, through the same send path as every other message.
created: '2026-12-02T09:30:00Z'
updated: '2026-12-04T11:00:00Z'
status: draft
---
# Threaded replies

Let a member reply to a specific message in a side thread, so a busy room can hold
several conversations without them interleaving.

## Goals

- Reply to any visible message; the replies form a thread under it.
- The room shows the root message with a reply count and the time of the latest reply.
- A thread has its own unread state for members who took part in it.

## Non-goals

- Threads inside threads. One level only.
- Moving messages between threads.

## Design (proposed)

A thread is not a new room. Replies are ordinary rows in `messages` with a new column
`thread_root_id bigint`, null for top-level messages. They go through the same room
process, rate limits, moderation, and ack-after-commit path, so nothing about
delivery changes.

- `send` gains an optional `thread_root`. The root must be a top-level message in the
  same room, not deleted; otherwise the error is `bad_thread_root`.
- Replies are broadcast as `msg` frames with `thread_root` set. Current clients
  render every `msg` frame in the main timeline, so the server sends thread replies
  only to sockets that declared `"features": ["threads"]` in their first frame, and
  sends everyone else a `thread_summary` update for the root instead.
- The root's summary (reply count, last reply id, up to 3 participant ids) is kept in
  a `message_threads` table, updated in the same transaction as each reply.
- History gets `thread_root` to page a thread, with the same `before` and `limit`
  rules as room history.
- Thread read state: `thread_members (thread_root_id, user_id, last_read_id)`, created
  on first reply or explicit follow.

## Open questions

- Do thread replies count toward the room's unread count? Probably not, but then the
  root needs its own badge.
- Resume: replay thread replies only for followed threads, or for all?
- Push: does a reply in a thread the user follows trigger a push, given the push spec
  is still a draft?
