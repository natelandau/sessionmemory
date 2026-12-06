---
title: Media uploads are sent in 512 KiB chunks because one customer's proxy rejects request bodies over 1 MiB with 413
uuid: 01b3f0a7-7d3b-4f2d-93e2-f2bb2988e766
summary: media.upload_chunk_kb defaults to 512; a contractor network's filtering proxy answers
  413 Request Entity Too Large above 1 MiB, which the old single PUT hit on every photo, and
  half the limit leaves room for headers and multipart overhead.
created: '2026-07-08T13:10:57Z'
updated: '2026-07-08T13:10:57Z'
---
Since app 1.6, a photo is uploaded through an upload session (`POST /v2/media/uploads`)
and then `PUT /v2/media/uploads/{uploadId}?offset=<n>` with one chunk per request.
Chunk size is `media.upload_chunk_kb`, default `512`.

The reason for 512: one contractor's office network routes all traffic through a
filtering proxy that refuses any request body over 1 MiB. Its response is an HTML page
with status 413, not the survey server's JSON, so the old client logged
`upload failed: HTTP 413 (non-JSON body)` and retried the same 1.1 MB photo forever.

Values:

- minimum `64`, maximum `8192`; outside that the profile value is ignored with
  `config: media.upload_chunk_kb 20000 out of range 64..8192, using 512`,
- a 413 on a chunk halves the chunk size for the rest of the upload, down to 64,
- the server accepts up to 8 MiB per chunk.

On a good connection 512 KiB costs about 6% more time than one request per photo,
measured over 200 photos on staging.

## Read when

- uploads fail with 413 on some networks
- tuning upload chunk size
