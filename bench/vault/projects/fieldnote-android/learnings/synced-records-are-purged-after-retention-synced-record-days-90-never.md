---
title: Synced records are purged after retention.synced_record_days (90), never before every photo upload is confirmed
uuid: 708467de-430b-446d-9caa-2ac25ac814b6
summary: The daily fieldnote-purge worker deletes records synced more than 90 days ago, with
  their field rows and photo files, but skips any record that has a media row not in state
  uploaded or a local edit not yet pushed.
created: '2026-10-07T15:48:11Z'
updated: '2026-10-07T15:48:11Z'
---
Phones on long contracts reached 30,000 records and 18 GB of photos. The purge keeps
the device to recent work.

`fieldnote-purge` is unique periodic work, every 24 hours, with `requiresCharging` and
`requiresDeviceIdle`. It deletes a record when all of these hold:

- `status = 'synced'` and `synced_at` older than `retention.synced_record_days`
  (default `90`; `0` disables purging),
- no `record_fields` row with `dirty = 1`,
- every `media` row for it has `upload_state = 'uploaded'` and a server
  confirmation (`server_sha256` matches),
- the record is not pinned ("Keep on this phone" in the record menu).

Photos are deleted with the record. Drafts are never purged by age.

A purged record is still on the server. Opening it from search fetches it read-only
with `GET /v2/records/{id}` when online; offline, the search result says "Older than
90 days, available when online".

Each run logs `purge: removed 412 records, 1.3 GB; skipped 3 (unconfirmed media)`.

## Read when

- old records disappear from a device
- a phone runs out of storage
