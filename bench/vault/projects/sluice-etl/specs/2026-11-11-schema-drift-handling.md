---
title: Schema drift handling
summary: Make capture the default for unknown columns, keeping them in an _extra jsonb column,
  while still failing a file for changes that could load wrong values, and add a command to
  compare a file with its contract.
created: '2026-11-11T14:00:00Z'
updated: '2026-11-11T16:20:00Z'
status: draft
---
# Schema drift handling

Decide what happens when a source's layout changes without notice: a new column, a
dropped column, or a wider type. Today any new column fails the whole file
(`extra_columns = reject`), which held two nights of vendor prices on 2026-11-10 and
2026-11-11 when the vendor added `pack_size`. This draft keeps new data instead of
refusing it, keeps refusing changes that would load wrong values, and gives a command
to see the difference between a file and its contract.

## Goals

- A new column never stops a load by itself.
- The new column's values are kept from the first day, so nothing needs a backfill
  once the column is added to the contract.
- A change that could put values in the wrong place (a renamed or dropped required
  column, a narrower type) still stops the load.
- Someone is told about every drift, once, with enough detail to act.
- Type widening that is provably safe is applied without a person.

## Non-goals

- Inferring contracts from files. Contracts stay written by people.
- Supporting files without a header row.
- Automatic renames. A column that disappears while a similar one appears is two
  changes, and a person decides whether it is a rename.

## Current behavior

- `extra_columns: reject` (default): unknown column fails the file at the header.
- `extra_columns: ignore`: unknown columns dropped, logged once per file.
- Missing required column: fails the file.
- Type change in values (an `int` column now holding decimals): every row fails
  validation, the reject threshold holds the batch.

File-level failures write nothing to quarantine, so `sluice quarantine list` shows
nothing for them. On 2026-11-11 that cost half an hour of looking.

## Proposal

### 1. Capture unknown columns

New option `extra_columns: capture`, and the default for new sources:

- unknown columns are kept as text in a `_extra jsonb` column on the staging and mart
  tables, for example `{"pack_size": "6"}`,
- keys are the header names exactly as sent; values are the raw text, never parsed,
- an empty value is stored as JSON `null`, not omitted, so a column that exists but is
  empty is distinguishable from one that is absent.

The mart table needs `_extra jsonb` before `capture` is set; the validate stage checks
for it at start and fails with:

```
validate vendor_prices: extra_columns = capture needs mart.fact_vendor_prices._extra
```

Upserts merge `_extra` with `t._extra || excluded._extra`, so a column a vendor stops
sending keeps its last value rather than disappearing from the row. Open question
below on whether that is right.

Existing sources move to `capture` one by one, with the column added by a migration
first. `vendor_prices` would be first: `pack_size` arrives every day.

### 2. Drift records and alerts

New table:

```sql
CREATE TABLE sluice_meta.schema_drift (
  source       text NOT NULL,
  column_name  text NOT NULL,
  change       text NOT NULL,  -- added, removed, type_changed
  first_seen   timestamptz NOT NULL,
  first_run_id text NOT NULL,
  last_seen    timestamptz NOT NULL,
  sample       text[],
  resolved_at  timestamptz,
  PRIMARY KEY (source, column_name, change)
);
```

Validate writes a row the first time a change is seen and updates `last_seen` and up to
5 `sample` values afterwards. An alert is sent when a row is created. `resolved_at` is
set by the validate stage when the contract covers the column.

### 3. Contract diff

```
sluice contract diff vendor_prices [--file <local file>] [--run <run_id>]
```

Compares the header (and a sample of values) of a file with the contract:

```
contract vendor_prices v4 vs prices_20261111.csv.gz
  + pack_size        not in contract   samples: 6, 12, 1, 24
  = vendor_sku       string            ok
  ~ unit_price       decimal(12,4)     3 values exceed scale 4 (12.34567)
```

With `--run`, it reads the file from the landing bucket. With neither, it uses the
newest file of the source.

### 4. Safe widening

The validate stage may widen a contract type in the staging step, and a migration
proposal is printed, when every value fits the wider type and the change cannot alter
an existing value's meaning:

| From | To | Automatic |
| --- | --- | --- |
| `int` | `bigint` | yes |
| `decimal(p,s)` | `decimal(p+n,s)` | yes |
| `decimal(p,s)` | `decimal(p,s+n)` | no: rounding of stored rows differs |
| `string max_length n` | `max_length m > n` | yes |
| `date` | `timestamp` | no |
| any | narrower | no |

"Automatic" here means the rows are staged and loaded; the mart column itself is only
changed by a migration, which `sluice contract diff` prints as SQL. If the mart column
cannot hold the value, the load fails as today.

### 5. Missing columns

Unchanged: a missing required column fails the file. A missing optional column
(`required: false`) is loaded as null, and a drift row with `change = 'removed'` is
written so someone notices that an optional column stopped arriving.

## Alternatives considered

- **Keep `reject` and alert faster.** Vendors change files a few times a year; each time
  costs at least one night of data and a manual change. `capture` costs a jsonb column.
- **`ignore` by default.** Loses the data of the days before someone adds the column to
  the contract. `pack_size` from 2026-11-10 onward would need a backfill from the
  landing bucket.
- **Add new columns to the mart table automatically.** Schema changes to tables that
  dashboards read should go through review. A jsonb column is invisible to existing
  queries.
- **Store `_extra` only in staging.** Then the values are gone after the staging table
  is dropped, and capture would be no better than ignore.

## Open questions

- Should a column a vendor stops sending keep its last value in `_extra` (current
  proposal, through `||`) or be removed on the next update? Keeping it can show a
  stale `pack_size` for a product whose pack changed after the vendor dropped the
  column. Removing it loses information for rows that are not re-sent.
- One alert per new drift row, or one per run while unresolved? Per row is quiet but
  easy to miss; per run is noisy. Leaning toward per row plus a line in the daily
  summary while any drift is unresolved.
- Should `capture` apply to API sources? The orders API adds fields often (12 new fields
  in 2026 so far), and today unknown JSON fields are dropped silently. Capturing them
  all would make `_extra` on `fact_orders` large; a per-source allowlist may be better.

## Testing plan

- Header table test: known, unknown, missing required, missing optional, duplicate
  names, under each `extra_columns` value.
- `capture`: a file with `pack_size` loads it into `_extra`; an empty value becomes
  JSON `null`; a second file without the column keeps the first value through `||`
  (or removes it, per the open question).
- Drift table: the first file creates one `added` row and one alert; later files update
  `last_seen` without alerts; adding the column to the contract sets `resolved_at`.
- `contract diff` output against fixture files, compared field by field.
- Widening: an `int` column with a value of 3,000,000,000 stages as `bigint`; a value
  with more decimal places than the scale still fails.
- Validate refuses `capture` when the mart table lacks `_extra`, with the message
  above.

## Rollout plan

1. Migration adding `_extra jsonb` to `fact_vendor_prices` and its staging template.
2. `vendor_prices` to `capture`. It is on `ignore` since 2026-11-11 to unblock loads.
   Days loaded under `ignore` (from 2026-11-10) are backfilled from the landing bucket
   to recover `pack_size`, which the `>=` guard allows since the source version is
   unchanged.
3. `sluice_meta.schema_drift` and the alert.
4. `contract diff`.
5. Other SFTP sources move to `capture` one at a time. API sources wait for the third
   open question.

Estimated size: about 7 percent more storage for `fact_vendor_prices` with one small
`_extra` key per row, measured on a copy of November's rows.

## Notes for whoever picks this up

- Header matching today is exact. The inventory vendor once sent `Unit_Cost` instead of
  `unit_cost` for a single file in July, and the file failed as a missing required
  column plus an extra one. The proposal keeps matching exact but makes
  `sluice contract diff` point out a probable case-only rename
  (`? Unit_Cost looks like unit_cost`), so the person reading the alert sees it at once.
- Both vendor agreements ask for 14 days' notice of a format change. The prices vendor
  gave none for `pack_size`. Capture makes the notice period matter less, but a removed
  required column will still stop a load, so the notice clause is still worth raising
  with the vendor.
- `_extra` keys must be valid JSON object keys and are limited to 63 characters, the
  Postgres identifier length, so a captured column can later become a real column with
  the same name.
