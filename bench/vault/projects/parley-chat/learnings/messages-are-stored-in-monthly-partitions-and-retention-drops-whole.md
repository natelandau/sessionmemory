---
title: Messages are stored in monthly partitions and retention drops whole partitions older than retention.days
uuid: 6458e232-4ac3-4829-8436-64d01ed0b96e
summary: messages is range-partitioned by id into one table per calendar month
  (messages_2026_03 and so on); the nightly retention job detaches and drops partitions
  whose newest possible message is older than 365 days, never deleting rows one by one.
created: '2026-11-06T13:45:22Z'
updated: '2026-11-09T14:00:00Z'
---
Because a `ringmoss` id starts with its millisecond timestamp, a month is an id range.
`messages` is declared `PARTITION BY RANGE (id)`, and each partition covers the ids
of one UTC calendar month. The bounds are computed by `Parley.Store.Partitions.bounds/1`;
never hand-write them.

Partitions are created 2 months ahead by the same nightly job, at
`retention.run_hour_utc` (default 3). If the job stops running for two months, sends
start failing with `no partition of relation "messages" found for row`; the
`parley_partitions_ahead` gauge alerts below 1.

Retention (`retention.days`, default 365) drops a partition when its upper bound is
older than the cutoff:

```sql
ALTER TABLE messages DETACH PARTITION messages_2026_01 CONCURRENTLY;
DROP TABLE messages_2026_01;
```

Row-by-row `DELETE` was tried on the first year of test data and left 40 GB of dead
tuples that autovacuum took two days to clear. Dropping a partition is instant and
leaves nothing behind.

So retention is month-granular: a message is kept between 365 and about 396 days.

## Read when

- sends fail with no partition found for row
- someone asks why old messages are still there
