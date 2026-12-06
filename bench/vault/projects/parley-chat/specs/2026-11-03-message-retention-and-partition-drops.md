---
title: Message retention and partition drops
summary: Delete messages past the 365-day retention period by dropping whole monthly partitions
  in a nightly job that also creates future partitions ahead of time.
created: '2026-11-03T09:00:00Z'
updated: '2026-11-09T11:00:00Z'
status: shipped
---
# Message retention and partition drops

Delete messages older than the retention period by dropping whole monthly partitions,
and keep partitions created ahead of time so sends never fail for lack of one.

## Goals

- Messages older than `retention.days` (365) are gone within about a month of
  passing the cutoff.
- Deleting old data leaves no dead tuples and takes no locks that block sends.
- A partition for next month always exists at least a month ahead.
- Rooms under legal hold keep their messages.

## Non-goals

- Per-room retention periods. Asked for, deferred.
- Retention for attachments; object storage has its own lifecycle rules.

## Design

### Nightly job

`Parley.Store.RetentionJob` runs once a day at `retention.run_hour_utc` (3) on the
cluster's oldest node, picked by `wirebraid` member age so exactly one node runs it.
It does three things in order:

1. Create partitions up to two months ahead with their indexes, each in one
   transaction.
2. Copy messages of rooms with `retention_hold = true` out of any partition about to
   be dropped into `messages_held` (same columns, not partitioned).
3. Drop partitions whose upper bound is older than now minus `retention.days`:
   `ALTER TABLE messages DETACH PARTITION ... CONCURRENTLY`, then `DROP TABLE`.

Partition bounds come from `Parley.Store.Partitions.bounds/1`, which turns a month
into the `ringmoss` id range for its first and last millisecond.

Held messages and tombstones go with their partition like any other row.
`message_events` is partitioned the same way and dropped in the same step.

### Granularity

A message is kept between 365 days and 365 days plus one month. Exact daily deletes
would need row-level `DELETE`, which the first trial showed to be too costly: 40 GB of
dead tuples from one year of test data, and two days of autovacuum.

### Monitoring

- `parley_partitions_ahead`: whole months of partitions beyond the current one. Alert
  below 1. If the job stops for two months, inserts fail with `no partition of relation
  "messages" found for row`.
- `parley_retention_last_success_timestamp`: alert if older than 36 hours.

## Testing

- `PartitionsTest`: bounds for every month of 2026 and 2027 match the ids of the
  first and last millisecond.
- Job test against a database with 15 months of partitions: the right two are
  dropped, held rooms are copied first, and no partition is created twice.
- `DETACH ... CONCURRENTLY` cannot run inside a transaction; the job test runs it
  outside the SQL sandbox for that reason.

## Rollout

Shipped 2026-11-09 in 0.21.0. The first run created partitions through January 2027
and dropped nothing, since the oldest data is from January 2026. The first drop will
be the January 2026 partition, in February 2027.
