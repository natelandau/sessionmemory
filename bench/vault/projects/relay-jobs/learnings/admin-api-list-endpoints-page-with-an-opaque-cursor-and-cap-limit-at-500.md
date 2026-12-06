---
title: Admin API list endpoints page with an opaque cursor and cap limit at 500
uuid: b459591f-6156-4d36-929b-7e249cad3a13
summary: GET /v1/jobs returns next_cursor, a base64 of (run_at, id); passing limit above 500
  gets a 400 with "limit 2000 exceeds maximum 500", and offset is not accepted.
created: '2026-05-19T09:15:52Z'
updated: '2026-05-19T09:15:52Z'
---
`GET /v1/jobs?state=dead&queue=email&limit=100` returns:

```json
{"jobs": [...], "next_cursor": "MjAyNi0wNS0xOVQwOToxNTo1MlosNDQxMjA5"}
```

Pass `cursor=<next_cursor>` to get the next page; an empty `next_cursor` means the
end. The cursor is base64 of the last row's `run_at` and `id`, and the query is a
keyset scan `WHERE (run_at, id) > ($1, $2)`, so pages stay fast deep into a table of
millions of dead jobs. Clients must treat it as opaque; the encoding may change.

`offset` was in the first draft and was removed: page 400 of dead jobs took 6
seconds and kept a pool connection busy the whole time.

`limit` defaults to 50 and may not exceed 500:

```
400 {"error": "limit 2000 exceeds maximum 500"}
```

`GET /v1/schedules` uses the same cursor shape, keyed on `name`.

## Read when

- writing a client for the admin API
- paging through dead jobs
