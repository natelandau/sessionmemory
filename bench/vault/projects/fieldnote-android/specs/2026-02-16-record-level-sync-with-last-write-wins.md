---
title: Record-level sync with last write wins
summary: 'Push changed records in batches and pull other devices'' changes by cursor, and
  settle a conflict per whole record: the version with the newest updated_at wins.'
created: '2026-02-16T10:00:00Z'
updated: '2026-04-06T09:00:00Z'
status: superseded
superseded_by: 2026-04-06-field-level-merge-with-hybrid-logical-clocks.md
---
# Record-level sync with last write wins

Send submitted records to the survey server and bring down records other crew members
changed, so that every phone assigned to a site sees the same data. Conflicts are settled
per whole record: the version with the newest `updated_at` wins.

## Goals

- Submitted records reach the server on the next sync with any network.
- Records another device changed appear on this device after its next sync.
- A retried request never creates a duplicate.
- Sync works over a weak 2G link, just slowly.

## Non-goals

- Merging two edits to the same record. One version wins whole.
- Background sync while the app is closed. Sync runs on app start, after Submit, and
  from the Sync button.
- Photo upload. Photos ride along in the push for now and get their own design later.

## Design

### Push

Records with `dirty = 1`, oldest `updated_at` first, in batches of `sync.batch_size`
(default 50) to `POST /v2/sync/push`. The server applies a batch in one transaction and
answers per record with `accepted` or `superseded`. The app clears `dirty` on accepted
rows in one local transaction. A timed-out batch is resent as is; client ids make that
safe. The server caps batches at 200 (`413 batch_too_large`); the app halves the batch
for the rest of the run.

### Pull

`GET /v2/sync/changes?cursor=<token>&limit=500`. The cursor is an opaque server sequence
token stored in `sync_state.pull_cursor`, written in the same transaction as the pulled
records. The first draft of this spec used `since=<device time>`; that misses changes
whenever the device clock runs ahead of the server, so it was replaced before shipping.
`410 cursor_expired` after 30 days starts a full pull.

### Conflicts

The server compares the pushed record's `updated_at` with the stored one and keeps the
newer record whole. A push that loses gets `superseded`, and the device replaces its
local copy with the server's on the next pull.

This relies on device clocks being right. Phones use network time, and crews sync daily,
so the risk was judged low.

## Testing

Two `SyncEngine` instances against `FakeSurveyServer`, checking convergence after
interleaved edits, timeouts, and 413 responses.

## Superseded

On 2026-03-17 a phone whose clock had reset to 2025-01-01 after its battery died lost
every comparison for three days. 23 site records lost edits, and every `superseded`
answer also overwrote the local edit on the next pull. The records were restored from
the server's version history. The 1.1.3 stopgap blocks sync on a clock earlier than the
build date or the last server time.

Whole-record conflict handling also loses work when two people edit different fields of
one record, which crews do routinely on shared sites. Both problems are addressed by
field-level merge with hybrid logical clocks, which replaces the Conflicts section of
this spec. Push batching and the pull cursor carry over unchanged.
