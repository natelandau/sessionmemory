---
title: Schema version upgrades for drafts
created: '2026-09-07T09:00:00Z'
updated: '2026-09-11T16:00:00Z'
status: shipped
---
# Schema version upgrades for drafts

Move a draft to the newest version of its form when the server publishes one, keeping
every value that still fits and showing the surveyor every value that does not. Submitted
records are never upgraded. Replaces the downloaded form schemas spec's rule that a draft
keeps the version it was started on.

## Background

The survey server accepts pushes only for the two newest versions of a form. When version 7
of `infra-inspection` was published, 64 drafts on versions 5 and 6 were refused at Submit
with `422 {"error": "form_version_unsupported", "version": 5, "accepted": [6, 7]}`. Some
were inspections done in parts over two weeks. The server team will not validate against
arbitrarily old schemas, and reports group answers by version, so the device must upgrade.

## Goals

- A draft on an older version can always be finished and submitted.
- No value is dropped silently: each value is kept, converted, or shown to the surveyor as
  needing attention.
- Submitted records keep the version they were filled on, for reports and review.
- Renamed fields carry their values across versions, including repeat rows.
- An upgrade is atomic and happens exactly once per version step, even with the same draft
  open in two places or shared between phones.

## Non-goals

- Upgrading submitted or synced records.
- Downgrades. A version never goes backwards.
- Arbitrary migration scripts in schemas. Conversion rules are fixed in the app.
- Field-level value mapping tables (for example old choice to new rating). Considered for
  `pole_condition` and rejected: the office's own mapping differs by region.

## Design

### Matching

Fields are matched by `key`, which the server's publishing rules keep stable across
versions. Labels, positions, and pages change freely and are never used for matching.

A field may declare `"renamed_from": ["oldKey", ...]`. The upgrader treats the old key as
the same field. Inside repeats, every row path is rewritten from `trees[<rowId>]/...` to
`stems[<rowId>]/...`, keeping row ids and `hlc`. The list allows a field renamed twice
across versions a draft skips. The server validates at publish: an old key missing from the
previous version, or claimed by two fields, fails with
`renamed_from "trees" is claimed by both "stems" and "shrubs"`.

### Conversion

| From | To | Result |
| --- | --- | --- |
| same type | same type | kept |
| `integer` | `decimal` | converted |
| `select_one` | `select_multiple` | wrapped in a one-item list |
| any | `text` | display text of the old value |
| `decimal` | `integer` | orphaned |
| other type changes | | orphaned |
| `select_one` or `select_multiple` value no longer a choice | | orphaned (only the missing values, for multiple) |
| key removed and not in any `renamed_from` | | orphaned |

`decimal` to `integer` is orphaned rather than rounded because rounding silently changes a
measurement.

New fields with a schema `default` get it, stamped with the draft's current `hlc` so the
default never beats a later edit on another phone. New required fields leave the draft
incomplete and Submit lists them as it does any missing required field.

### Orphaned values

Database version 6 adds `orphaned_values`:

| Column | Meaning |
| --- | --- |
| `record_id` | the draft |
| `field_key` | old key |
| `old_label` | label in the old version |
| `old_type` | widget in the old version |
| `value_json` | the value |
| `from_version` | version it was orphaned from |

The draft shows "3 values from the previous form version" at the top. The panel lists each
with its old label and links to the new field when the key still exists. Orphans sync with
the record under `_orphaned` and stay after Submit, so reviewers can compare a retyped value
with the old one.

### When

- On open, before the first page renders.
- At Submit, for a draft never opened since the update.
- Before any push of a shared draft.

Not in the background on schema download: upgrading 64 drafts at once took 9 seconds of
database time and left a mixed state when the app was killed halfway. On open the cost is
one draft, about 80 ms for the 300-field ecology form.

The draft list shows "Will update to version 7" on drafts behind the current version.

### Steps

A draft two versions behind upgrades one version at a time, using each intermediate
schema, so renames and type changes compose correctly. The device keeps
`forms.keep_versions` (default 5) versions per form, plus any version a draft references.
If an intermediate schema is missing, the app fetches it with
`GET /v2/forms/{formId}/schema?version=<n>`; offline, the draft opens read-only with
"Connect to download form version 6 before continuing this draft."

### Exactly once

Each step begins with

```sql
UPDATE records SET form_version = :to, upgraded_to_version = :to
WHERE id = :id AND form_version = :from
```

inside the step's transaction, and continues only if exactly one row changed. A second
upgrader on the same draft (the draft list and a reminder notification opening it within
the same second did this in testing) finds zero rows, rolls back, and reloads.

### Shared drafts

`records.form_version` merges like a field, except the higher version always wins. A
phone pulling a draft at a newer version runs its own unsynced values through the same
upgrade steps before merging them by field. If it lacks the newer schema and is offline,
the draft opens read-only with "This draft was updated to form version 7 on another phone.
Connect to download the new form." and local edits wait as dirty fields.

### Submitted records

Never upgraded. Reopening one for a correction renders its own version, fetched if the
device pruned it. The server keeps every published version's schema for 365 days after a
newer one is published; older versions return `410 schema_retired` and the record opens
read-only with "This form version is no longer available. Ask the office to update this
record."

### Server responsibilities

The server's half, agreed with the server team:

- keep the two-version acceptance window for pushes, and say which versions are accepted
  in the `422 form_version_unsupported` body,
- validate `renamed_from` and refuse to publish a version that changes a field's `key`
  without it,
- keep each published schema for 365 days after it is superseded, and answer
  `410 schema_retired` after that,
- accept `_orphaned` in a pushed record and show it to reviewers next to the record's
  answers, without validating it against the schema,
- warn the form author at publish time when a change will orphan values, listing the
  affected keys and how many open drafts the server knows of (shared drafts only; private
  drafts are invisible to it).

The publish warning reads, for example:
`Publishing version 7 will orphan pole_condition (select_one to integer) in 12 shared drafts.`

### Messages

| Situation | Shown |
| --- | --- |
| draft behind the current version, in the list | "Will update to version 7" |
| orphans after an upgrade | "3 values from the previous form version", expandable |
| intermediate schema missing, offline | "Connect to download form version 6 before continuing this draft." |
| shared draft newer than local schema, offline | "This draft was updated to form version 7 on another phone. Connect to download the new form." |
| submitted record on a retired version | "This form version is no longer available. Ask the office to update this record." |

The orphan panel stays visible until every orphan is dismissed. Dismissing an orphan hides
it on this phone only; it still syncs, since the office may need it.

### Diagnostics

Each upgrade step logs one line with the draft id, the versions, and counts:

```
forms: upgraded 0196e4a1-... infra-inspection 5->6 kept=41 converted=2 orphaned=0
forms: upgraded 0196e4a1-... infra-inspection 6->7 kept=42 converted=0 orphaned=1
```

The exported diagnostics include `orphaned_values`, so support can see what moved without
asking the crew to read it out.

## Testing

- `DraftUpgraderTest`: one parametrized table over `SchemaPairs`, 18 old and new schema
  pairs, one per rule above, plus the real `infra-inspection` versions 5, 6, and 7 as a
  three-step case. Each row checks values, orphan rows, and the resulting version.
- `DraftUpgradeRaceTest`: two upgraders on one draft from two threads, 200 iterations, no
  double orphans.
- Shared-draft scenarios in the two-device sync table: upgrade on one phone, edit on the
  other, with and without the newer schema present.
- `MigrationChainTest` covers version 5 to 6.

## Rollout

Ships in 1.8.0. The 64 refused drafts upgrade when opened and submit normally. The office
is told to expect orphan panels on `pole_condition` only. The server's two-version window
stays; the app now always meets it.
