---
title: Downloaded form schemas
created: '2026-01-26T09:30:00Z'
updated: '2026-01-30T15:00:00Z'
status: shipped
---
# Downloaded form schemas

Replace the bundled form with form schemas the survey server publishes, so the office can
add or change a form without an app release. The app downloads the schemas assigned to
the signed-in account, parses them with `formquarry`, and renders them with Compose. A
schema the app cannot fully understand is never half-rendered.

## Goals

- The office publishes a form on the server and crews see it on their next refresh, with
  no app release.
- A schema the installed app cannot render leaves the previous version usable and tells
  the surveyor an update is needed.
- Skip logic and validation run on the device, offline, fast enough that typing never
  waits on them.
- An unchanged form costs one small request per refresh, not a full download.
- A malformed or hostile schema cannot crash or hang the app.

## Non-goals

- Upgrading drafts started on an older form version. A draft keeps the version it was
  started on. Revisit if the server starts refusing old versions.
- A form designer in the app.
- Arbitrary scripting in forms. The expression language is deliberately small.
- Per-device form assignment. Assignment is per account, on the server.

## Design

### Endpoints

| Request | Returns |
| --- | --- |
| `GET /v2/forms` | the account's forms: `form_id`, `title`, `version`, `etag` |
| `GET /v2/forms/{formId}/schema` | the schema JSON for the current version, with `ETag` |
| `GET /v2/forms/{formId}/schema?version=<n>` | a specific version |

### Schema format

A schema is JSON with `"fq-schema": 3` at the top, then `form_id`, `version`, `title`, and
`pages`. Each page has `fields`. A field has:

| Property | Meaning |
| --- | --- |
| `key` | stable id, unique in the form, used for export columns and storage |
| `label` | display text, may change between versions |
| `widget` | how to render and what type the value has |
| `required` | boolean or an expression |
| `relevant` | expression; the field shows only when true |
| `constraint` | expression; the value is rejected when false, with `constraint_message` |
| `calculate` | expression; the value is computed, the field is read-only |
| `fallback` | widget to use when `widget` is unknown to this app |
| `choices` | for select widgets, list of `value` and `label` |

`formquarry` 0.9 understands these widgets: `text`, `long_text`, `integer`, `decimal`,
`select_one`, `select_multiple`, `date`, `time`, `photo`, `geopoint`, `note`, `repeat`,
`signature`. A `repeat` holds its own `fields` and repeats as rows.

### Unknown widgets

An unknown `widget` fails the whole schema:

```
FormquarryParseException: unknown widget "signature2" at /pages/2/fields/5
```

unless the field names a `fallback`. Allowed fallbacks are `text`, `number` (alias for
`decimal`), and `select_one`, the only widgets whose stored values every later widget can
read back. A fallback field shows a small "Shown in a simpler form" note.

On a failed parse, `FormRepository.refresh()` keeps the stored version, logs the form id,
version, and JSON path, and marks the form "Update needed" in the list, linking to the
store listing. Rendering a schema with fields skipped was rejected: a skipped field may be
required, and the server would refuse the submission long after the crew left the site.

### Expressions

Expressions use a small infix language:

- literals: numbers, single-quoted strings, `true`, `false`,
- field references: `${key}`; inside a repeat, `${../key}` reaches the parent,
- operators: `and`, `or`, `not`, `=`, `!=`, `<`, `<=`, `>`, `>=`, `+`, `-`, `*`, `/`,
- functions: `selected(${f}, 'value')`, `count-selected(${f})`, `count(${repeat})`,
  `today()`, `now()`, `string-length(${f})`, `round(x, digits)`, `if(c, a, b)`,
  `coalesce(a, b)`.

`now()` and `today()` read the device clock. They are for defaults and display only;
nothing orders data by them.

Parsing builds a tree. Before checking depth, a chain of one associative operator
(`a or b or c ...`) is folded into a single n-ary node. Depth above
`forms.max_expression_depth` (default 32, maximum 128) fails the schema:

```
FormquarryParseException: expression depth 401 exceeds 32 at /pages/0/fields/3/relevant
```

The limit exists because evaluation is recursive on the main thread, and a 400-deep tree
from a spreadsheet export overflowed a 1 MB stack.

### Evaluation

On each field change, `formquarry` re-evaluates only the expressions that reference the
changed key, using a dependency graph built at parse time. A cycle in `calculate`
references fails the parse (`calculate cycle: area -> width -> area`).

Budget: re-evaluation after one change must finish within 4 ms on the cheapest phone for
the largest current form (the 300-field ecology form). Measured at 1.1 ms. Evaluation
stays on the main thread because relevance decides what is on screen, so the UI would
wait for it anyway.

Evaluation errors (division by zero, comparing a string with a number) make the expression
false and log once per field per session. A broken `relevant` therefore hides its field
rather than crashing the form.

### Refresh

The app refreshes the form list and changed schemas:

- on the next sync after `forms.schema_refresh_hours` (default 12) since the last success,
- on pull-to-refresh in the form list, ignoring the interval,
- at sign-in.

Schema requests send `If-None-Match` with the stored `etag`; an unchanged form costs a 304.
This cut a refresh of 11 forms from 640 KB to under 4 KB.

Never while a form is open. A new version stored mid-capture is used for the next new
draft; the open draft keeps its version.

A stored schema has no expiry, and capture never waits on a refresh. When the last
successful refresh is over 24 hours old, the list shows "Checked 3 days ago" under the
title.

### Storage

`forms` keeps, per form, the current version and every older version a draft or a
submitted-but-unsynced record still references. Others are deleted after each refresh.

A form removed from the account's assignment disappears from the list, but its stored
versions stay while drafts reference them, so those drafts can still be finished and
submitted.

### Stored value types

Each widget stores one JSON type in the answer map, which is what the server validates and
what any later upgrade logic will have to convert between:

| Widget | Stored as |
| --- | --- |
| `text`, `long_text` | string, trimmed, at most 10,000 characters |
| `integer` | number with no fraction |
| `decimal` | number, rounded to the field's `decimals` (default 6) |
| `select_one` | string, one choice `value` |
| `select_multiple` | array of choice values, in choice order |
| `date` | `"YYYY-MM-DD"` string, no time zone |
| `time` | `"HH:MM"` string, local wall time |
| `geopoint` | object `lat`, `lon`, `accuracy_m`, `fix_time` |
| `photo` | array of media ids |
| `repeat` | array of row objects |
| `signature` | media id of a PNG |
| `note`, `calculate` | not stored; `calculate` values are recomputed on open |

`date` and `time` carry no zone on purpose. A plot visited at 07:30 local time was visited
at 07:30 for the office too, wherever the reviewer sits.

Empty means absent: clearing a field removes its key from the map rather than storing
`null` or `""`, so `required` has one thing to check.

### Limits

| Limit | Value | On breach |
| --- | --- | --- |
| schema size | 2 MB | refused before parsing |
| fields per form, repeats included | 1,000 | parse error |
| choices per select | 5,000 | parse error |
| repeat nesting | 3 levels | parse error |
| expression depth | `forms.max_expression_depth` | parse error |

The choice limit is generous because species lists run to 3,200 entries. Select widgets
with more than 50 choices render as a searchable list instead of radio buttons.

## Testing

- `SchemaCorpusTest` (JVM) parses every schema in `feature/forms/src/test/resources/corpus/`:
  37 schemas exported from the staging server on 2026-01-27, plus 12 hand-written ones that
  each break one rule. One parametrized table; each row names the expected result or error
  path.
- `ExpressionEvaluatorTest`: one table of expressions, inputs, and expected values,
  including folding of long `or` chains and every function.
- `EvaluationBudgetTest` runs on the CI emulator: loads the ecology form, applies 500
  random edits, and fails if the 99th percentile re-evaluation exceeds 4 ms.
- `FormRepositoryTest` against `FakeSurveyServer`: 304 handling, keeping the old version
  on a parse failure, and no refresh while a form is open.

## Rollout

Ship with 1.0 to the pilot crew. The server publishes the bundled inspection form as
`infra-inspection` version 4, identical to the bundled one, so the switch is invisible.
The bundled copy is removed in the same release; a fresh install with no network shows
"Sign in to download your forms".
