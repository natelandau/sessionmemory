---
title: An upload session expires 24 hours after it is created and the app restarts that photo from byte 0
uuid: e2acd784-ba5c-4e04-8245-dfabfe730412
summary: The server discards incomplete upload sessions after 24 hours; a PUT or HEAD on an
  expired one returns 404 upload_expired, and the media worker creates a new session rather
  than treating it as a failure.
created: '2026-07-08T15:46:02Z'
updated: '2026-07-08T15:46:02Z'
---
`media_uploads` stores, per photo, the `upload_id`, `committed_offset`, and
`expires_at` returned by `POST /v2/media/uploads`. Sessions live 24 hours from
creation, regardless of activity.

Before resuming, the worker sends `HEAD /v2/media/uploads/{uploadId}` and reads
`Upload-Offset`, which is the server's word on how much it has. The local
`committed_offset` is only a hint, since a response can be lost after the server wrote
the chunk.

If `HEAD` or `PUT` returns `404 {"error": "upload_expired"}`, the worker deletes the
local session row and starts a new session at offset 0. This is normal for crews that
go a weekend without Wi-Fi. It is logged at info, not error:

```
media: upload 7c1f... expired after 26h, restarting 0196c2e1-... from 0
```

The 24 hour limit is the server's, chosen so abandoned partial files do not pile up in
its staging bucket. The app does not try to beat it by uploading partial photos on
mobile data.

## Read when

- photos re-upload from the start after a few days offline
- seeing upload_expired
