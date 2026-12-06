---
title: Swap loads reapply load.grants because a newly built table has no grants
uuid: babf4d1a-bc14-48a6-9372-6f653d02c0da
summary: The table built by a swap starts with no privileges, so the reporting role lost SELECT on
  dim_regions after the first swap; the load now runs every GRANT in load.grants before the
  rename commits.
created: '2026-05-20T19:45:03Z'
updated: '2026-05-20T19:45:03Z'
---
`CREATE TABLE mart.dim_regions__new` gives the new table only the load role's
ownership. After the rename, the dashboard tool's role saw:

```
ERROR: permission denied for table dim_regions
```

Grants are now part of the table's load config:

```toml
[tables.dim_regions.load]
strategy = "swap"
grants = [
  "SELECT TO reporting_ro",
  "SELECT TO analyst",
]
```

The load runs each as `GRANT <entry> ON mart.dim_regions__new` inside the swap
transaction, before the rename. If a grant fails, the whole swap rolls back and the
old table stays in place.

`ALTER DEFAULT PRIVILEGES` for the load role would cover new tables too, but it would
also grant the reporting role every staging table. The explicit list is narrower.

`replace` and the upsert strategies keep the existing table, so they need no grants.

## Read when

- permission denied on a table after a load
- adding a swap-loaded table
