---
title: ctl protocol is JSON lines with a required id and a 64 KiB line limit
uuid: 2ccaafae-bea4-4bc0-9d02-ae8d63f96bd0
summary: Each request on the control socket is one JSON object per line with an "id" the reply
  echoes; lines over 65536 bytes close the connection with "line too long".
created: '2026-08-05T15:55:09Z'
updated: '2026-08-05T15:55:09Z'
---
The control protocol is newline-delimited JSON. A request:

```json
{"id": 7, "cmd": "seek", "args": {"seconds": 90}}
```

The reply echoes the id: `{"id": 7, "ok": true}` or
`{"id": 7, "ok": false, "error": "unknown command: skip"}`. A request with no `id`
gets `{"id": null, "ok": false, "error": "missing id"}`, because scripts that pipeline
several requests could not match replies otherwise.

The reader caps a line at 65536 bytes. A longer line gets the error `line too long`
and the server closes the connection, since the rest of the line cannot be found
reliably. `queue add` with many paths should send several requests.

Events (track change, pause) are pushed only to clients that sent `subscribe`.

## Read when

- writing a script or plugin that drives cassette
- adding a ctl command
