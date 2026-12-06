---
title: Adding a job state needs ALTER TYPE in a ledgerwick migration marked no-transaction
uuid: fa562ceb-182b-42d5-b266-81cbffdf115f
summary: relay_job_state is a Postgres enum, and ALTER TYPE ... ADD VALUE cannot be used in
  the same transaction that adds it, so the migration file starts with the
  "-- ledgerwick:no-transaction" directive.
created: '2026-01-15T13:20:02Z'
updated: '2026-01-15T13:20:02Z'
---
Job state is the enum `relay_job_state` with values `scheduled`, `available`,
`running`, `succeeded`, `failed`, `dead`, and `cancelled`. Migrations run through the
`ledgerwick` runner, which wraps each file in a transaction by default.

Adding a value inside that transaction and then using it in the same migration fails:

```
ERROR: unsafe use of new value "cancelled" of enum type relay_job_state
```

Put the `ALTER TYPE relay_job_state ADD VALUE 'cancelled';` statement alone in its own
migration whose first line is:

```sql
-- ledgerwick:no-transaction
```

and use the new value (indexes, defaults, backfills) in the next migration. A
no-transaction migration that fails half way is not rolled back, so keep it to the one
statement.

Removing an enum value is not possible in place; it needs a new type and a column
rewrite, which is why no value has ever been removed.

## Read when

- adding or renaming a job state
- a migration fails with "unsafe use of new value"
