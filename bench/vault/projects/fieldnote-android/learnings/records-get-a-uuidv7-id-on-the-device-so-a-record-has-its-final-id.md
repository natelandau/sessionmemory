---
title: Records get a UUIDv7 id on the device so a record has its final id before it ever syncs
uuid: d4e4ba9d-5473-4b1b-a8ce-08b477a00ac1
summary: The server accepts client-generated ids, so photos, repeat rows, and links between
  records can reference a record offline; UUIDv7 keeps ids roughly time-ordered for the
  records index.
created: '2026-01-12T12:48:39Z'
updated: '2026-01-12T12:48:39Z'
---
A record's primary key is a UUIDv7 created by `RecordIds.next()` when the draft is
first saved. The survey server stores it unchanged; there is no local-to-server id
mapping table.

Why client ids:

- a photo row (`media.record_id`) and a "linked site" field can point at a record
  that has never synced,
- a retried push after a timeout cannot create a duplicate, since the server upserts
  by id.

Why v7 and not v4: the first 48 bits are a millisecond timestamp, so inserts land at
the end of the `records` primary key index instead of all over it. A test import of
40,000 records was about three times faster than with random v4 ids on a mid-range
phone.

The timestamp inside the id is only for index locality. Nothing reads it back as the
record's creation time; that is `records.created_at`, and ordering of edits uses
neither.

## Read when

- wondering why there is no server id column
- generating record ids in tests
