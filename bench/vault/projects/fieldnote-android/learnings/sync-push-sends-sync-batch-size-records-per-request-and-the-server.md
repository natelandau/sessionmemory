---
title: Sync push sends sync.batch_size records per request and the server refuses batches over 200
uuid: 6863601f-4a97-4f0e-b479-a7b082011887
summary: The push loop sends 50 changed records per POST /v2/sync/push by default; the server
  answers 413 batch_too_large above 200, and a batch is retried whole because the server
  applies it in one transaction.
created: '2026-02-18T15:12:33Z'
updated: '2026-02-18T15:12:33Z'
---
`SyncEngine.push()` reads records whose `dirty = 1`, oldest `updated_at` first, and
posts them in batches of `sync.batch_size` (default `50`) to `POST /v2/sync/push`.
Media is never in the push body; it goes through its own upload path.

The server applies a batch in one transaction and answers with the accepted ids. Only
then does the app clear `dirty` on those rows, in one local transaction. If the request
times out the batch is retried as is; ids are client-generated, so a retry cannot
create duplicates.

Limits:

- the server refuses more than 200 records with
  `413 {"error": "batch_too_large", "max": 200}`, and the app halves the batch size
  for the rest of that sync,
- a batch body over 4 MB is split before sending, whatever the count, since a few
  forms carry long free text.

Lowering `sync.batch_size` to 10 helps on a weak 2G link where a 50-record request
times out after the 30 second read timeout.

## Read when

- sync is slow or times out on poor connections
- seeing 413 batch_too_large
