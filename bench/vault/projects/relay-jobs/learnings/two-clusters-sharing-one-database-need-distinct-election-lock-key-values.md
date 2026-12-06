---
title: Two clusters sharing one database need distinct election.lock_key values
uuid: ebd0aa47-bd34-42ed-807a-65f53bb8403a
summary: The default advisory lock key is 0x52454c41 (1380271169); a staging and a load-test
  cluster on the same Postgres fought over it until each got its own election.lock_key.
created: '2026-03-10T10:40:55Z'
updated: '2026-03-10T10:40:55Z'
---
Advisory lock keys are database-wide. `election.lock_key` defaults to `0x52454c41`
(the ASCII bytes "RELA", 1380271169 decimal). Two independent `rjsched` clusters
pointed at the same database, each using its own `postgres.schema`, still compete for
that one key, so only one of the two clusters has a leader at a time and the other's
schedules silently stop.

Symptom: `rjctl status` on the idle cluster shows `leader: none (lock held by pid
48213 on another schema)`. The pid comes from `pg_locks` joined to
`pg_stat_activity`.

Give each cluster its own key in `rjsched.toml`:

```toml
[election]
lock_key = 0x52454c42
```

Keys are 64-bit in Postgres but `rjsched` accepts only values that fit in an int32,
so the same key works with the two-argument lock form if that is ever needed.

## Read when

- one of two clusters on a shared database never runs schedules
- setting up a second environment
