---
title: An unexpected column rejects the whole file until contract.extra_columns is changed
uuid: dfae5eca-2576-4ec5-84f2-22faee0eebf1
summary: The default extra_columns = reject fails a file with any column its contract does not list,
  so when the prices vendor added pack_size every file was held; ignore drops the column and
  capture keeps it in an _extra jsonb column.
created: '2026-11-11T13:25:57Z'
updated: '2026-11-11T13:25:57Z'
---
On 2026-11-10 the prices vendor added a `pack_size` column at the end of its file.
The validate stage failed before reading a row:

```
validate vendor_prices: unexpected column 'pack_size' (extra_columns = reject)
```

This is file-level, not row-level, so it does not go through quarantine or the reject
threshold.

Contract options:

```yaml
extra_columns: reject   # default: fail the file
# extra_columns: ignore  # drop unknown columns, log their names once per file
# extra_columns: capture # keep them as {"pack_size": "6"} in _extra jsonb
```

`capture` needs an `_extra jsonb` column on the staging and mart tables. The load
fails with `column "_extra" does not exist` if it is missing.

Columns that are missing from the file but listed in the contract still fail the file
unless they are `nullable: true` with `required: false`.

The immediate fix was `ignore` for `vendor_prices`. Adding `pack_size` to the contract
properly is part of the schema drift work.

## Read when

- validate fails with "unexpected column"
- a vendor announces a format change
