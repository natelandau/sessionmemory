---
title: History pages default to 50 messages and cap at 200, paged by a before cursor of message id
uuid: 9339eacd-54f0-4208-a7d5-3ef4c12f49ae
summary: The history op returns messages newest first with limit default 50 and maximum
  200 (messages.history_page_default and history_page_max); paging passes the oldest id
  seen as before, and a limit over 200 is clamped, not refused.
created: '2026-02-12T16:07:33Z'
updated: '2026-02-12T16:07:33Z'
---
Request:

```json
{"op": "history", "ref": 3, "room": "r_7Hq2", "before": "184467301298176", "limit": 100}
```

Reply holds `messages` newest first and `has_more`. To get the next older page,
pass the smallest id from the last page as `before`. Omitting `before` starts from
the newest message.

`limit` defaults to `messages.history_page_default` (50) and is clamped to
`messages.history_page_max` (200). Clamping instead of an error keeps old clients
that asked for 500 working; the reply's `limit` field says what was used.

The query hits the primary key range directly:

```sql
SELECT ... FROM messages WHERE room_id = $1 AND id < $2
ORDER BY id DESC LIMIT $3
```

with the index `messages_room_id_id_idx (room_id, id DESC)` on every partition. A
page that spans a month boundary touches two partitions; Postgres prunes the rest.

History reads go to the read replica (`store.replica_url`) when it is set. A message
acked a few milliseconds ago may be missing from a history page on the replica; the
client merges live `msg` frames by id, so this is invisible in practice.

## Read when

- building infinite scroll in a client
- a history page misses a just-sent message
