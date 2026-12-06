---
title: Duplicates within one file are removed with a temp table unique index, not a Python set
uuid: 39b79ca1-ae17-4d78-81ac-28b50567a8bf
summary: Streaming ingest cannot hold every key of a 61 million row file in memory, so in-file dedupe
  copies key hashes into a temporary table with a unique index and lets ON CONFLICT DO NOTHING drop
  repeats.
created: '2026-10-09T10:20:48Z'
updated: '2026-10-09T10:20:48Z'
---
Before chunked ingest, in-file dedupe kept a `set` of 16-byte key hashes. For the
inventory snapshot that set alone took about 5.8 GB.

The dedupe stage now creates, per file:

```sql
CREATE TEMP TABLE dedupe_keys (
  key_hash bytea PRIMARY KEY,
  line_no  bigint NOT NULL
) ON COMMIT DROP;
```

and for each chunk:

```sql
INSERT INTO dedupe_keys SELECT key_hash, line_no FROM ...
ON CONFLICT (key_hash) DO UPDATE SET line_no = excluded.line_no
WHERE excluded.line_no > dedupe_keys.line_no
RETURNING ...;
```

so the last line of a key in the file wins, as before. Rows whose line lost are
deleted from staging at the end.

Key hashes are `blake2b` with a 16-byte digest over the normalized key columns joined
by `\x1f`. Collisions at that size are not a practical concern.

The temporary table lives in the warehouse session, so its size counts against
`temp_file_limit` (set to 20 GB for the load role).

## Read when

- dedupe memory use grows with file size
- changing how in-file duplicates are chosen
