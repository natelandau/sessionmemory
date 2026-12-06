---
title: Swap loads are refused for tables with dependent views, because a view follows the renamed old table
uuid: f786a9a4-6ab7-4853-a4e1-64eb9cc2290e
summary: Postgres binds a view to the table's identity, not its name, so after a rename swap
  v_products_current kept reading dim_products__old; the load now checks pg_depend and refuses
  a swap when any view depends on the table.
created: '2026-05-20T17:05:51Z'
updated: '2026-05-20T17:05:51Z'
---
`load.strategy = "swap"` builds `mart.dim_products__new`, then in one transaction:

```sql
ALTER TABLE mart.dim_products RENAME TO dim_products__old;
ALTER TABLE mart.dim_products__new RENAME TO dim_products;
DROP TABLE mart.dim_products__old;  -- fails if a view depends on it
```

With a view on the table, the first swap did not fail at the `DROP`: an earlier
version used `DROP ... CASCADE`, which dropped `mart.v_products_current` and
`mart.v_price_history` without a word. Without `CASCADE` the drop fails. Either way the
view never moves to the new table, because a view refers to the table by its
internal identity.

The load now checks before building:

```
load: swap refused for dim_products, 2 dependent views (v_products_current,
v_price_history); use strategy = "replace"
```

`replace` deletes and inserts inside one transaction. Views keep working. It takes
about 3 times as long on `dim_products` (40 seconds against 13).

## Read when

- a view shows stale or missing data after a full refresh
- choosing a load strategy for a dimension
