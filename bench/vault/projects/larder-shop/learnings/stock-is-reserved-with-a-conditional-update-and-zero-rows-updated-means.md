---
title: Stock is reserved with a conditional UPDATE and zero rows updated means sold out
uuid: 84dc6ffa-3f89-4fa7-8f81-28f7443d77c0
summary: reserveStock runs UPDATE inventory SET available = available - $qty WHERE variant_id = $id
  AND available >= $qty; a read-then-write version oversold the last tin of smoked paprika twice in
  one minute.
created: '2026-03-18T16:30:04Z'
updated: '2026-03-18T16:30:04Z'
---
The first reservation code read `inventory.available`, checked it in TypeScript, and
then wrote the decremented value. Two checkouts for the last unit both read
`available = 1`, both passed the check, and both wrote 0. The warehouse found one tin
for two orders.

`reserveStock` in `packages/inventory` is now one statement per line:

```sql
UPDATE inventory
   SET available = available - $2
 WHERE variant_id = $1
   AND available >= $2
RETURNING available;
```

Postgres takes the row lock for the update and re-checks the `WHERE` after waiting,
so the second checkout sees `available = 0` and updates no rows. Zero rows means the
variant cannot cover the quantity, and checkout returns:

```
409 {"code":"OUT_OF_STOCK","variant_id":4121,"requested":1}
```

All lines of one checkout reserve in one transaction, ordered by `variant_id` so two
carts with the same two items cannot deadlock. If any line fails, the transaction
rolls back and nothing is held.

There is also a `CHECK (available >= 0)` constraint as a backstop. Hitting it means
some code path skipped `reserveStock`.

## Read when

- an oversell is reported
- writing any code that changes inventory.available
