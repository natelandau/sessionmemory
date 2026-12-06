---
title: Resumable media uploads
created: '2026-07-08T12:30:00Z'
updated: '2026-07-10T15:00:00Z'
status: shipped
---
# Resumable media uploads

Upload photos in chunks through an upload session that survives dropped connections,
networks that cap request sizes, and days offline, and verify every byte the server keeps.
Replaces the single `PUT /v2/media/{mediaId}` per photo from the photo attachments spec.

## Background

The single-request upload restarts a 1.1 MB photo from zero after every drop, which on a
site hotspot can mean many attempts per photo. In July one contractor's crews had photos
stuck for nine days: their office network routes traffic through a filtering proxy that
refuses request bodies over 1 MiB with its own HTML 413 page, and the app retried that
forever with no cap. 1,284 photos across 11 phones never left the devices.

## Goals

- An interrupted upload resumes from what the server already has, not from zero.
- Uploads work through proxies that limit request size to 1 MiB, and adapt to stricter
  limits without a profile change.
- The server never keeps a photo whose bytes differ from the file on the phone, and the app
  knows which chunk went wrong when it happens.
- A rejected upload stops retrying and tells the surveyor, instead of looping.
- Photos already stuck in the old path move over without any action from the crew.

## Non-goals

- Uploading from several phones' copies of one photo. A photo exists on one phone.
- Parallel chunk uploads. One chunk at a time keeps the protocol and the server simple, and
  the link is the bottleneck anyway.
- Upload of anything but photos and signatures.
- A general resumable upload library. The protocol is small and specific.

## Design

### Protocol

| Request | Purpose |
| --- | --- |
| `POST /v2/media/uploads` | create a session: body `media_id`, `record_id`, `bytes`, `sha256`; returns `upload_id`, `expires_at` |
| `HEAD /v2/media/uploads/{uploadId}` | returns `Upload-Offset`, the bytes the server holds |
| `PUT /v2/media/uploads/{uploadId}?offset=<n>` | append one chunk at offset n |
| `POST /v2/media/uploads/{uploadId}/complete` | finish: body `sha256`; server verifies and stores the photo |

Chunk requests use `Content-Type: application/offset+octet-stream` and carry
`X-Fieldnote-Chunk-Crc32c` with the chunk's CRC32C in hex.

A `PUT` at an offset other than the server's current one gets
`409 {"error": "offset_mismatch", "offset": <server offset>}` and appends nothing; the
client continues from the server's offset.

Creating a session for a `media_id` that already has a completed photo returns
`200 {"status": "complete"}`, so a client that lost the `complete` response does not upload
twice.

### Chunk size

`media.upload_chunk_kb`, default 512, range 64 to 8192. 512 KiB is half the contractor
proxy's limit, leaving room for headers, and small enough that a drop loses little. A value
outside the range is ignored with
`config: media.upload_chunk_kb 20000 out of range 64..8192, using 512`.

A `413` on a chunk, JSON or not, halves the chunk size for the rest of that upload, down to
64 KiB, and resends at once. At 64 KiB a further 413 fails the photo as `failed_rejected`.

Cost: over good Wi-Fi, 512 KiB chunks took about 6% longer than one request per photo for
200 photos on staging. Over a throttled 2G profile, chunked uploads finished sooner because
drops no longer cost whole photos.

### Client state

Database version 5 adds `media_uploads`:

| Column | Meaning |
| --- | --- |
| `media_id` | the photo |
| `upload_id` | server session id |
| `committed_offset` | last offset the client believes the server holds |
| `expires_at` | session expiry from the server |
| `chunk_kb` | chunk size in use, after any halving |

`committed_offset` is a hint. Before resuming, the worker always asks `HEAD` for
`Upload-Offset`, because a response can be lost after the server wrote a chunk.

The worker opens the photo by looking up `media.file_path` from `media_id` at the start of
every run, never from a path held from an earlier run.

### Integrity

Per chunk: the server computes CRC32C of the received bytes and compares it with the
header before appending. A mismatch returns
`422 {"error": "chunk_checksum_mismatch", "offset": 1572864}`; the worker resends that chunk
up to 5 times, then sets `upload_state = 'failed_checksum'` and keeps the file.

Per file: `complete` carries the sha256 that `photoglean` computed when it wrote the photo.
The server hashes the assembled file; a mismatch is `409 file_checksum_mismatch` and the
client restarts the photo from 0 with a new session.

CRC32C rather than sha256 per chunk: on the cheapest phone a 512 KiB sha256 took 11 ms
against 1.5 ms for CRC32C. TLS already protects the bytes in transit; the per-chunk check
guards against the app reading the wrong bytes. It found one such bug before release: the
media janitor could delete a just-renamed photo under a running upload, which truncated
the last chunk. The janitor now skips files modified in the last 60 seconds.

### Expiry

Sessions expire 24 hours after creation, regardless of activity. Afterwards `HEAD` and
`PUT` return `404 {"error": "upload_expired"}`. The worker deletes the local session row and
starts again at offset 0 with a new session, logging at info:

```
media: upload 7c1f... expired after 26h, restarting 0196c2e1-... from 0
```

Crews that reach Wi-Fi once a week will see some photos restart. Nothing partial is lost
that the server kept, since the server discards it anyway. The 24 hours keep abandoned
partial files out of the server's staging bucket, which is cleaned hourly.

### Retry policy

| Response | Action |
| --- | --- |
| network error, timeout, 5xx | WorkManager backoff from 30 s, capped at 5 h, no attempt limit |
| 413 | halve the chunk, resend at once |
| 422 `chunk_checksum_mismatch` | resend that chunk, up to 5 times, then `failed_checksum` |
| 409 `offset_mismatch` | continue from the server's offset |
| 409 `file_checksum_mismatch` | restart from 0, once; a second mismatch is `failed_checksum` |
| 404 `upload_expired` | new session from 0 |
| other 4xx | `failed_rejected`, keep the file, show the server's message |

No attempt limit on network errors, because crews may be offline for days and the photo is
still wanted. The old path's infinite retry on 413 was the problem, not the lack of a limit.

Photos in a `failed_*` state are listed on the sync screen under "Photos that could not be
uploaded" with the reason and a Retry button, which resets them to `pending`.

### Size limit

`media.max_file_mb`, default 40. Camera photos are resized well under it; the limit stops
gallery picks of huge files at attach time with "This photo is 52 MB. The limit is 40 MB."
rather than at upload hours later. The server refuses sessions over 50 MB.

### Ordering

The media worker uploads only photos whose record the server has accepted, oldest record
first and, within a record, in field order. A session for a photo whose record is unknown
to the server is refused with `422 record_unknown`; the worker treats that as "not yet"
and leaves the photo `pending` without counting a failure.

One photo at a time. After each completed photo the worker checks `isStopped` and its
constraints, so switching from Wi-Fi to mobile data stops photo uploads at the next photo
boundary when `sync.wifi_only_media` is on, rather than finishing a queue of 200.

Signatures are PNGs of a few KB and go through the same sessions, almost always in one
chunk.

### Keys

| Key | Default |
| --- | --- |
| `media.upload_chunk_kb` | 512 |
| `media.max_file_mb` | 40 |
| `media.chunked_uploads` | true, for one release only |

`media.chunked_uploads = false` sends photos through the old single-request path, without
the infinite 413 retry, in case the server side misbehaves after release. It is removed in
1.6.1.

## Testing

- `ChunkedUploadTest` against `FakeSurveyServer` with the upload endpoints and a settable
  clock: one parametrized table of plain upload, a 1 MiB proxy in front
  (`FakeProxyRule(maxBodyBytes = 1_048_576)` answering HTML 413), a drop after chunk 2, a
  corrupt chunk, a lost response after a successful chunk, an expired session, and a lost
  `complete` response. Each row checks the server's final sha256 and the bytes sent.
- Soak test on a physical phone: 500 photos uploading while capture continues. Zero
  checksum mismatches required; the first run found the janitor race.
- Manual on the emulator with `adb emu network speed gsm` and `adb emu network delay gprs`,
  toggling airplane mode every 20 seconds during 30 uploads: all complete, no restart from
  zero except expiry.

## Rollout

1.6.0 ships to the contractor's 11 phones from the internal track first, then to everyone
at 20% for two days and 100% after. On first start, 1.6.0 moves every `pending` photo into
the chunked path, which clears the contractor's 1,284 stuck photos on their next office
upload. Watch the server's daily counts of `upload_expired` and `chunk_checksum_mismatch`
during the staged rollout; a mismatch rate above 0.1% of chunks stops the rollout.
