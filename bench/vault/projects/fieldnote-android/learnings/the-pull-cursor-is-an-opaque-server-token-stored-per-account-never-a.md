---
title: The pull cursor is an opaque server token stored per account, never a device timestamp
uuid: 09c35a1e-82cb-4b62-bf3f-6c5dd659d85c
summary: GET /v2/sync/changes takes the cursor the previous pull returned; sync_state keeps
  one per account, and clearing it forces a full re-download rather than a gap.
created: '2026-02-18T11:20:45Z'
updated: '2026-02-18T11:20:45Z'
---
Pulling changes made by other devices uses `GET /v2/sync/changes?cursor=<token>&limit=500`.
The response holds the changed records and `next_cursor`. The app stores `next_cursor`
in `sync_state.pull_cursor` for the signed-in account, in the same local transaction
that writes the records. A crash between the two cannot skip changes.

The cursor is a server sequence number, base64-encoded with the server's shard id.
Treat it as opaque: never parse it, compare it, or build one.

An earlier draft passed `since=<last sync time>` from the device clock. It missed
changes whenever the device clock ran ahead of the server's, which is exactly the
case on phones that lose network time in the field.

When `has_more` is true the app pulls again at once. A `410 cursor_expired` (cursors
older than 30 days) clears the cursor and starts a full pull of every record assigned
to the account, which shows "Downloading site records" with a count.

Signing in as a different account never reuses the previous account's row.

## Read when

- a device is missing records another crew member synced
- seeing 410 cursor_expired
