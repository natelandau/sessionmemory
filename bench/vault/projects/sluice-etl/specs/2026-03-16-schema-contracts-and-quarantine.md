---
title: Schema contracts and quarantine
summary: Check every row against a per-source YAML contract before loading, keep rejected
  rows in quarantine with their reason, and hold a batch whose reject rate passes the threshold.
created: '2026-03-16T09:30:00Z'
updated: '2026-03-20T11:00:00Z'
status: shipped
---
# Schema contracts and quarantine

Describe each source's columns and types in a contract file, check every row against
it before anything reaches the warehouse, keep rejected rows with their reason, and
refuse to load a batch whose reject rate shows the file itself is wrong.

## Goals

- A row that does not match the expected types never reaches a `mart` table.
- A rejected row can be found, explained, and loaded later without asking the vendor
  for the file again.
- A changed file layout (a new, missing, or reordered column) stops the load instead of
  loading values into the wrong columns.
- Contracts are readable by analysts, not only by developers.
- Prices and costs are exact decimals end to end.

## Non-goals

- Cross-row rules (uniqueness, totals, row counts). Those are data-quality checks after
  the load.
- Rules that need other tables, such as "SKU exists in `dim_products`".
- Fixing bad values automatically. A value is valid or it is rejected.

## Design

### Contract files

One YAML file per source in `contracts/`, read with `tallyschema`, our contract
library. `contracts/vendor_prices.yaml`:

```yaml
contract: vendor_prices
version: 4
header: required
extra_columns: reject
fields:
  vendor_sku:
    type: string
    max_length: 32
    nullable: false
  price_date:
    type: date
    formats: ["%Y-%m-%d"]
  unit_price:
    type: decimal(12,4)
    min: 0
  currency:
    type: enum
    values: [EUR, USD, GBP]
  promo_code:
    type: string
    nullable: true
```

Types: `string`, `int`, `bigint`, `decimal(p,s)`, `date`, `timestamp`, `bool`, `enum`.
Options per field: `nullable`, `required`, `min`, `max`, `max_length`, `formats`,
`values`, `decimal_separator`, `thousands_separator`, `true_values`, `false_values`.

`header: required` means the first line names the columns and is matched by name,
not position. A reordered file is fine; a renamed column is a missing one.

### Decimals

Decimal columns are parsed to `Decimal` and written to the staging `COPY` as text,
never through `float`. The `decimal_separator` and `thousands_separator` options handle
locale formats: the inventory vendor writes `1.234,50`.

### File-level checks

Before any row:

- every contract field with `required: true` (the default) has a column,
- any column not in the contract follows `extra_columns`: `reject` (default) fails
  the file, `ignore` drops the column,
- the header has no duplicate names.

A file-level failure fails the validate stage at once and writes nothing to
quarantine:

```
validate vendor_prices: unexpected column 'pack_size' (extra_columns = reject)
validate vendor_prices: missing required column 'currency'
```

### Row checks and quarantine

Each row is checked against every field. A row with any failing field goes to
quarantine with all of its failures, not only the first:

```sql
CREATE TABLE sluice_meta.quarantine (
  run_id         text NOT NULL,
  source         text NOT NULL,
  file_name      text NOT NULL,
  line_no        bigint NOT NULL,
  raw_line       text NOT NULL,
  reason         jsonb NOT NULL,
  quarantined_at timestamptz NOT NULL DEFAULT now()
);
```

`reason` example:

```json
[{"field": "unit_cost", "rule": "type", "message": "'1.234,50' is not a decimal(12,4)"},
 {"field": "sku", "rule": "nullable", "message": "required"}]
```

The raw line is stored exactly as read (after decoding), so a replay can parse it again
with a newer contract.

### Reject threshold

After the last row, the stage compares rejected rows with all rows:

```
validate: 3.4% of rows rejected in vendor_prices (limit 2.0%), batch held
```

`validate.reject_threshold` defaults to `0.02` and can be set per source. Over the
limit, the stage fails and nothing of the batch is loaded, including the valid rows.
Under the limit, valid rows go on to dedupe and load, and the stage succeeds with a
warning that names the count.

Why hold valid rows: a large share of rejects means the file changed shape or the
contract is wrong, and the rows that happen to pass may be parsed into the wrong
meaning. A few rejects are typos.

### Replay

```
sluice quarantine list --source <s> [--run <id>] [--reason <field>]
sluice quarantine replay --run <id> [--source <s>]
```

Replay validates the run's quarantined rows against the current contract, runs dedupe
and load for the rows that pass, and deletes them from quarantine. It does not move
watermarks and does not run the row count check. Rows that still fail stay with their
original `quarantined_at`.

Quarantine rows are deleted after `validate.quarantine_days` (default `30`).

### Contract versions

`version` is an integer in the file. The validate stage records the version it used in
`stage_runs.outputs`, and quarantine rows of a run can be read with the contract
version that rejected them. Version is bumped by hand with every change. A contract file
whose content changed without a version change is caught in CI by comparing with the
previous commit's file.

### Local check

`sluice validate --contract contracts/vendor_prices.yaml --file prices.csv.gz` checks a
local file and prints the summary and the first 20 rejects. It writes nothing to the
warehouse. Used when a vendor sends a sample of a new format.

## Testing

- `tallyschema` type tests live in the library. Here: one table per contract option with
  a passing and failing value, including `1.234,50` with and without separators set,
  `0x96` text decoded from cp1252, a 33-character SKU against `max_length: 32`, and an
  enum value in the wrong case (`eur`), which is rejected (enums are case-sensitive).
- File-level tests: reordered columns pass, an extra column fails or is dropped per
  `extra_columns`, a missing required column fails, duplicate header names fail.
- Threshold: 2 rejects of 100 rows pass at `0.02` (the limit is inclusive), 3 fail.
- A file of 10 rows with every row bad writes 10 quarantine rows with all reasons and
  fails the stage.
- Replay: reject rows under contract version 3, change the contract to version 4, replay,
  assert loaded rows and remaining rows.
- CI check: changing a contract without bumping `version` fails with
  `contracts/vendor_prices.yaml changed but version is still 4`.

## Rollout

- 2026-03-17: contracts for `vendor_prices`, `orders`, and `returns`, threshold `0.02`.
  `vendor_prices` ran at 0.1 percent rejects in its first week.
- 2026-03-18: `vendor_inventory` connected. First file held at 3.1 percent rejects;
  threshold for this source set to `0.05`. Then 4,812 rows quarantined for decimal
  commas, fixed with the separator options and replayed on 2026-03-19. The source also
  needed `encoding = "cp1252"`.
- 2026-03-20: CI version check added after a contract change shipped without a version
  bump and two runs recorded the wrong version.

## Operational notes

- Quarantine size: about 4,000 rows per night across sources, nearly all from
  `vendor_inventory` discontinued SKUs. With 30 days kept, the table holds about 120,000
  rows. An index on `(run_id, source)` covers both CLI commands.
- The alert on a held batch includes the top three reasons from quarantine, so most
  cases can be judged from the alert alone: a column of type errors means a format
  change, scattered nullable errors mean bad data at the vendor.
- Analysts read contracts as documentation. The `description` option on each field is
  shown by `sluice contract show vendor_prices` and copied into column comments in the
  warehouse by the load stage, so `\d+ mart.fact_vendor_prices` shows it too.
- Enum values are matched exactly. The orders API sent `eur` once, on 2026-03-19, for
  12 orders from one marketplace; they were quarantined and the partner fixed it within
  a day. Adding lowercase values to the enum was considered and rejected, since the
  mart column is used in joins with exact matches.
- Null tokens: a field's value counts as null when it matches `null_values`, by default
  `["", "NULL", "\\N"]`. The inventory vendor writes `n/a` for an unknown `unit_cost`,
  which was a type error until its contract set `null_values: ["", "n/a"]` on that field
  with `nullable: true`. `null_values` set on a field replaces the default list rather
  than adding to it, so `NULL` is a type error in that column now, which is intended:
  the vendor never writes it.
- Speed: `tallyschema` compiles a contract into one validator per field at stage start
  and checks about 250,000 rows per second per core on the stage pod. Validation is
  about a fifth of ingest time for the prices file; the rest is download and `COPY`.
- Boolean fields accept `true_values` and `false_values`, by default
  `["true", "1", "yes"]` and `["false", "0", "no"]`, compared without case. No source
  sends booleans yet; the returns API's `restocked` flag arrives as JSON `true`/`false`
  and skips text parsing.
