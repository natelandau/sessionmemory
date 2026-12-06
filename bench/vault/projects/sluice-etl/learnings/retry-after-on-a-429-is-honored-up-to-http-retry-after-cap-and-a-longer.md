---
title: Retry-After on a 429 is honored up to http.retry_after_cap, and a longer wait fails the stage
uuid: 4096c874-c286-4b23-926e-582757a75de2
summary: The orders API sends 429 with Retry-After when the 120 requests per minute budget is spent;
  ingest sleeps that long up to retry_after_cap (300s) and http.max_retries (5) times, then
  fails rather than hanging the nightly run.
created: '2026-02-11T17:25:13Z'
updated: '2026-02-11T17:25:13Z'
---
The partner allows 120 requests per minute per token. Over the limit it answers:

```
HTTP/1.1 429 Too Many Requests
Retry-After: 37
```

Settings in `sluice.toml`:

| Key | Default | Meaning |
| --- | --- | --- |
| `http.rate_limit_per_minute` | `120` | client-side token bucket, so 429s are rare |
| `http.max_retries` | `5` | per request, for 429 and 5xx |
| `http.retry_after_cap` | `"300s"` | longest single sleep |
| `http.backoff_base` | `"2s"` | used for 5xx, which carry no Retry-After |

A `Retry-After` larger than the cap is not shortened. Sleeping less would only
earn another 429. The request fails at once with:

```
ingest orders: Retry-After 3600s exceeds http.retry_after_cap 300s
```

The partner sends an hour-long Retry-After during its maintenance window. Failing
fast lets `--resume` pick the stage up after the window instead of holding a worker
pod for an hour.

`Retry-After` can also be an HTTP date. Both forms are parsed.

## Read when

- the orders stage fails on 429 or Retry-After
- changing the API rate limit settings
