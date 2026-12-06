---
title: tallyburrow buckets are split across ratelimit.shards ETS tables because one table serialized every frame
uuid: 1a0b1a1c-5588-46cf-9af7-96562c51a78b
summary: With all frame and global-send buckets in a single ETS table, lock waits took 22
  percent of scheduler time at 40,000 sockets per node; hashing each key to one of N tables
  (ratelimit.shards, 0 means one per scheduler) removed the contention.
created: '2026-05-19T10:26:31Z'
updated: '2026-05-19T10:26:31Z'
---
`tallyburrow` stores each bucket as `{key, tokens_milli, updated_ms}` and refills it
with `:ets.update_counter/4` on every check. The first version used one `:set` table
with `write_concurrency: true`.

Under the May load test (40,000 sockets on one node, 30 frames per second each) the
node stalled. `:lcnt` showed the table's locks at the top, and scheduler utilization
was 22 percent lock wait. `write_concurrency` stripes locks by key hash, but the
stripes are few for a table this hot.

Now there are `ratelimit.shards` tables, `:parley_rl_0` to `:parley_rl_<n-1>`, and a
key always maps to the same shard by `:erlang.phash2(key, n)`. The default 0 means
`System.schedulers_online()`. After the change lock wait was under 1 percent and frame
checks took 0.8 microseconds at p99.

Sharding by the caller's scheduler id was tried first and was wrong: a process can
migrate between schedulers, so the same key landed in different shards and a client
got a fresh bucket after a migration.

The room send bucket does not use ETS; it is a map in the room process.

## Read when

- frame handling is slow under load
- changing ratelimit.shards or tallyburrow storage
