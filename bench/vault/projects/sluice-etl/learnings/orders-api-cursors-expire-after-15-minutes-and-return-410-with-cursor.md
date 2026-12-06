---
title: Orders API cursors expire after 15 minutes and return 410 with cursor_expired
uuid: 1234b3a7-a880-4726-aa0b-1f0edbe21717
summary: The partner orders API invalidates a pagination cursor 15 minutes after it was issued,
  so a page fetch delayed by rate-limit waits gets HTTP 410; ingest restarts the pull from the
  watermark instead of failing.
created: '2026-02-11T15:10:37Z'
updated: '2026-02-11T15:10:37Z'
---
`GET /v3/orders?updated_since=...&limit=500` returns `next_cursor` with each page. The
cursor is valid for 15 minutes from the response that issued it. A later request
fails:

```
HTTP/1.1 410 Gone
{"error": "cursor_expired", "detail": "cursor older than 900s"}
```

A long run of 429 responses can easily make the next page request later than that.

`sluice_etl.ingest.http.OrdersPager` treats `cursor_expired` as a restart, not an error:
it discards the cursor and requests page one again with `updated_since` set to the
largest `updated_at` already fetched in this run. Rows fetched twice are removed by the
dedupe stage.

Restarts are counted. After `http.max_cursor_restarts` (default `3`) in one stage the
stage fails with:

```
ingest orders: cursor expired 4 times, last updated_at 2026-02-10T18:22:05Z
```

which usually means the rate limit is too tight for the volume.

## Read when

- the orders ingest logs 410 or cursor_expired
- tuning orders API paging
