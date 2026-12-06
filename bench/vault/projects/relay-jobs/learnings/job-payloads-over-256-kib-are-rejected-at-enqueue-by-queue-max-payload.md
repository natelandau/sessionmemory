---
title: Job payloads over 256 KiB are rejected at enqueue by queue.max_payload_bytes
uuid: 266910f3-354e-4c3a-b6e4-c82496df0927
summary: Enqueue fails with "enqueue - payload is N bytes, limit is 262144" when the JSON
  payload exceeds queue.max_payload_bytes; large inputs go in object storage and the job
  carries a reference.
created: '2026-01-09T10:05:44Z'
updated: '2026-01-09T10:05:44Z'
---
`Client.Enqueue` marshals the payload to JSON and checks its length before the insert.
Above `queue.max_payload_bytes` (default 262144, 256 KiB) it returns
`relayjobs.ErrPayloadTooLarge` with the text:

```
enqueue: payload is 301204 bytes, limit is 262144
```

The limit exists because the claim query returns whole rows. A few multi-megabyte
payloads made every claim batch slow and pushed the `relay_jobs` heap into TOAST
for rows that workers read on every attempt.

The limit can be raised in `rjsched.toml`, but the intended pattern is to write the
input somewhere else (a blob store, another table) and pass a key in the payload.

`rjctl enqueue` applies the same check client-side, so the error appears before any
network round trip.

## Read when

- an enqueue fails with a payload size error
- designing a job that carries a large input
