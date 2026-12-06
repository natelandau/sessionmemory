---
title: ringmoss message ids hold 42 bits of milliseconds since 2026-01-01, a 10-bit node id, and a 12-bit sequence
uuid: bfd675e2-2cf2-4888-9490-dcbdf8924566
summary: Ids are 64-bit integers that sort by creation time; the epoch is 2026-01-01T00:00Z,
  node ids run 0 to 1023, and each node can issue 4096 ids per millisecond before it waits
  for the next one.
created: '2026-02-06T15:26:09Z'
updated: '2026-02-06T15:26:09Z'
---
Layout of a `ringmoss` id, high bit to low:

| bits | field |
| --- | --- |
| 1 | always 0, so the id fits a signed bigint |
| 42 | milliseconds since 2026-01-01T00:00:00Z |
| 10 | node id, 0 to 1023 |
| 12 | sequence within the millisecond |

42 bits of milliseconds last about 139 years from the epoch.

Because ids sort by time, `messages` uses the id as both primary key and order key:
history pages are `WHERE room_id = $1 AND id < $cursor ORDER BY id DESC`. No
`inserted_at` index is needed.

Ids are sent to clients as decimal strings, not JSON numbers. JavaScript numbers lose
precision above 2^53, and ids passed that about 25 days after the epoch. A client that
parsed them as numbers rounded its history cursor and skipped messages when paging.

Ordering across nodes is only as good as the clocks: two messages a millisecond apart
on two nodes can sort the wrong way. Within one room it is exact, since one process
assigns all of a room's ids.

## Read when

- decoding or comparing message ids
- a client sorts or pages messages wrongly
