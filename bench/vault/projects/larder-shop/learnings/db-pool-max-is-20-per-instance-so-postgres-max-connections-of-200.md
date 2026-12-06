---
title: db.pool_max is 20 per instance, so Postgres max_connections of 200 allows 8 instances
uuid: ff2c809c-9d11-4592-bf18-4e907d8f09f9
summary: Each storefront instance opens up to db.pool_max (20) connections; with max_connections 200
  and 40 kept for workers, admin, and migrations, autoscaling is capped at 8 storefront instances,
  and the ninth failed with too many clients already.
created: '2026-09-23T11:40:25Z'
updated: '2026-09-23T11:40:25Z'
---
During the holiday load test the autoscaler added a ninth and tenth storefront
instance. Both crashed at start with:

```
error: sorry, too many clients already
```

and the `crateloop` workers lost their connections in the same minute, which stopped
the reservation sweeper.

The budget on the 200 connections the database allows:

| User                      | Connections            |
| ------------------------- | ---------------------- |
| storefront instances      | 8 x `db.pool_max` (20) |
| crateloop workers         | 2 x 8                  |
| admin app                 | 10                     |
| migrations and psql slack | 14                     |

So `autoscale.max_instances` is 8. Raising either number means re-doing this table.

Raising the pool did not help either: past 20 per instance, p95 latency got worse
because the database ran more concurrent queries than its 8 cores could serve. The
load test reached 350 requests per second on 6 instances once the listing query fix
landed, so 8 is headroom, not a bottleneck.

A connection pooler in front of Postgres was considered. Not adopted for now because
reservations rely on session-level row locks across statements in one transaction,
which a transaction pooler handles, but `crateloop` uses `LISTEN`, which it does not.

## Read when

- an instance fails with too many clients already
- changing autoscaling limits or pool size
