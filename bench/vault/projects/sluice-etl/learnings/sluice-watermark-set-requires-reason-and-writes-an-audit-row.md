---
title: sluice watermark set requires --reason and writes an audit row
uuid: 9dedaf28-8f77-492b-85c7-88c87b6566e5
summary: Moving a watermark by hand changes what the next run pulls, so the command refuses to run
  without a reason and records old value, new value, and reason in sluice_meta.watermark_audit.
created: '2026-03-05T16:20:31Z'
updated: '2026-03-05T16:20:31Z'
---
```
$ sluice watermark show orders
orders  live  2026-03-05T01:58:12Z  run 20260305-0200

$ sluice watermark set orders 2026-02-20T00:00:00Z --reason "re-pull after partner fix"
watermark: orders live 2026-03-05T01:58:12Z -> 2026-02-20T00:00:00Z
```

Without `--reason` it exits 2: `watermark set: --reason is required`.

Each change adds a row to `sluice_meta.watermark_audit (source, namespace, old_value,
new_value, reason, set_by, set_at)`. `set_by` is the `USER` of the shell, or
`SLUICE_ACTOR` when that is set (the debug pod sets it to the operator's name).

Moving a watermark forward skips data. The command asks for confirmation when the new
value is later than the current one, and `--yes` skips the prompt.

Moving it back more than 31 days prints a warning with the estimated request count,
since the nightly run would then spend hours on the API. Use `sluice backfill` for
long ranges instead.

## Read when

- re-pulling a range of orders
- someone asks why a watermark moved
