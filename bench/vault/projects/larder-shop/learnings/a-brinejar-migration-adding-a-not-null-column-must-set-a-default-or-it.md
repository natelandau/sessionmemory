---
title: A brinejar migration adding a NOT NULL column must set a default or it fails with BRJ012
uuid: 6d98044d-1ae1-4f2a-95f6-73811aca16a5
summary: brinejar's preflight refuses ALTER TABLE ... ADD COLUMN ... NOT NULL without DEFAULT on a
  table with rows, failing the deploy with BRJ012; add the column nullable, backfill, then add the
  constraint in a second migration.
created: '2026-06-03T09:14:36Z'
updated: '2026-06-03T09:14:36Z'
---
Migrations live in `db/migrations/NNNN_name.sql` and run with `brinejar up` as the
first step of every deploy. Before applying anything, `brinejar` parses the pending
files and checks each statement against the live table sizes.

Adding `cold_chain boolean NOT NULL` to `variants` failed the deploy:

```
BRJ012 0042_variant_cold_chain.sql: column "cold_chain" on "variants" is NOT NULL
without a default and the table has 6,812 rows
```

On an empty table the statement would succeed; on a table with rows Postgres
rejects it, and the deploy would have stopped halfway through a multi-statement
file. The preflight catches it before anything runs.

Two ways through:

- When there is a correct default: `ADD COLUMN cold_chain boolean NOT NULL DEFAULT
  false`. Postgres stores the default without rewriting the table.
- When existing rows need real values: add the column nullable, backfill in the same
  or a later migration, then `ALTER COLUMN ... SET NOT NULL` in its own migration.

Every migration runs in its own transaction unless the file starts with
`-- brinejar: no-transaction`, which is needed for `CREATE INDEX CONCURRENTLY`.

## Read when

- a deploy fails at the migration step with a BRJ code
- adding a required column
