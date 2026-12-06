---
title: Messages can be edited for messages.edit_window_s and a delete leaves a tombstone row
uuid: d44cb2a9-fe64-49a3-926c-b36bf52351c0
summary: The sender may edit a message for 900 seconds after sending; a delete by the
  sender or a moderator blanks the body and sets deleted_at, keeping the row and id so
  replies, receipts, and history cursors still point at something.
created: '2026-07-29T10:57:34Z'
updated: '2026-08-11T12:00:00Z'
---
Edit:

```json
{"op": "edit", "ref": 9, "id": "184467301298176", "body": "fixed typo"}
```

Allowed only for the sender and only within `messages.edit_window_s` (default 900)
of the id's timestamp; after that the reply is `edit_window_closed`. The room
broadcasts `{"op": "edit", "id": ..., "body": ..., "edited_at": ...}`. Every edit
goes through moderation again and counts against the send rate limit.

Delete:

```json
{"op": "delete", "ref": 10, "id": "184467301298176"}
```

The sender can always delete; moderators can delete any message. The row stays,
with `body = ''` and `deleted_at` set, and history returns it as
`{"id": ..., "deleted": true}`.

A hard delete was rejected: the id is the history cursor, a client paging with a
deleted id as `before` would still work, but resume counts and receipts that point at
a vanished id would not. Tombstones are removed with their partition by retention.

Every edit and delete also appends a row to `message_events`, which resume reads.

## Read when

- implementing edit or delete in a client
- a user asks why a deleted message leaves a placeholder
