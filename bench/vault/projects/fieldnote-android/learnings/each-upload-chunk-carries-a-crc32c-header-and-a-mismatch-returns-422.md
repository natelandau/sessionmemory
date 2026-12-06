---
title: Each upload chunk carries a CRC32C header, and a mismatch returns 422 and retries only that chunk
uuid: e76fc038-d8c6-4edf-9a80-1eb255cd9382
summary: The app sends X-Fieldnote-Chunk-Crc32c with every PUT; the server checks it before
  appending, answers 422 chunk_checksum_mismatch on a bad chunk, and the final complete call
  also verifies the whole file's sha256.
created: '2026-07-08T16:58:40Z'
updated: '2026-07-08T16:58:40Z'
---
Every chunk `PUT` includes:

```
Content-Type: application/offset+octet-stream
X-Fieldnote-Chunk-Crc32c: 5b1e09a7
```

(the CRC32C of the chunk bytes, hex). The server computes its own before appending.
On a mismatch it appends nothing and returns
`422 {"error": "chunk_checksum_mismatch", "offset": 1572864}`. The worker resends that
chunk up to 5 times, then marks the photo `upload_state = 'failed_checksum'` and keeps
the file.

After the last chunk, `POST /v2/media/uploads/{uploadId}/complete` sends
`{"sha256": "<hex>"}` of the whole file, which `photoglean` computed when it wrote the
photo. A mismatch there (`409 file_checksum_mismatch`) restarts the upload from 0.

Why per-chunk checks when TLS already protects the bytes: the mismatches seen in
testing came from the app side, from reading a file that `MediaJanitor` was deleting
during a rename. The per-chunk check found that race; the final hash alone would only
have shown a corrupt photo once.

CRC32C rather than sha256 per chunk because hashing on older phones cost more than
the network time for small chunks.

## Read when

- seeing chunk_checksum_mismatch or failed_checksum
- changing how photos are read for upload
