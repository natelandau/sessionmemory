---
title: The orders API caps limit at 500 and sorts each page by updated_at then id
uuid: 0b083595-9e59-4286-ac2b-591336027e62
summary: Asking for limit above 500 returns 400 invalid_limit rather than clamping, and rows that
  share an updated_at second are ordered by id, which is why the watermark key is the pair
  (updated_at, id).
created: '2026-02-11T19:40:26Z'
updated: '2026-02-11T19:40:26Z'
---
`http.page_size` must be between 1 and 500. A larger value is sent as is and the
partner refuses it:

```
HTTP/1.1 400 Bad Request
{"error": "invalid_limit", "detail": "limit must be <= 500"}
```

Config validation now rejects it before any request:
`config: sources.orders.http.page_size 1000 is above the API maximum 500`.

Pages are sorted by `updated_at` ascending, then by `id`. `updated_at` has whole-second
precision, and at the end-of-day order export several hundred orders share one second.
The pager therefore records the last `(updated_at, id)` pair it saw, not just the
timestamp, and the dedupe stage keys orders on `(order_id, updated_at)`.

The `returns` endpoint (`/v3/returns`) has the same limit and ordering.

## Read when

- the orders API returns 400 invalid_limit
- reasoning about ties at the watermark
