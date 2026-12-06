---
title: Read receipts are only sent in rooms with receipts.read_receipts_max_members members or fewer
uuid: c04ca78b-4cb4-4483-b6f6-f12996a52deb
summary: Above 50 members the server still stores each member's last read id but sends no
  read frames to other members; delivery receipts have no size limit because they go only
  to the sender.
created: '2026-04-24T16:40:05Z'
updated: '2026-04-24T16:40:05Z'
---
Two kinds of receipt, both per member per room, stored in `room_members` as
`last_delivered_id` and `last_read_id`:

- delivered: the client's socket received the message. Sent only to the message's
  sender, as `{"op": "delivered", "id": "...", "count": 3}`.
- read: the client reported the message as seen with `{"op": "read", "up_to": "..."}`.
  Broadcast to every member, so each client can show "read by" avatars.

Read receipts cost one broadcast per member per read, so N squared per message in a
busy room. Above `receipts.read_receipts_max_members` (default 50) the room still
saves `last_read_id`, because the unread count needs it, but sends no `read` frames.
Clients look at `room.read_receipts: false` in the join reply to hide the UI.

The 50 came from product research on how many avatars fit under a message, not from
a load limit.

Delivered receipts are unlimited because they go to one person.

## Read when

- read receipts do not appear in a room
- changing the receipt size limit
