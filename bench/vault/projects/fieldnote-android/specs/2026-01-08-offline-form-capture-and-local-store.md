---
title: Offline form capture and local store
summary: Autosave every answer to a local SQLite database on the phone, so a crew can fill
  and submit forms with no network and never lose work to a killed process.
created: '2026-01-08T09:00:00Z'
updated: '2026-01-14T16:00:00Z'
status: shipped
---
# Offline form capture and local store

Let a survey crew fill in forms with no network for days at a time, and never lose an
answer to a killed process, a dead battery, or a full phone. Every answer is written to a
local SQLite database on the device first; sending it to the survey server is a separate
concern, designed in its own spec.

## Goals

- A surveyor can start, fill, pause, and submit a form with no network at all.
- Nothing typed is lost to process death; at most the last 10 seconds are lost to a hard
  power-off during typing, and nothing at all after Submit returns.
- The database schema can change across releases without data loss, and CI catches a
  schema change that has no migration.
- Settings that crews or the office may need to tune come from one place, with safe
  defaults and bounds, so a bad value from the server cannot break capture.
- The app stays responsive on the cheapest phone in use (2 GB RAM, eMMC storage).

## Non-goals

- Sending records to the server, conflict handling, and multi-device editing. Covered by
  the sync spec.
- Photo processing beyond storing what the camera returns. A later spec covers resizing,
  location tags, and uploads.
- Encrypting the database at rest. The phones are managed devices with full-disk
  encryption; revisit if a contract requires more.
- Forms downloaded from the server. Until that spec lands, one form is bundled.

## Design

### Modules

| Module | Holds |
| --- | --- |
| `:core:db` | `fieldnote.db`, entities, DAOs, `FieldnoteMigrations` |
| `:core:config` | `FieldnoteConfig`, defaults, profile loading |
| `:feature:capture` | form screens, `CaptureViewModel`, `DraftEditor` |
| `:feature:forms` | form list, form models |
| `:app` | navigation, dependency wiring, `FieldnoteApplication` |

Feature modules never talk to each other; they share models through `:core:*`.

### Database

The database is one SQLite file, `fieldnote.db`, in the app's private files directory,
accessed through a thin DAO layer with migrations managed by `kilnmigrate`.

Version 1 tables:

| Table | Columns |
| --- | --- |
| `records` | `id` text primary key, `form_id`, `form_version`, `site_id`, `status`, `values_json`, `created_at`, `updated_at`, `dirty` |
| `media` | `id`, `record_id`, `field_path`, `file_path`, `created_at` |
| `forms` | `form_id`, `version`, `schema_json`, `etag`, `fetched_at` |

`records.status` is text constrained to `draft`, `submitted`, `synced`, readable in a
plain SQLite browser when support opens an exported diagnostics database.

`values_json` holds the whole answer map for a record. Per-field storage is deferred to
the sync work, which is where it pays off.

### Record ids

Ids are UUIDv7, generated on the device by `RecordIds.next()` when a draft is first
saved. The survey server accepts client ids and upserts by id, so there is no mapping
table and a record can be referenced (by photos, by linked-site fields) before it ever
syncs. v7 over v4 because time-ordered keys append to the primary key index: a
40,000-record import took 13.6 s against 41.8 s with v4 on the mid-range test phone.

The timestamp inside the id is never read back. `created_at` is the creation time.

### Draft lifecycle

```
(new) -> draft -> submitted -> synced
           |
           +-> deleted (Discard)
```

- `draft`: editable, autosaved, invisible to the office.
- `submitted`: validated on the device and frozen for sending.
- `synced`: acknowledged by the server. Set only by the sync engine.

Discard deletes the draft row and its media rows and files.

### Autosave

`DraftEditor` keeps the open draft in memory. Each edit marks it dirty; a debounced
coroutine writes it after `drafts.autosave_seconds` (default 10, range 1 to 60) with no
further edit. Page changes, `ON_STOP`, and Submit flush at once.

Saving on every keystroke was measured first and dropped: the full answer map is about
14 KB for the inspection form, and rewriting it on each key dropped frames on the
cheapest phone.

An autosave failure is never silent. It shows a persistent banner and retries on the next
edit.

### Process death

`CaptureViewModel` stores only `draftId`, `pageIndex`, and `pendingPhotoUri` in its
`SavedStateHandle`. On recreation it reloads the draft from the database. Field values
never go into saved state: a long form overflowed the binder limit and crashed in the
background with `TransactionTooLargeException`.

### Durability

The database opens in WAL mode with `synchronous=NORMAL`. WAL lets the form list read
while an autosave writes; autosave latency on the cheapest phone fell from about 35 ms
to 9 ms.

`NORMAL` can lose the most recent transactions on power loss without corrupting the
file. That is acceptable for autosave, which is already up to 10 seconds behind. It is
not acceptable for Submit, so the Submit transaction runs with `synchronous=FULL` on its
connection and restores `NORMAL` afterwards. Cost: about 25 ms per submit.

### Low storage

Starting a new draft is refused when free space on the data partition is under
`drafts.min_free_mb` (default 200): "Phone storage is almost full. Free up space to start
a new form." Existing drafts stay editable, because blocking them traps work that is
already on the phone. 200 MB leaves room for WAL checkpoints and a day of photos at
current sizes; revisit when photo compression lands.

### Configuration

Every tunable value is a key in `FieldnoteConfig`. Values come from three layers, later
layers winning:

1. `assets/fieldnote-defaults.json`, bundled with the app,
2. the deployment profile, `GET /v2/profile`, fetched at sign-in and with each form
   refresh and cached in `files/profile.json`,
3. debug-only overrides from the hidden developer screen, never present in release
   builds.

Each key declares a type, a default, and a range. A profile value outside its range is
clamped and logged, for example
`config: drafts.autosave_seconds 300 clamped to 60`. A profile key the app does not know
is logged once per load and ignored:
`profile: ignoring unknown key "drafts.autosaveSeconds"`. Ignoring rather than failing
keeps older app versions working when the office adds keys for newer ones.

Keys defined by this spec:

| Key | Default | Range |
| --- | --- | --- |
| `drafts.autosave_seconds` | 10 | 1 to 60 |
| `drafts.min_free_mb` | 200 | 50 to 2000 |

A profile that fails to parse as JSON is discarded whole and the previous cached profile
is kept, with `profile: invalid JSON at line 14, keeping profile from 2026-01-10`.

### Release builds

R8 runs on release builds. Form models are decoded through a polymorphic serializer
module R8 cannot trace, so `feature/forms/consumer-rules.pro` keeps their companions and
`serializer()` methods. Any module depending on `:feature:forms` inherits the rules.

## Testing

- `MigrationChainTest` (JVM): opens the oldest schema export, inserts one row per table,
  and runs every migration up to the current version. `./gradlew :core:db:verifySchemaExports`
  runs before unit tests in CI and fails on a missing export, a missing migration path, or
  a changed schema hash for an existing version.
- `CaptureProcessDeathTest` (instrumented): recreates the activity with a fresh
  ViewModel store mid-form and checks the draft and page come back.
- `DraftEditorTest` (JVM, virtual time): debounce timing, flush on page change and stop,
  and the banner on a simulated `SQLiteFullException`.
- `FieldnoteConfigTest` (JVM): one table of profile inputs covering clamping, unknown keys,
  and invalid JSON.
- Manual, once per release candidate: 20 battery pulls during autosave and 20 right after
  Submit on the old phone with a removable battery. Expected: no corruption, no submitted
  record reverting to draft, at most 10 seconds of typing lost.
- CI runs one instrumented smoke test against the minified staging build with
  `./gradlew :app:connectedStagingReleaseAndroidTest -Pfieldnote.minifiedTests=true` on an
  API 34 x86_64 emulator image. The property is refused for the prod flavor.

## Rollout

Pilot with one infrastructure inspection crew of four on the bundled form for two weeks
from 2026-01-15, with paper sheets kept as a backup. Success means no lost answers
reported and no crash-free rate below 99.5% in that period.

The pilot build carries a crash reporter and the diagnostics export below from day one,
since support will have no other way to see what happened on a phone in the field.

## Diagnostics export

Settings > About > Export diagnostics builds a zip and opens the Android share sheet. It
contains:

- a copy of `fieldnote.db` made with `VACUUM INTO`, so it is consistent even while an
  autosave runs and does not include the WAL file separately,
- the last 2,000 lines of the app log, which rotates at 1 MB,
- the cached deployment profile and the effective config after clamping,
- app version, Android version, device model, and free storage.

It never contains the session tokens or photo files. Photos would make the zip hundreds of
megabytes; support asks for specific photos when needed. The zip is written to the
cache directory and deleted after 24 hours.
