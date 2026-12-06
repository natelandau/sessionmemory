---
title: On-device data retention
summary: Purge old records and photos overnight on the charger once the server has confirmed
  them, keep discarded drafts in a trash for a week, and show crews what uses their storage.
created: '2026-10-05T09:00:00Z'
updated: '2026-10-09T12:00:00Z'
status: shipped
---
# On-device data retention

Keep phones on long contracts from filling up: remove records and photos the server has
safely stored once they are old, give discarded drafts a short trash instead of instant
deletion, and show crews where their storage goes.

## Goals

- A phone's storage use levels off instead of growing for the life of a contract.
- Nothing is removed from the phone until the server provably has it.
- A discarded draft can be recovered for a week.
- Crews and support can see what uses space on a phone.

## Non-goals

- Server-side retention. The server keeps records under the contract's terms.
- Removing drafts by age. A draft is unfinished work; only the surveyor discards it.
- Compressing old photos further on the device.

## Design

### Purge worker

`fieldnote-purge` is unique periodic work every 24 hours with `requiresCharging` and
`requiresDeviceIdle`, so it runs overnight on the charger.

A record is removed with its `record_fields`, `media` rows, and photo files when all hold:

- `status = 'synced'` and `synced_at` older than `retention.synced_record_days`
  (default 90, `0` disables purging),
- no dirty field,
- not pinned ("Keep on this phone" in the record menu),
- every photo is `uploaded` and `media.server_sha256` equals the local sha256.

`server_sha256` comes from the `complete` response of the upload session. Photos uploaded
before 1.6.0 have none; the purge asks the server for their hashes in batches of 500
(`POST /v2/media/hashes`) and fills the column first. A photo the server does not have is
set back to `pending` and uploaded again.

Each run logs `purge: removed 412 records, 1.3 GB; skipped 3 (unconfirmed media)`.

### Trash

Discard sets `records.discarded_at` and hides the draft. A snackbar offers Undo for 8
seconds. Settings > Trash lists discarded drafts with photo thumbnails and Restore. The
purge deletes drafts discarded more than `retention.trash_days` (default 7, range 1 to 60)
ago, then their photo files.

A discarded shared draft sends a delete on the next sync; restoring it pushes it again.

### Purged records in search

Search covers purged records by id, site, and form through a small `purged_records` table
(id, site id, form id, synced date). Opening one online fetches it read-only with
`GET /v2/records/{id}`; offline the result says "Older than 90 days, available when online".

### Storage screen

Settings > Storage shows records, photos, offline maps, trash, and free space, from
`media` and `tile_packs` row sizes rather than walking the files (6 seconds on a contract
phone). Buttons: Empty trash, and a link to Maps.

### Database

Version 7 adds `records.synced_at`, `records.pinned`, `records.discarded_at`,
`media.server_sha256`, and the `purged_records` table.

## Testing

- `PurgeRuleTest`: one table of record and media states against keep or remove.
- `PurgeWorkerTest` with a copy of a contract phone's database: 21,400 records and
  12.6 GB of photos removed, 3 skipped for unconfirmed media and re-queued.
- `TrashTest`: discard, undo, restore, and deletion after the trash period with virtual
  time.

## Rollout

Ships in 1.9.0. The first run on a long-contract phone takes several minutes on the
charger; support is told to expect a large one-time drop in storage use.
