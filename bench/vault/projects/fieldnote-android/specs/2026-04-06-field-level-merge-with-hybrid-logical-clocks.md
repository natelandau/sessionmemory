---
title: Field-level merge with hybrid logical clocks
summary: Store each record as field values stamped with a hybrid logical clock and merge conflicts
  field by field, so edits to different fields both survive and a wrong device clock cannot
  win every comparison.
created: '2026-04-06T09:00:00Z'
updated: '2026-04-20T13:00:00Z'
status: shipped
---
# Field-level merge with hybrid logical clocks

Settle sync conflicts per field instead of per record, and order edits with a hybrid
logical clock (HLC) instead of the device's wall clock. Two people editing different
fields of a shared site record both keep their work, and a phone with a wrong clock can
no longer win or lose every comparison. Replaces the Conflicts section of the
record-level sync spec; push batching and the pull cursor carry over.

## Background

Under record-level last write wins, a phone whose clock reset to 2025-01-01 after a flat
battery lost every comparison for three days in March, and 23 site records lost edits.
Separately, crews sharing a site routinely edit different parts of one record on the same
day (one person does water readings, the other vegetation), and whole-record conflicts
threw away one person's half. The 1.1.3 stopgap blocks sync when the clock is before the
build date or the last server time; it does not protect edits from clocks that are only
somewhat wrong, and does nothing for the shared-record case.

## Goals

- Edits to different fields of one record never conflict.
- Edits to the same field are ordered by causality where it is known: an edit made after a
  device has seen another edit always wins over it.
- One device's bad clock cannot move other devices' clocks by more than a fixed bound.
- Repeat-group rows added on two devices are both kept.
- The losing value of a same-field conflict is kept on the device where it lost, and the
  surveyor can restore it.
- Existing data and app versions 1.1.x keep working during the rollout.

## Non-goals

- Merging inside a value (character-level text merge, list merge inside a
  `select_multiple`). A field is the unit.
- A general CRDT library. The data model is a flat map of paths to values, which needs
  only last-writer-wins registers and tombstones.
- Correcting device clocks. The app warns; Android owns the clock.

## Design

### Storage

Database version 3 adds `record_fields`:

| Column | Meaning |
| --- | --- |
| `record_id` | the record's UUIDv7 |
| `field_path` | `key`, or `group[rowId]/key` inside a repeat, nested as needed |
| `value_json` | the field's value, JSON |
| `hlc` | 64-bit HLC timestamp of the last write |
| `dirty` | 1 until the server accepts this field |

Primary key `(record_id, field_path)`. `records.values_json` remains as a read cache,
rebuilt from `record_fields` after each write, so the form screens did not change.

Record-level attributes that can change after creation (`status`, `site_id`) are stored as
reserved fields `_status` and `_site_id` and merge like any other field.

### Clock

`knotclock` 1.2 provides the HLC. A timestamp is 64 bits:

| Bits | Content |
| --- | --- |
| 48 | physical milliseconds since the Unix epoch |
| 12 | logical counter |
| 4 | per-install tiebreak, random at first start |

`now()` returns max(wall clock, last timestamp) with the counter bumped when the physical
part did not advance. `observe(remote)` advances the local clock past a remote timestamp.
Every incoming field timestamp is observed before it is merged, so any later local edit
is ordered after everything the device has seen. That is the property that would have
saved the March records: the reset phone pulled the other phone's edits on its first sync
and every edit it made afterwards was ordered after them, whatever its wall clock said.

The tiebreak bits make two devices' timestamps unequal even with identical clocks. 16
values can collide between two installs; then the comparison falls through to
`record_id` order, which is arbitrary but identical on every device.

The clock state (last timestamp) is persisted in `sync_state.hlc_last` on every write
batch, so a restart cannot issue a timestamp lower than one already used.

### Skew bound

`observe()` refuses a remote timestamp whose physical part is more than
`sync.max_clock_skew_s` (default 300) ahead of the local wall clock:

```
KnotclockSkewException: remote timestamp 2026-04-09T17:12:04.311Z is ahead of local clock by 412s (limit 300s)
```

The pull stops before writing anything. The server applies the same bound against its own
clock on push and answers `409 {"error": "clock_skew", "offset_s": 412}`. Either way the
app shows a blocking banner naming the offset in minutes and asking the surveyor to turn
on automatic date and time. Capture continues; edits wait for the next good sync.

300 seconds is wide enough for phones that have not had network time for a few days
(drift on the test set was under 2 s per day) and narrow enough that a phone set an hour
ahead is caught at once. Setting the key to 0 disables the check; it exists for the fake
server's clock tests only.

The 1.1.3 floors stay: sync is refused when the wall clock is before the build time or
before `sync_state.last_server_time`. The skew bound catches clocks ahead, the floors catch
clocks behind.

### Merge rule

On pull, for each incoming `(record_id, field_path, value, hlc)`:

- local row missing, or local `hlc` lower: write the incoming value and `hlc`, `dirty = 0`,
- local `hlc` higher: keep local; it is pushed on the next sync,
- equal: identical write already applied; nothing to do.

The server runs the same comparison on push and answers per field: `accepted` or `stale`.
A `stale` field is not an error; the newer value arrives on the next pull.

When an incoming value replaces a local value that was `dirty` (an unsynced local edit
lost), the local value is kept in `record_field_conflicts` (`record_id`, `field_path`,
`lost_value_json`, `lost_hlc`, `winner_hlc`, `seen_at`) and the record shows "Another edit
replaced your notes" with a Restore button. Restoring writes the lost value with a new
`now()`, so it wins from then on. Conflict rows are deleted after 30 days.

### Repeat groups

Rows are addressed by a row id (a UUIDv7 created with the row), never by index:
`trees[<rowId>]/species`. Adding rows on two devices therefore never conflicts. Index paths
lost the third tree on one device in the first two-device test.

Deleting a row writes `trees[<rowId>]/_deleted = true` with a fresh timestamp. Fields of a
deleted row are hidden, not removed, so a later edit on another device with a newer
timestamp than the delete brings the row back with a "Restored by a newer edit" note. Rows
whose delete is older than 90 days and fully synced are removed from storage.

Row order on screen is row id order, which is creation time order per device. Schemas may
set `"order_by"` on a repeat to sort by a field instead.

### Protocol

Push body, one entry per record with dirty fields:

```json
{"records": [{"id": "0196...", "form_id": "infra-inspection", "form_version": 5,
  "fields": [{"path": "pole_height_m", "value": 9.5, "hlc": 1857322190331183105}]}]}
```

Pull responses carry the same shape. `sync.batch_size` now counts records, as before,
with the 4 MB body split unchanged.

### Migration

Migration 2 to 3 explodes each `values_json` into `record_fields` rows. The `hlc` of each
migrated field is `knotclock.fromPhysical(records.updated_at)` with a zero counter, so
pre-migration order is preserved as well as it was known. Repeat rows get row ids in their
current index order. Migrated fields are `dirty = 0` when the record was `synced`,
otherwise 1.

Timed on the pilot phone with 6,200 records: 31 seconds, run behind the splash screen with
a progress bar. Records with `clock_suspect = 1` from the 1.1.3 stopgap keep that flag; the
server's review queue still lists them.

## Testing

- Two-device scenarios with two `SyncEngine` instances against `FakeSurveyServer`, one
  parametrized table of 14 rows: different fields, same field, add rows on both, delete
  versus edit, edit after observing, the March case (one clock a year behind), a clock 10
  minutes ahead (skew refused), a clock 4 minutes ahead (accepted), interleaved partial
  pushes, and a mid-pull crash.
- `ConvergenceTest`: three engines and the fake server apply random edit, sync, and clock
  jump sequences for 500 fixed seeds and must end with identical `record_fields` on every
  device. A failing seed is printed and kept as a regression row.
- `KnotclockPersistenceTest`: restart between writes never reissues a timestamp.
- `MigrationChainTest` covers 1 to 3 with repeat groups and `clock_suspect` rows.

## Rollout

The server accepts both push formats during the transition. A record-level push from a
1.1.x device is converted on the server into field writes whose `hlc` derives from the
pushed `updated_at`, the same rule as the migration, and pulls to 1.1.x devices are
flattened back into whole records.

Release 1.2.0 ships to all crews on 2026-04-21. The deployment profile then sets
`app.min_version = "1.2.0"` from 2026-05-15; older versions show "This version of
Fieldnote is no longer supported. Update to continue syncing." and keep capturing offline.
The server removes the record-level push path after no 1.1.x device has synced for 14 days.

The wetland crew stops keeping paper backup sheets once 1.2.0 has run for two weeks with
no conflict reports.
